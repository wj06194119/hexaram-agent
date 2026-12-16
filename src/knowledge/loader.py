"""读取指定目录的 JSON，全部校验通过后才提供查询。"""

import json
from pathlib import Path

from pydantic import BaseModel, ValidationError

from src.config import DATA_DIR
from src.schemas import (
    MAYHEM, Alias, Augment, Build, Champion, ChampionBalance, DataSource,
    GameRecord, HeroSamples, Interaction, Item, Kind, PatchNote,
)

from .query import KnowledgeBase


class KnowledgeError(ValueError):
    """本地数据缺失、结构不正确或引用失效。"""


def _read_array(path: Path) -> list[dict]:
    def unique_fields(pairs):
        # json.loads 默认保留最后一个同名字段，可能覆盖模式或版本。
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise KnowledgeError(f"{path.name} 存在重复的 JSON 字段")
        return fields

    try:
        rows = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields)
    except json.JSONDecodeError as exc:
        raise KnowledgeError(f"{path.name} 第 {exc.lineno} 行第 {exc.colno} 列 JSON 格式错误") from None
    except (OSError, UnicodeError):
        raise KnowledgeError(f"无法读取 {path.name}，请检查文件是否存在及 UTF-8 编码") from None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise KnowledgeError(f"{path.name} 必须是 JSON 对象数组")
    return rows


def _load[T: BaseModel](path: Path, model: type[T]) -> list[T]:
    result = []
    for index, row in enumerate(_read_array(path), start=1):
        try:
            result.append(model.model_validate(row))
        except ValidationError as exc:
            error = exc.errors(include_input=False)[0]
            field = ".".join(map(str, error["loc"])) or "记录"
            raise KnowledgeError(
                f"{path.name} 第 {index} 条的 {field} 校验失败：{error['msg']}"
            ) from None
    return result


def load_knowledge(
    directory: Path = DATA_DIR, *, allow_synthetic: bool = False
) -> KnowledgeBase:
    """默认只读正式目录，测试数据须显式指定其他目录并启用许可。"""
    directory = Path(directory).resolve()
    sources = _load(directory / "sources.json", DataSource)
    by_id = {s.id: s for s in sources}
    urls = {source.url for source in sources}
    if len(urls) != len(sources) or len({s.id for s in sources}) != len(sources):
        raise KnowledgeError("sources.json 的来源 ID 和 URL 必须各自唯一")
    if any(s.synthetic for s in sources) and (not allow_synthetic or directory == DATA_DIR.resolve()):
        raise KnowledgeError("sources.json 包含合成测试来源，禁止作为正式资料加载")

    records: dict[Kind, list[GameRecord]] = {}
    models: dict[Kind, type[GameRecord]] = {
        "augment": Augment, "champion": Champion, "item": Item,
    }
    # 同一个 ID 可以跨版本复用，别名只能指向完全相同的资料范围。
    positions = {}
    for kind, model in models.items():
        path = directory / f"{kind}s.json"
        rows = _load(path, model)
        for index, row in enumerate(rows):
            key = (kind, row.id, row.scope_key)
            if key in positions:
                raise KnowledgeError(f"{path.name} 第 {index + 1} 条在同一范围内 ID 重复")
            if row.source_url not in urls:
                raise KnowledgeError(f"{path.name} 第 {index + 1} 条的 source_url 未在 sources.json 登记")
            if not set(row.evidence_ids) <= by_id.keys():
                raise KnowledgeError(f"{path.name} 第 {index + 1} 条引用了未登记的证据")
            positions[key] = index
        records[kind] = rows

    for number, alias in enumerate(_load(directory / "aliases.json", Alias), start=1):
        key = (alias.kind, alias.target_id, alias.scope_key)
        if key not in positions:
            raise KnowledgeError(f"aliases.json 第 {number} 条找不到同范围的目标记录")
        index = positions[key]
        row = records[alias.kind][index]
        if alias.alias not in row.aliases:
            records[alias.kind][index] = row.model_copy(
                update={"aliases": (*row.aliases, alias.alias)}
            )

    interactions = _load(directory / "synergies.json", Interaction)
    # 独立测试库可以只提供基础六表。
    production = directory == DATA_DIR.resolve()

    def supplement(name, model):
        path = directory / f"{name}.json"
        return _load(path, model) if production or path.exists() else []

    builds = supplement("builds", Build)
    balance = supplement("champion_balance", ChampionBalance)
    patches = supplement("patch_notes", PatchNote)
    samples = supplement("augment_samples", HeroSamples)
    rules_path = directory / "mode_rules.md"
    try:
        rules = rules_path.read_text("utf-8-sig").strip() if production or rules_path.exists() else ""
    except (UnicodeError, OSError):
        raise KnowledgeError("无法读取 mode_rules.md") from None
    if production and not rules:
        raise KnowledgeError("mode_rules.md 不能为空")

    for extra in [*interactions, *builds, *balance, *patches, *samples]:
        source = by_id.get(extra.source_id)
        if source is None or source.patch != extra.patch or extra.mode != MAYHEM:
            raise KnowledgeError("扩展记录的来源、版本或模式不匹配")
    seen = set()
    for sample in samples:
        base = by_id.get(sample.baseline_source_id)
        key = (sample.scope_key, sample.champion_id)
        if (key in seen or not base or base.patch != sample.patch
                or (sample.server, sample.patch) != ("CN", "26.24")
                or ("champion", sample.champion_id, sample.scope_key) not in positions
                or any(("augment", aid, sample.scope_key) not in positions for aid in sample.holdings)):
            raise KnowledgeError("augment_samples.json 重复或引用了错误范围的来源、英雄或强化")
        seen.add(key)
    for link in interactions:
        if (("augment", link.augment_id, link.scope_key) not in positions or
                (link.target_kind, link.target_id, link.scope_key) not in positions):
            raise KnowledgeError("synergies.json 找不到同范围的联动目标")
    # 历史公告和历史三件套只解析稳定 ID 的名称，不借用当前版本的数值。
    identities = {(kind, key) for kind, key, _ in positions}
    for entry in [*balance, *builds]:
        if ("champion", entry.champion_id) not in identities:
            raise KnowledgeError("平衡或构筑记录引用了未知英雄")
    for build in builds:
        if any(("item", key) not in identities for key in build.item_ids):
            raise KnowledgeError("builds.json 引用了未知装备")
        if build.basis == "individual_holdings" and (
            ("champion", build.champion_id, build.scope_key) not in positions
            or any(("item", key, build.scope_key) not in positions for key in build.item_ids)
        ):
            raise KnowledgeError("builds.json 单件持有样本的服务器或版本不匹配")
    return KnowledgeBase(records, sources, interactions=interactions, builds=builds,
                         balance=balance, patches=patches, rules=rules, samples=samples)
