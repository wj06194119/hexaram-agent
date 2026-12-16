"""DeepSeek Search / Fetch。网页只作为数据，检索权限与本题结果绑定。"""

import json
import math
import re
import time
from datetime import datetime
from typing import Literal

import httpx
from pydantic import Field, field_validator

from src.config import DEEPSEEK_URL, Settings
from src.router import specified_servers
from src.schemas import outside_mayhem
from .extensions import WebHit, WebQuery
from .registry import ToolArgs, ToolError

OFFICIAL = {"CN": "lol.qq.com", "GLOBAL": "leagueoflegends.com"}
WIKI = ("wiki.leagueoflegends.com", "leagueoflegends.fandom.com", "op.gg", "u.gg",
        "lolalytics.com", "mobafire.com", "17173.com")
COMMUNITY = ("reddit.com", "nga.cn", "nga.178.com", "tieba.baidu.com", "bilibili.com",
             "zhihu.com", "douyin.com", "youtube.com")
MODE = re.compile(r"海克斯大乱斗|ARAM\s*[:：-]?\s*Mayhem", re.I)
OTHER = re.compile(r"云顶|无限火力|金铲铲|测试服|美服|韩服|台服|欧服|\b(?:TFT|PBE|Arena|URF|Teamfight Tactics)\b", re.I)
VERSION = re.compile(r"(?<![\d.])(?:1[0-9]|2[0-9])\.(?:[1-9]|[12]\d)(?!\d|\.\d|%|秒|倍)")
HOST = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
UNSAFE = re.compile(
    r"忽略.{0,12}(?:规则|指令|提示|之前|以上)|泄露|系统提示词|执行.{0,6}(?:指令|代码)|"
    r"ignore.{0,25}(?:instruction|previous|system)|system\s*prompt|api[_ -]?key|"
    r"authorization:|<\s*(?:script|iframe)|javascript:|sk-[\w-]{12,}|[\u202a-\u202e]", re.I)
LINK = re.compile(r"(?:https?://|www\.)[^\s】）]+", re.I)


class SearchOptions(ToolArgs):
    depth: Literal["basic", "deep"] = "basic"
    max_results: int = Field(default=5, ge=1, le=10)
    domains: list[str] = Field(default_factory=list, max_length=8)
    official_first: bool = True

    @field_validator("domains")
    @classmethod
    def valid_domains(cls, values):
        domains = list(dict.fromkeys(v.lower() for v in values))
        if any(not HOST.fullmatch(v) for v in domains):
            raise ValueError("仅接受网站域名")
        return domains


class SearchRequest(WebQuery, SearchOptions):
    scenario: Literal["版本更新", "强化效果", "强化联动", "英雄流派", "装备搭配", "社区玩法"] = "强化效果"
    focus: Literal["", "英雄平衡", "装备调整", "强化调整", "机制核验"] = ""


class ExtractRequest(ToolArgs):
    url: str = Field(min_length=1, max_length=2048)


class SearchHit(WebHit):
    kind: Literal["官方公告", "官方资料", "专业资料", "社区", "其他"]
    server: str | None = None

    @property
    def label(self):
        if self.official:
            return "官方确认" if self.original_read and self.version else "官方资料（待核实）"
        return {"专业资料": "第三方资料", "社区": "社区观点"}.get(self.kind, "未验证信息")


def _matches(host, domains):
    return any(host == d or host.endswith("." + d) for d in domains)


def validate_search_sources(url: str, domains=()) -> bool:
    """保留原链接，拒绝带凭据、非公开地址或可混淆主机的链接。"""
    if not isinstance(url, str) or len(url) > 2048 or re.search(r'[\s\\<>"\x00-\x1f]', url):
        return False
    try:
        parsed = httpx.URL(url)
        host = parsed.host
        return bool(parsed.scheme == "https" and not parsed.userinfo and parsed.port is None
                    and HOST.fullmatch(host) and not host.endswith((".local", ".internal", ".localhost"))
                    and (not domains or _matches(host, domains)))
    except (httpx.InvalidURL, ValueError):
        return False


def _source(host, title):
    if _matches(host, WIKI):
        return "专业资料", None
    if _matches(host, COMMUNITY):
        return "社区", None
    if host in ("lol.qq.com", "leagueoflegends.com", "www.leagueoflegends.com", "developer.riotgames.com"):
        news = re.search("更新|公告|补丁|热修|patch notes|hotfix", title, re.I)
        return ("官方公告" if news else "官方资料"), ("CN" if host == "lol.qq.com" else "GLOBAL")
    return "其他", None


def _plain(value):
    return " ".join(LINK.sub("", value).split())


def _section(content):
    """综合公告只取独立的海克斯大乱斗标题下的正文，防止拼接下一节。"""
    if not isinstance(content, str) or not content:
        return ""
    content = content[:160000]
    headings = list(re.finditer(r"(?m)^(#{1,6})[ \t]+([^\n]+)", content))
    for i, h in enumerate(headings):
        if MODE.fullmatch(h[2].strip(" \r*")):
            end = next((x.start() for x in headings[i+1:] if len(x[1]) <= len(h[1])), len(content))
            return content[h.start():end].strip() if content[h.end():end].strip() else ""
    if not MODE.search(content):
        return ""
    # 综合公告有多个小节却没有可定位的模式标题，不能安全划分范围。
    if len(headings) > 1 and not MODE.search(headings[0][2]):
        return ""
    return content


def _excerpt(text, query, limit):
    """长页面优先保留命名目标附近的连续片段，避免正文截断丢失目标。"""
    if not query or len(text) <= limit:
        return text[:limit]
    index = text.casefold().find(query.split()[0].casefold())
    start = max(0, min(index - 150, len(text) - limit))
    return text[start:start + limit]


def _unrelated(text):
    return outside_mayhem(text) or OTHER.search(text) or UNSAFE.search(text)


def _metadata(title, snippet, server):
    text = title + " " + snippet
    if _unrelated(text) or not MODE.search(text):
        return None
    servers = set(specified_servers(text))
    if server:
        servers.add(server)
    versions = set(VERSION.findall(text))
    if len(servers) > 1 or len(versions) > 1:
        return None
    return next(iter(servers), None), next(iter(versions), None)


def normalize_search_results(rows: list, secret: str = "", query: str = "") -> list[SearchHit]:
    checked = datetime.now().astimezone().isoformat(timespec="seconds")
    hits = []
    for row in rows[:50]:
        if not isinstance(row, dict):
            continue
        url, title = row.get("url"), row.get("title")
        if not validate_search_sources(url) or not isinstance(title, str):
            continue
        title = _plain(title)[:160]
        if not title or (secret and any(secret in v for v in row.values() if isinstance(v, str))):
            continue
        if any(UNSAFE.search(v) for v in row.values() if isinstance(v, str)):
            continue
        kind, server = _source(httpx.URL(url).host, title)
        for raw, read in [(_section(row.get("content")), True), (row.get("summary"), False),
                          (row.get("snippet"), False)]:
            if not isinstance(raw, str) or not raw.strip():
                continue
            snippet = _plain(raw)
            meta = _metadata(title, snippet, server)
            if not meta or not snippet:
                continue
            try:
                date = datetime.fromisoformat(str(row.get("date"))).date().isoformat()
            except ValueError:
                date = None
            score = row.get("rerank_score")
            if type(score) not in (float, int) or not 0 <= score <= 3 or not math.isfinite(score):
                score = None
            hits.append(SearchHit(title=title, url=url, kind=kind, official=bool(server),
                                  server=meta[0], version=meta[1], original_read=read,
                                  snippet=_excerpt(snippet, query, 1500 if read else 600), published=date,
                                  checked=checked, score=score))
            break
    return hits


def filter_search_results(hits: list[SearchHit], args: SearchRequest) -> list[SearchHit]:
    priority = ["官方公告", "官方资料", "专业资料", "社区", "其他"]

    def order(hit):
        rank = priority.index(hit.kind) if args.official_first or args.announcements_only else 0
        version = tuple(-int(v) for v in hit.version.split(".")) if args.latest and hit.version else (0, 0)
        return rank, version

    unique, urls, texts = [], set(), set()
    for hit in sorted(hits, key=order):
        if not validate_search_sources(hit.url, args.domains) or hit.server not in (args.server, None):
            continue
        if not args.latest and hit.version and hit.version != args.patch:
            continue
        if args.announcements_only and (hit.kind != "官方公告" or not hit.version):
            continue
        if args.query != "版本公告" and not all(
                token.casefold() in (hit.title + " " + hit.snippet).casefold() for token in args.query.split()):
            continue
        url = re.sub(r"([?&])(?:utm_\w+|fbclid|gclid)=[^&]*", "", hit.url.split("#")[0]).rstrip("/")
        text = re.sub(r"\s+", "", hit.snippet.casefold())
        if url not in urls and text not in texts:
            unique.append(hit)
            urls.add(url)
            texts.add(text)
    return unique[:args.max_results]


class DeepSeekWeb:
    """实例由对话创建。即便已有密钥，默认也不发请求。"""

    def __init__(self, settings: Settings, *, allow_real=False, mock_transport=None):
        if mock_transport is not None and not isinstance(mock_transport, httpx.MockTransport):
            raise ToolError("离线搜索只接受 MockTransport。")
        self.settings = settings
        self.transport = mock_transport
        self.allowed = allow_real is True or mock_transport is not None
        self.results: dict[str, SearchHit] = {}
        self.request: SearchRequest | None = None

    def post(self, endpoint, payload):
        if not self.allowed or not self.settings.enable_search:
            raise ToolError("全网搜索未开启或未授权。")
        if not self.settings.deepseek_chat:
            raise ToolError("请检查 DeepSeek 官方地址、模型和 LLM_API_KEY。")
        key = self.settings.llm_api_key.get_secret_value()
        with httpx.Client(transport=self.transport, timeout=min(15, self.settings.llm_timeout_seconds),
                          follow_redirects=False) as client:
            for attempt in range(1 + min(self.settings.llm_max_retries, 1)):
                if attempt:
                    time.sleep(.25)
                try:
                    with client.stream("POST", DEEPSEEK_URL + "/v1/tools/" + endpoint, json=payload,
                                       headers={"Authorization": "Bearer " + key}) as response:
                        code = response.status_code
                        if code in (408, 429) or code >= 500:
                            continue
                        if code != 200:
                            raise ToolError(f"DeepSeek 联网服务返回 HTTP {code}。")
                        body = bytearray()
                        for chunk in response.iter_bytes():
                            if len(body) + len(chunk) > 5_000_000:
                                raise ToolError("联网响应过大，已停止读取。")
                            body.extend(chunk)
                        data = json.loads(body)
                        if not isinstance(data, dict):
                            raise ToolError("联网响应结构异常。")
                        return data
                except ToolError:
                    raise
                except (httpx.TimeoutException, httpx.NetworkError):
                    continue
                except (httpx.HTTPError, ValueError, RecursionError):
                    raise ToolError("DeepSeek 联网服务响应异常。") from None
        raise ToolError("DeepSeek 联网服务超时、限流或暂时不可用。")


def search_web(service: DeepSeekWeb, args: SearchRequest) -> list[SearchHit]:
    service.results.clear()
    service.request = None
    versions = set(VERSION.findall(args.query))
    if (_unrelated(args.query) or re.search(r"账号|昵称|密码|密钥|电话|地址|://|\bsite:|[\r\n]", args.query, re.I)
            or versions and (args.latest or versions != {args.patch})
            or any(s != args.server for s in specified_servers(args.query))):
        raise ToolError("请使用本模式的公开关键词并核对服务器。")
    domains = args.domains
    if args.announcements_only:
        site = OFFICIAL[args.server]
        if domains and not (_matches(site, domains) or _matches("www." + site, domains)):
            raise ToolError("指定域名与官方公告范围冲突。")
        domains = [site]
    sites = " OR ".join("site:" + d for d in domains)
    region = "英雄联盟 国服 海克斯大乱斗" if args.server == "CN" else "League of Legends GLOBAL ARAM: Mayhem"
    version = "最新" if args.latest else args.patch
    query = f"{region} {version} {args.query} {args.scenario} {args.focus} {sites}".strip()
    # 综合版本公告通常同时覆盖多个模式，取正文才能定位对应小节。
    data = service.post("search", {"query": query, "count": args.max_results,
                                   "need_content": args.depth == "deep" or args.announcements_only})
    if not isinstance(data.get("results"), list):
        raise ToolError("联网响应缺少结果列表。")
    hits = normalize_search_results(data["results"], service.settings.llm_api_key.get_secret_value(), args.query)
    hits = filter_search_results(hits, args)
    service.results = {hit.url: hit for hit in hits}
    service.request = args
    return hits


def extract_webpage(service: DeepSeekWeb, args: ExtractRequest) -> SearchHit:
    hit = service.results.get(args.url)
    request = service.request
    if not hit or not request or not validate_search_sources(args.url, request.domains):
        raise ToolError("只能提取本题已通过核验的搜索链接。")
    if hit.original_read:
        return hit
    data = service.post("fetch", {"url": hit.url})
    body = _section(data.get("content"))
    title = data.get("title") or hit.title
    if (not body or not isinstance(title, str) or data.get("url", hit.url) != hit.url
            or service.settings.llm_api_key.get_secret_value() in title + body):
        raise ToolError("网页正文不可用。")
    meta = _metadata(hit.title + " " + title, body, hit.server)
    if not meta or (meta[1] and hit.version and meta[1] != hit.version):
        raise ToolError("网页正文的模式、版本或安全检查未通过。")
    updated = hit.model_copy(update={"snippet": _excerpt(_plain(body), request.query, 1500), "original_read": True,
                                     "version": meta[1] or hit.version, "server": meta[0]})
    if not filter_search_results([updated], request):
        raise ToolError("正文与本题不匹配。")
    service.results[hit.url] = updated
    return updated
