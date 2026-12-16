"""对局状态只由当前 Streamlit 会话持有，不使用全局变量或磁盘持久化。"""

import re
from dataclasses import dataclass, field

from src.agent import Agent, AgentResult, can_rank, supplement_answer
from src.dialogue import Clarify, STAGES, STYLES, explicit_changes, explain, resolve, summary
from src.knowledge import KnowledgeBase
from src.router import MatchContext, latest_requested, specified_scope
from src.schemas import outside_mayhem
from src.tools.extensions import WebQuery
from src.tools.web_search import SearchHit


@dataclass
class Turn:
    question: str
    answer: str
    sources: list[str] = field(default_factory=list)
    web_query: WebQuery | None = None
    web_hits: list[SearchHit] = field(default_factory=list)
    search_status: str = ""

    @classmethod
    def from_result(cls, question, result, answer=None):
        content = answer if answer is not None else result.answer.partition("\n资料来源\n")[0]
        if result.web_hits:
            # 来源列表由界面按开关单独显示，不重复拼进对话。
            content = content.partition("\n【资料来源】")[0]
        return cls(question, content, result.sources, result.web_query, result.web_hits, result.search_status)


@dataclass
class MatchSession:
    context: MatchContext
    slots: list[str | None] = field(default_factory=lambda: [None] * 3)
    history: list[Turn] = field(default_factory=list)
    decisions: list[tuple[str, str]] = field(default_factory=list)
    analysis: AgentResult | None = None
    pending: str | None = None
    pending_owned: list[str] = field(default_factory=list)
    topic: str | None = None
    notice: str = ""
    error: str = ""
    sample: bool = False

    def reset(self, server: str | None = None, patch: str | None = None) -> None:
        self.context = MatchContext(server=server or self.context.server,
                                    patch=patch or self.context.patch, stage="第一轮")
        self.history.clear()
        self.decisions.clear()
        self.sample = False
        self.clear_candidates()
        self.notice = "新对局已就绪，上一局的选择和对话已清空。"

    def invalidate(self) -> None:
        # 输入一旦改变，旧卡片不能再用于确认选择。
        if self.history:
            self.history[-1].web_query = None
        self.analysis = None
        self.pending = None
        self.pending_owned.clear()
        self.topic = None
        self.error = self.notice = ""

    def clear_candidates(self) -> None:
        self.invalidate()
        self.slots = [None] * 3
        self.context.candidate_augments = []

    def edit(self, **changes) -> None:
        self.invalidate()
        self.context = MatchContext.model_validate(self.context.model_dump() | changes)

    def set_slot(self, index: int, value: str | None) -> None:
        self.slots[index] = value
        self.edit(candidate_augments=[v for v in self.slots if v])

    def example(self) -> None:
        self.sample = True
        self.slots = ["炼狱导管", "珠光护手", "尤里卡"]
        self.edit(champion="布兰德", candidate_augments=self.slots.copy())

    def canonical(self, kb: KnowledgeBase, kind, name: str) -> str | None:
        hits = kb.lookup(kind, name, server=self.context.server, patch=self.context.patch)
        return hits[0].record.name_cn if len(hits) == 1 else None

    def confirm_import(self, kb, champion, candidates, owned, items):
        """只在用户核对后调用。全部校验完成才更新，不能因部分失败留下半局数据。"""
        def resolve(kind, labels):
            values = [self.canonical(kb, kind, label) for label in labels]
            if None in values:
                raise ValueError("存在未知或有歧义的名称，请核对本服本版资料库。")
            if len(set(values)) != len(values):
                raise ValueError("同一栏有重复名称，请同时检查别名。")
            return values

        hero = resolve("champion", [champion])[0] if champion else self.context.champion
        if self.context.champion and hero != self.context.champion:
            raise ValueError("当前英雄与录入信息不一致，请先核对侧边栏或新建对局。")
        choices = resolve("augment", candidates)
        if not hero or len(choices) not in (3, 4):
            raise ValueError("请核对英雄，并填入三个或四个候选强化。")
        picked = list(dict.fromkeys(self.context.owned_augments + resolve("augment", owned)))
        equipment = resolve("item", items) if items else self.context.items
        if len(picked) > 12 or len(equipment) > 6 or set(choices) & set(picked):
            raise ValueError("候选与已有强化不能重叠。已有强化最多 12 项，装备最多 6 件。")
        self.edit(champion=hero, candidate_augments=choices, items=equipment, owned_augments=picked)
        self.slots = choices.copy()
        self.notice = "已导入核对后的信息，请在「强化推荐」点击开始分析。"

    def analyze(self, agent: Agent) -> None:
        self.invalidate()
        hero = self.context.champion
        if not hero:
            self.error = "请先在侧边栏选择当前英雄。"
            return
        if not all(self.slots):
            self.error = "请补齐本轮所有候选强化。"
            return
        names = [self.canonical(agent.kb, "augment", name) for name in self.slots]
        if None in names:
            self.error = "存在无法唯一匹配的强化，请核对候选名称或在资料库中查找。"
            return
        if len(set(names)) != len(names):
            self.error = "候选强化不能重复，同一强化的别名也算重复。"
            return
        if set(names) & set(self.context.owned_augments):
            self.error = "候选包含已有强化，请核对本轮选择。"
            return
        self.context.candidate_augments = names
        # 直接使用结构化对局信息，避免把带有标点的正式名称拆开。
        result = agent.run("怎么选", self.context)
        if len(result.ratings) != len(names):
            self.error = result.answer.split("\n资料来源\n")[0]
            return
        self.remember(result)

    def remember(self, result: AgentResult) -> None:
        # 保留卡片排序，同时把“原来的第二个”等输入序号统一为正式名称。
        self.analysis = result.model_copy(update={"context": self.context.model_copy(deep=True)})
        rows = result.ratings
        self.topic = (rows[0].name if can_rank(rows) and len(rows) > 1
                      and rows[0].result.score != rows[1].result.score else None)

    def confirm(self, name: str) -> None:
        allowed = {r.name for r in self.analysis.ratings} if self.analysis else set()
        if not name or (name not in allowed and name != self.pending):
            self.error = "本轮结果已变化，请重新分析后再选择。"
            return
        if name in self.context.owned_augments or len(self.context.owned_augments) >= 12:
            self.error = "请检查已有强化，不能重复添加或超过上限。"
            return
        self.context.owned_augments = [*self.context.owned_augments, name]
        self.decisions.append((str(self.context.stage or "本轮"), name))
        if self.context.stage in STAGES[:-1]:
            self.context.stage = STAGES[STAGES.index(self.context.stage) + 1]
        self.clear_candidates()
        self.topic = name
        self.notice = f"已将「{name}」加入本局已有强化。"

    def confirm_owned(self, agent: Agent) -> None:
        """补录已有强化不消耗本轮选择机会。确认后按已核对的对局重算。"""
        if not self.pending_owned:
            return
        self.edit(owned_augments=self.pending_owned.copy())
        if self.context.champion and all(self.slots):
            self.analyze(agent)
        self.notice = "已补录已有强化，当前轮次不变。"

    def resolve_search(self, turn: Turn, registry=None) -> None:
        # 先消费当次请求，再访问网络。过期回调、重绘、失败都不能触发第二次请求。
        if not self.history or self.history[-1] is not turn or not turn.web_query:
            return
        query, turn.web_query = turn.web_query, None
        if registry is not None:
            answer, turn.sources = supplement_answer(registry, query, turn.answer, turn.sources)
            turn.answer = answer.partition("\n资料来源\n")[0]

    def ask(self, question: str, agent: Agent) -> None:
        question = question.strip()
        if not question:
            return
        if self.history:
            self.history[-1].web_query = None
        self.notice = self.error = ""
        self.pending = None
        self.pending_owned.clear()
        try:
            turn = self._reply(question, agent)
        except Clarify as exc:
            turn = Turn(question, str(exc))
        if turn is not None:
            self.history.append(turn)

    def _reply(self, question: str, agent: Agent) -> Turn | None:
        ctx = self.context
        server, patch = specified_scope(question)
        same_scope = (not server or server == ctx.server) and (not patch or patch == ctx.patch)
        if outside_mayhem(question) or not same_scope:
            result = agent.run(question, ctx)
            if result.intent.confirmed_augment or result.intent.new_match:
                raise Clarify("查询范围与本局不同，未修改当前对局。")
            return Turn.from_result(question, result)

        if re.fullmatch(r"(?:请|帮我|我想|我要)?(?:新建对局|开始新对局|新的一局|新开一局|新对局|下一局|开新局)[。！!]*", question):
            self.reset()
            return None
        if re.fullmatch(r"(?:查看|显示|看看|告诉我)?(?:当前|本局|这局|我的)?(?:对局信息|对局状态|本局信息|本局状态|当前信息)"
                        r"[？?]*|我(?:现在|目前|这局|刚才)?(?:玩的是谁|玩什么英雄|是什么英雄|有哪些装备|有什么装备|有哪些强化|选了什么(?:强化)?|有什么强化|出了什么装备)[？?]*"
                        r"|(?:我(?:现在|目前)?的)?(?:我方|己方|敌方|对面|当前装备|装备|英雄|当前英雄|已有强化|玩法偏好)(?:阵容)?(?:是谁|是什么|有哪些|有什么|有谁)[？?]*", question):
            return Turn(question, summary(ctx))

        # 假设、否定和历史问题允许查询，永远不作为本局更新或选择的依据。
        readonly = bool(re.search(r"假设|假如|如果|要是|假使|上局|上一局|上把|并非|还没|没有选|不是|没选|不选|别选", question))
        changes, text = ({}, question) if readonly else explicit_changes(question, ctx, agent.kb)
        proposed = changes.pop("owned_augments", [])
        changes = {k: v for k, v in changes.items() if v != getattr(ctx, k)}
        base = MatchContext.model_validate(ctx.model_dump() | changes)
        if proposed and proposed != ctx.owned_augments:
            if set(proposed) & set(base.candidate_augments) and not text:
                raise Clarify("已有强化与本轮候选重叠，请先核对候选。")
            base.owned_augments = proposed

        # 支持先给候选、后补英雄。更新装备等字段时让旧报告失效。
        if not text and not ctx.champion and base.champion and len(base.candidate_augments) in (3, 4):
            text = "怎么选"
        if not text:
            if changes:
                self.edit(**changes)
            self.pending_owned = proposed if proposed != ctx.owned_augments else []
            answer = summary(self.context)
            if self.pending_owned:
                answer += "\n待补录　" + "、".join(self.pending_owned) + "。请点击确认补录。"
            return Turn(question, answer)

        picked = next((n for _, n in reversed(self.decisions) if n in ctx.owned_augments), None)
        text, references = resolve(text, self.analysis, self.topic, picked)
        if references and self.analysis and not changes and not proposed:
            cards = {row.name for row in self.analysis.ratings}
            if (set(references) <= cards and re.search("为啥|为什么|理由|分数|评分|对比|比较|哪个好|更好|差距|区别|多少分|几分|哪个强|哪个更强", question)
                    and not latest_requested(question)
                    and not re.search("联动|出装|更新|装备|阵容|公告|联网|全网|社区|搜索", question)):
                self.topic = references[0] if len(references) == 1 else None
                return Turn(question, explain(self.analysis, references), self.analysis.sources.copy())

        # 指代已解析的效果、联动和选择可直接走同一套本地工具，不发送聊天历史。
        local_only = bool(references) and not latest_requested(text) and not re.search(
            "联网|全网|社区|搜索|禁用|移除|修改|流派|装备搭配", text)
        result = agent.run(text, base, local_only=local_only)
        if result.intent.new_match and not readonly:
            # 只有完整的重置命令能清空历史，避免“新建对局会丢记录吗？”误触。
            raise Clarify("如要清空当前对局，请单独发送「新建对局」或点击侧边栏按钮。")
        answer = result.answer.split("\n资料来源\n")[0]
        if readonly or (result.context.server, result.context.patch) != (ctx.server, ctx.patch):
            return Turn.from_result(question, result, answer)
        if result.intent.confirmed_augment:
            choice = result.intent.confirmed_augment
            if choice in ctx.owned_augments:
                answer = f"「{choice}」已在已有强化中，不重复添加。"
            elif len(ctx.owned_augments) >= 12:
                answer = "当前记录已满，请先核对侧边栏的已有强化。"
            elif ctx.candidate_augments and not any(
                self.canonical(agent.kb, "augment", n) == choice for n in ctx.candidate_augments
            ):
                answer = f"「{choice}」不在本轮候选中，请先核对候选。"
            else:
                self.pending = self.topic = choice
                answer = f"准备将「{choice}」加入本局。请点击确认选择，或取消。"
            return Turn(question, answer)

        if proposed and proposed != ctx.owned_augments:
            candidates = {self.canonical(agent.kb, "augment", v) for v in result.context.candidate_augments}
            if candidates.intersection(proposed):
                raise Clarify("已有强化与本轮候选重叠，请先核对候选。")
        if changes:
            self.edit(**changes)
        self.topic = result.topic
        if result.intent.need_scoring:
            self._save_recommendation(result, agent.kb, question)
        if proposed and proposed != ctx.owned_augments:
            self.pending_owned = proposed
            answer += "\n已有强化待确认补录，确认后才会写入本局。"
        return Turn.from_result(question, result, answer)

    def _save_recommendation(self, result: AgentResult, kb: KnowledgeBase, question: str):
        """只同步同一对局，不能把任意查询或模型补出的信息当成用户声明。"""
        ctx = result.context
        hero = self.canonical(kb, "champion", ctx.champion) if ctx.champion else None
        if hero and not self.context.champion:
            self.edit(champion=hero)
        if hero != self.context.champion:
            return
        # 数字轮次转为控件使用的正式名称，前中后期等模糊说法不擅自映射。
        stage = re.search(r"第([一二三四1234])(?:轮|次|阶段)", question)
        if stage:
            self.edit(stage=STAGES["一二三四1234".index(stage[1]) % 4])
        if ctx.playstyle in STYLES and ctx.playstyle in question:
            self.edit(playstyle=ctx.playstyle)
        names = [self.canonical(kb, "augment", v) or v for v in ctx.candidate_augments]
        if len(names) > 4:
            self.invalidate()
            return
        self.slots = names + [None] * max(0, 3 - len(names))
        self.edit(candidate_augments=names)
        if not result.ratings or set(names) & set(self.context.owned_augments):
            return
        if any(getattr(ctx, key) != getattr(self.context, key)
               for key in ("owned_augments", "items", "ally_team", "enemy_team")):
            return
        self.remember(result)
