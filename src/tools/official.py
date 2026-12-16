"""点击后读取官方公告。仅访问固定站点，关键词在本机匹配，不携带 API 密钥。"""

import json
import re
from datetime import datetime
from html.parser import HTMLParser

import httpx

from src.router import CURRENT_VERSION
from src.schemas import outside_mayhem
from .registry import ToolError


CN_INDEX = "https://apps.game.qq.com/cmc/zmMcnTargetContentList?page=1&num=16&target=24&source=web_pc"
RIOT = "https://www.leagueoflegends.com"
RIOT_INDEX = RIOT + "/en-us/news/tags/patch-notes/"
CN_URL = re.compile(r"https://lol\.qq\.com/gicp/news/410/[0-9]{6,12}\.html")
CN_TITLE = re.compile(r"([0-9]{1,3}\.[0-9]{1,3})\s*版本更新公告")
RIOT_TITLE = re.compile(r"League of Legends Patch ([0-9]{1,3}\.[0-9]{1,3}) Notes", re.I)
RIOT_PATH = "/en-us/news/game-updates/league-of-legends-patch-{}-notes/"
MAX_BYTES = 3_000_000


def _fetch(client, url):
    # 不跟随跳转，也不执行页面脚本。仅在临时错误时重试一次。
    for attempt in range(2):
        try:
            with client.stream("GET", url, follow_redirects=False) as response:
                if response.status_code in (502, 503, 504) and not attempt:
                    continue
                if response.status_code != 200:
                    raise ToolError(f"官网返回 HTTP {response.status_code}，未取得公告。请稍后重试或查看本地版本公告。")
                body = bytearray()
                for chunk in response.iter_bytes():
                    if len(body) + len(chunk) > MAX_BYTES:
                        raise ToolError("公告页面过大，已停止读取。")
                    body.extend(chunk)
                encoding = "gb18030" if re.search(rb'charset\s*=\s*["\x27]?gb', body[:1024], re.I) else "utf-8-sig"
                return body.decode(encoding)
        except (httpx.TimeoutException, httpx.NetworkError):
            if attempt:
                raise ToolError("连接官网超时或网络不可用，请稍后重试。") from None
        except (httpx.HTTPError, UnicodeError):
            raise ToolError("未能读取官网的有效响应，请稍后重试。") from None


def _directory(client, server):
    if server == "GLOBAL":
        page = _fetch(client, RIOT_INDEX)
        entries = re.findall(r'href=["\x27]/en-us/news/game-updates/league-of-legends-patch-'
                             r'([0-9]{1,3})-([0-9]{1,3})-notes/?["\x27]', page)
        return {f"{a}.{b}": RIOT + RIOT_PATH.format(f"{a}-{b}") for a, b in entries}

    raw = _fetch(client, CN_INDEX)
    try:
        rows = json.loads(raw)["data"]["result"]
        if not isinstance(rows, list):
            raise ValueError
    except (ValueError, TypeError, KeyError, RecursionError):
        raise ToolError("腾讯公告目录格式异常，无法确认版本。") from None
    index = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        match = CN_TITLE.fullmatch(str(row.get("sTitle", "")).strip())
        url = str(row.get("sRedirectURL", ""))
        if match and CN_URL.fullmatch(url):
            index[match[1]] = url
    return index


class _Article(HTMLParser):
    """标题层级界定模式范围，正文中提到模式名不能当作小节起点。"""

    def __init__(self):
        super().__init__()
        self.title = self.published = self.heading = ""
        self.level = 0
        self.lines = []
        self.parts = []
        self.skip = False
        self.finished = False

    def flush(self):
        line = " ".join("".join(self.parts).split())
        self.parts.clear()
        if line and self.level and not outside_mayhem(line):
            self.lines.append(line)

    def handle_starttag(self, tag, attrs):
        if self.finished:
            return
        if tag in ("script", "style", "noscript"):
            self.skip = True
        if self.skip:
            return
        data = dict(attrs)
        if not self.published:
            if tag == "time":
                self.published = data.get("datetime") or ""
            if tag == "span" and data.get("class") == "art-time":
                self.published = data.get("data") or ""
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.flush()
            if self.level and int(tag[1]) <= self.level:
                self.finished = True
                return
            self.heading = tag
        elif tag in ("p", "li", "br", "blockquote", "div") and not self.heading:
            self.flush()

    def handle_data(self, data):
        if not self.finished and not self.skip and (self.heading or self.level):
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self.skip = False
        if self.finished or self.skip:
            return
        if tag == self.heading:
            label = " ".join("".join(self.parts).split())
            self.heading = ""
            if tag == "h1" and not self.title:
                self.title = label
            elif not self.level and re.fullmatch(r"海克斯大乱斗|ARAM\s*[:：-]?\s*Mayhem", label, re.I):
                self.level = int(tag[1])
            elif self.level:
                self.flush()
            self.parts.clear()
        elif tag in ("p", "li", "div", "blockquote") and not self.heading:
            self.flush()


def _excerpt(lines, query):
    # 用户可以直接输入“版本公告”查看小节概览，具体名称必须命中正文。
    cleaned = re.sub(rf"(?:{CURRENT_VERSION})(?:信息|号)?(?:是多少)?|"
                     r"海克斯大乱斗|ARAM\s*[:：-]?\s*Mayhem|国服|全球|官方|[0-9]+\.[0-9]+|"
                     r"请问|帮我|查询|联网|搜索|最新|版本|更新|公告|改动|调整|有什么变化|有哪些|"
                     r"有什么|怎么改了|改了什么|了什么|latest|patch notes", " ", query, flags=re.I)
    terms = [word.casefold() for word in re.findall(r"[\w]+", cleaned) if word not in ("的", "了")]
    if not terms:
        return " ".join(lines)[:360]
    matches = [i for i, line in enumerate(lines) if all(t in line.casefold() for t in terms)]
    if not matches:
        return ""
    # 短标题通常紧接着具体变化，优先于介绍段落。
    index = min(matches, key=lambda i: len(lines[i]))
    line = lines[index]
    offset = max(0, line.casefold().find(terms[0]) - 60)
    # 只为短标题补一行正文，避免把下一条强化或者下一节标题拼进本条效果。
    block = " ".join(lines[index:index+2]) if len(line) <= 45 else line
    return ("…" if offset else "") + block[offset:offset+360]


def search_official(client, args, archived_url=None):
    """目录发现新版本。历史国服链接仅作定位，每次都重新下载原文并核对标题。"""
    patch, url = args.patch, None
    if not args.latest:
        if args.server == "GLOBAL":
            url = RIOT + RIOT_PATH.format(patch.replace(".", "-"))
        elif archived_url and CN_URL.fullmatch(archived_url):
            url = archived_url
    if not url:
        index = _directory(client, args.server)
        if not index:
            raise ToolError("官网近期目录没有可核对的版本更新公告，请指定已收录版本。")
        if args.latest:
            patch = max(index, key=lambda v: tuple(map(int, v.split("."))))
        url = index.get(patch)
        if not url:
            raise ToolError(f"官网近期目录未找到 {patch} 的公告链接，未借用其他版本。")

    article = _Article()
    article.feed(_fetch(client, url))
    article.close()
    article.flush()
    expected = CN_TITLE if args.server == "CN" else RIOT_TITLE
    match = expected.fullmatch(article.title)
    if not match or match[1] != patch:
        raise ToolError("官网正文标题与查询版本不匹配，已停止展示。")
    if not article.lines or not article.finished:
        raise ToolError(f"已读取 {patch} 公告，未能确认独立的海克斯大乱斗小节范围。")
    snippet = _excerpt(article.lines, args.query)
    published = re.match(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", article.published)
    return dict(title=article.title, url=url, snippet=snippet, official=True, original_read=True, version=patch,
                published=published[0] if published else None,
                checked=datetime.now().astimezone().isoformat(timespec="seconds"))
