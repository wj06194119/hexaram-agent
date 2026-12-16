"""只使用只读快照、临时对局上下文和模拟模型。"""

import json

import httpx
import pytest
from pydantic import ValidationError

from src.agent import Agent, ToolChoice
from src.config import Settings
from src.knowledge import load_knowledge
from src.llm import LLMClient, LLMTimeoutError
from src.router import IntentResult, MatchContext, route
from src.tools import ALLOWED_TOOLS, ToolError, create_registry
from src.tools.local import Named

SCOPE = {"server": "CN", "patch": "26.24"}
QUERY = "国服26.24，火男三选一：炼狱导管、珠光护手、魔法飞弹"


@pytest.fixture(scope="module")
def kb():
    return load_knowledge()


@pytest.fixture
def agent(kb):
    return Agent(kb, settings=Settings())


@pytest.mark.parametrize("text, intent", [
    ("珠光护手有什么效果", "augment_query"),
    (QUERY, "augment_recommendation"),
    ("拉克丝怎么玩", "champion_build"),
    ("钢化你心和心之钢能联动吗", "synergy_analysis"),
    ("火男出装", "item_build"),
    ("我方：火男、拉克丝，敌方：盖伦，团战分析", "team_analysis"),
    ("26.24 更新了什么", "patch_query"),
    ("帮我识别截图", "screenshot_analysis"),
    ("复盘这局", "match_review"),
    ("今天天气怎么样", "other"),
])
def test_intent_schema(kb, text, intent):
    state = route(text, MatchContext(), kb).result
    as_json = json.loads(state.model_dump_json())
    assert as_json["intent"] == intent and intent in as_json["intents"]
    assert set(as_json) == set(IntentResult.model_fields)


def test_mixed_intents_and_context(agent):
    result = agent.run("国服26.24，查询强化电涌力场，看看更新公告")
    assert {"patch_query", "augment_query"} <= set(result.intent.intents)
    assert "get_patch_notes" in result.calls and "get_augment_info" in result.calls
    assert "召唤师技能" in result.answer and "60" in result.answer
    assert result.intent.server == "CN" and result.intent.patch == "26.24"
    assert result.sources


def test_explicit_input_extraction(agent):
    result = agent.run(
        "火男三选一：炼狱导管、珠光护手、魔法飞弹，已有强化：大力，当前装备：帽子，"
        "己方：拉克丝、伊泽瑞尔，敌方：盖伦，第一轮，玩法偏好：持续输出"
    )
    intent = result.intent
    assert intent.champion == "火男"
    assert intent.owned_augments == ["大力"] and intent.items == ["帽子"]
    assert intent.ally_team == ["拉克丝", "伊泽瑞尔"] and intent.enemy_team == ["盖伦"]
    assert intent.stage == "第一轮" and intent.playstyle == "持续输出"
    assert intent.need_knowledge and intent.need_scoring and not intent.need_clarification


def test_clarify_and_follow_up(agent):
    partial = agent.run("三选一：炼狱导管、珠光护手、魔法飞弹")
    assert partial.intent.need_clarification and "英雄" in partial.answer and not partial.calls
    result = agent.run("火男", partial.context)
    assert len(result.ratings) == 3 and result.context.owned_augments == []
    assert result.rounds == 3 and result.calls.count("calculate_score") == 3
    assert result.answer.count("启发式策略评分，不代表真实胜率") == 1
    assert "优先考虑「炼狱导管」" in result.answer
    assert not partial.context.champion


def test_missing_candidates_and_optional_fields(agent):
    partial = agent.run("我玩火男，三选一怎么选")
    assert partial.stop_reason == "clarification" and "候选" in partial.answer
    complete = agent.run("候选：炼狱导管、珠光护手、魔法飞弹", partial.context)
    assert complete.ratings and not complete.intent.need_clarification
    assert complete.intent.server is None and complete.intent.patch is None
    assert "本地快照" in complete.answer


@pytest.mark.parametrize("text", ["我该选珠光护手吗？", "如果我选了珠光护手", "你推荐我选珠光护手",
                                  "我没选珠光护手", "我选了珠光护手吗？"])
def test_no_implicit_confirmation(agent, text):
    result = agent.run(text)
    assert not result.intent.confirmed_augment and not result.context.owned_augments


def test_selection_is_explicit_and_reset_is_isolated(agent):
    context = agent.run(QUERY).context
    selected = agent.run("我选了法爆", context)
    assert selected.intent.confirmed_augment == "珠光护手"
    assert selected.context.owned_augments == ["珠光护手"]
    assert not selected.context.candidate_augments and not context.owned_augments
    assert not agent.run("我选了未知测试强化", context).context.owned_augments
    reset = agent.run("新建对局", selected.context)
    assert reset.intent.new_match and reset.context == MatchContext()
    assert selected.context.owned_augments == ["珠光护手"]


@pytest.mark.parametrize("text", ["如果我已有大力，怎么选", "假设我已有大力", "我已拥有大力吗？"])
def test_hypothetical_inventory_never_changes_context(agent, text):
    result = agent.run(text, {"owned_augments": ["灵巧"]})
    assert result.context.owned_augments == ["灵巧"]


def test_following_query_is_not_inventory(agent):
    result = agent.run("已有强化：灵巧，想知道珠光护手怎么样")
    assert result.context.owned_augments == ["灵巧"]
    result = agent.run(QUERY + "，请推荐")
    assert len(result.ratings) == 3 and "请推荐" not in result.intent.candidate_augments
    assert agent.run("我确认选择了法爆").context.owned_augments == ["珠光护手"]
    assert agent.run("我想新开一局", result.context).context == MatchContext()


def test_scores_derived_from_verified_equipment(agent):
    result = agent.run("我玩盖伦，当前装备：心之钢，候选：钢化你心、坦克引擎、灵巧，第一轮")
    grades = {r.name: r.result for r in result.ratings}
    assert grades["钢化你心"].dimensions.item_fit == 90
    assert grades["坦克引擎"].dimensions.stage_value == 85
    assert grades["坦克引擎"].dimensions.growth == 85
    assert "结算持有" in result.answer and "按已知维度优先考虑" in result.answer


def test_question_does_not_equate_an_item_to_current_equipment(agent):
    result = agent.run("盖伦三选一：钢化你心、坦克引擎、灵巧，怎么选？需要心之钢吗？")
    assert result.context.items == []
    assert result.ratings[0].result.dimensions.item_fit is None


def test_no_fabricated_win_rate_or_previous_patch(agent):
    result = agent.run("珠光护手的真实胜率是多少")
    assert "未提供可验证的真实胜率" in result.answer
    old = agent.run("国服26.23电涌力场效果")
    assert not old.sources and "60秒" not in old.answer


def test_no_unrelated_synergy_from_stale_candidates(agent):
    result = agent.run("珠光护手和大力有联动吗", {"candidate_augments": ["钢化你心"],
                                                  "items": ["心之钢"]})
    assert "钢化你心" not in result.answer


def test_unknown_candidates_and_duplicate_aliases(agent):
    missing = agent.run("火男三选一：大力、灵巧、未知测试强化")
    assert "资料不足" in missing.answer and not missing.ratings
    assert "calculate_score" not in missing.calls
    repeated = agent.run("火男三选一：法爆、珠光护手、灵巧")
    assert "同一强化" in repeated.answer and not repeated.ratings


def test_unknown_scores_are_not_ranked(agent):
    result = agent.run("火男三选一：电涌力场、金色测试、技能测试")
    assert not result.ratings
    unknown = agent.run("盖伦三选一：仆从大师、拯救、利刃华尔兹")
    assert len(unknown.ratings) == 3 and unknown.ratings[0].result.score is None
    assert unknown.ratings[1].result.dimensions.trigger_stability == 55
    assert unknown.ratings[2].result.dimensions.trigger_stability == 65
    assert "未评分" in unknown.answer and "优先考虑" not in unknown.answer


def test_ezreal_range_and_conditional_scores(agent):
    result = agent.run("怎么选", MatchContext(
        **SCOPE, stage="第一轮", champion="伊泽瑞尔", owned_augments=["亮出你的剑"],
        candidate_augments=["万用瞄准镜", "三重射击", "仆从大师"],
    ))
    scope, triple, pet = result.ratings
    assert scope.result.score == 80 and scope.result.weights == {"champion_fit": 1}
    assert scope.result.dimensions.augment_synergy is None
    assert "亮出你的剑" in scope.reasons["champion_fit"]
    assert triple.result.weights == {"trigger_stability": 1}
    assert triple.result.coverage == .15 and "指定技能" in triple.reasons["trigger_stability"]
    assert pet.result.score == 0 and pet.result.dimensions.champion_fit == 0
    assert "不判定首选" in result.answer and "优先考虑" not in result.answer
    assert "英雄适配 80 分" in result.answer and "触发稳定性 55 分" in result.answer


@pytest.mark.parametrize("hero, expected", [("安妮", 79.35), ("维迦", 0), ("盖伦", None)])
def test_only_reviewed_summons_affect_score(agent, hero, expected):
    result = agent.run("怎么选", MatchContext(
        **SCOPE, champion=hero, candidate_augments=["仆从大师", "万用瞄准镜", "三重射击"],
    ))
    pet, scope, _ = result.ratings
    assert pet.result.score == expected
    assert scope.result.dimensions.trigger_stability == 90
    assert pet.result.coverage == (0 if expected is None else .3)


def test_four_candidates_not_truncated(agent):
    result = agent.run("火男四选一：大力、灵巧、炼狱导管、魔法飞弹")
    assert len(result.ratings) == 4
    assert "不判定首选" in result.answer


def test_synergy_uses_matching_evidence(agent):
    result = agent.run("钢化你心和心之钢联动")
    assert "analyze_synergy" in result.calls
    assert "已记录机制" in result.answer
    fix = agent.run("火男和三重射击联动")
    assert "修复记录" in fix.answer and "不能推断增益" in fix.answer
    unknown = agent.run("珠光护手和大力联动")
    assert "没有可核实" in unknown.answer


@pytest.mark.parametrize("name, expected", [
    ("罪恶快感！", "罪恶快感！"), ("罪恶快感", "罪恶快感"),
    ("小蜜蜂！！！", "小蜜蜂！！！"), ("法爆！", "珠光护手"),
])
def test_confirmation_keeps_meaningful_punctuation(agent, name, expected):
    result = agent.run(f"我选了{name}")
    assert result.intent.confirmed_augment == expected
    assert result.context.owned_augments == [expected]


def test_attribute_alias_requires_context(agent):
    for question in ("金身的装备属性是什么？", "心之钢的属性", "女神之泪属性"):
        result = agent.run(question)
        assert result.calls == ["get_item_info"] and "属性锻造器" not in result.answer
    assert "属性锻造器" in agent.run("强化属性！有什么效果？").answer


def test_owned_alias_cannot_be_scored_again(agent):
    result = agent.run("火男三选一：法爆、灵巧、大力", {"owned_augments": ["珠光护手"]})
    assert not result.ratings and "calculate_score" not in result.calls
    assert "候选包含已有强化" in result.answer


@pytest.mark.parametrize("mode", ["手游", "Wild Rift", "普通 ARAM", "极地大乱斗", "Summoner's Rift"])
def test_other_modes_cannot_change_context_or_use_tools(agent, mode):
    ctx = MatchContext(**SCOPE, champion="亚索")
    result = agent.run(f"查询{mode}火男怎么玩，韩服26.21", ctx)
    assert result.context == ctx and not result.calls and not result.sources
    assert "只处理端游" in result.answer


def test_version_fallback_and_boundaries(agent):
    no_patch = agent.run("国服26.25版本更新公告")
    assert not no_patch.sources and "未收录" in no_patch.answer
    result = agent.run("国服最新版本更新了什么")
    assert "get_patch_notes" in result.calls and result.intent.need_search
    assert "无法确认最新" in result.answer
    assert not agent.run("斗魂竞技场珠光护手").calls
    assert not agent.run("普通大乱斗火男出装").calls
    assert "手动输入" in agent.run("截图识别").answer


def test_champion_ranking_uses_baseline_only(agent, kb):
    ctx = MatchContext(**SCOPE, champion="布兰德", owned_augments=["珠光护手"])
    result = agent.run("帮我列出一份英雄胜率榜单", ctx)
    assert result.calls == ["get_champion_ranking"] and result.rounds == 1
    assert result.intent.need_knowledge and not result.intent.need_search
    assert result.context == ctx and not result.ratings
    assert result.sources == [str(kb.sources["heroes"].url)]
    assert "前 10 名 / 共 173 位英雄" in result.answer
    assert "1. 亚索　59.07%　1,080,234 胜 / 1,828,828 次出场" in result.answer
    assert "10. 瑞兹　54.29%" in result.answer and "11. " not in result.answer
    assert all(word not in result.answer for word in ("公告", "本次未联网", "未提供可验证", "只处理端游"))


@pytest.mark.parametrize("text", ["英雄胜率前三", "国服26.24英雄胜率排行前3名", "英雄胜率 TOP 3"])
def test_champion_ranking_limit(agent, text):
    result = agent.run(text)
    assert "3. 菲奥娜" in result.answer and "4. 卑尔维斯" not in result.answer


def test_champion_ranking_scope_and_limits(agent):
    for query in ("韩服26.24英雄胜率榜", "国服26.23英雄胜率榜"):
        result = agent.run(query)
        assert not result.sources and "无法排行" in result.answer and "亚索" not in result.answer
    for query in ("我的胜率排名", "召唤师峡谷英雄胜率榜", "强化胜率排行", "装备胜率榜"):
        assert "get_champion_ranking" not in agent.run(query).calls
    for args in ({"limit": 0}, {"limit": "5"}, {"mode": "ARAM"}):
        with pytest.raises(ToolError):
            agent.registry.call("get_champion_ranking", {**SCOPE, **args})
    latest = agent.run("最新英雄胜率榜")
    assert latest.intent.need_search and "本次未联网" in latest.answer and "本地快照" in latest.answer


@pytest.mark.parametrize("prefix, expected", [
    ("", False), ("不用联网，", False), ("查最新热修，", True), ("联网查一下，", True)
])
def test_recommendation_search_requires_evidence_in_question(kb, prefix, expected):
    class SearchHint:
        def complete_structured(self, question, schema):
            if schema is IntentResult:
                return IntentResult(intent="augment_recommendation", need_search=True,
                                    intents=["augment_recommendation", "synergy_analysis"])
            payload = json.loads(question.splitlines()[-1])
            return ToolChoice(tools=[call["tool"] for call in payload["pending"]])

    agent = Agent(kb, model=SearchHint(), settings=Settings())
    result = agent.run(prefix + "我玩火男，第一轮三选一：炼狱导管、珠光护手、尤里卡，怎么选？", SCOPE)
    assert result.intent.need_search is expected and ("本次未联网" in result.answer) is expected
    assert len(result.ratings) == 3 and result.calls.count("calculate_score") == 3
    assert "search_web" not in result.calls


def test_whitelist_and_parameter_validation(kb):
    registry = create_registry(kb)
    assert set(registry.schemas()) == ALLOWED_TOOLS
    for name in ("eval", "__import__", "search_web", "analyze_image", "open"):
        with pytest.raises(ToolError):
            registry.call(name, {})
    with pytest.raises(ToolError):
        registry.register("get_item_info", Named, lambda args: None)
    for payload in ({"name": "大力"}, {**SCOPE, "name": "大力", "mode": "ARAM"},
                    {**SCOPE, "name": "   "}, {**SCOPE, "name": "大力", "extra": 1}):
        with pytest.raises(ToolError):
            registry.call("get_augment_info", payload)
    with pytest.raises(ToolError):
        registry.call("calculate_score", {"dimensions": {"growth": 101}})
    result = registry.call("search_knowledge", {**SCOPE, "query": "金身", "kind": "item"})
    assert result.record.name_cn == "中娅沙漏" and result.sources


def test_one_round_limit_and_invalid_settings(kb):
    result = Agent(kb, settings=Settings(max_tool_rounds=1)).run(QUERY)
    assert result.rounds == 1 and result.stop_reason == "round_limit"
    assert not result.ratings and "calculate_score" not in result.calls
    for limit in (0, 6):
        with pytest.raises(ValidationError):
            Settings(max_tool_rounds=limit)


class Planner:
    def __init__(self, tools):
        self.tools = iter(tools)
        self.questions = []

    def complete_structured(self, question, schema):
        self.questions.append(question)
        if schema is IntentResult:
            return IntentResult(intent="augment_recommendation",
                                intents=["augment_recommendation", "patch_query"],
                                owned_augments=["虚构选择"], confirmed_augment="灵巧",
                                new_match=True, champion="模型虚构的英雄")
        return ToolChoice(tools=[next(self.tools)])


def test_five_round_cap_and_observation_feedback(kb):
    planner = Planner(["get_patch_notes", "get_champion_info", "get_item_info",
                       "get_augment_info", "analyze_synergy", "calculate_score"])
    # 复合任务仍需模型规划，普通三选一已在本地执行。
    result = Agent(kb, model=planner, settings=Settings()).run("查更新公告，" + QUERY, {"items": ["金身"]})
    assert result.rounds == 5 and result.stop_reason == "round_limit"
    assert not result.ratings and "calculate_score" not in result.calls
    assert len(planner.questions) == 6
    assert "泰坦的坚决" in planner.questions[2]
    assert not result.intent.new_match and not result.intent.confirmed_augment
    assert not result.context.owned_augments and result.context.champion == "火男"


def test_illegal_model_tool_never_runs(kb):
    result = Agent(kb, model=Planner(["exec"]), settings=Settings()).run("查更新公告，" + QUERY)
    assert result.stop_reason == "tool_error" and not result.calls
    assert "拒绝执行" in result.answer


@pytest.mark.parametrize("question, context", [
    (QUERY, {"items": ["金身"], "owned_augments": ["大力"]}),
    ("亚索三选一：关键暴击、命运之武器、鼓声暴起 低音轰鸣，第一轮", {}),
    ("火男四选一：炼狱导管、珠光护手、尤里卡、电涌力场", {}),
    ("三选一：炼狱导管、珠光护手、尤里卡", {}),
    ("火男三选一：炼狱导管、珠光护手、未收录候选", {}),
    ("怎么选", {"champion": "布兰德", "candidate_augments": ["炼狱导管", "法爆", "尤里卡"]}),
    ("我选了法爆", {}),
])
def test_local_recommendation_preserves_full_result(kb, agent, question, context):
    class NoRequests:
        def complete_structured(self, *args):
            pytest.fail("明确推荐、必要追问和确认不应发送模型请求")

    context = MatchContext(**SCOPE, **context)
    accelerated = Agent(kb, settings=Settings(), model=NoRequests())
    assert accelerated.run(question, context) == agent.run(question, context)


def test_ambiguous_recommendation_only_needs_intent(kb):
    class IntentOnly:
        requests = 0

        def complete_structured(self, question, schema):
            self.requests += 1
            assert schema is IntentResult
            return IntentResult(intent="augment_recommendation",
                                intents=["augment_recommendation", "synergy_analysis"], need_search=True)

    model = IntentOnly()
    agent = Agent(kb, settings=Settings(), model=model)
    ctx = MatchContext(**SCOPE, champion="布兰德", candidate_augments=["炼狱导管", "珠光护手", "尤里卡"])
    result = agent.run("这几个给我挑个适合的", ctx)
    assert model.requests == 1 and not result.intent.need_search
    assert result.rounds == 3 and len(result.calls) == 8 and len(result.ratings) == 3
    assert "优先考虑「炼狱导管」" in result.answer


def test_equipment_question_does_not_score_previous_candidates(kb):
    class ItemPlanner:
        def complete_structured(self, question, schema):
            if schema is IntentResult:
                return IntentResult(intent="item_build", intents=["item_build"])
            return ToolChoice(tools=["get_champion_info"])

    ctx = MatchContext(**SCOPE, champion="布兰德", candidate_augments=["炼狱导管", "珠光护手", "尤里卡"])
    result = Agent(kb, settings=Settings(), model=ItemPlanner()).run("装备怎么选？", ctx)
    assert result.intent.intent == "item_build" and not result.ratings
    assert result.calls == ["get_champion_info"]


def test_model_timeout_uses_local_knowledge(kb):
    class Timeout:
        def complete_structured(self, *args):
            raise LLMTimeoutError("timeout")

    result = Agent(kb, model=Timeout(), settings=Settings()).run("电涌力场是什么")
    assert "本地规则" in result.answer and "60" in result.answer


def test_third_stage_sdk_via_mock_transport(kb):
    requests = []

    def respond(request):
        body = json.loads(request.content)
        requests.append(body["messages"][1]["content"])
        data = ({"intent": "augment_query", "intents": ["augment_query"]}
                if len(requests) == 1 else {"tools": ["get_augment_info"]})
        return httpx.Response(200, json={"choices": [{
            "index": 0, "finish_reason": "stop",
            "message": {"role": "assistant", "content": json.dumps(data)},
        }]})

    settings = Settings(llm_api_key="mock-marker", llm_model="offline",
                        llm_base_url="https://mock.invalid/v1")
    model = LLMClient(settings, mock_transport=httpx.MockTransport(respond))
    result = Agent(kb, model=model, settings=settings).run("查珠光护手", {"champion": "火男"})
    assert len(requests) == 2 and "意图识别" in requests[0] and "火男" in requests[0]
    assert result.calls == ["get_augment_info"] and "暴击" in result.answer
