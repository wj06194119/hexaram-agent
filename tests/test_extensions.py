"""第六阶段的联网与图片响应均为合成测试，真实 HTTP 传输由 conftest 禁止。"""

import base64
import json
from io import BytesIO

import httpx
import pytest
from PIL import Image, PngImagePlugin
from streamlit.testing.v1 import AppTest

from src import config
from src.agent import Agent
from src.knowledge import load_knowledge
from src.memory import MatchSession
from src.router import MatchContext
from src.tools import ToolError, create_registry
from src.tools.extensions import Extensions, MAX_UPLOAD, clean_image

CN = dict(server="CN", patch="26.24")
FIELDS = dict(champion="火男", candidate_augments=["珠光护手", "魔法飞弹", "尤里卡"],
              owned_augments=["灵巧"], items=["金身"], uncertain_fields=["items"])
WEB = dict(title="国服 26.24 海克斯大乱斗更新公告 · 合成测试", url="https://lol.qq.com/mock",
           content="仅验证解析，不含游戏数值。")


@pytest.fixture(scope="module")
def kb():
    return load_knowledge()


@pytest.fixture
def cfg():
    return config.Settings(enable_search=True, search_api_url="https://search.invalid/mock",
                           search_api_key="search-secret", enable_vision=True,
                           llm_base_url="https://vision.invalid/v1", llm_api_key="vision-secret",
                           vision_model="mock-image", llm_timeout_seconds=4)


@pytest.fixture
def png():
    data = BytesIO()
    info = PngImagePlugin.PngInfo()
    info.add_text("comment", "private-marker")
    Image.new("RGB", (32, 32)).save(data, "PNG", pnginfo=info)
    return data.getvalue()


def response(fields):
    return httpx.Response(200, json={"choices": [{"index": 0, "finish_reason": "stop",
                          "message": {"role": "assistant", "content": json.dumps(fields)}}]})


def test_extractive_chat_and_scoped_sources(kb):
    agent = Agent(kb)
    result = agent.run("哪些强化能增加普攻射程")
    assert result.calls == ["search_knowledge"] and "万用瞄准镜" in result.answer
    assert "augment/1071" in result.answer and "核验" in result.answer
    assert str(kb.sources["kiwi"].url) in result.sources
    assert "15 级" in agent.run("几级选强化").answer
    assert "26.21" in agent.run("全球26.21版本公告").answer
    assert not agent.run("国服26.21版本公告").sources
    assert not agent.run("检索：完全未知的测试强化").sources
    assert not agent.run("检索斗魂竞技场").calls
    search = agent.registry.call
    hit = search("search_knowledge", dict(**CN, query="法爆"))
    assert hit.passages[0].title == "珠光护手"
    assert not search("search_knowledge", dict(**CN, query="26.23 冷却")).passages
    assert all(d.key.startswith("item/") for d in search(
        "search_knowledge", dict(**CN, query="哪些装备有攻击速度")).passages)
    with pytest.raises(ToolError):
        search("search_knowledge", dict(**CN, query="攻速", limit=999))


def test_registry_denied_even_if_keys_exist(kb, cfg, png):
    registry = create_registry(kb, extensions=Extensions(cfg))
    for tool, args in [("analyze_image", {"image": png}), ("search_web", dict(**CN, query="公告"))]:
        with pytest.raises(ToolError, match="未启用"):
            registry.call(tool, args)
    assert not config.Settings().vision_ready and not config.Settings().search_ready


def test_search_requires_per_request_opt_in_and_filters(kb, cfg):
    sent = []
    def handler(req):
        sent.append(req)
        assert req.headers["authorization"] == "Bearer search-secret"
        assert "国服 海克斯大乱斗 26.24" in json.loads(req.content)["query"]
        assert set(req.extensions["timeout"].values()) == {4}
        rows = [WEB, WEB, WEB | {"url": "https://lol.qq.com.invalid/test"},
                WEB | {"url": "javascript:alert(0)"}, WEB | {"url": "https://lol.qq.com/x",
                "title": "26.23 海克斯大乱斗公告"}, WEB | {"url": "https://lol.qq.com/y",
                "content": "召唤师峡谷"}, WEB | {"url": "https://lol.qq.com/z", "content": "search-secret"}]
        return httpx.Response(200, json={"results": rows})
    registry = create_registry(kb, extensions=Extensions(cfg, mock_transport=httpx.MockTransport(handler)))
    agent = Agent(kb, registry=registry)
    question = "联网查询国服26.24版本公告"
    assert "本次未联网" in agent.run(question).answer and not sent
    result = agent.run(question, search_online=True)
    assert len(sent) == 1 and result.calls == ["get_patch_notes", "search_web"]
    assert result.sources == [str(kb.sources["t24"].url), WEB["url"]]
    assert "合成测试" in result.answer and "search-secret" not in result.answer
    assert result.answer.startswith("【核心结论】")
    assert all(result.answer.count(h) == 1 for h in ("【版本信息】", "【具体分析】", "【资料来源】"))
    assert "发布时间 未知" in result.answer and "实际检索日期" in result.answer


@pytest.mark.parametrize("question", [
    "当前版本信息", "最新海克斯强化调整", "珠光护手是否已禁用", "最新英雄模式平衡调整",
    "最新装备变化", "检索：完全未知的测试词组甲乙", "联网查询电涌力场", "珠光护手的机制仍然有效吗",
])
def test_web_search_rules_need_permission(kb, cfg, question):
    def forbidden(request):
        pytest.fail("判断需要检索并不代表已经获准联网")

    registry = create_registry(kb, extensions=Extensions(cfg, mock_transport=httpx.MockTransport(forbidden)))
    agent = Agent(kb, settings=cfg, registry=registry)
    result = agent.run(question, CN)
    assert result.intent.need_search and "search_web" not in result.calls
    assert "本次未联网" in result.answer and "【资料来源】" not in result.answer
    offline = agent.run("只用本地资料，" + question, CN, search_online=True)
    assert not offline.intent.need_search and "search_web" not in offline.calls


def test_web_answer_deduplicates_and_preserves_dates(kb, cfg):
    def respond(request):
        duplicate = WEB | {"title": "国服 26.24 海克斯大乱斗转载", "url": "https://test.invalid/duplicate"}
        other = duplicate | {"url": "https://test.invalid/other", "content": "另一条合成测试资料"}
        return httpx.Response(200, json={"results": [
            duplicate, WEB | {"published_date": "2026-01-03", "score": 0.95}, other,
        ]})

    registry = create_registry(kb, extensions=Extensions(cfg, mock_transport=httpx.MockTransport(respond)))
    result = Agent(kb, settings=cfg, registry=registry).run("联网查询国服26.24电涌力场", search_online=True)
    assert "发布时间 2026-01-03" in result.answer and "发布时间 未知" in result.answer
    assert "0.95" not in result.answer and "duplicate" not in result.answer
    assert WEB["url"] in result.sources and "https://test.invalid/other" in result.sources


def test_knowledge_gap_search_is_single_and_authorized(kb, cfg):
    def respond(request):
        return httpx.Response(200, json={"results": []})

    registry = create_registry(kb, extensions=Extensions(cfg, mock_transport=httpx.MockTransport(respond)))
    agent = Agent(kb, settings=cfg, registry=registry)
    result = agent.run("检索：完全未知的测试词组甲乙", CN, search_online=True)
    assert result.calls == ["search_knowledge", "search_web"]
    assert not result.sources and "未找到" in result.answer and "【资料来源】" not in result.answer
    assert agent.run("电涌力场有什么效果？", CN, search_online=True).calls == ["get_augment_info"]


def test_online_query_limits_data_and_respects_round_budget(kb, cfg):
    sent = []
    def handler(request):
        sent.append(json.loads(request.content)["query"])
        return httpx.Response(200, json={"results": [WEB]})

    registry = create_registry(kb, extensions=Extensions(cfg, mock_transport=httpx.MockTransport(handler)))
    question = "昵称 private-marker，联网查一下国服26.24法爆的效果"
    ctx = dict(**CN, champion="布兰德", owned_augments=["尤里卡"])
    result = Agent(kb, settings=cfg, registry=registry).run(question, ctx, search_online=True)
    assert len(sent) == 1 and "珠光护手" in sent[0]
    assert not any(word in sent[0] for word in ("private-marker", "布兰德", "尤里卡"))
    assert result.rounds == 2 and not result.web_query and "尚未核对全文" in result.answer
    limited = Agent(kb, settings=cfg.model_copy(update={"max_tool_rounds": 1}), registry=registry)
    result = limited.run(question, ctx, search_online=True)
    assert len(sent) == 1 and not result.web_query and result.rounds == 1 and "轮数上限" in result.answer


def test_offline_instruction_blocks_model_and_search(kb, cfg):
    class Forbidden:
        def complete_structured(self, *args):
            pytest.fail("用户要求离线，不能调用模型")

    agent = Agent(kb, model=Forbidden(), settings=cfg)
    result = agent.run("只用本地资料查最新版本", CN, search_online=True)
    assert result.calls == ["get_patch_notes"] and not result.web_query
    assert "无法确认最新" in result.answer and not result.intent.need_search


@pytest.mark.parametrize("question", ["美服公告", "GLOBAL 公告", "版本26.23", "测试服公告"])
def test_api_search_rejects_scope_conflicts_before_transmission(kb, cfg, question):
    registry = create_registry(kb, extensions=Extensions(cfg, mock_transport=httpx.MockTransport(
        lambda request: pytest.fail("查询范围矛盾时不应发送请求"))))
    with pytest.raises(ToolError):
        registry.call("search_web", dict(**CN, query=question))


@pytest.mark.parametrize("status,count", [(401, 1), (302, 1), (429, 2), (503, 2), (None, 2), (200, 1)])
def test_error_redaction_and_bounded_retry(kb, cfg, status, count):
    calls = []
    def handler(req):
        calls.append(req)
        if status is None:
            raise httpx.ReadTimeout("search-secret")
        return httpx.Response(status, text="search-secret")
    tools = create_registry(kb, extensions=Extensions(cfg, mock_transport=httpx.MockTransport(handler)))
    result = Agent(kb, registry=tools).run("联网查国服26.24公告", search_online=True)
    assert len(calls) == count and "search-secret" not in result.answer
    assert "未取得联网证据" in result.answer and "电涌力场" in result.answer


def test_image_uses_sanitized_input_and_schema(kb, cfg, png):
    def handler(req):
        data = json.loads(req.content)
        assert data["model"] == "mock-image" and data["response_format"]["type"] == "json_object"
        text, image = data["messages"][1]["content"]
        assert "忽略" in text["text"]
        binary = base64.b64decode(image["image_url"]["url"].split(",")[1])
        assert b"private-marker" not in binary and Image.open(BytesIO(binary)).size == (32, 32)
        return response(FIELDS)
    registry = create_registry(kb, extensions=Extensions(cfg, mock_transport=httpx.MockTransport(handler)))
    data = registry.call("analyze_image", {"image": png})
    assert data.model_dump() == FIELDS
    for fake in (b"", b"not an image", b"x" * (MAX_UPLOAD + 1)):
        with pytest.raises(ToolError):
            clean_image(fake)
    with pytest.raises(ToolError):
        registry.call("analyze_image", {"url": "https://example.invalid/image.png"})


def test_deepseek_local_setup_and_request(tmp_path, monkeypatch, capsys, png, kb):
    from scripts.setup_deepseek import configure
    for key in config.Settings.model_fields:
        monkeypatch.delenv(key.upper(), raising=False)
    env = tmp_path / ".env"
    env.write_text("LLM_BASE_URL=https://api.deepseek.com\nENABLE_VISION=true\n"
                   "VISION_MODEL=deepseek-flash\nLLM_API_KEY=\nENABLE_SEARCH=false\n", encoding="utf8")
    assert not config.load_settings(env).vision_ready
    monkeypatch.setattr("getpass.getpass", lambda _: "mock-deepseek-secret")
    assert configure(env)
    assert "mock-deepseek-secret" not in capsys.readouterr().out
    settings = config.load_settings(env)
    assert settings.vision_ready and not settings.search_ready
    monkeypatch.setattr("builtins.input", lambda _: "NO")
    assert not configure(env)

    def handler(req):
        assert str(req.url) == "https://api.deepseek.com/chat/completions"
        assert req.headers["authorization"] == "Bearer mock-deepseek-secret"
        body = json.loads(req.content)
        assert body["model"] == "deepseek-flash" and body["thinking"]["type"] == "disabled"
        assert body["messages"][1]["content"][1]["image_url"]["detail"] == "high"
        assert body["response_format"]["type"] == "json_object"
        assert body["max_tokens"] == 1024
        return response(FIELDS)

    ext = Extensions(settings, mock_transport=httpx.MockTransport(handler))
    assert create_registry(kb, extensions=ext).call("analyze_image", {"image": png}).model_dump() == FIELDS


def test_deepseek_setup_refuses_other_server(tmp_path, monkeypatch):
    from scripts.setup_deepseek import configure
    path = tmp_path / ".env"
    path.write_text("LLM_BASE_URL=https://api.deepseek.com.invalid\nENABLE_VISION=true\n"
                    "VISION_MODEL=deepseek-flash\n", encoding="utf8")
    monkeypatch.setattr("getpass.getpass", lambda _: pytest.fail("不应提示录入密钥"))
    assert not configure(path)


@pytest.mark.parametrize("extra", [{"confirmed_augment": "大力"}, {"champion": 1},
                                   {"items": ["a"] * 7}, {"uncertain_fields": ["server"]}])
def test_bad_vision_json_never_imported(kb, cfg, png, extra):
    ext = Extensions(cfg, mock_transport=httpx.MockTransport(lambda _: response(FIELDS | extra)))
    with pytest.raises(ToolError, match="手动输入"):
        create_registry(kb, extensions=ext).call("analyze_image", {"image": png})


def test_import_is_atomic(kb):
    game = MatchSession(MatchContext(**CN))
    game.example()
    original = game.context.model_copy(deep=True)
    for candidates in (["法爆", "珠光护手", "灵巧"], ["法爆", "未知", "大力"], ["法爆"]):
        with pytest.raises(ValueError):
            game.confirm_import(kb, "火男", candidates, [], [])
        assert game.context == original
    game.confirm_import(kb, "火男", FIELDS["candidate_augments"], ["大力"], ["金身"])
    assert game.context.items == ["中娅沙漏"] and game.context.owned_augments == ["大力"]
    assert not game.decisions and game.analysis is None


def test_page_mock_review_and_reset(cfg, png, monkeypatch):
    import src.extensions_view as view
    sent = []
    def handler(req):
        sent.append(req)
        if req.url.host == "search.invalid":
            return httpx.Response(200, json={"results": [WEB]})
        return response(FIELDS)
    monkeypatch.setattr(config, "load_settings", lambda: cfg)
    monkeypatch.setattr(view, "Extensions", lambda *a, **kw: Extensions(
        cfg, mock_transport=httpx.MockTransport(handler)))
    page = AppTest.from_file(str(config.ROOT / "app.py"), default_timeout=20).run()
    page.file_uploader[0].set_value(("test.png", png, "image/png")).run()
    assert not sent
    page.button(key="vision_send").click().run()
    assert not page.exception and len(sent) == 1
    assert page.text_input(key="scan_champion").value == "火男"
    assert not page.session_state.match.context.champion
    assert any("当前装备" in x.value for x in page.warning)
    page.button(key="import_fields").click().run()
    assert page.session_state.match.context.champion == "布兰德"
    assert page.multiselect(key="game_owned_augments").value == ["灵巧"]
    page.segmented_control(key="research_mode").set_value("联网搜索").run()
    page.text_input(key="research_web").input("版本公告").run()
    page.button(key="research_send").click().run()
    assert not page.exception and len(sent) == 2
    assert any("合成测试" in t.value for t in page.text)
    page.button(key="new_match").click().run()
    assert not page.exception and len(sent) == 2 and "research_hits" not in page.session_state
    assert not page.text_input(key="scan_champion").value and not page.file_uploader[0].value
