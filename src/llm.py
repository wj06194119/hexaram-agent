"""海斗助手的 OpenAI 兼容客户端。请求只在显式调用方法时发送。"""

import json

import httpx
import openai
from pydantic import BaseModel, ValidationError

from src import config


class LLMError(Exception):
    """只向调用方提供安全的错误说明，不透传请求头和服务端正文。"""


class LLMConfigError(LLMError):
    """模型配置、授权或提示词不可用。"""


class LLMTimeoutError(LLMError):
    """重试后仍然超时。"""


class LLMRequestError(LLMError):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class LLMOutputError(LLMError):
    """响应为空、未完成或不符合结构要求。"""


def _validate_endpoint(url: str) -> None:
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL:
        raise LLMConfigError("LLM_BASE_URL 格式错误。") from None
    if (
        parsed.scheme not in ("https", "http")
        or not parsed.host
        or parsed.userinfo
        or parsed.query
        or parsed.fragment
        or parsed.path.rstrip("/").endswith("/chat/completions")
    ):
        raise LLMConfigError("请将 LLM_BASE_URL 设为不含凭据、查询参数和对话端点的 API 根地址。")


def _unique_fields(pairs: list[tuple]) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("重复的 JSON 字段")
    return fields


def _invalid_number(value: str) -> None:
    raise ValueError("JSON 不支持非有限数值")


class LLMClient:
    def __init__(
        self,
        settings: config.Settings | None = None,
        *,
        mock_transport: httpx.MockTransport | None = None,
        allow_real: bool = False,
    ):
        # 即使本地已填写密钥，默认也不会发出真实请求。
        if mock_transport is None and allow_real is not True:
            raise LLMConfigError("真实模型请求尚未确认。离线测试请传入 MockTransport。")
        if mock_transport is not None and not isinstance(mock_transport, httpx.MockTransport):
            raise LLMConfigError("离线测试只接受 MockTransport。")
        try:
            self.settings = settings if settings is not None else config.load_settings()
            self.system_prompt = config.load_system_prompt()
        except config.PromptError as exc:
            raise LLMConfigError(str(exc)) from None
        except (ValidationError, OSError, UnicodeError):
            raise LLMConfigError("请检查本地模型配置文件和环境变量。") from None

        missing = self.settings.missing_llm_fields
        if missing:
            raise LLMConfigError("缺少模型配置：" + "、".join(missing))
        _validate_endpoint(self.settings.llm_base_url)
        self._transport = mock_transport

    def complete(self, question: str) -> str:
        """获取单轮文本回复。"""
        return self._request(question)

    def complete_structured[T: BaseModel](
        self, question: str, schema: type[T], *, image_url: str | None = None
    ) -> T:
        """请求 JSON 对象，再按调用方提供的 Pydantic 模型进行严格校验。"""
        content = self._request(question, schema, image_url=image_url)
        try:
            # 先拒绝重复字段和非标准 JSON，再保留 Pydantic 对 JSON 日期等类型的解析。
            data = json.loads(content, object_pairs_hook=_unique_fields, parse_constant=_invalid_number)
            if not isinstance(data, dict):
                raise ValueError("必须是 JSON 对象")
            return schema.model_validate_json(content, strict=True, extra="forbid")
        except (ValueError, RecursionError):
            raise LLMOutputError("模型未返回符合指定结构的 JSON 对象。") from None

    def check_connection(self) -> bool:
        """按当前传输方式发送一次最小对话。Mock 成功只说明本地调用链正常。"""
        try:
            question = config.load_prompt(config.CONNECTION_PROMPT)
        except config.PromptError as exc:
            raise LLMConfigError(str(exc)) from None
        return self._request(question, check=True) == "OK"

    def _request(self, question: str, schema: type[BaseModel] | None = None,
                 *, image_url: str | None = None, check: bool = False) -> str:
        if not question.strip():
            raise ValueError("模型输入不能为空。")
        system = self.system_prompt
        options = {}
        if schema is not None:
            try:
                template = config.load_prompt(config.STRUCTURED_PROMPT)
            except config.PromptError as exc:
                raise LLMConfigError(str(exc)) from None
            if "{schema}" not in template:
                raise LLMConfigError("结构化提示词缺少 {schema} 占位符。")
            description = json.dumps(schema.model_json_schema(), ensure_ascii=False)
            system += "\n\n" + template.replace("{schema}", description)
            options["response_format"] = {"type": "json_object"}

        settings = self.settings
        content = question
        if settings.deepseek_chat:
            options["extra_body"] = {"thinking": {"type": "disabled"}}
            if check:
                options["max_tokens"] = 16
        if image_url is not None:
            if not settings.vision_ready or settings.vision_model != settings.llm_model or not (
                image_url.startswith("data:image/png;base64,")
            ):
                raise LLMConfigError("仅允许启用的视觉模型处理本次上传的图片。")
            content = [{"type": "text", "text": question},
                       {"type": "image_url", "image_url": {"url": image_url}}]
            if settings.deepseek_vision:
                # 截图只需提取短字段，限制输出并保留小字细节。
                content[1]["image_url"]["detail"] = "high"
                options["max_tokens"] = 1024
        # 连接检查只发固定短提示，不携带系统提示或对局数据，也不自动重试。
        messages = [] if check else [{"role": "system", "content": system}]
        messages.append({"role": "user", "content": content})
        try:
            # 只由 SDK 按配置退避重试。关闭重定向，避免将请求转发到其他地址。
            with httpx.Client(transport=self._transport, follow_redirects=False) as http:
                client = openai.OpenAI(
                    api_key=settings.llm_api_key.get_secret_value(),
                    base_url=settings.llm_base_url,
                    timeout=settings.llm_timeout_seconds,
                    max_retries=0 if check else settings.llm_max_retries,
                    http_client=http,
                )
                response = client.chat.completions.create(
                    model=settings.llm_model,
                    messages=messages,
                    **options,
                )
        except openai.APITimeoutError:
            raise LLMTimeoutError("模型请求超时，请稍后再试。") from None
        except openai.APIStatusError as exc:
            code = exc.status_code
            if code in (408, 504):
                raise LLMTimeoutError(f"模型服务超时（HTTP {code}）。") from None
            hints = {401: "认证失败", 402: "账户余额不足", 403: "无访问权限", 429: "请求受限或额度不足"}
            hint = hints.get(code, "请求失败")
            raise LLMRequestError(f"模型服务{hint}（HTTP {code}）。", code) from None
        except openai.APIConnectionError:
            raise LLMRequestError("无法连接模型服务，请检查网络和服务地址。") from None
        except (openai.APIResponseValidationError, json.JSONDecodeError, ValidationError):
            raise LLMOutputError("模型服务响应格式异常。") from None
        except (openai.OpenAIError, httpx.HTTPError, ValueError):
            raise LLMRequestError("模型调用失败，请检查服务配置。") from None

        choices = getattr(response, "choices", None)
        if not isinstance(choices, list) or not choices:
            raise LLMOutputError("模型未返回可用回复。")
        choice = choices[0]
        message = getattr(choice, "message", None)
        content = getattr(message, "content", None)
        if getattr(choice, "finish_reason", None) != "stop" or getattr(message, "refusal", None):
            raise LLMOutputError("模型回复被截断、被拒绝或未正常完成。")
        if not isinstance(content, str) or not content.strip():
            raise LLMOutputError("模型回复为空或格式异常。")
        return content.strip()
