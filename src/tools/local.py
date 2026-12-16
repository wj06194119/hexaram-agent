"""离线资料工具，保留来源、记录和未知项供后续轮次使用。"""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, SerializeAsAny

from src.config import Settings
from src.knowledge import KnowledgeBase
from src.knowledge.hud import identify
from src.knowledge.retrieval import Passage, retrieve
from src.schemas import MAYHEM, Augment, Champion, GameRecord, HeroSamples, Kind, Text

from .extensions import Extensions, HudUpload, Upload, WebHit, WebQuery, decode_image
from .registry import ToolArgs, ToolRegistry
from .scoring import Dimensions, calculate_score
from .web_search import DeepSeekWeb, ExtractRequest, SearchRequest, extract_webpage, search_web


class Scoped(ToolArgs):
    server: Text
    patch: Text
    mode: Literal["ARAM: Mayhem"] = MAYHEM


class Named(Scoped):
    name: Text


class ChampionRanking(Scoped):
    limit: int = Field(default=10, ge=1, le=1000)


class Search(Scoped):
    query: Annotated[Text, Field(max_length=1000)]
    kind: Kind | None = None
    limit: int = Field(default=5, ge=1, le=8)


class Synergy(Scoped):
    candidate_augments: Annotated[list[Text], Field(min_length=1, max_length=12)]
    champion: Text | None = None
    owned_augments: list[Text] = Field(default_factory=list, max_length=12)
    items: list[Text] = Field(default_factory=list, max_length=12)


class ScoreArgs(ToolArgs):
    dimensions: Dimensions


class Evidence(BaseModel):
    lines: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    record: SerializeAsAny[GameRecord] | None = None
    # 分开存储机制和修复，后者不能被解释为额外收益。
    mechanics: dict[str, list[str]] = Field(default_factory=dict)
    samples: HeroSamples | None = None
    passages: list[Passage] = Field(default_factory=list)
    web_hits: list[WebHit] = Field(default_factory=list)


def lookup(kb: KnowledgeBase, kind: Kind, args: Named) -> Evidence:
    hits = kb.lookup(kind, args.name, server=args.server, patch=args.patch, fuzzy=True)
    if not hits:
        return Evidence(gaps=[f"未查到「{args.name}」在该范围的可用资料。"])
    if len(hits) > 1 or hits[0].matched_by == "fuzzy":
        labels = "、".join(f"{h.record.name_cn}（{h.record.id}）" for h in hits)
        return Evidence(gaps=[f"「{args.name}」需要确认，可能是{labels}。"])
    hit = hits[0]
    row = hit.record
    result = Evidence(record=row, sources=[str(hit.source.url)])
    title = row.name_cn
    if isinstance(row, Augment):
        title += f"（{row.tier}）"
        if row.trigger_conditions:
            result.lines.append("触发条件　" + "、".join(row.trigger_conditions))
        if row.restrictions:
            result.lines.append("限制　" + "、".join(row.restrictions))
        if row.cooldown is not None:
            cd = f"{row.cooldown:g} 秒" if isinstance(row.cooldown, float) else row.cooldown
            result.lines.append(f"冷却时间　{cd}")
    if isinstance(row, Champion):
        result.samples = kb.samples.get((row.scope_key, row.id))
        result.lines.extend(row.abilities)
        result.lines.extend(row.balance_adjustments)
        for balance in kb.balance:
            if balance.scope_key == row.scope_key and balance.champion_id == row.id:
                result.lines.extend(balance.changes)
                result.sources.append(str(kb.sources[balance.source_id].url))
        for build in kb.builds:
            if build.scope_key != row.scope_key or build.champion_id != row.id:
                continue
            names = [kb.name_of("item", key) for key in build.item_ids]
            if build.basis == "individual_holdings":
                result.lines.append("单件持有记录（不表示出装顺序）　" + "、".join(names))
            else:
                result.lines.append("历史样本三件套　" + " → ".join(names))
            result.sources.append(str(kb.sources[build.source_id].url))
    result.lines.insert(0, f"{title}　{row.description}")
    return result


def champion_ranking(kb: KnowledgeBase, args: ChampionRanking) -> Evidence:
    # 分母是该英雄的全部出场人次。各强化的结算持有样本可能重叠，不能相加。
    rows = []
    for kind, hero in kb.active_records(args.server, args.patch):
        if kind != "champion":
            continue
        sample = kb.samples.get((hero.scope_key, hero.id))
        if sample:
            rows.append((hero.name_cn, sample))
    if not rows:
        return Evidence(gaps=["该服务器和版本没有可核对的英雄胜率样本，无法排行。"])

    # 按原始比值排序，显示时才四舍五入。胜率相同时优先展示样本量大的英雄。
    rows.sort(key=lambda pair: (-pair[1].wins / pair[1].games, -pair[1].games, pair[0]))
    source = kb.sources[rows[0][1].baseline_source_id]
    shown = rows[:args.limit]
    lines = [f"英雄样本胜率榜 · 前 {len(shown)} 名 / 共 {len(rows)} 位英雄"]
    for rank, (name, sample) in enumerate(shown, 1):
        lines.append(f"{rank}. {name}　{sample.wins / sample.games:.2%}　"
                     f"{sample.wins:,} 胜 / {sample.games:,} 次出场")
    lines.append(f"{source.title} · 数据更新于 {source.updated_at}" if source.updated_at else source.title)
    lines.append("按样本胜场除以出场人次计算，仅反映该快照，不能预测个人对局胜负。")
    return Evidence(lines=lines, sources=[str(source.url)])


def patch_notes(kb: KnowledgeBase, args: Scoped) -> Evidence:
    result = Evidence()
    for note in kb.patches:
        if note.scope_key == (MAYHEM.casefold(), args.server.casefold(), args.patch):
            src = kb.sources[note.source_id]
            result.lines.append(f"{note.server} / {note.patch} · {src.title} · 核验 {note.verified_at}")
            result.lines.extend(note.changes)
            result.sources.append(str(src.url))
    if not result.lines:
        result.gaps.append("未收录对应服务器和版本的海克斯大乱斗公告。")
    return result


def search_knowledge(kb: KnowledgeBase, args: Search) -> Evidence:
    if args.kind and kb.lookup(args.kind, args.query, server=args.server, patch=args.patch):
        return lookup(kb, args.kind, Named(name=args.query, server=args.server, patch=args.patch))
    docs = retrieve(kb, args.query, args.server, args.patch, args.limit, args.kind)
    if not docs:
        if args.kind:
            return lookup(kb, args.kind, Named(name=args.query, server=args.server, patch=args.patch))
        return Evidence(gaps=["没有匹配当前服务器和版本的可靠片段，请换用具体名称或机制关键词。"])
    lines = []
    if len(docs) > 1 and len({d.title for d in docs}) == len(docs):
        lines.append("相关条目　" + "、".join(f"{d.title}[{i}]" for i, d in enumerate(docs, 1)))
    for i, doc in enumerate(docs, 1):
        lines.append(f"[{i}] {doc.title}　{doc.text}\n来源　{doc.source} · 核验 {doc.checked} · {doc.key}")
    return Evidence(passages=docs, lines=lines, sources=list(dict.fromkeys(d.url for d in docs)))


def search_archive(service: Extensions, args: WebQuery, kb: KnowledgeBase) -> Evidence:
    archived = next((str(kb.sources[n.source_id].url) for n in kb.patches
                     if n.scope_key == (MAYHEM.casefold(), args.server.casefold(), args.patch)), None)
    hits = service.search(args, archived_url=archived)
    if not hits:
        return Evidence(gaps=["未找到可核对模式、服务器和版本的网页结果。"])
    intro = ("官方公告原文节选，不参与评分。" if hits[0].original_read else
             "联网搜索摘要，尚未核对全文，不参与评分。")
    return Evidence(web_hits=hits, sources=[h.url for h in hits],
                    lines=[intro] +
                          [f"[{i}] {'官方' if h.official else '第三方参考'} · {h.version or '版本未知'} · "
                           f"{h.title}　{h.snippet}" for i, h in enumerate(hits, 1)])


def analyze_synergy(kb: KnowledgeBase, args: Synergy) -> Evidence:
    result = Evidence()
    records = {}
    for kind, labels in (
        ("champion", [args.champion] if args.champion else []),
        ("augment", [*args.candidate_augments, *args.owned_augments]),
        ("item", args.items),
    ):
        for label in labels:
            hit = lookup(kb, kind, Named(server=args.server, patch=args.patch, name=label))
            result.gaps.extend(hit.gaps)
            if hit.record:
                records[kind, hit.record.id] = hit.record
    for link in kb.interactions:
        if link.scope_key != (MAYHEM.casefold(), args.server.casefold(), args.patch):
            continue
        left = records.get(("augment", link.augment_id))
        right = records.get((link.target_kind, link.target_id))
        if not left or not right:
            continue
        if link.relation == "mechanic":
            label = "已记录机制"
            result.mechanics.setdefault(left.id, []).append(link.target_kind)
        else:
            label = "修复记录，不能推断增益"
        result.lines.append(f"{left.name_cn} × {right.name_cn}（{label}）　{link.description}")
        result.sources.append(str(kb.sources[link.source_id].url))
    if not result.lines:
        result.gaps.append("没有可核实的直接联动记录，不能判定有效或冲突。")
    return result


def create_registry(kb: KnowledgeBase, *, extensions: Extensions | None = None,
                    web: DeepSeekWeb | None = None) -> ToolRegistry:
    registry = ToolRegistry()
    service = extensions or Extensions(Settings())
    for kind in ("augment", "champion", "item"):
        registry.register(f"get_{kind}_info", Named, lambda args, k=kind: lookup(kb, k, args))
    registry.register("get_patch_notes", Scoped, lambda args: patch_notes(kb, args))
    registry.register("get_champion_ranking", ChampionRanking, lambda args: champion_ranking(kb, args))
    registry.register("search_knowledge", Search, lambda args: search_knowledge(kb, args))
    if web is None:
        registry.register("search_web", SearchRequest, lambda args: search_archive(service, args, kb))
    else:
        registry.register("search_web", SearchRequest, lambda args: search_web(web, args))
    reader = web or DeepSeekWeb(Settings())
    registry.register("extract_webpage", ExtractRequest, lambda args: extract_webpage(reader, args))
    registry.register("analyze_image", Upload, service.recognize)
    registry.register("identify_hud", HudUpload, lambda args: identify(
        decode_image(args.image), kb, args.server, args.patch
    ))
    registry.register("analyze_synergy", Synergy, lambda args: analyze_synergy(kb, args))
    registry.register("calculate_score", ScoreArgs, lambda args: calculate_score(args.dimensions))
    return registry
