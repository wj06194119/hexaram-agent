"""本局对话的显式字段与指代。只保存用户声明，复用已经展示的评分和来源。"""

import re

from src.agent import AgentResult, can_rank
from src.knowledge import KnowledgeBase
from src.router import MatchContext
from src.tools.scoring import DISCLAIMER, LABELS

STAGES = ["第一轮", "第二轮", "第三轮", "第四轮"]
STYLES = ["均衡", "持续输出", "爆发伤害", "坦克承伤", "治疗保护", "灵活机动"]
FIELDS = {
    "champion": "当前英雄", "stage": "选择阶段", "owned_augments": "已有强化",
    "items": "当前装备", "playstyle": "玩法偏好", "ally_team": "己方阵容",
    "enemy_team": "敌方阵容", "candidate_augments": "本轮候选",
}
# 字段、资料类别、数量上限。用全名或别名精确解析整项，不把查询中的名称写回。
LISTS = {
    "items": (r"当前装备|已有装备|我的装备|装备栏|装备(?=[：:]|换成|是)|我?已出(?:了)?|我?又?出了|我?买了|我?卖了", "item", 6),
    "ally_team": (r"(?:我方|己方|队友)(?:阵容|英雄)?", "champion", 5),
    "enemy_team": (r"(?:敌方|对面|对方)(?:阵容|英雄)?", "champion", 5),
    "owned_augments": (r"我?已有强化|已拥有强化|已有(?=[：:])", "augment", 12),
}


class Clarify(ValueError):
    """需要用户核对的信息。不能用模糊命中自动改写侧边栏。"""


def summary(ctx: MatchContext) -> str:
    lines = [f"本局信息 · {ctx.server} / {ctx.patch}"]
    for key, label in FIELDS.items():
        value = getattr(ctx, key)
        value = "、".join(value) if isinstance(value, list) else value
        lines.append(f"{label}　{value or '未填写'}")
    return "\n".join(lines)


def explicit_changes(question: str, ctx: MatchContext, kb: KnowledgeBase) -> tuple[dict, str]:
    """将同一条消息中的明确陈述和实际问题分开，整组校验后再写入。"""
    changes, rest = {}, []
    parts = re.split(r"[，,；;。\n]+", question)
    scope = dict(server=ctx.server, patch=ctx.patch)

    def canonical(kind, value):
        hits = kb.lookup(kind, value, **scope)
        return hits[0].record.name_cn if len(hits) == 1 else None

    i = 0
    while i < len(parts):
        part = parts[i].strip()
        i += 1
        if not part:
            continue
        if re.search(r"吗|[?？]|怎么|如何|什么|推荐|查询|[三四]选一|[34]选1|选哪个|能否|是否|合适|建议|联动|效果|属性|出装|玩法(?!偏好)", part):
            rest.append(part)
            continue
        hero = re.fullmatch(r"(?:当前英雄|我的英雄|我(?:现在)?(?:玩|用|是|改玩)|英雄换成|英雄(?=[：:]))[：:\s]*(?:是|换成|改为)?(.+)", part)
        stage = re.fullmatch(r"(?:现在是|当前|选择阶段|阶段)?[：:\s]*第([一二三四1234])(?:轮|次|阶段)", part)
        style = re.fullmatch(r"(?:我)?(?:玩法偏好|偏好|偏爱|喜欢)[：:\s]*(?:是|换成|改为)?(.+)", part)
        if hero:
            name = canonical("champion", hero[1])
            if not name:
                raise Clarify("当前英雄无法唯一匹配，请填写完整英雄名称。")
            changes["champion"] = name
        elif stage:
            changes["stage"] = STAGES["一二三四1234".index(stage[1]) % 4]
        elif style:
            if style[1] not in [*STYLES, "不限"]:
                raise Clarify("请选择玩法偏好　" + "、".join(STYLES) + "或不限。")
            changes["playstyle"] = None if style[1] == "不限" else style[1]
        else:
            for key, (pattern, kind, limit) in LISTS.items():
                match = re.fullmatch(rf"({pattern})[：:\s]*(?:是|有|为|换成)?[：:\s]*(.+)", part)
                if not match:
                    continue
                label, value = match.groups()
                if value in {"清空", "无", "没有"} and key != "owned_augments":
                    changes[key] = []
                    break
                names = [canonical(kind, v.strip()) for v in re.split(r"[、/]+", value)]
                if not all(names):
                    raise Clarify(f"{FIELDS[key]}中有未收录或不明确的名称，请核对后用顿号分隔。")
                while i < len(parts) and (extra := canonical(kind, parts[i].strip())):
                    names.append(extra)
                    i += 1
                previous = changes.get(key, getattr(ctx, key))
                if "卖了" in label:
                    if not set(names) <= set(previous):
                        raise Clarify("要移除的装备未全部记录，请先核对当前装备。")
                    names = [n for n in previous if n not in names]
                elif key == "owned_augments" or label.endswith(("已出", "出了", "买了")):
                    names = [*previous, *names]
                names = list(dict.fromkeys(names))
                if len(names) > limit:
                    raise Clarify(f"{FIELDS[key]}最多 {limit} 项，请核对后重新输入。")
                changes[key] = names
                break
            else:
                rest.append(part)
    return changes, "，".join(rest) if changes else question


# “第二个”按展示顺序，“原来的第二个”按输入顺序。排名称呼还要核对并列项。
REFERENCE = re.compile(
    r"(?P<original>原来(?:的)?|原始(?:的)?|输入(?:的)?|候选栏(?:的)?)?"
    r"第\s*(?P<number>[一二三四五六七八九十两]|\d{1,3})\s*(?P<unit>个|项|张|名|位)(?:强化|卡片)?"
    r"|(?P<last>最后一个)|(?P<picked>(?:上轮|上一轮|刚才)(?:我)?选(?:择)?(?:了)?的(?:那个|强化)?)"
    r"|(?P<best>(?:你)?(?:刚才|上次|刚刚|之前)推荐的(?:那个|那一个|强化)?|(?:你|最)?推荐的(?:那个|那一个|强化)|首选)"
    r"|(?P<topic>(?<!其)它(?!们)|刚才那个|这个强化|那个强化)"
)


def resolve(text: str, report: AgentResult | None, topic: str | None, picked: str | None):
    """只引用本次有效报告。返回替换后的问题及明确提及的强化，保留原始问题供历史展示。"""
    names = []
    if report and re.fullmatch(r"(?:为什么|为啥)(?:这样选|这么选|这么推荐|这样推荐|选这个)?[？?]*", text):
        text = "为什么选它" if topic in {r.name for r in report.ratings} else "为什么推荐首选"
    if re.fullmatch(r"(?:比较|对比)前两个[？?]*", text):
        text = "比较第一个和第二个"

    def replace(match):
        if match["picked"]:
            name = picked
        elif match["topic"]:
            if match[0] in {"这个强化", "那个强化"} and match.start() and text[match.start()-1] not in "那，。问":
                return match[0]
            name = topic
        elif not report:
            raise Clarify("当前没有有效的推荐卡片，请先分析本轮候选，或说明具体强化名称。")
        elif match["best"]:
            if not can_rank(report.ratings) or report.ratings[0].result.score == report.ratings[1].result.score:
                raise Clarify("本轮没有唯一首选，请指定卡片序号或强化名。")
            name = report.ratings[0].name
        else:
            raw = match["number"] or ""
            index = int(raw) if raw.isdecimal() else "一二三四五六七八九十".find(raw.replace("两", "二")) + 1
            if match["last"]:
                index = len(report.ratings)
            if not 1 <= index <= len(report.ratings):
                raise Clarify(f"本轮只有 {len(report.ratings)} 张卡片，请核对序号。")
            if match["unit"] in {"名", "位"}:
                if not can_rank(report.ratings):
                    raise Clarify("本轮资料不足，未排序。请按卡片顺序提问。")
                scores = [r.result.score for r in report.ratings]
                if scores.count(scores[index - 1]) != 1:
                    raise Clarify("该名次涉及并列，请指定卡片序号或强化名。")
            name = report.context.candidate_augments[index - 1] if match["original"] else report.ratings[index - 1].name
        if not name:
            raise Clarify("暂时无法确定你指的是哪一项，请说出名称或当前卡片序号。")
        names.append(name)
        return name

    rewritten = REFERENCE.sub(replace, text)
    return rewritten, list(dict.fromkeys(names))


def explain(report: AgentResult, names: list[str]) -> str:
    """只读已经展示的结果。缺少共同依据时不能用分项分数推断胜负。"""
    ranked = can_rank(report.ratings)
    rows = [next(r for r in report.ratings if r.name == name) for name in names]
    lines = ["本轮卡片顺序　" + "、".join(r.name for r in report.ratings)]
    if len(rows) == 2 and ranked:
        a, b = sorted(rows, key=lambda row: row.result.score, reverse=True)
        gap = a.result.score - b.result.score
        lines.append(f"「{a.name}」比「{b.name}」高 {gap:.2f} 分。" if gap else f"「{a.name}」与「{b.name}」同分。")
    if not ranked:
        lines.append("本轮资料不足，分项分数不能直接比较，按输入顺序展示。")
    for row in rows:
        lines.append(f"「{row.name}」{row.score_label(ranked)} · 已知权重 {row.result.coverage:.0%}")
        for key, weight in row.result.weights.items():
            score = getattr(row.result.dimensions, key)
            lines.append(f"{LABELS[key]} {score:g} 分（权重 {weight:.1%}）　{row.reasons[key]}")
    lines.append(DISCLAIMER)
    return "\n".join(lines)
