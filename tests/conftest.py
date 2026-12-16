"""所有业务样例均为合成记录，永不写入正式目录。"""

from pathlib import Path

import httpx
import pytest

from src.knowledge import load_knowledge


@pytest.fixture(autouse=True)
def block_real_model_requests(monkeypatch):
    """即使开发者已配置密钥，普通测试也不能使用真实 HTTP 传输。"""
    def deny(*args, **kwargs):
        pytest.fail("禁止在自动化测试中发送真实 HTTP 请求")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", deny)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", deny)


@pytest.fixture
def fixture_dir():
    return Path(__file__).parent / "fixtures" / "knowledge"


@pytest.fixture
def knowledge(fixture_dir):
    return load_knowledge(fixture_dir, allow_synthetic=True)


@pytest.fixture
def empty_dir(tmp_path):
    for name in ("augments", "champions", "items", "sources", "aliases", "synergies"):
        (tmp_path / f"{name}.json").write_text("[]", encoding="utf-8")
    return tmp_path
