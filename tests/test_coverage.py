"""对正式快照做离线遍历。组合数量只描述程序覆盖，不表明局内可选。"""

from collections import Counter

import pytest
from pydantic import ValidationError

from src.agent import Agent, can_rank
from src.config import Settings
from src.knowledge import load_knowledge
from src.schemas import HeroSamples
from src.tools.augment_rules import RULES
from src.tools.heuristics import estimate, sample_fit
from src.tools.scoring import calculate_score

SCOPE = {"server": "CN", "patch": "26.24"}


@pytest.fixture(scope="module")
def kb():
    return load_knowledge()


def records(kb, kind):
    for name in kb.names(kind, **SCOPE):
        hit, = kb.lookup(kind, name, **SCOPE)
        yield hit.record


def test_full_coverage(kb):
    heroes, augments = list(records(kb, "champion")), list(records(kb, "augment"))
    assert len(heroes) == 173 and len(augments) == 238
    assert RULES.keys() == {a.id for a in augments}
    assert all(rule.condition for rule in RULES.values())
    assert len(kb.samples) == 173
    assert sum(len(s.holdings) for s in kb.samples.values()) == 19392
    coverage = Counter()
    scored, fitted = set(), set()
    for hero in heroes:
        samples = kb.samples[hero.scope_key, hero.id]
        for aug in augments:
            values, reasons = estimate(aug, hero, [], [], [], "第一轮", [], samples)
            result = calculate_score(values)
            assert reasons.keys() == result.weights.keys()
            assert all(reasons.values())
            if result.score is None:
                assert not reasons and result.coverage == 0
                assert aug.name_cn == "仆从大师" and hero.combat_summons is None
                coverage["未评分"] += 1
                continue
            scored.add(aug.id)
            assert 0 <= result.score <= 100 and abs(sum(result.weights.values()) - 1) < 1e-9
            if values.champion_fit is None:
                coverage["仅分项"] += 1
            else:
                fitted.add(aug.id)
                coverage["含英雄适配"] += 1
    assert scored == fitted == RULES.keys()
    assert sum(coverage.values()) == 41174
    print(dict(coverage), "有分数的强化", len(scored), "有英雄适配的强化", len(fitted))
    print("未找到英雄适配的强化", [a.name_cn for a in augments if a.id not in fitted])


def test_flash_uses_mechanism_not_small_sample(kb):
    hero = kb.lookup("champion", "佐伊", **SCOPE)[0].record
    aug = kb.lookup("augment", "闪光弹", **SCOPE)[0].record
    samples = kb.samples[hero.scope_key, hero.id]
    assert sample_fit(samples, hero, aug) is None
    values, reasons = estimate(aug, hero, [], [], [], 1, [], samples)
    assert values.champion_fit == 75 and "召唤师技能" in reasons["champion_fit"]
    assert "结算持有" not in reasons["champion_fit"]


def test_yasuo_first_round_and_late_growth(kb):
    agent = Agent(kb, settings=Settings())
    question = "亚索三选一：关键暴击、命运之武器、鼓声暴起 低音轰鸣"
    result = agent.run(question + "，第一轮")
    assert can_rank(result.ratings)
    assert [r.result.score for r in result.ratings] == [79.51, 77.67, 70.28]
    drum, crit, destiny = result.ratings
    assert drum.name == "鼓声暴起 低音轰鸣" and "普攻" in drum.reasons["champion_fit"]
    assert "暴击" in crit.reasons["champion_fit"]
    assert "151,121" in destiny.reasons["champion_fit"]
    assert "仅为统计关联" in result.answer
    assert all(str(kb.sources[k].url) in result.sources for k in ("heroes", "ghaug"))
    assert destiny.result.dimensions.stage_value == 85
    late = agent.run(question + "，第四轮")
    assert next(r for r in late.ratings if r.name == "命运之武器").result.dimensions.stage_value == 45


def test_skips_low_samples_and_wrong_scope(kb):
    hero = kb.lookup("champion", "亚索", **SCOPE)[0].record
    other = kb.lookup("champion", "伊泽瑞尔", **SCOPE)[0].record
    candidate = kb.lookup("augment", "命运之武器", **SCOPE)[0].record
    samples = kb.samples[hero.scope_key, hero.id]
    assert samples.holdings["3081"] == (151121, 89551)
    assert (samples.games, samples.wins) == (1828828, 1080234)
    assert sample_fit(samples, other, candidate) is None
    assert sample_fit(samples.model_copy(update={"patch": "26.23"}), hero, candidate) is None
    assert all("1187" not in row.holdings for row in kb.samples.values())
    for counts in ([2999, 12], [3000, 3001], [3000, -1], ["3000", 10], [1828829, 500]):
        with pytest.raises(ValidationError):
            HeroSamples.model_validate(samples.model_dump() | {"holdings": {"3081": counts}})
    for changes in ({"id": "unknown"}, {"patch": "26.23"}, {"mode": "ARAM"},
                    {"status": "disabled"}, {"server": "NA"}):
        values, reasons = estimate(candidate.model_copy(update=changes), hero, [], [], [], 1, [], samples)
        assert not reasons and calculate_score(values).score is None


def test_no_mana_is_not_an_unknown_resource(kb):
    hero = kb.lookup("champion", "亚索", **SCOPE)[0].record
    aug = kb.lookup("augment", "蓝色屏障", **SCOPE)[0].record
    values, _ = estimate(aug, hero, [], [], [], 1, [], kb.samples[hero.scope_key, hero.id])
    assert values.champion_fit == 0 and values.trigger_stability is None
    assert calculate_score(values).score == 0
    empty, _ = estimate(aug, hero.model_copy(update={"uses_mana": None}), [], [], [], 1, [])
    assert empty.champion_fit is None
