"""意图节点。模型负责提取，Python 负责上下文边界和必要参数检查。"""

import json
import re
from functools import lru_cache
from typing import Annotated, Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src import config
from src.knowledge import KnowledgeBase
from src.llm import LLMError
from src.schemas import Kind, Text, outside_mayhem

Intent = Literal[
    "augment_query", "augment_recommendation", "champion_build", "synergy_analysis",
    "item_build", "team_analysis", "patch_query", "screenshot_analysis", "match_review", "other",
]
Names = Annotated[list[Text], Field(max_length=12)]


class StructuredModel(Protocol):
    def complete_structured[T: BaseModel](self, question: str, schema: type[T]) -> T: ...


class MatchContext(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    champion: Text | None = None
    candidate_augments: Names = Field(default_factory=list)
    owned_augments: Names = Field(default_factory=list)
    items: Names = Field(default_factory=list)
    ally_team: Names = Field(default_factory=list, max_length=5)
    enemy_team: Names = Field(default_factory=list, max_length=5)
    server: Text | None = None
    patch: Text | None = None
    stage: Text | int | None = None
    playstyle: Text | None = None


class IntentResult(MatchContext):
    intent: Intent
    intents: list[Intent]
    need_search: bool = False
    need_knowledge: bool = False
    need_scoring: bool = False
    need_clarification: bool = False
    clarification_question: Text | None = None
    new_match: bool = False
    confirmed_augment: Text | None = None

    @model_validator(mode="after")
    def check_primary(self) -> Self:
        if self.intent not in self.intents or len(set(self.intents)) != len(self.intents):
            raise ValueError("全部意图必须包含主意图且不能重复")
        return self


class Route(BaseModel):
    # 查询目标单独保存，不能把查过的装备或强化自动记成已拥有。
    result: IntentResult
    targets: dict[Kind, list[str]]
    scope: tuple[str, str] | None
    warnings: list[str] = Field(default_factory=list)
    model_failed: bool = False
    ranking_limit: int | None = None

    @property
    def fixed_recommendation(self) -> bool:
        # 推荐本身就包含联动分析。公告、阵容等额外意图仍需独立规划。
        return self.result.need_scoring and set(self.result.intents) <= {
            "augment_recommendation", "synergy_analysis",
        }
    retrieval_query: str | None = None


def _unique(values):
    return list(dict.fromkeys(values))


def _scope(kb: KnowledgeBase, server: str | None, patch: str | None):
    if server and patch:
        return server, patch
    options = [(s, p) for s, p in kb.available_scopes
               if (not server or s.casefold() == server.casefold()) and (not patch or patch == p)]
    if len(options) == 1:
        return options[0]
    # 历史公告可能有独立的版本，不能拿现版资料填补。
    history = {(p.server, p.patch) for p in kb.patches if p.patch == patch
               and p.server != "GLOBAL" and not server}
    if len(history) == 1:
        return next(iter(history))
    servers = {s for s, _ in kb.available_scopes}
    if not server and patch and len(servers) == 1:
        return next(iter(servers)), patch
    return None


@lru_cache(maxsize=8)
def _matcher(kb: KnowledgeBase, scope: tuple[str, str]):
    # 缓存只包含静态名称，不保留用户提问或对局记录。
    labels = {}
    for kind in ("champion", "item", "augment"):
        for name in sorted(kb.vocabulary(kind, *scope)):
            labels.setdefault(name.casefold(), []).append((kind, name))
    words = []
    for label in sorted(labels, key=lambda s: -len(s)):
        pattern = re.escape(label)
        if label.isascii():
            pattern = r"(?<![a-z0-9])" + pattern + r"(?![a-z0-9])"
        if len(label) == 1:
            pattern = r"^" + pattern + r"$"
        words.append(pattern)
    return re.compile("|".join(words) or r"(?!)", re.I), labels


def _mentions(kb, text, scope):
    result = {"champion": [], "item": [], "augment": []}
    if not scope:
        return result
    # 长名称优先，防止“升级：无尽之刃”被同时识别成已购装备。
    pattern, labels = _matcher(kb, scope)
    for found in pattern.finditer(text):
        for kind, label in labels.get(found.group().casefold(), []):
            # “属性”也是“属性！”的简称。装备属性、基础属性等普通用语不能触发强化查询。
            if kind == "augment" and label in ("属性", "属性！") and re.search(
                r"(?:装备|基础|面板|物品|的)\s*$", text[:found.start()]
            ):
                continue
            result[kind].append(label)
    for kind in result:
        result[kind] = _unique(result[kind])
    if result["item"] and not re.search("强化|候选|联动|搭配|三选一|四选一", text):
        result["augment"] = [v for v in result["augment"] if v != "属性"]
    return result


CURRENT_VERSION = (r"(?:当前|最新|现行|现在的?|目前)(?:游戏)?版本|版本号?是多少|"
                   r"(?:现在|目前|当前)(?:是|用的?是?)?(?:什么|哪个|多少|几)(?:游戏)?版本|"
                   r"(?:现在|目前|当前)(?:的)?(?:海克斯大乱斗|国服|全球)(?:是)?(?:什么|哪个|多少)?版本")


def _detect(text, targets) -> list[Intent]:
    if not any(targets.values()) and re.search(
            r"最新(?:的)?(?:海克斯大乱斗|海克斯)?(?:装备|强化|英雄平衡)(?:有哪些|有什么|列表)?[？?。]?$", text):
        return ["patch_query"]
    rules = [
        ("screenshot_analysis", r"截图|识图|识别图片"),
        ("match_review", r"复盘|上局分析"),
        ("augment_recommendation", r"三选一|3选1|四选一|4选1|选哪|选谁|怎么选(?!择阵容)|推荐强化|强化推荐|候选|评分|选什么"),
        ("synergy_analysis", r"联动|协同|冲突|(?<!装备)搭配|配合|能触发"),
        ("patch_query", r"更新|改动|削弱|加强|补丁|公告|热修|版本变化|版本.*调整|"
                        rf"{CURRENT_VERSION}|(?:英雄|装备|强化|平衡).{{0,8}}(?:调整|变化|新增|删除|禁用|移除|修改)|"
                        r"(?:新增|删除|禁用|移除|修改).{0,8}强化"),
        ("team_analysis", r"阵容|团战"),
        ("item_build", r"出装|装备推荐|买什么|装备属性|装备搭配"),
        ("champion_build", r"流派|玩法(?!偏好)|怎么玩|英雄技能|技能介绍"),
        ("augment_query", r"强化效果|强化查询|查询强化|强化介绍"),
    ]
    tasks = [name for name, pattern in rules if re.search(pattern, text)]
    if not tasks:
        if targets["augment"] or re.search("强化|海克斯", text):
            tasks.append("augment_query")
        elif targets["item"] or "装备" in text:
            tasks.append("item_build")
        elif targets["champion"]:
            tasks.append("champion_build")
    return tasks or ["other"]


def _declared(kb, text, scope, label, kind):
    """只在明确陈述的字段中提取名称。逗号后的追问、假设和建议不能写入状态。"""
    for part in re.finditer(rf"(?:{label})[是有：:\s]*([^，,。；;！!\n]+)", text):
        prefix = re.split(r"[，,。；;！!\n]", text[:part.start()])[-1]
        if re.search(r"假如|假设|如果|要是|是否|并非|没有|还没|不是|推荐|建议|可能|未|别|不", prefix):
            continue
        value = re.split(
            r"当前英雄|已有强化|候选|当前装备|装备栏|我方|己方|对面|敌方|偏好|三选一|想问|查询",
            part[1],
        )[0]
        if re.search(r"吗|[?？]|假设|如果|推荐|建议", value):
            continue
        names = _mentions(kb, value, scope)[kind]
        # 兼容中文、英文逗号分隔的名字，但遇到下一个字段或自然语言就停止。
        tail = text[part.end():]
        while tail.startswith(("，", ",")) and scope:
            piece = re.split(r"[，,。；;！!\n]", tail[1:])[0]
            if not kb.lookup(kind, piece.strip(), server=scope[0], patch=scope[1]):
                break
            names.append(piece.strip())
            tail = tail[len(piece) + 1:]
        if names:
            return _unique(names)
    return []


def _clarify(tasks, state, targets):
    missing = []
    if "augment_recommendation" in tasks:
        if not state.champion:
            missing.append("当前英雄")
        if len(set(state.candidate_augments)) not in (3, 4) or len(
                set(state.candidate_augments)) != len(state.candidate_augments):
            missing.append("三个不同的候选强化（四选一时提供四个）")
    if "champion_build" in tasks and not state.champion:
        missing.append("当前英雄")
    if "item_build" in tasks and not state.champion and not targets["item"]:
        missing.append("英雄或装备名称")
    if "augment_query" in tasks and not targets["augment"]:
        missing.append("要查的强化名称")
    if "team_analysis" in tasks and not (state.ally_team or state.enemy_team):
        missing.append("已知的己方或敌方阵容")
    if "synergy_analysis" in tasks and not (
        targets["augment"] or state.owned_augments or state.candidate_augments
    ):
        missing.append("要分析的强化名称")
    return "请补充" + "、".join(_unique(missing)) + "。" if missing else None


def _ranking_limit(text: str) -> int | None:
    """只处理英雄整体样本榜，不能用它回答个人胜率或强化、装备胜率。"""
    if "胜率" not in text or re.search("强化|装备|出装|个人|我的|这局|本局|三选一|四选一", text):
        return None
    if not re.search(r"胜率\s*(?:排行|排名|榜|前|最高|top)|英雄.*胜率.*(?:榜|排名|排行)|"
                     r"英雄.*(?:榜|排名|排行).*胜率|哪些英雄.*胜率高|哪个英雄.*胜率高", text, re.I):
        return None
    if re.search("全部|所有|完整榜", text):
        return 1000
    count = re.search(r"(?:前|top|最高的?)\s*([1-9]\d{0,2}|[一二三四五六七八九十])(?![\d.十])", text, re.I)
    if count:
        value = count[1]
        return int(value) if value.isdecimal() else "一二三四五六七八九十".index(value) + 1
    return 1 if re.search("哪个英雄|第一名|胜率最高的英雄是谁", text) else 10


def offline_requested(text: str) -> bool:
    return bool(re.search(r"(?:不要|不用|无需|禁止|不必|别|不)\s*(?:联网|上网|搜索网页|全网搜|搜网|调用搜索)|"
                          r"(?:只|仅)(?:使用|用|查|看|依据|根据)?本地|离线(?:查询|回答|模式|检索)", text))


def latest_requested(text: str) -> bool:
    return bool(re.search(rf"{CURRENT_VERSION}|最新|latest|实时|热修|刚更新|刚改动|"
                          r"(?:是否|已经|已被|被|是不是).{0,6}(?:禁用|下架|修改|删除|移除)|"
                          r"(?:禁用|下架|移除|修改|删除)了?吗|"
                          r"(?:仍然?|还|现在).{0,5}(?:有效|生效|可用|能用|能选|能触发|能联动|存在)", text, re.I))


def _needs_search(text: str, tasks: list[Intent], extracted: IntentResult | None) -> bool:
    if offline_requested(text):
        return False
    if latest_requested(text) or re.search(
        r"社区|玩家攻略|玩家讨论|网友|全网|搜一下|网上查|"
        r"联网|上网(?:查|搜)|全网搜|网页搜索|新增|禁用|下架|暂时关闭|(?:是否|被|已).{0,6}(?:修改|删除|移除)|"
        r"(?:修改|删除|移除).{0,6}强化|强化.{0,6}(?:修改|删除|移除)", text
    ):
        return True
    # 普通推荐和本地榜单不应因模型猜测需要联网而显示过期提示。
    if "augment_recommendation" in tasks:
        return False
    return bool(extracted and extracted.need_search)


def route(text: str, context: MatchContext, kb: KnowledgeBase,
          model: StructuredModel | None = None) -> Route:
    """先用同一套本地规则识别明确的推荐。只把仍需理解的输入交给模型。"""
    local = _parse_route(text, context, kb, None)
    if model is None or local.ranking_limit is not None or local.result.confirmed_augment:
        return local
    if local.fixed_recommendation and not local.result.need_search:
        # 显式选项缺失时直接追问。仅依赖上文候选时，防止把“装备怎么选”当成强化。
        explicit = re.search("三选一|四选一|3选1|4选1|强化推荐|推荐强化|候选强化", text)
        followup = re.fullmatch(
            r"(?:这几个|这三个|这四个|这轮|这次|强化)?(?:该|应该)?"
            r"(?:怎么选|选哪个|选哪一个|选什么|选谁|选哪项|选哪个强化|怎么选强化)[？?！!。]*",
            text.strip(),
        )
        supplied_hero = not context.champion and text.strip() in local.targets["champion"]
        if explicit or len(local.targets["augment"]) >= 3 or (
            not local.result.need_clarification and (followup or supplied_hero)
        ):
            return local
    return _parse_route(text, context, kb, model)


def specified_servers(text: str) -> list[str]:
    names = re.findall(r"国服|全球|美服|韩服|台服|欧服|(?<![a-z])(?:CN|KR|NA|EUW|TW|GLOBAL)(?![a-z])", text, re.I)
    aliases = {"国服": "CN", "全球": "GLOBAL", "美服": "NA", "韩服": "KR", "台服": "TW", "欧服": "EUW"}
    return _unique(aliases.get(name, name.upper()) for name in names)


def specified_scope(text: str):
    """会话写入和查询共用显式服务器、版本解析。"""
    version = re.search(r"(?<![\d.])\d{1,3}\.\d{1,3}(?![\d.%])", text)
    servers = specified_servers(text)
    return (servers[0] if servers else None, version.group() if version else None)


def _parse_route(text: str, context: MatchContext, kb: KnowledgeBase,
                 model: StructuredModel | None) -> Route:
    text = text.strip()
    reset = bool(re.search(
        r"(?:^|[，。,])\s*(?:请|帮我|我想|我要)?(?:新建对局|开始新对局|新的一局|新开一局|新对局|下一局|开新局)",
        text,
    ))
    state = MatchContext() if reset else context.model_copy(deep=True)
    warnings = []
    outside = outside_mayhem(text)
    if outside:
        return Route(result=IntentResult(**context.model_dump(), intent="other", intents=["other"]),
                     targets={"champion": [], "augment": [], "item": []}, scope=None)
    ranking_limit = _ranking_limit(text)
    extracted = None
    if model and ranking_limit is None:
        try:
            prompt = config.load_prompt(config.INTENT_PROMPT)
            payload = json.dumps({"input": text, "context": state.model_dump()}, ensure_ascii=False)
            extracted = model.complete_structured(prompt + "\n" + payload, IntentResult)
        except (LLMError, config.PromptError, ValueError):
            warnings.append("意图模型不可用，已使用本地规则。")

    server, version = specified_scope(text)
    if version:
        state.patch = version
    if server:
        state.server = server
    if extracted:
        for field in ("server", "patch", "stage", "playstyle", "champion"):
            value = getattr(extracted, field)
            if value is not None and str(value).casefold() in text.casefold() and not getattr(state, field):
                setattr(state, field, value)
    scope = _scope(kb, state.server, state.patch)
    if ranking_limit is not None:
        # 在范围解析之后直接查榜。不能让模型把榜单改派到版本公告或改变对局。
        # 和全文检索一样使用现有 other 类别，具体查询类型由本地路由单独保存。
        result = IntentResult(
            **state.model_dump(), intent="other", intents=["other"],
            need_knowledge=True, need_search=_needs_search(text, [], None),
            need_clarification=scope is None, new_match=reset,
            clarification_question=None if scope else "请指定要查询英雄胜率榜的服务器和版本。",
        )
        return Route(result=result, targets={"champion": [], "augment": [], "item": []},
                     scope=scope, ranking_limit=ranking_limit)
    # 其他版本只借用名称断词，查资料仍必须用用户指定的范围。
    names_scope = scope if scope in kb.available_scopes else _scope(kb, None, None)
    targets = _mentions(kb, text, names_scope)
    tasks = extracted.intents.copy() if extracted else _detect(text, targets)
    if extracted:
        tasks = _unique([extracted.intent, *tasks])
        if tasks == ["other"] and _needs_search(text, tasks, extracted):
            # 模型只标记了搜索意图时，仍先执行本题可明确识别的本地查询。
            tasks = _detect(text, targets)
    if not extracted and (
        (context.candidate_augments and not context.champion and targets["champion"]
         and tasks == ["champion_build"] and not reset)
        or (len(targets["augment"]) in (3, 4) and tasks == ["augment_query"]
            and not re.search("查询|效果|介绍|解释", text))
    ):
        tasks = ["augment_recommendation"]
    # 只接受用户自己的明确选择。模型的确认字段没有写入对局的权限。
    confirm = re.fullmatch(
        r"(?:我(?:已经|已)?|已经)?(?:确认选择了?|确认选了?|选择了|选了|已选|锁定了|确定选|选择的是|选定|选(?!哪|谁|什么))\s*[：:]?\s*([^，,。？?]+)。?", text
    )
    confirmed = None
    if confirm and scope:
        hits = kb.lookup("augment", confirm[1], server=scope[0], patch=scope[1])
        # 先按完整名称识别“罪恶快感！”等条目，只有未命中时才去掉句尾感叹号。
        if not hits and confirm[1].endswith(("!", "！")):
            hits = kb.lookup("augment", confirm[1].rstrip("!！"), server=scope[0], patch=scope[1])
        if len(hits) == 1:
            confirmed = hits[0].record.name_cn
            previous = [v for v in state.owned_augments if v not in hits[0].record.aliases]
            state.owned_augments = _unique([*previous, confirmed])
            state.candidate_augments = []
        else:
            warnings.append("没有唯一匹配的强化，未记录选择。")
    if confirm or (reset and tasks == ["other"]):
        tasks = ["other"]
    if not confirm:
        for label, field, kind in [
            ("已有强化|已有(?!装备)|已拥有(?:强化)?", "owned_augments", "augment"),
            ("当前装备|已有装备|已出|出了|装备栏|装备(?=[：:])", "items", "item"),
            ("我方|己方|队友", "ally_team", "champion"),
            ("对面|敌方|对方", "enemy_team", "champion"),
        ]:
            names = _declared(kb, text, scope, label, kind)
            if names:
                setattr(state, field, names)
        hero = re.search(r"(?:当前英雄|英雄|我玩|我是|我用)[：:\s]*([^，,。；;\s]+)", text)
        if hero and (names := _mentions(kb, hero[1], names_scope)["champion"]):
            state.champion = names[0]
        else:
            solo = [v for v in targets["champion"] if v not in state.ally_team + state.enemy_team]
            if len(solo) == 1 and (not state.champion or "augment_recommendation" in tasks
                                   or "champion_build" in tasks or "item_build" in tasks):
                state.champion = solo[0]
        stage = re.search(r"第[一二三四1234](?:轮|次|阶段)|(?:前|中|后)期", text)
        style = re.search(r"(?:偏好|偏爱|喜欢)[：:\s]*([^，,。；;\s]+)", text)
        if stage:
            state.stage = stage.group()
        if style:
            state.playstyle = style[1]
        if extracted:
            for field in ("ally_team", "enemy_team"):
                provided = [v for v in getattr(extracted, field) if v in text]
                if provided:
                    setattr(state, field, _unique(provided))
        if "augment_recommendation" in tasks:
            candidates = [v for v in targets["augment"] if v not in state.owned_augments]
            # 用户已列出候选时，未知名称也要保留下来，不能偷偷用上局或上轮候选补足。
            listed = re.search(
                r"(?:候选(?:强化)?|三选一|四选一|3选1|4选1)[：:\s]+(.+?)"
                r"(?=[。？！?；;\n]|[，, ]*(?:我玩|我用|当前英雄|已有|当前装备|装备栏|我方|敌方|偏好|怎么选|选哪个|"
                r"请推荐|推荐哪个|帮我选|哪个更好|选什么|哪个好|第[一二三四1-4]轮)|$)", text,
            )
            if listed:
                parts = [part.strip(" 【】") for part in re.split(r"[、，,/]", listed[1]) if part.strip()]
                if len(parts) >= 2:
                    candidates = parts
            if extracted and not candidates:
                candidates = [v for v in extracted.candidate_augments if v in text]
            if candidates:
                state.candidate_augments = _unique(candidates)
            elif listed and listed[1].strip():
                state.candidate_augments = []
        if "augment_query" in tasks and not targets["augment"] and extracted:
            targets["augment"] = [v for v in extracted.candidate_augments if v in text]

    retrieval = None
    if (not confirm and not reset and not set(tasks).intersection(
            {"screenshot_analysis", "augment_recommendation", "patch_query", "match_review"})
            and (re.search(r"检索|知识库|全文搜索|联网搜索|模式规则|赛季之星|几级.*强化|强化.*几级|哪些强化|哪些装备|哪些英雄", text)
                 or (tasks == ["other"] and re.search("射程|冷却|攻击距离|刷新次数|普攻|击飞|联网|上网查|网页搜索|全网|社区|玩家攻略", text)))):
        retrieval = text
        tasks = ["other"]
        # 泛检索只读取范围，不将问题里的装备或英雄写回对局。
        state = context.model_copy(update={"server": state.server, "patch": state.patch})
    if "augment_query" in tasks and not targets["augment"]:
        target = re.search(r"(?:查询强化|强化查询|强化)[：:\s]*([^？?，。]+)", text)
        if target and target[1] not in ("效果", "介绍", "查询"):
            targets["augment"] = [target[1]]
    state = MatchContext.model_validate(state.model_dump())
    question = _clarify(tasks, state, targets)
    if not scope and (retrieval or tasks[0] not in ("other", "screenshot_analysis")) and not question:
        question = "请指定可核对的服务器和版本，当前没有唯一匹配的资料范围。"
    result = IntentResult(
        **state.model_dump(), intent=tasks[0], intents=tasks, new_match=reset,
        confirmed_augment=confirmed, need_scoring="augment_recommendation" in tasks,
        need_search=_needs_search(text, tasks, extracted),
        need_knowledge=bool(retrieval) or any(t not in ("other", "screenshot_analysis") for t in tasks),
        need_clarification=bool(question), clarification_question=question,
    )
    if "胜率" in text:
        warnings.append("本地资料未提供可验证的真实胜率。")
    return Route(result=result, targets=targets, scope=scope, warnings=warnings, retrieval_query=retrieval,
                 model_failed=model is not None and extracted is None)
