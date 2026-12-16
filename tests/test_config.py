"""只使用临时配置或公开模板，不依赖开发者本机密钥。"""

import pytest
from dotenv import dotenv_values
from pydantic import ValidationError

from src.config import ROOT, Settings, load_settings


@pytest.fixture(autouse=True)
def clear_settings(monkeypatch):
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)


def test_no_env_file(tmp_path):
    settings = load_settings(tmp_path / ".env")
    assert settings.max_tool_rounds == 5
    assert not settings.llm_api_key.get_secret_value()
    assert not settings.search_api_key.get_secret_value()


def test_blank_limits_keep_defaults(tmp_path):
    path = tmp_path / ".env"
    path.write_text("MAX_TOOL_ROUNDS=  \nLLM_TIMEOUT_SECONDS=\n", encoding="utf-8")
    assert load_settings(path) == Settings()


def test_template_matches_defaults():
    template = ROOT / ".env.example"
    values = dotenv_values(template)
    assert set(values) == {name.upper() for name in Settings.model_fields}
    assert values["LLM_API_KEY"] == values["SEARCH_API_KEY"] == ""
    assert load_settings(template) == Settings()


def test_environment_overrides_file(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text("MAX_TOOL_ROUNDS=4\nLLM_MODEL=测试模型\n", encoding="utf-8-sig")
    monkeypatch.setenv("MAX_TOOL_ROUNDS", "3")
    settings = load_settings(path)
    assert settings.max_tool_rounds == 3
    assert settings.llm_model == "测试模型"


def test_secret_is_masked(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test-only-marker")
    settings = load_settings(tmp_path / ".env")
    assert settings.llm_api_key.get_secret_value() == "test-only-marker"
    assert "test-only-marker" not in repr(settings)
    assert "test-only-marker" not in settings.model_dump_json()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("MAX_TOOL_ROUNDS", "0"),
        ("LLM_TIMEOUT_SECONDS", "0"),
        ("LLM_TIMEOUT_SECONDS", "inf"),
        ("LLM_MAX_RETRIES", "-1"),
    ],
)
def test_invalid_limits(tmp_path, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(ValidationError):
        load_settings(tmp_path / ".env")
