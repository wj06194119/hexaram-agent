"""固定合成页面。客户端只走 MockTransport，不依赖真实公告或个人配置。"""

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from src import config
from src.agent import Agent
from src.knowledge import load_knowledge
from src.memory import MatchSession
from src.router import MatchContext
from src.tools import create_registry, ToolError
from src.tools.extensions import Extensions, WebQuery
from src.tools.official import CN_INDEX, RIOT, RIOT_INDEX

URL = "https://lol.qq.com/gicp/news/410/12345678.html"
CN = {"server": "CN", "patch": "99.8", "query": "测试甲"}
ARTICLE = """<meta charset="gbk"><h1>99.8版本更新公告</h1><span class="art-time" data="2026-01-02"></span>
<p>正文提到海克斯大乱斗，测试甲在其他模式</p>
<h3><strong>海克斯大乱斗</strong></h3><p>合成公告</p>
<h4>测试条目</h4><p><strong>测试甲<br></strong>合成内容</p>
<script>不可展示</script><h3>其他模式</h3><p>测试甲无关文字</p>"""
DIRECT = config.Settings(enable_search=True, search_provider="official",
                         llm_api_key="mock-secret", search_api_key="unused-key")


def catalog(url=URL):
    return httpx.Response(200, json={"data": {"result": [
        {"sTitle": "99.8版本更新公告", "sRedirectURL": url},
        {"sTitle": "100.0云顶之弈版本更新公告", "sRedirectURL": URL},
        {"sTitle": "99.9版本更新公告", "sRedirectURL": URL.replace("qq.com", "qq.com.invalid")},
    ]}})


def test_direct_uses_no_secrets_or_user_text_and_only_reads_bounded_section():
    calls = []

    def handler(req):
        assert req.method == "GET" and "authorization" not in req.headers
        assert str(req.url) in (CN_INDEX, URL) and not req.content
        assert max(req.extensions["timeout"].values()) <= 10
        calls.append(str(req.url))
        return catalog() if len(calls) == 1 else httpx.Response(200, content=ARTICLE.encode("gbk"))

    service = Extensions(DIRECT, mock_transport=httpx.MockTransport(handler))
    hit, = service.search(WebQuery(**CN))
    assert calls == [CN_INDEX, URL] and hit.official and hit.version == "99.8" and hit.checked
    assert hit.published == "2026-01-02" and hit.url == URL
    assert "合成内容" in hit.snippet and "其他模式" not in hit.snippet
    assert "不可展示" not in hit.snippet and "无关文字" not in hit.snippet


@pytest.mark.parametrize("suffix", ["", "/"])
def test_latest_riot_version_uses_numeric_order_and_verified_title(suffix):
    def handler(req):
        if str(req.url) == RIOT_INDEX:
            return httpx.Response(200, text="".join(
                f'<a href="/en-us/news/game-updates/league-of-legends-patch-99-{i}-notes{suffix}">test</a>'
                for i in [9, 10, 8]))
        assert str(req.url) == RIOT + "/en-us/news/game-updates/league-of-legends-patch-99-10-notes/"
        return httpx.Response(200, text='<h1>League of Legends Patch 99.10 Notes</h1>'
                              '<time dateTime="2026-01-03T12:00:00Z"></time><h2>ARAM: Mayhem</h2>'
                              '<h4>Test Label</h4><li>synthetic entry</li><h2>Other</h2>unrelated')

    service = Extensions(DIRECT, mock_transport=httpx.MockTransport(handler))
    hit, = service.search(WebQuery(server="GLOBAL", patch="99.1", latest=True, query="Test Label"))
    assert hit.version == "99.10" and "synthetic entry" in hit.snippet and "unrelated" not in hit.snippet
    assert hit.published == "2026-01-03"


@pytest.mark.parametrize("query", ["手游", "召唤师峡谷", "全球公告", "韩服版本", "99.7版本公告"])
def test_wrong_scope_never_connects(query):
    def forbidden(req):
        pytest.fail("错误范围不能出站")

    service = Extensions(DIRECT, mock_transport=httpx.MockTransport(forbidden))
    with pytest.raises(ToolError):
        service.search(WebQuery(**(CN | {"query": query})))


@pytest.mark.parametrize("url", ["https://lol.qq.com.invalid/gicp/news/410/12345678.html",
                                 "https://test.invalid/path", URL + "?redirect=x", "http://127.0.0.1/"])
def test_directory_rejects_untrusted_links(url):
    def handler(req):
        assert str(req.url) == CN_INDEX
        return catalog(url)

    service = Extensions(DIRECT, mock_transport=httpx.MockTransport(handler))
    with pytest.raises(ToolError, match="目录"):
        service.search(WebQuery(**CN), archived_url=url)


@pytest.mark.parametrize("page,error", [
    (ARTICLE.replace("99.8", "99.7"), "标题"),
    (ARTICLE.replace("海克斯大乱斗", "普通模式"), "小节"),
    (ARTICLE.split("<h3>其他模式")[0], "小节"),
    (ARTICLE.replace("测试甲", "另一个测试名称"), "未命中"),
])
def test_no_fallback_to_cached_facts(page, error):
    service = Extensions(DIRECT, mock_transport=httpx.MockTransport(
        lambda req: httpx.Response(200, content=page.encode("gbk"))))
    with pytest.raises(ToolError, match=error):
        service.search(WebQuery(**CN), archived_url=URL)


@pytest.mark.parametrize("status,count", [(302, 1), (404, 1), (503, 2), (429, 1)])
def test_redirect_and_retry_bound(status, count):
    calls = []

    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(status, headers={"location": "https://test.invalid"})

    service = Extensions(DIRECT, mock_transport=httpx.MockTransport(handler))
    with pytest.raises(ToolError, match="HTTP"):
        service.search(WebQuery(**CN), archived_url=URL)
    assert calls == [URL] * count


def test_direct_search_requires_permission_and_enabled():
    for cfg in (DIRECT, config.Settings(search_provider="official")):
        tools = create_registry(load_knowledge(), extensions=Extensions(cfg))
        with pytest.raises(ToolError, match="未启用"):
            tools.call("search_web", CN)
    assert not config.Settings(enable_search=True).search_ready
    assert config.Settings(enable_search=True, search_provider="official").search_ready


def test_web_page_requires_click_and_hides_old_hits(monkeypatch):
    import src.extensions_view as view
    calls = []

    def handler(req):
        calls.append(str(req.url))
        if str(req.url) == CN_INDEX:
            return catalog()
        return httpx.Response(200, content=ARTICLE.encode("gbk"))

    monkeypatch.setattr(config, "load_settings", lambda: DIRECT)
    monkeypatch.setattr(view, "Extensions", lambda *a, **kw: Extensions(
        DIRECT, mock_transport=httpx.MockTransport(handler)))
    app = AppTest.from_file(str(config.ROOT / "app.py"), default_timeout=20).run()
    app.segmented_control(key="research_mode").set_value("联网搜索").run()
    app.checkbox(key="research_latest").check().run()
    app.text_input(key="research_web").input("测试甲").run()
    assert not calls and not app.exception
    app.button(key="research_send").click().run()
    assert not app.exception and calls == [CN_INDEX, URL]
    assert any("合成内容" in row.value for row in app.text)
    assert any("99.8" in row.value for row in app.caption)
    app.text_input(key="research_web").input("新词").run()
    assert len(calls) == 2 and not any("合成内容" in row.value for row in app.text)


@pytest.fixture
def chat_page(monkeypatch):
    calls = []

    def handler(req):
        calls.append(str(req.url))
        assert "authorization" not in req.headers
        if str(req.url) == CN_INDEX:
            return catalog()
        assert str(req.url) == URL
        return httpx.Response(200, content=ARTICLE.encode("gbk"))

    def service(settings, *, allow_real):
        assert allow_real is True
        return Extensions(settings, mock_transport=httpx.MockTransport(handler))

    monkeypatch.setattr(config, "load_settings", lambda: DIRECT)
    monkeypatch.setattr("src.match_view.Extensions", service)
    app = AppTest.from_file(str(config.ROOT / "app.py"), default_timeout=20).run()
    return app, calls


def test_chat_search_only_supplements_one_turn(chat_page, monkeypatch):
    app, calls = chat_page
    app.button(key="demo").click().run()
    app.button(key="analyze").click().run()
    match = app.session_state.match
    original = match.context.model_copy(deep=True)
    report = match.analysis
    app.chat_input(key="chat_box").set_value("海克斯大乱斗现在是什么版本？").run()
    assert not app.exception and not calls
    assert match.history[-1].web_query.latest and "本次未联网" in match.history[-1].answer
    monkeypatch.setattr(Agent, "run", lambda *a, **kw: pytest.fail("不应重新运行对话或模型"))
    app.button(key="chat_search_send").click().run()
    assert not app.exception and calls == [CN_INDEX, URL]
    assert len(match.history) == 1 and match.analysis is report and match.context == original
    turn = match.history[-1]
    assert "【核心结论】" in turn.answer and "合成内容" in turn.answer and "本次未联网" not in turn.answer
    assert "26.24" in turn.answer and "99.8" in turn.answer and "版本不同" in turn.answer
    assert "2026-01-02" in turn.answer and URL in turn.sources and not turn.web_query
    assert any("合成内容" in t.value for t in app.text)
    app.run()
    assert not any(b.key == "chat_search_send" for b in app.button)
    app.button(key="new_match").click().run()
    assert not match.history and calls == [CN_INDEX, URL]


def test_chat_skip_and_invalidation(chat_page):
    app, calls = chat_page
    def ask(text):
        app.chat_input(key="chat_box").set_value(text).run()
        assert not app.exception
        return any(b.key == "chat_search_send" for b in app.button)

    assert ask("当前版本信息")
    app.button(key="chat_search_skip").click().run()
    assert not any(b.key == "chat_search_send" for b in app.button)
    assert not ask("只用本地资料查最新版本")
    assert not ask("韩服最新公告")
    assert not ask("联网查询国服和全球最新公告")
    assert not ask("联网查询召唤师峡谷版本公告")
    assert ask("联网查询法爆")
    assert app.session_state.match.history[-1].web_query.query == "珠光护手"
    app.selectbox(key="game_champion").set_value("布兰德").run()
    assert not any(b.key == "chat_search_send" for b in app.button)
    assert ask("全球最新公告")
    assert not ask("查看本局信息")
    assert ask("最新版本公告")
    app.button(key="new_match").click().run()
    assert not app.session_state.match.history and not calls


def test_missing_hit_consumes_authorization_and_preserves_local_answer():
    calls = []
    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(503)

    agent = Agent(settings=DIRECT)
    match = MatchSession(MatchContext(server="CN", patch="26.24"))
    registry = create_registry(agent.kb, extensions=Extensions(DIRECT, mock_transport=httpx.MockTransport(handler)))
    match.ask("最新公告", agent)
    old = match.history[-1]
    match.ask("联网查询国服26.24版本公告", agent)
    turn = match.history[-1]
    match.resolve_search(old, registry)
    assert not calls
    match.resolve_search(turn, registry)
    match.resolve_search(turn, registry)
    assert calls == turn.sources * 2 and len(calls) == 2
    assert "未取得联网证据" in turn.answer and "电涌力场" in turn.answer
    assert "【资料来源】" not in turn.answer and not turn.web_query
