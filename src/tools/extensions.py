"""外部请求只能来自显式启用的服务和用户当次操作，工具参数不接受服务地址。"""

import base64
import re
import time
from datetime import datetime
from io import BytesIO
from typing import Annotated, Literal

import httpx
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src import config
from src.llm import LLMClient, LLMError
from src.router import latest_requested, specified_servers
from src.schemas import MAYHEM, Text, outside_mayhem
from .official import search_official
from .registry import ToolArgs, ToolError

MAX_UPLOAD = 6 * 1024 * 1024
Label = Annotated[Text, Field(max_length=80)]


class WebQuery(ToolArgs):
    query: Annotated[Text, Field(max_length=180)]
    server: Literal["CN", "GLOBAL"]
    patch: Annotated[str, Field(pattern=r"^\d{1,3}\.\d{1,3}$")]
    mode: Literal["ARAM: Mayhem"] = MAYHEM
    announcements_only: bool = False
    latest: bool = False


class WebHit(BaseModel):
    title: str
    url: str
    snippet: str
    official: bool
    original_read: bool = False
    version: str | None = None
    published: str | None = None
    checked: str | None = None
    score: float | None = None

    @property
    def website(self) -> str:
        return httpx.URL(self.url).host


class Upload(ToolArgs):
    image: bytes = Field(min_length=1, max_length=MAX_UPLOAD, repr=False)


class HudUpload(Upload):
    server: Text
    patch: Text
    mode: Literal["ARAM: Mayhem"] = MAYHEM


class ImageFields(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    champion: Label | None
    candidate_augments: list[Label] = Field(max_length=4)
    owned_augments: list[Label] = Field(max_length=12)
    items: list[Label] = Field(max_length=6)
    uncertain_fields: list[Literal["champion", "candidate_augments", "owned_augments", "items"]] = Field(max_length=4)


def decode_image(raw: bytes) -> Image.Image:
    """只在内存解码单帧图片，重新编码去掉原文件名、EXIF 及附加信息。"""
    if not 0 < len(raw) <= MAX_UPLOAD:
        raise ToolError("截图必须非空且不超过 6 MB。")
    try:
        with Image.open(BytesIO(raw), formats=("PNG", "JPEG", "WEBP")) as image:
            if image.width * image.height > 12_000_000 or getattr(image, "n_frames", 1) != 1:
                raise ToolError("仅支持单帧截图，最多 1,200 万像素。")
            rgb = ImageOps.exif_transpose(image).convert("RGB")
            rgb.info.clear()
            return rgb
    except ToolError:
        raise
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, OverflowError):
        raise ToolError("无法读取截图，请使用有效的 PNG、JPEG 或 WebP 图片。") from None


def clean_image(raw: bytes) -> bytes:
    rgb = decode_image(raw)
    rgb.thumbnail((2560, 2560))
    out = BytesIO()
    rgb.save(out, format="PNG")
    return out.getvalue()


def _filter(rows, args: WebQuery, secret: str):
    hits, seen, snippets = [], set(), set()
    checked = datetime.now().astimezone().isoformat(timespec="seconds")
    for row in rows[:20]:
        if not isinstance(row, dict):
            continue
        title, url = row.get("title"), row.get("url")
        snippet = row.get("content") or row.get("snippet")
        if not all(isinstance(x, str) and x.strip() and secret not in x for x in (title, url, snippet)):
            continue
        if len(url) > 2048 or re.search(r"[\s\\<>\[\]()]", url):
            continue
        try:
            address = httpx.URL(url)
        except httpx.InvalidURL:
            continue
        if address.scheme != "https" or not address.host or address.userinfo or url in seen:
            continue
        host = address.host.lower()
        cn = host == "lol.qq.com"
        riot = host in {"leagueoflegends.com", "www.leagueoflegends.com"}
        official = cn if args.server == "CN" else riot
        text = title + " " + snippet
        if not re.search(r"海克斯大乱斗|aram\s*[:：-]?\s*mayhem", text, re.I):
            continue
        if outside_mayhem(text) or re.search("测试服|美服|韩服|台服|欧服", text):
            continue
        versions = set(re.findall(r"(?<![\d.])\d{1,3}\.\d{1,3}(?!\d|\.\d|%)", text))
        if args.patch not in versions or any(v.split(".")[0] == args.patch.split(".")[0]
                                            and v != args.patch for v in versions):
            continue
        if args.server == "CN" and (riot or "全球" in text or not (cn or "国服" in text)):
            continue
        if args.server == "GLOBAL" and (cn or "国服" in text or not (riot or "全球" in text)):
            continue
        if args.announcements_only and not (official and re.search("公告|更新|补丁|patch notes", text, re.I)):
            continue
        published = row.get("published_date") or row.get("published")
        try:
            published = datetime.fromisoformat(str(published)).date().isoformat()
        except ValueError:
            published = None
        # 搜索服务的相关性仅作检索元数据，不参与事实判断或强化评分。
        score = row.get("score")
        if type(score) not in (float, int) or not -float("inf") < score < float("inf"):
            score = None
        seen.add(url)
        hits.append(WebHit(title=title.strip()[:150], url=url, snippet=snippet.strip()[:400],
                           official=official, version=args.patch, checked=checked, published=published, score=score))
    unique = []
    for hit in sorted(hits, key=lambda h: not h.official):
        key = " ".join(hit.snippet.casefold().split())
        if key not in snippets:
            unique.append(hit)
            snippets.add(key)
    return unique[:5]


class Extensions:
    def __init__(self, settings: config.Settings, *, mock_transport: httpx.MockTransport | None = None,
                 allow_real: bool = False):
        if mock_transport is not None and not isinstance(mock_transport, httpx.MockTransport):
            raise ToolError("仅接受 MockTransport 模拟请求。")
        self.settings = settings
        self.transport = mock_transport
        self.allowed = mock_transport is not None or allow_real is True

    def search(self, args: WebQuery, *, archived_url: str | None = None) -> list[WebHit]:
        cfg = self.settings
        if not self.allowed or not cfg.search_ready:
            raise ToolError("联网搜索未启用或尚未确认。可使用本地检索。")
        if outside_mayhem(args.query):
            raise ToolError("只检索端游海克斯大乱斗资料。")
        if "测试服" in args.query or any(s != args.server for s in specified_servers(args.query)):
            raise ToolError("关键词与所选服务器不一致，请核对查询范围。")
        versions = set(re.findall(r"(?<![\d.])\d{1,3}\.\d{1,3}(?![\d.%])", args.query))
        if versions and (args.latest or versions != {args.patch}):
            raise ToolError("请移除关键词中的版本号，使用查询版本指定范围。")
        if cfg.search_provider == "official":
            if not versions and latest_requested(args.query):
                args = args.model_copy(update={"latest": True})
            with httpx.Client(transport=self.transport, timeout=min(10, cfg.llm_timeout_seconds),
                              follow_redirects=False) as client:
                hit = WebHit(**search_official(client, args, archived_url))
            if not hit.snippet:
                raise ToolError(f"已读取 {hit.version} 官方公告，海克斯大乱斗小节未命中关键词。请尝试正式名称或留空浏览。")
            return [hit]
        if args.latest:
            raise ToolError("自动发现版本仅适用于直连官方公告。")
        try:
            endpoint = httpx.URL(cfg.search_api_url)
        except httpx.InvalidURL:
            raise ToolError("请检查 SEARCH_API_URL。") from None
        if (endpoint.scheme != "https" or not endpoint.host or endpoint.userinfo
                or endpoint.query or endpoint.fragment):
            raise ToolError("搜索地址应使用不含凭据和查询参数的 HTTPS 地址。")
        key = cfg.search_api_key.get_secret_value()
        region = "国服 海克斯大乱斗" if args.server == "CN" else "ARAM: Mayhem"
        site = (" site:lol.qq.com" if args.server == "CN" else " site:leagueoflegends.com") if args.announcements_only else ""
        payload = {"query": f"{region} {args.patch} {args.query}{site}", "max_results": 10}
        retries = min(cfg.llm_max_retries, 1)
        with httpx.Client(transport=self.transport, timeout=cfg.llm_timeout_seconds,
                          follow_redirects=False) as client:
            for attempt in range(retries + 1):
                try:
                    response = client.post(endpoint, headers={"Authorization": f"Bearer {key}"}, json=payload)
                    if response.status_code not in (408, 429, 500, 502, 503, 504):
                        if response.status_code != 200:
                            raise ToolError(f"搜索请求失败（HTTP {response.status_code}），请检查服务配置。")
                        data = response.json()
                        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
                            raise ToolError("搜索响应缺少结果列表。")
                        return _filter(data["results"], args, key)
                except ToolError:
                    raise
                except (httpx.TimeoutException, httpx.NetworkError):
                    pass
                except (httpx.HTTPError, ValueError, RecursionError):
                    raise ToolError("搜索服务响应异常，请改用本地资料。") from None
                if attempt < retries:
                    time.sleep(.25 * 2**attempt)
        raise ToolError("搜索超时、限流或服务暂不可用，请稍后再试。")

    def recognize(self, upload: Upload) -> ImageFields:
        cfg = self.settings
        if not self.allowed or not cfg.vision_ready:
            raise ToolError("截图识别未启用或尚未确认，请手动输入。")
        png = clean_image(upload.image)
        try:
            vision = cfg.model_copy(update={"llm_model": cfg.vision_model,
                                            "llm_max_retries": min(cfg.llm_max_retries, 2)})
            client = LLMClient(vision, mock_transport=self.transport, allow_real=self.allowed)
            prompt = config.load_prompt(config.VISION_PROMPT)
            fields = client.complete_structured(
                prompt, ImageFields, image_url="data:image/png;base64," + base64.b64encode(png).decode("ascii")
            )
            if cfg.llm_api_key.get_secret_value() in fields.model_dump_json():
                raise ToolError("识别结果异常，请手动输入。")
            return fields
        except (LLMError, config.PromptError, ValidationError) as exc:
            raise ToolError("识别失败，请手动输入。" + (str(exc) if isinstance(exc, LLMError) else "")) from None
