"""使用真正的 SDK 构造请求，所有响应由内存中的 MockTransport 提供。"""

import json
import time
import traceback

import httpx
import pytest
from pydantic import BaseModel

from src import config
from src.llm import (
    LLMClient,
    LLMConfigError,
    LLMOutputError,
    LLMRequestError,
    LLMTimeoutError,
)


class Answer(BaseModel):
    answer: str
    confidence: int


@pytest.fixture(autouse=True)
def offline_environment(monkeypatch):
    for name in config.Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setattr(config, "dotenv_values", lambda *args, **kwargs: {})
    monkeypatch.setenv("LLM_API_KEY", "mock-only-marker")
    monkeypatch.setenv("LLM_BASE_URL", "https://mock.invalid/api/v1")
    monkeypatch.setenv("LLM_MODEL", "test-model")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "3.5")
    monkeypatch.setenv("LLM_MAX_RETRIES", "2")
    # 跳过真实等待，重试逻辑仍由 SDK 执行。
    monkeypatch.setattr(time, "sleep", lambda seconds: None)


def success(text="OK", *, finish="stop", refusal=None):
    return httpx.Response(200, json={
        "id": "mock-response",
        "object": "chat.completion",
        "created": 1,
        "model": "test-model",
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": text, "refusal": refusal},
            "finish_reason": finish,
        }],
    })


def mock_client(handler):
    return LLMClient(mock_transport=httpx.MockTransport(handler))


def test_environment_and_system_prompt():
    requests = []

    def respond(request):
        requests.append(request)
        return success("  测试回复  ")

    assert mock_client(respond).complete("测试输入") == "测试回复"
    request, = requests
    assert request.method == "POST"
    assert str(request.url) == "https://mock.invalid/api/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer mock-only-marker"
    assert set(request.extensions["timeout"].values()) == {3.5}
    data = json.loads(request.content)
    path = config.ROOT / "prompts" / "system_prompt.md"
    assert data["model"] == "test-model"
    assert data["messages"] == [
        {"role": "system", "content": path.read_text(encoding="utf-8").strip()},
        {"role": "user", "content": "测试输入"},
    ]
    assert "response_format" not in data
    assert b"mock-only-marker" not in request.content


def test_no_network_by_default():
    with pytest.raises(LLMConfigError, match="尚未确认"):
        LLMClient()
    with pytest.raises(LLMConfigError, match="MockTransport"):
        LLMClient(mock_transport=object())


@pytest.mark.parametrize("name", ["LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"])
def test_missing_config_does_not_call_sdk(name, monkeypatch):
    monkeypatch.delenv(name)
    monkeypatch.setenv("OPENAI_API_KEY", "unrelated-marker")
    with pytest.raises(LLMConfigError, match=name):
        mock_client(lambda request: pytest.fail("配置缺失时不应调用模型"))


@pytest.mark.parametrize("url", [
    "invalid", "file:///test", "https://secret@mock.invalid/",
    "https://mock.invalid/?key=secret", "https://mock.invalid/v1/chat/completions/",
])
def test_unsafe_or_invalid_endpoint(url, monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", url)
    with pytest.raises(LLMConfigError, match="LLM_BASE_URL") as exc:
        mock_client(lambda request: pytest.fail("地址错误时不应发送请求"))
    assert "secret" not in str(exc.value)


@pytest.mark.parametrize("content", [None, "  "])
def test_missing_or_empty_system_prompt(content, tmp_path, monkeypatch):
    path = tmp_path / "system_prompt.md"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    monkeypatch.setattr(config, "SYSTEM_PROMPT", path)
    with pytest.raises(LLMConfigError, match="系统提示词"):
        mock_client(lambda request: pytest.fail("提示词错误时不应调用模型"))


def test_blank_input():
    with pytest.raises(ValueError, match="不能为空"):
        mock_client(lambda request: pytest.fail("空输入不能发送")).complete("   ")


def test_mock_connection():
    assert mock_client(lambda request: success()).check_connection()
    assert not mock_client(lambda request: success("unexpected")).check_connection()


def test_deepseek_probe_only_once(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", config.DEEPSEEK_URL)
    monkeypatch.setenv("LLM_MODEL", config.DEEPSEEK_FLASH)
    calls = []

    def respond(request):
        calls.append(json.loads(request.content))
        return httpx.Response(503)

    with pytest.raises(LLMRequestError):
        mock_client(respond).check_connection()
    body, = calls
    assert body["messages"] == [{"role": "user", "content": config.load_prompt(config.CONNECTION_PROMPT)}]
    assert body["model"] == "deepseek-flash" and body["max_tokens"] == 16
    assert body["thinking"] == {"type": "disabled"}


def test_structured_response():
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        return success('{"answer":"合成结果","confidence":1}')

    result = mock_client(respond).complete_structured("结构测试", Answer)
    assert result == Answer(answer="合成结果", confidence=1)
    data, = requests
    assert data["response_format"] == {"type": "json_object"}
    system = data["messages"][0]["content"]
    assert system.startswith(config.load_system_prompt())
    assert json.dumps(Answer.model_json_schema(), ensure_ascii=False) in system


@pytest.mark.parametrize("content", [
    "not-json", "[]", '{"answer":"x"}', '{"answer":"x","confidence":"1"}',
    '{"answer":"x","confidence":1,"unknown":0}',
    '{"answer":"x","confidence":0,"confidence":1}',
    '{"answer":"x","confidence":NaN}',
    '```json\n{"answer":"x","confidence":1}\n```',
])
def test_invalid_structured_output_is_not_retried(content):
    attempts = []

    def respond(request):
        attempts.append(request)
        return success(content)

    with pytest.raises(LLMOutputError, match="JSON"):
        mock_client(respond).complete_structured("结构测试", Answer)
    assert len(attempts) == 1


@pytest.mark.parametrize("response", [
    success(" "), success(None), success("partial", finish="length"),
    success("rejected", refusal="拒绝"), httpx.Response(200, json={"choices": []}),
    httpx.Response(200, json={"choices": [{}]}),
    httpx.Response(200, text="unexpected HTML"),
    httpx.Response(200, headers={"content-type": "application/json"}, content=b"{"),
])
def test_bad_envelope_or_incomplete_reply(response):
    with pytest.raises(LLMOutputError):
        mock_client(lambda request: response).complete("测试")


@pytest.mark.parametrize("error, expected", [
    (httpx.ReadTimeout, LLMTimeoutError),
    (httpx.ConnectTimeout, LLMTimeoutError),
    (httpx.ConnectError, LLMRequestError),
])
@pytest.mark.parametrize("retries", [0, 2])
def test_network_failure_stops_at_limit(error, expected, retries, monkeypatch):
    monkeypatch.setenv("LLM_MAX_RETRIES", str(retries))
    attempts = []

    def respond(request):
        attempts.append(request)
        raise error("mock-only-marker", request=request)

    with pytest.raises(expected) as exc:
        mock_client(respond).complete("测试")
    assert len(attempts) == retries + 1
    assert "mock-only-marker" not in "".join(traceback.format_exception(exc.value))


@pytest.mark.parametrize("code, count", [(400, 1), (401, 1), (403, 1), (429, 3), (503, 3)])
def test_http_status_and_redaction(code, count, caplog):
    attempts = []

    def respond(request):
        attempts.append(request)
        return httpx.Response(code, json={"error": {"message": "mock-only-marker"}})

    with pytest.raises(LLMRequestError) as exc:
        mock_client(respond).complete("测试")
    assert exc.value.status_code == code
    assert len(attempts) == count
    assert "mock-only-marker" not in "".join(traceback.format_exception(exc.value))
    assert "mock-only-marker" not in caplog.text


def test_transient_failure_recovers():
    responses = iter([httpx.Response(429), httpx.Response(500), success("已恢复")])
    assert mock_client(lambda request: next(responses)).complete("测试") == "已恢复"


@pytest.mark.parametrize("code", [408, 504])
def test_http_timeout(code):
    with pytest.raises(LLMTimeoutError):
        mock_client(lambda request: httpx.Response(code)).complete("测试")


def test_missing_schema_placeholder(tmp_path, monkeypatch):
    template = tmp_path / "template.md"
    template.write_text("测试模板缺少占位符", encoding="utf-8")
    monkeypatch.setattr(config, "STRUCTURED_PROMPT", template)
    with pytest.raises(LLMConfigError, match="占位符"):
        client = mock_client(lambda request: pytest.fail("缺少模板时不能发出请求"))
        client.complete_structured("测试", Answer)


def test_redirect_is_not_followed():
    requests = []

    def redirect(request):
        requests.append(request)
        return httpx.Response(307, headers={"Location": "https://other.invalid/v1"})

    with pytest.raises(LLMRequestError):
        mock_client(redirect).complete("测试")
    assert len(requests) == 1
