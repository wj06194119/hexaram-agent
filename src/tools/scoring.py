"""策略分由 Python 计算。零分有意义，None 表示没有依据。"""

from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

Point = Annotated[float, Field(strict=True, ge=0, le=100, allow_inf_nan=False)]
WEIGHTS = {
    "champion_fit": 30, "augment_synergy": 25, "trigger_stability": 15,
    "stage_value": 10, "item_fit": 10, "team_fit": 5, "growth": 5,
}
LABELS = dict(zip(WEIGHTS, ("英雄适配", "已有强化联动", "触发稳定性", "阶段收益",
                           "装备适配", "阵容适配", "成长潜力"), strict=True))
DISCLAIMER = "启发式策略评分，不代表真实胜率。"


class Dimensions(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    champion_fit: Point | None = None
    augment_synergy: Point | None = None
    trigger_stability: Point | None = None
    stage_value: Point | None = None
    item_fit: Point | None = None
    team_fit: Point | None = None
    growth: Point | None = None


class Score(BaseModel):
    score: float | None
    grade: str | None
    weights: dict[str, float]
    dimensions: Dimensions
    coverage: float


def calculate_score(dimensions: Dimensions | dict) -> Score:
    values = Dimensions.model_validate(dimensions)
    known = values.model_dump(exclude_none=True)
    total = sum(WEIGHTS[k] for k in known)
    if not total:
        return Score(score=None, grade=None, weights={}, dimensions=values, coverage=0)
    weights = {k: WEIGHTS[k] / total for k in known}
    weighted = sum(Decimal(str(v)) * WEIGHTS[k] for k, v in known.items())
    value = (weighted / total).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    grade = next(g for limit, g in [(90, "S"), (80, "A"), (65, "B"), (50, "C"), (0, "D")]
                 if value >= limit)
    return Score(score=float(value), grade=grade, weights=weights, dimensions=values,
                 coverage=total / sum(WEIGHTS.values()))
