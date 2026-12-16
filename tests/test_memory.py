"""对局状态和推荐结果的有效性，完全使用本地 Agent。"""

import pytest

from src.agent import Agent
from src.config import Settings
from src.memory import MatchSession
from src.router import MatchContext


@pytest.fixture(scope="module")
def agent():
    return Agent(settings=Settings())


@pytest.fixture
def game():
    return MatchSession(MatchContext(server="CN", patch="26.24", stage="第一轮"))


def test_buttons_commit_once_and_never_select_for_user(agent, game):
    game.example()
    game.analyze(agent)
    assert len(game.analysis.ratings) == 3
    assert not game.context.owned_augments
    game.confirm("大力")
    assert not game.context.owned_augments
    game.confirm("珠光护手")
    assert game.context.owned_augments == ["珠光护手"]
    assert game.context.stage == "第二轮" and game.slots == [None] * 3
    assert game.analysis is None and not game.context.candidate_augments
    game.confirm("炼狱导管")
    assert game.context.owned_augments == ["珠光护手"]
    assert game.decisions == [("第一轮", "珠光护手")]


def test_edit_invalidates_stale_result(agent, game):
    game.example()
    game.analyze(agent)
    game.edit(items=["中娅沙漏"])
    assert game.analysis is None
    game.confirm("炼狱导管")
    assert not game.context.owned_augments


@pytest.mark.parametrize("value, expected", [
    (None, "补齐"), ("法爆", "重复"), ("不存在的测试强化", "无法唯一匹配"),
])
def test_unusable_candidate(agent, game, value, expected):
    game.example()
    game.set_slot(0, value)
    game.analyze(agent)
    assert expected in game.error and not game.analysis


def test_missing_hero_and_owned_conflict(agent, game):
    game.analyze(agent)
    assert "英雄" in game.error
    game.example()
    game.edit(owned_augments=["尤里卡"])
    game.analyze(agent)
    assert "已有强化" in game.error
    assert not game.analysis


def test_alias_and_active_zone_score(agent, game):
    game.example()
    game.set_slot(1, "法爆")
    game.set_slot(2, "电涌力场")
    game.analyze(agent)
    by_name = {r.name: r for r in game.analysis.ratings}
    assert "珠光护手" in by_name
    assert by_name["电涌力场"].result.dimensions.trigger_stability == 60
    assert "区域" in by_name["电涌力场"].reasons["trigger_stability"]


def test_followup_then_explicit_chat_confirmation(agent, game):
    game.ask("三选一：炼狱导管、珠光护手、魔法飞弹", agent)
    assert "英雄" in game.history[0].answer
    game.ask("火男", agent)
    assert game.context.champion == "布兰德"
    assert game.analysis and len(game.analysis.ratings) == 3
    game.ask("我选了法爆", agent)
    assert game.pending == "珠光护手" and game.context.owned_augments == []
    game.confirm(game.pending)
    assert game.context.owned_augments == ["珠光护手"]
    assert game.pending is None


def test_two_independent_sessions_and_complete_reset(agent, game):
    second = MatchSession(MatchContext(server="CN", patch="26.24"))
    game.example()
    game.edit(items=["心之钢"], ally_team=["拉克丝"], enemy_team=["盖伦"], playstyle="均衡")
    game.analyze(agent)
    game.confirm("炼狱导管")
    game.ask("电涌力场有什么效果？", agent)
    assert not second.history and not second.context.owned_augments and not second.analysis
    game.ask("新建对局", agent)
    assert game.context == MatchContext(server="CN", patch="26.24", stage="第一轮")
    assert game.slots == [None] * 3
    assert not game.history and not game.decisions and not game.pending and not game.sample


def test_hero_lookup_does_not_assign_hero_and_old_patch_cannot_replace_match(agent, game):
    game.ask("查询拉克丝的出装", agent)
    assert game.context.champion is None
    game.ask("我玩火男", agent)
    assert game.context.champion == "布兰德"
    game.ask("国服26.23更新了什么", agent)
    assert game.context.champion == "布兰德" and game.context.patch == "26.24"
