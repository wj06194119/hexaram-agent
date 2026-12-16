"""在本地执行 Streamlit 页面，不读取用户的 .env 或调用模型。"""

import json

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from src import config
from src import knowledge as knowledge_api
from src.llm import LLMClient


@pytest.fixture
def page(monkeypatch):
    for field in config.Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)
    monkeypatch.setattr(config, "dotenv_values", lambda *args, **kwargs: {})
    return AppTest.from_file(str(config.ROOT / "app.py"), default_timeout=15)


def test_offline_startup(page, monkeypatch, empty_dir):
    empty = knowledge_api.load_knowledge(empty_dir)
    monkeypatch.setattr(knowledge_api, "load_knowledge", lambda: empty)
    page.run()
    assert not page.exception and not page.error
    assert page.title[0].value == "海斗助手"
    assert "资料尚未导入" in page.info[0].value
    assert "离线预览" in page.caption[-1].value
    assert "LLM_API_KEY" in page.caption[-1].value
    assert not page.text_input


def test_configured_page_stays_offline(page, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "local-test-marker")
    monkeypatch.setenv("LLM_BASE_URL", "https://mock.invalid/v1")
    monkeypatch.setenv("LLM_MODEL", "local-test-model")
    page.run()
    assert not page.exception and not page.error
    assert any("尚未测试连接" in note.value for note in page.caption)
    assert "local-test-marker" not in str(page)
    assert not any(t.key == "use_deepseek" for t in page.toggle)


@pytest.fixture
def chat_requests(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "mock-chat-key")
    monkeypatch.setenv("LLM_BASE_URL", config.DEEPSEEK_URL)
    monkeypatch.setenv("LLM_MODEL", config.DEEPSEEK_FLASH)
    requests = []
    responses = []

    def handler(req):
        assert str(req.url) == "https://api.deepseek.com/chat/completions"
        assert req.headers["authorization"] == "Bearer mock-chat-key"
        body = json.loads(req.content)
        requests.append(body)
        result = responses.pop(0)
        if isinstance(result, int):
            return httpx.Response(result, text="private-response")
        return httpx.Response(200, json={
            "id": "mock", "object": "chat.completion", "created": 1, "model": "deepseek-flash",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {
                "role": "assistant", "content": json.dumps(result)}}],
        })

    def client(settings, *, allow_real):
        assert allow_real is True
        return LLMClient(settings, mock_transport=httpx.MockTransport(handler))

    monkeypatch.setattr("src.match_view.LLMClient", client)
    return requests, responses


def test_deepseek_chat_is_opt_in_and_separate_from_scoring(page, chat_requests):
    requests, responses = chat_requests
    page.run()
    assert not page.toggle(key="use_deepseek").value
    page.toggle(key="use_deepseek").set_value(True).run()
    page.button(key="demo").click().run()
    page.button(key="analyze").click().run()
    assert not page.exception and page.session_state.match.analysis.ratings and not requests
    responses.extend([{"intent": "augment_query", "intents": ["augment_query"]},
                      {"tools": ["get_augment_info"]}])
    page.button(key="ask_0").click().run()
    assert not page.exception and len(requests) == 2
    first, second = requests
    assert "电涌力场" in first["messages"][1]["content"]
    assert "布兰德" in first["messages"][1]["content"]
    assert "get_augment_info" in second["messages"][1]["content"]
    for body in requests:
        assert body["model"] == "deepseek-flash" and body["thinking"]["type"] == "disabled"
        assert body["response_format"] == {"type": "json_object"}
        assert "mock-chat-key" not in str(body) and "image_url" not in str(body)
    turn = page.session_state.match.history[-1]
    assert turn.sources and "召唤师技能" in turn.answer and "不可用" not in turn.answer
    page.toggle(key="use_deepseek").set_value(False).run()
    page.chat_input(key="chat_box").set_value("电涌力场有什么效果？").run()
    assert not page.exception and len(requests) == 2 and len(page.session_state.match.history) == 2


@pytest.mark.parametrize("failure", [401, {"intent": "bad"}])
def test_deepseek_failure_uses_local_evidence(page, chat_requests, failure):
    requests, responses = chat_requests
    responses.append(failure)
    page.run()
    page.toggle(key="use_deepseek").set_value(True).run()
    page.chat_input(key="chat_box").set_value("电涌力场有什么效果？").run()
    assert not page.exception and len(requests) == 1
    turn = page.session_state.match.history[-1]
    assert turn.sources and "意图模型不可用" in turn.answer and "召唤师技能" in turn.answer
    assert "private-response" not in str(page) and "mock-chat-key" not in str(page)


def test_ranking_bypasses_deepseek_even_when_enabled(page, chat_requests):
    requests, _ = chat_requests
    page.run()
    page.toggle(key="use_deepseek").set_value(True).run()
    page.chat_input(key="chat_box").set_value("帮我列出一份英雄胜率榜单").run()
    assert not requests and not page.exception
    turn = page.session_state.match.history[-1]
    assert "1. 亚索" in turn.answer and "更新公告" not in turn.answer and len(turn.sources) == 1


def test_reference_followups_keep_history_local(page, chat_requests):
    requests, _ = chat_requests
    page.run()
    page.toggle(key="use_deepseek").set_value(True).run()
    page.chat_input[0].set_value("我玩火男，当前装备：金身，敌方：盖伦，第一轮三选一：炼狱导管、珠光护手、尤里卡，怎么选？").run()
    page.chat_input[0].set_value("第二个为什么比第三个好？").run()
    page.button(key="follow_1").click().run()
    assert "尤里卡" in page.session_state.match.history[-1].answer
    page.chat_input[0].set_value("我选它").run()
    assert not requests and not page.exception
    assert page.session_state.match.pending == "尤里卡"
    assert not page.multiselect(key="game_owned_augments").value


def test_three_choices_no_requests_and_followup_one_request(page, chat_requests):
    requests, responses = chat_requests
    page.run()
    page.toggle(key="use_deepseek").set_value(True).run()
    page.chat_input(key="chat_box").set_value("我玩火男，第一轮三选一：炼狱导管、珠光护手、尤里卡，怎么选？").run()
    assert not page.exception and not requests
    report = page.session_state.match.analysis
    assert [r.result.score for r in report.ratings] == [86.15, 74.5, 74.16]
    assert report.sources and report.rounds == 3 and len(report.calls) == 8
    page.chat_input(key="chat_box").set_value("怎么选").run()
    assert not page.exception and not requests
    responses.append({"intent": "augment_recommendation", "intents": ["augment_recommendation"]})
    page.chat_input(key="chat_box").set_value("这几个给我挑个适合的").run()
    assert not page.exception and len(requests) == 1 and not responses
    assert page.session_state.match.analysis.ratings == report.ratings
    assert page.session_state.match.analysis.sources == report.sources
    assert not page.session_state.match.context.owned_augments


def test_session_reuses_validated_snapshot_until_file_changes(page, monkeypatch, tmp_path):
    original = knowledge_api.load_knowledge
    calls = []

    def load():
        calls.append(True)
        return original()

    monkeypatch.setattr(knowledge_api, "load_knowledge", load)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    page.run()
    page.button(key="demo").click().run()
    page.button(key="analyze").click().run()
    assert not page.exception and len(calls) == 1
    (tmp_path / "mode_rules.md").write_text("更新测试", encoding="utf8")
    page.run()
    assert not page.exception and len(calls) == 2


def test_failed_tool_choice_stays_local_for_remaining_rounds(page, chat_requests):
    requests, responses = chat_requests
    responses.extend([{"intent": "augment_recommendation", "intents": ["augment_recommendation", "patch_query"]}, 401])
    page.run()
    page.toggle(key="use_deepseek").set_value(True).run()
    page.button(key="demo").click().run()
    page.chat_input(key="chat_box").set_value("查更新公告，再说怎么选").run()
    assert not page.exception and len(requests) == 2
    report = page.session_state.match.analysis
    assert report.rounds == 3 and len(report.ratings) == 3
    assert "工具选择模型不可用" in report.answer


def test_local_search_with_fixture(page, monkeypatch, knowledge):
    monkeypatch.setattr(knowledge_api, "load_knowledge", lambda: knowledge)
    page.run()
    assert not page.exception
    page.selectbox(key="game_scope").select(("TEST-A", "test-1.10")).run()
    page.text_input(key="library_name").input("外部甲").run()
    assert not page.exception
    assert "测试方块甲" in page.text[0].value
    assert any("合成测试来源" in item.value for item in page.text)
    assert page.json
    page.text_input[0].input("共享别名").run()
    assert page.warning and not page.json
    assert len([t for t in page.text if "测试方块" in t.value]) == 2
    page.selectbox(key="library_kind").select("装备")
    page.text_input(key="library_name").input("外部丁").run()
    assert "测试物件丁" in page.text[0].value
    page.text_input[0].input("完全未知").run()
    assert any("无匹配" in note.value for note in page.info)
    assert not page.json and not page.exception


def test_bad_knowledge_shows_error(page, monkeypatch):
    def fail():
        raise knowledge_api.KnowledgeError("items.json 格式错误")

    monkeypatch.setattr(knowledge_api, "load_knowledge", fail)
    page.run()
    assert not page.exception and not page.text_input
    assert "items.json" in page.error[0].value


def test_invalid_setting_shows_field_only(page, monkeypatch):
    monkeypatch.setenv("MAX_TOOL_ROUNDS", "invalid-value")
    page.run()
    assert not page.exception
    assert "MAX_TOOL_ROUNDS" in page.error[0].value
    assert "invalid-value" not in page.error[0].value


def test_missing_prompt(page, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SYSTEM_PROMPT", tmp_path / "missing.md")
    page.run()
    assert not page.exception
    assert "系统提示词" in page.error[0].value


def test_empty_prompt(page, monkeypatch, tmp_path):
    prompt = tmp_path / "empty.md"
    prompt.write_text("  \n", encoding="utf-8")
    monkeypatch.setattr(config, "SYSTEM_PROMPT", prompt)
    page.run()
    assert not page.exception and not page.success
    assert "提示词为空" in page.error[0].value


def test_data_files_are_json_arrays():
    for name in ("augments", "champions", "items", "aliases", "synergies", "sources",
                 "builds", "champion_balance", "patch_notes"):
        path = config.DATA_DIR / f"{name}.json"
        assert isinstance(json.loads(path.read_text(encoding="utf-8")), list)


def test_real_snapshot_offline_page(page):
    page.run()
    assert not page.exception and not page.error
    assert page.selectbox(key="game_scope").value == ("CN", "26.24")
    page.text_input[0].input("电涌力场").run()
    assert not page.exception
    assert any("召唤师技能" in element.value for element in page.text)
    page.selectbox(key="library_kind").select("英雄")
    page.text_input[0].input("火男").run()
    assert not page.exception and page.json
    assert any("布兰德" in element.value for element in page.text)
    assert any("26.23" in element.value for element in page.text)
    assert any("承伤" in element.value for element in page.text)
    page.selectbox(key="library_kind").select("装备")
    page.text_input[0].input("卡莉丝塔的黑色长矛").run()
    assert not page.exception and page.warning and not page.json
    page.selectbox(key="library_match").select(1).run()
    assert not page.exception and page.json
