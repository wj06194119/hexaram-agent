"""读取本地配置，进程环境变量优先于项目根目录的 .env。"""

import os
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from pydantic import BaseModel, Field, SecretStr

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "processed"
SYSTEM_PROMPT = ROOT / "prompts" / "system_prompt.md"
STRUCTURED_PROMPT = ROOT / "prompts" / "structured_output.md"
CONNECTION_PROMPT = ROOT / "prompts" / "connection_check.md"
INTENT_PROMPT = ROOT / "prompts" / "intent.md"
TOOL_PROMPT = ROOT / "prompts" / "tool_choice.md"
VISION_PROMPT = ROOT / "prompts" / "vision.md"
DEEPSEEK_URL = "https://api.deepseek.com"
DEEPSEEK_FLASH = "deepseek-flash"


class PromptError(ValueError):
    """提示词缺失或内容不可用。"""


def load_prompt(path: Path, label: str = "提示词") -> str:
    try:
        text = path.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        raise PromptError(f"无法读取{label} prompts/{path.name}，请检查文件和 UTF-8 编码。") from None
    if not text:
        raise PromptError(f"{label}为空，请检查 prompts/{path.name}。")
    return text


def load_system_prompt() -> str:
    return load_prompt(SYSTEM_PROMPT, "系统提示词")


class Settings(BaseModel):
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_timeout_seconds: float = Field(default=30, gt=0, allow_inf_nan=False)
    llm_max_retries: int = Field(default=2, ge=0)
    max_tool_rounds: int = Field(default=5, ge=1, le=5)
    search_api_url: str = ""
    search_api_key: SecretStr = SecretStr("")
    search_provider: Literal["api", "official"] = "api"
    vision_model: str = ""
    enable_search: bool = False
    enable_vision: bool = False

    @property
    def search_ready(self) -> bool:
        return self.enable_search and (self.search_provider == "official" or bool(
            self.search_api_url.strip() and self.search_api_key.get_secret_value().strip()
        ))

    @property
    def vision_ready(self) -> bool:
        return bool(self.enable_vision and self.vision_model.strip() and self.llm_base_url.strip()
                    and self.llm_api_key.get_secret_value().strip())

    @property
    def deepseek_chat(self) -> bool:
        return (self.llm_base_url.rstrip("/") == DEEPSEEK_URL
                and self.llm_model == DEEPSEEK_FLASH and not self.missing_llm_fields)

    @property
    def deepseek_vision(self) -> bool:
        return (self.llm_base_url.rstrip("/") == DEEPSEEK_URL
                and self.vision_model == DEEPSEEK_FLASH)

    @property
    def missing_llm_fields(self) -> list[str]:
        values = {
            "LLM_BASE_URL": self.llm_base_url,
            "LLM_MODEL": self.llm_model,
            "LLM_API_KEY": self.llm_api_key.get_secret_value(),
        }
        return [name for name, value in values.items() if not value.strip()]


def load_settings(env_file: Path = ROOT / ".env") -> Settings:
    local = dotenv_values(env_file, encoding="utf-8-sig")
    # 只读取已声明的配置项，未填写的数值沿用默认值。
    values = {}
    for name in Settings.model_fields:
        key = name.upper()
        value = os.getenv(key, local.get(key) or "").strip()
        if value:
            values[name] = value
    return Settings.model_validate(values)
