"""只有在代码中登记且在白名单内的工具可被调用。"""

from collections.abc import Callable

from pydantic import BaseModel, ConfigDict, ValidationError


ALLOWED_TOOLS = frozenset({
    "get_augment_info", "get_champion_info", "get_item_info", "get_patch_notes",
    "search_knowledge", "analyze_synergy", "calculate_score", "search_web", "analyze_image",
    "identify_hud", "get_champion_ranking", "extract_webpage",
})


class ToolError(ValueError):
    """工具未授权、未注册或参数不合法。"""


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, tuple[type[ToolArgs], Callable]] = {}

    def register(self, name: str, schema: type[ToolArgs], handler: Callable) -> None:
        if name not in ALLOWED_TOOLS or name in self._tools:
            raise ToolError("工具未获授权或重复注册。")
        self._tools[name] = schema, handler

    def schemas(self) -> dict:
        return {name: schema.model_json_schema() for name, (schema, _) in self._tools.items()}

    def call(self, name: str, arguments: dict):
        if name not in ALLOWED_TOOLS or name not in self._tools:
            raise ToolError("拒绝执行未授权或未注册的工具。")
        schema, handler = self._tools[name]
        try:
            args = schema.model_validate(arguments)
        except ValidationError:
            raise ToolError("工具参数不符合预定义结构。") from None
        return handler(args)
