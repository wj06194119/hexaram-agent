"""用 Streamlit AppTest 在无真实网络的环境中操作界面。"""

import pytest
from streamlit.testing.v1 import AppTest

from src import config
from src.llm import LLMClient


@pytest.fixture
def page(monkeypatch):
    for name in config.Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setattr(config, "dotenv_values", lambda *args, **kwargs: {})
    monkeypatch.setenv("LLM_API_KEY", "test-no-requests")
    monkeypatch.setenv("LLM_BASE_URL", "https://mock.invalid/v1")
    monkeypatch.setenv("LLM_MODEL", "test")

    def block(*args, **kwargs):
        pytest.fail("网页不应创建真实模型客户端")

    monkeypatch.setattr(LLMClient, "__init__", block)
    return AppTest.from_file(str(config.ROOT / "app.py"), default_timeout=20).run()


def test_demo_modes_and_confirmation(page):
    page.button(key="demo").click().run()
    assert page.selectbox(key="game_champion").value == "布兰德"
    page.button(key="analyze").click().run()
    assert not page.exception
    report = page.session_state.match.analysis
    assert len(report.ratings) == 3 and report.rounds == 3
    assert not page.multiselect(key="game_owned_augments").value
    page.segmented_control(key="decision_mode").set_value("深度分析").run()
    assert any("未计入" in note.value for note in page.caption)
    assert page.session_state.match.analysis == report
    page.button(key="choose_1").click().run()
    assert page.multiselect(key="game_owned_augments").value == ["珠光护手"]
    assert page.selectbox(key="game_stage").value == "第二轮"
    assert all(page.selectbox(key=f"slot_{i}").value is None for i in range(3))
    assert not page.exception


def test_edit_keeps_inputs_and_invalidate_on_equipment_change(page):
    page.button(key="demo").click().run()
    page.button(key="analyze").click().run()
    page.button(key="edit").click().run()
    assert page.selectbox(key="slot_1").value == "珠光护手"
    page.button(key="analyze").click().run()
    page.multiselect(key="game_items").select("心之钢").run()
    assert page.session_state.match.analysis is None
    assert page.selectbox(key="slot_2").value == "尤里卡"
    assert not page.exception


def test_four_choices_and_missing_info(page):
    page.button(key="analyze").click().run()
    assert "英雄" in page.warning[0].value
    page.button(key="demo").click().run()
    page.toggle(key="four_slots").set_value(True).run()
    page.button(key="analyze").click().run()
    assert "补齐" in page.warning[0].value
    page.selectbox(key="slot_3").select("电涌力场").run()
    page.button(key="analyze").click().run()
    assert len(page.session_state.match.analysis.ratings) == 4
    assert all(r.result.score is not None for r in page.session_state.match.analysis.ratings)
    assert page.button(key="choose_3")
    assert not page.exception


def test_chat_does_not_automatically_confirm(page):
    page.chat_input[0].set_value("我选了法爆").run()
    assert page.session_state.match.pending == "珠光护手"
    assert page.multiselect(key="game_owned_augments").value == []
    page.button(key="chat_cancel").click().run()
    assert page.session_state.match.pending is None
    page.chat_input[0].set_value("我选了法爆").run()
    page.button(key="chat_confirm").click().run()
    assert page.multiselect(key="game_owned_augments").value == ["珠光护手"]
    assert not page.exception
    page.chat_input[0].set_value("我选了珠光护手").run()
    assert page.session_state.match.pending is None
    assert "不重复添加" in page.session_state.match.history[-1].answer


def test_yasuo_screenshot_in_both_modes(page):
    page.selectbox(key="game_champion").select("亚索").run()
    for i, label in enumerate(["关键暴击", "命运之武器", "鼓声暴起 低音轰鸣"]):
        page.selectbox(key=f"slot_{i}").select(label).run()
    page.button(key="analyze").click().run()
    for mode in ["快速决策", "深度分析"]:
        page.segmented_control(key="decision_mode").set_value(mode).run()
        assert not page.exception
        cards = "".join(el.proto.body for el in page.get("html"))
        assert "未评分" not in cards
        assert all(f"第 {i} 名" in cards for i in (1, 2, 3))
        assert any("151,121" in note.value for note in page.caption)
    page.button(key="choose_0").click().run()
    assert page.session_state.match.context.owned_augments == ["鼓声暴起 低音轰鸣"]


def test_partial_ratings_in_both_modes(page):
    page.selectbox(key="game_champion").select("伊泽瑞尔").run()
    page.multiselect(key="game_owned_augments").select("亮出你的剑").run()
    for i, label in enumerate(["万用瞄准镜", "三重射击", "仆从大师"]):
        page.selectbox(key=f"slot_{i}").select(label).run()
    page.button(key="analyze").click().run()
    for mode in ["快速决策", "深度分析"]:
        page.segmented_control(key="decision_mode").set_value(mode).run()
        assert not page.exception
        cards = "".join(el.proto.body for el in page.get("html"))
        for label in ["英雄适配 80 分", "触发稳定性 55 分", "英雄适配 0 分"]:
            assert label in cards
        assert any("分项分数不能直接比较" in note.value for note in page.info)
        assert page.multiselect(key="game_owned_augments").value == ["亮出你的剑"]


def test_hero_alias_and_no_score_for_duplicate(page):
    # AppTest 只会提交选项中的值。模拟浏览器将输入的别名作为新选项提交。
    hero = page.selectbox(key="game_champion")
    assert hero.proto.accept_new_options
    hero.options.append("火男")
    hero.select("火男").run()
    assert page.session_state.match.context.champion == "布兰德"
    assert page.selectbox(key="game_champion").value == "布兰德"
    for i, label in enumerate(["珠光护手", "珠光护手", "尤里卡"]):
        page.selectbox(key=f"slot_{i}").select(label).run()
    page.button(key="analyze").click().run()
    assert not page.exception and not page.session_state.match.analysis
    assert "不能重复" in page.warning[0].value


def test_chat_followup_and_reset_all_widgets(page):
    page.chat_input[0].set_value("三选一：炼狱导管、珠光护手、魔法飞弹").run()
    page.chat_input[0].set_value("火男").run()
    assert page.selectbox(key="game_champion").value == "布兰德"
    assert len(page.chat_message) == 4
    page.button(key="choose_0").click().run()
    page.selectbox(key="game_playstyle").select("持续输出").run()
    page.multiselect(key="game_items").select("中娅沙漏").run()
    page.multiselect(key="game_ally_team").select("盖伦").run()
    page.multiselect(key="game_enemy_team").select("亚索").run()
    page.text_input(key="library_name").input("电涌力场").run()
    page.button(key="new_match").click().run()
    assert not page.exception and not page.chat_message
    assert page.selectbox(key="game_champion").value is None
    assert page.selectbox(key="game_playstyle").value is None
    assert page.selectbox(key="game_scope").value == ("CN", "26.24")
    assert page.text_input(key="library_name").value == ""
    assert all(not m.value for m in page.multiselect)
    assert not page.session_state.match.decisions


def test_sidebar_round_trip_and_confirm_by_card(page):
    page.chat_input[0].set_value(
        "我玩火男，当前装备：金身，己方：亚索、拉克丝，敌方：盖伦，偏好：持续输出，"
        "第2轮三选一：炼狱导管、法爆、尤里卡，怎么选？"
    ).run()
    assert not page.exception
    assert page.selectbox(key="game_champion").value == "布兰德"
    assert page.selectbox(key="game_stage").value == "第二轮"
    assert page.selectbox(key="game_playstyle").value == "持续输出"
    assert page.multiselect(key="game_items").value == ["中娅沙漏"]
    assert page.multiselect(key="game_ally_team").value == ["亚索", "拉克丝"]
    assert page.multiselect(key="game_enemy_team").value == ["盖伦"]
    page.button(key="follow_0").click().run()
    assert "尤里卡" in page.session_state.match.history[-1].answer
    page.chat_input[0].set_value("我选第二个").run()
    assert page.session_state.match.pending == "尤里卡"
    page.multiselect(key="game_items").unselect("中娅沙漏").run()
    assert not page.session_state.match.pending and not page.session_state.match.analysis
    page.chat_input[0].set_value("查看本局信息").run()
    assert "当前装备　未填写" in page.session_state.match.history[-1].answer
    page.chat_input[0].set_value("怎么选").run()
    page.chat_input[0].set_value("我选第二个").run()
    assert page.session_state.match.pending == "珠光护手"
    page.button(key="chat_confirm").click().run()
    assert page.selectbox(key="game_stage").value == "第三轮"
    assert page.multiselect(key="game_owned_augments").value == ["珠光护手"]
    page.chat_input[0].set_value("新建对局").run()
    assert not page.exception and not page.chat_message
    assert not page.session_state.match.topic and all(not m.value for m in page.multiselect)


def test_import_owned_requires_explicit_confirmation(page):
    page.chat_input[0].set_value("已有强化：法爆、灵巧").run()
    assert not page.multiselect(key="game_owned_augments").value
    page.button(key="chat_cancel").click().run()
    assert not page.session_state.match.pending_owned
    page.chat_input[0].set_value("已有强化：法爆、灵巧").run()
    page.button(key="chat_import_owned").click().run()
    assert not page.exception
    assert page.multiselect(key="game_owned_augments").value == ["珠光护手", "灵巧"]
    assert page.selectbox(key="game_stage").value == "第一轮"
