"""在同一模式、服务器、版本和状态内查找资料。"""

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal
from unicodedata import normalize

from src.schemas import (
    MAYHEM, Build, ChampionBalance, DataSource, GameRecord, HeroSamples, Interaction, Kind,
    PatchNote, Scope, Status,
)


@dataclass(frozen=True)
class Match:
    record: GameRecord
    source: DataSource
    matched_by: Literal["name", "alias", "fuzzy"]
    matched_name: str


def _normalize(text: str) -> str:
    # 兼容全角字母及英文大小写，保留标点以免把不同名称合并。
    return " ".join(normalize("NFKC", text).casefold().split())


class KnowledgeBase:
    def __init__(
        self, records: dict[Kind, list[GameRecord]], sources: list[DataSource], *,
        interactions: list[Interaction], builds: list[Build], balance: list[ChampionBalance],
        patches: list[PatchNote], rules: str, samples: list[HeroSamples] | None = None,
    ):
        self._records = records
        self._sources = {source.url: source for source in sources}
        self.sources = {s.id: s for s in sources}
        self.interactions = tuple(interactions)
        self.builds = tuple(builds)
        self.balance = tuple(balance)
        self.patches = tuple(patches)
        self.rules = rules
        self.samples = {(s.scope_key, s.champion_id): s for s in samples or []}
        self._names = {
            (kind, row.id): row.name_cn for kind, rows in records.items()
            for row in rows if row.mode.casefold() == MAYHEM.casefold()
        }
        # 索引只含当前快照的静态资料，按范围、状态和类别隔离。保留同名歧义。
        self._exact: dict[tuple, list[Match]] = {}
        for kind, rows in records.items():
            for row in rows:
                source = self._sources[row.source_url]
                for method, labels in (("name", (row.name_cn, row.name_en)), ("alias", row.aliases)):
                    for label in labels:
                        key = (kind, row.scope_key, row.status, method, _normalize(label))
                        matches = self._exact.setdefault(key, [])
                        # 同一记录的两个写法归一化后相同，只保留第一个。
                        if not matches or matches[-1].record is not row:
                            matches.append(Match(row, source, method, label))

    def name_of(self, kind: Kind, key: str) -> str:
        return self._names[(kind, key)]

    def source_for(self, record: GameRecord) -> DataSource:
        return self._sources[record.source_url]

    def active_records(self, server: str, patch: str):
        """全文索引只使用同范围且已核验可用的条目。"""
        scope = Scope(mode=MAYHEM, server=server, patch=patch)
        for kind, rows in self._records.items():
            for row in rows:
                if row.scope_key == scope.scope_key and row.status == "active":
                    yield kind, row

    def names(self, kind: Kind, server: str, patch: str) -> list[str]:
        """选项只列同范围内可用的正式中文名，别名仍可以通过查询识别。"""
        scope = Scope(mode=MAYHEM, server=server, patch=patch)
        return sorted({row.name_cn for row in self._records[kind]
                       if row.scope_key == scope.scope_key and row.status == "active"
                       and row.mode.casefold() == MAYHEM.casefold()})

    def vocabulary(self, kind: Kind, server: str, patch: str) -> set[str]:
        """仅用于分词。是否可用、同名歧义仍由 lookup 校验。"""
        scope = Scope(mode=MAYHEM, server=server, patch=patch)
        return {
            label for row in self._records[kind] if row.scope_key == scope.scope_key
            and row.status == "active" for label in (row.name_cn, row.name_en, *row.aliases)
        }

    def related(self, kind: Kind, row: GameRecord) -> list[Interaction]:
        """主强化和联动对象都可反查，修复记录不作为推荐依据。"""
        return [
            link for link in self.interactions
            if link.scope_key == row.scope_key and (
                (kind == "augment" and link.augment_id == row.id)
                or (kind == link.target_kind and link.target_id == row.id)
            )
        ]

    @property
    def available_scopes(self) -> list[tuple[str, str]]:
        """只列出有可用海克斯大乱斗资料的服务器和版本组合。"""
        return sorted({
            (row.server, row.patch)
            for rows in self._records.values()
            for row in rows
            if row.mode.casefold() == MAYHEM.casefold() and row.status == "active"
        })

    def lookup(
        self,
        kind: Kind,
        name: str,
        *,
        server: str,
        patch: str,
        mode: str = MAYHEM,
        status: Status = "active",
        fuzzy: bool = False,
    ) -> list[Match]:
        """返回同一优先级的全部精确结果。模糊候选必须由用户确认。"""
        scope = Scope(mode=mode, server=server, patch=patch)
        query = _normalize(name)
        if not query or scope.mode.casefold() != MAYHEM.casefold():
            return []
        if kind not in self._records:
            raise ValueError("不支持的知识库类别")

        for method in ("name", "alias"):
            matches = self._exact.get((kind, scope.scope_key, status, method, query))
            if matches:
                return matches.copy()
        if not fuzzy:
            return []

        # 每条记录只选最接近的名称，最多展示五个候选。
        candidates = []
        for row in self._records[kind]:
            if row.scope_key != scope.scope_key or row.status != status:
                continue
            score, label = max(
                (SequenceMatcher(None, query, _normalize(label)).ratio(), label)
                for label in (row.name_cn, row.name_en, *row.aliases)
            )
            if score >= 0.75:
                match = Match(row, self._sources[row.source_url], "fuzzy", label)
                candidates.append((score, match))
        candidates.sort(key=lambda pair: (-pair[0], pair[1].record.id))
        return [match for _, match in candidates[:5]]
