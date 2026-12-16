import math

import pytest
from pydantic import ValidationError

from src.tools import calculate_score
from src.tools.scoring import WEIGHTS


def test_seven_dimensions_and_weights():
    score = calculate_score(dict(champion_fit=100, augment_synergy=80, trigger_stability=60,
                                 stage_value=40, item_fit=30, team_fit=20, growth=10))
    assert score.score == 67.5 and score.grade == "B"
    assert score.coverage == 1
    assert list(score.weights.values()) == [.30, .25, .15, .10, .10, .05, .05]


def test_unknown_is_ignored_but_zero_is_preserved():
    result = calculate_score({"champion_fit": 100, "augment_synergy": None, "item_fit": 0})
    assert result.weights == {"champion_fit": .75, "item_fit": .25}
    assert result.score == 75 and result.grade == "B"
    assert result.coverage == .4


@pytest.mark.parametrize("data", [{}, dict.fromkeys(WEIGHTS)])
def test_no_known_dimension(data):
    result = calculate_score(data)
    assert result.score is None and result.grade is None
    assert result.weights == {} and result.coverage == 0


@pytest.mark.parametrize("score, grade", [
    (100, "S"), (90, "S"), (89.99, "A"), (80, "A"), (79.99, "B"),
    (65, "B"), (64.99, "C"), (50, "C"), (49.99, "D"), (0, "D"),
])
def test_boundaries(score, grade):
    assert calculate_score({"growth": score}).grade == grade


@pytest.mark.parametrize("value", [-1, 101, math.nan, math.inf, True, "80"])
def test_invalid_dimension(value):
    with pytest.raises(ValidationError):
        calculate_score({"growth": value})


def test_every_subset_renormalizes():
    for mask in range(1, 128):
        values = {k: 82 if mask & (1 << i) else None for i, k in enumerate(WEIGHTS)}
        score = calculate_score(values)
        assert sum(score.weights.values()) == pytest.approx(1.0)
        assert score.score == 82
