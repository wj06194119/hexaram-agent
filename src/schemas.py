"""正式知识库和测试样例共用的 JSON 数据结构。"""

import re
from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StrictBool,
    StringConstraints,
    field_validator,
    model_validator,
)

MAYHEM = "ARAM: Mayhem"


def outside_mayhem(text: str) -> bool:
    """对话、检索和搜索用同一套边界，不能把其他模式自动当成海斗。"""
    return bool(re.search(
        r"手游|移动版|wild\s*rift|召唤师峡谷|斗魂竞技场|普通\s*(?:大乱斗|ARAM)|"
        r"极地大乱斗|云顶之弈|排位上分|summoner['’]?s\s+rift", text, re.I
    ))


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Kind = Literal["augment", "champion", "item"]
Status = Literal["active", "disabled", "removed", "unverified"]


class KnowledgeModel(BaseModel):
    # 未知字段通常是导入时的拼写错误，不能悄悄丢弃。
    model_config = ConfigDict(extra="forbid", frozen=True)


class DataSource(KnowledgeModel):
    id: Text
    title: Text
    url: HttpUrl
    synthetic: StrictBool = False
    patch: Text | None = None
    checked_at: date | None = None
    updated_at: Text | None = None
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    attribution: Text | None = None


class Scope(KnowledgeModel):
    mode: Text
    server: Text
    patch: Text  # 版本是标识符，不能把 1.10 转换成浮点数 1.1。

    @property
    def scope_key(self) -> tuple[str, str, str]:
        return self.mode.casefold(), self.server.casefold(), self.patch


class Alias(Scope):
    kind: Kind
    target_id: Text
    alias: Text


class GameRecord(Scope):
    id: Text
    name_cn: Text
    name_en: Text
    aliases: tuple[Text, ...]
    description: Text
    status: Status
    source_url: HttpUrl
    evidence_ids: tuple[Text, ...] = ()
    verified_at: AwareDatetime | date | None

    @field_validator("verified_at", mode="before")
    @classmethod
    def parse_verified_at(cls, value):
        # 禁止把紧凑日期（如 20261215）误当成 Unix 时间戳。
        if value is None:
            return None
        if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}(T.+)?", value):
            value = date.fromisoformat(value) if len(value) == 10 else datetime.fromisoformat(value)
        if not isinstance(value, date) or (isinstance(value, datetime) and value.tzinfo is None):
            raise ValueError("请使用 YYYY-MM-DD 或带时区的 ISO 时间")
        return value

    @model_validator(mode="after")
    def check_verification(self) -> Self:
        if self.status != "unverified" and self.verified_at is None:
            raise ValueError("已核验记录必须提供 verified_at")
        return self


class Augment(GameRecord):
    tier: Text
    trigger_conditions: tuple[Text, ...]
    cooldown: Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)] | Text | None
    restrictions: tuple[Text, ...]
    tags: tuple[Text, ...]
    synergies: tuple[Text, ...]
    conflicts: tuple[Text, ...]


class Champion(GameRecord):
    abilities: tuple[Text, ...]
    balance_adjustments: tuple[Text, ...]
    # 仅限已复核的英雄自身技能。空列表表示无作战召唤物，缺失表示未核对。
    combat_summons: tuple[Text, ...] | None = None
    uses_mana: StrictBool | None = None


class Item(GameRecord):
    stats: tuple[Text, ...]
    effects: tuple[Text, ...]
    availability: Text | None = None


class SupplementalRecord(Scope):
    source_id: Text
    verified_at: date


Count = Annotated[int, Field(strict=True, ge=0)]
MIN_SAMPLE = 3000


class HeroSamples(SupplementalRecord):
    """同版本出场基线和结算持有计数。每对数值依次为人次、胜场。"""
    champion_id: Text
    source_id: Literal["ghaug"]
    baseline_source_id: Literal["heroes"]
    games: Count
    wins: Count
    holdings: dict[Text, tuple[Count, Count]]

    @model_validator(mode="after")
    def validate_counts(self) -> Self:
        if self.games < MIN_SAMPLE or self.wins > self.games:
            raise ValueError("英雄基线无效")
        for count, won in self.holdings.values():
            if not MIN_SAMPLE <= count <= self.games or won > min(count, self.wins):
                raise ValueError("强化样本不足或胜场异常")
            if count - won > self.games - self.wins:
                raise ValueError("强化样本负场超出英雄总负场")
        return self


class ChampionBalance(SupplementalRecord):
    champion_id: Text
    changes: tuple[Text, ...] = Field(min_length=1)


class Interaction(SupplementalRecord):
    augment_id: Text
    target_kind: Kind
    target_id: Text
    relation: Literal["mechanic", "bugfix"]
    description: Text


class Build(SupplementalRecord):
    champion_id: Text
    item_ids: tuple[Text, ...] = Field(min_length=1)
    basis: Literal["ordered_triple", "individual_holdings"]
    sample_counts: tuple[int, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_sample(self) -> Self:
        if self.basis == "ordered_triple":
            if len(self.item_ids) != 3 or len(self.sample_counts) != 1:
                raise ValueError("三件套需要三个装备 ID 和一个组合样本量")
        elif len(self.item_ids) != len(self.sample_counts):
            raise ValueError("每件装备必须有独立持有样本量")
        if min(self.sample_counts) <= 0:
            raise ValueError("样本量必须大于零")
        return self


class PatchNote(SupplementalRecord):
    changes: tuple[Text, ...] = Field(min_length=1)
