"""第八阶段。真实快照只读，模拟模型不得修改本局或接收历史对话。"""

import pytest

from src.agent import Agent, ToolChoice
from src.config import Settings
from src.memory import MatchSession
from src.router import MatchContext, IntentResult

QUESTION = "我玩火男，当前装备：中娅沙漏，敌方：盖伦，第一轮三选一：炼狱导管、珠光护手、尤里卡，怎么选？"


@pytest.fixture(scope="module")
def agent():
    return Agent(settings=Settings())


@pytest.fixture
def session():
    return MatchSession(MatchContext(server="CN", patch="26.24", stage="第一轮"))


def test_full_question_keeps_scoring_and_cards(agent, session):
    direct = agent.run(QUESTION, session.context)
    session.ask(QUESTION, agent)
    ctx = session.context
    assert (ctx.champion, ctx.items, ctx.enemy_team) == ("布兰德", ["中娅沙漏"], ["盖伦"])
    assert session.analysis.ratings == direct.ratings
    assert session.analysis.context == ctx and session.analysis.sources == direct.sources
    assert [r.name for r in session.analysis.ratings] == ["炼狱导管", "尤里卡", "珠光护手"]
    assert session.slots == ["炼狱导管", "珠光护手", "尤里卡"]
    session.ask("第二个为什么比第三个好？", agent)
    turn = session.history[-1]
    assert "「尤里卡」比「珠光护手」高 0.72 分" in turn.answer
    assert "装备适配" in turn.answer and "不代表真实胜率" in turn.answer
    assert turn.sources == direct.sources and not session.pending
    session.ask("我选原来的第二个", agent)
    assert session.pending == "珠光护手" and not ctx.owned_augments
    session.ask("我选第二个", agent)
    assert session.pending == "尤里卡" and not ctx.owned_augments
    session.confirm(session.pending)
    assert ctx.owned_augments == ["尤里卡"] and ctx.stage == "第二轮"
    session.ask("上一轮我选的那个有什么效果？", agent)
    assert "尤里卡" in session.history[-1].answer and session.history[-1].sources
    session.ask("我选第二个", agent)
    assert not session.pending and "没有有效" in session.history[-1].answer


def test_canonical_lists_stage_and_recompute(agent, session):
    session.ask("我玩火男，当前装备：金身、帽子，己方：拉克丝、亚索，敌方：盖伦，偏好：持续输出，第2轮", agent)
    ctx = session.context
    assert ctx.playstyle == "持续输出" and ctx.stage == "第二轮"
    assert ctx.items == ["中娅沙漏", "灭世者的死亡之帽"]
    assert ctx.ally_team == ["拉克丝", "亚索"] and ctx.enemy_team == ["盖伦"]
    session.ask("我又出了心之钢", agent)
    assert session.context.items == [*ctx.items, "心之钢"]
    session.ask("我卖了金身", agent)
    assert session.context.items == ["灭世者的死亡之帽", "心之钢"]
    session.ask("三选一：法爆、尤里卡、炼狱导管", agent)
    assert session.analysis and session.slots[0] == "珠光护手"
    session.ask("我选原来的第一个", agent)
    assert session.pending == "珠光护手"
    session.edit(items=[], enemy_team=["拉克丝"], playstyle="均衡")
    assert not session.pending and not session.analysis
    session.ask("第二个几分？", agent)
    assert "没有有效" in session.history[-1].answer
    session.ask("对面有谁？", agent)
    assert "敌方阵容　拉克丝" in session.history[-1].answer
    session.ask("怎么选", agent)
    assert session.analysis.context == session.context and session.analysis.context.items == []


def test_pending_import_is_not_a_round(agent, session):
    session.ask("我玩火男，已有强化：大力、灵巧，三选一：炼狱导管、珠光护手、尤里卡", agent)
    assert session.pending_owned == ["大力", "灵巧"] and session.context.owned_augments == []
    session.confirm_owned(agent)
    assert session.context.owned_augments == ["大力", "灵巧"]
    assert session.context.stage == "第一轮" and not session.decisions
    assert not session.pending_owned and session.analysis


@pytest.mark.parametrize("question", [
    "如果我出了金身，会更好吗？", "查看拉克丝的出装", "我选了第二个吗？", "我不选第二个",
    "我没选第二个", "假设我玩亚索，当前装备：帽子", "韩服26.24，我玩亚索，当前装备：帽子",
    "国服26.23，敌方：拉克丝", "召唤师峡谷我玩盖伦", "我方：盖伦、未知名称",
    "我玩亚索，当前装备：金身、未收录装备", "我方：亚索、盖伦、拉克丝、菲奥娜、凯尔、瑞兹",
    "我选第5个", "已有强化：珠光护手", "我选了灵巧", "新建对局会丢记录吗？",
    "我玩亚索，已有强化：法爆，三选一：珠光护手、尤里卡、灵巧",
])
def test_no_accidental_writes(agent, session, question):
    session.ask(QUESTION, agent)
    expected = session.context.model_copy(deep=True)
    previous = session.analysis
    session.ask(question, agent)
    assert session.context == expected and not session.pending and not session.pending_owned
    assert session.analysis == previous


def test_followup_topic_ambiguity_and_reset(agent, session):
    session.ask("电涌力场有什么效果？", agent)
    session.ask("它的冷却是多少？", agent)
    assert "60 秒" in session.history[-1].answer and session.history[-1].sources
    session.ask(QUESTION, agent)
    session.ask("刚才推荐的那个有什么效果？", agent)
    assert "炼狱导管" in session.history[-1].answer
    session.ask("比较前两个", agent)
    session.ask("我选它", agent)
    assert not session.pending and "无法确定" in session.history[-1].answer
    session.ask("我选了第二个", agent)
    session.ask("新建对局", agent)
    assert not session.history and not session.topic and not session.pending and not session.analysis
    session.ask("我选刚才推荐的那个", agent)
    assert "没有有效" in session.history[-1].answer and not session.pending


def test_four_and_partial(agent, session):
    session.ask("我玩火男，四选一：炼狱导管、珠光护手、尤里卡、电涌力场", agent)
    last = session.analysis.ratings[-1].name
    session.ask("我选第4个", agent)
    assert session.pending == last
    session.reset()
    session.edit(champion="伊泽瑞尔", owned_augments=["亮出你的剑"])
    session.ask("三选一：万用瞄准镜、三重射击、仆从大师", agent)
    session.ask("第二个为什么比第三个好？", agent)
    assert "不能直接比较" in session.history[-1].answer and "高 " not in session.history[-1].answer
    session.ask("我选首选", agent)
    assert not session.pending and "没有唯一首选" in session.history[-1].answer
    session.ask("我选第二个", agent)
    assert session.pending == "三重射击"


def test_never_trust_model_to_update_sidebar(agent, session):
    class Model:
        def complete_structured(self, question, schema):
            if schema is IntentResult:
                return IntentResult(intent="champion_build", intents=["champion_build"],
                                    enemy_team=["盖伦"], confirmed_augment="灵巧", new_match=True)
            return ToolChoice(tools=["get_champion_info"])

    session.ask(QUESTION, agent)
    session.edit(enemy_team=["拉克丝"])
    session.ask("帮我查查盖伦怎么玩", Agent(agent.kb, model=Model(), settings=Settings()))
    assert session.context.enemy_team == ["拉克丝"] and session.context.champion == "布兰德"
    assert not session.context.owned_augments and not session.pending and len(session.history) == 2
