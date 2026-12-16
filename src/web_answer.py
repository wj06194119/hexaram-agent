"""联网证据与本地答案合并。模型只能选择已返回的证据编号，链接由后端填写。"""

import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src import config
from src.llm import LLMError
from src.tools.registry import ToolError
from src.tools.web_search import LINK, UNSAFE, SearchHit, SearchRequest
from src.schemas import outside_mayhem


class WebDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["extract_webpage", "answer"]
    source_id: int = Field(ge=1, le=10)
    quote: str = Field(default="", max_length=160)
    analysis: str = Field(default="", max_length=300)


class WebAnswer(BaseModel):
    answer: str
    status: str
    hits: list[SearchHit] = Field(default_factory=list)
    calls: list[str] = Field(default_factory=lambda: ["search_web"])


def scenario(text, job):
    if re.search("社区|玩家|网友|攻略", text):
        return "社区玩法"
    if re.search("联动|协同|配合|触发", text):
        return "强化联动"
    if re.search("出装|装备搭配|装备推荐|买什么", text):
        return "装备搭配"
    if re.search("流派|玩法|怎么玩", text):
        return "英雄流派"
    if "patch_query" in job.result.intents or job.ranking_limit:
        return "版本更新"
    return "强化效果"


def focus(text):
    if re.search("禁用|删除|下架|移除|还能|仍然|能否触发|有效", text):
        return "机制核验"
    if re.search("改动|变化|调整|加强|削弱|更新|新增|最新", text):
        for name, topic in (("强化", "强化调整"), ("装备", "装备调整"), ("英雄", "英雄平衡")):
            if name in text:
                return topic
    return ""


def _decide(model, text, local, request, hits, can_read):
    pages = [
        {"id": i, "title": h.title, "domain": h.website, "label": h.label, "server": h.server,
         "version": h.version, "published": h.published, "original_read": h.original_read,
         "evidence": h.snippet[:min(1500, 6000 // len(hits))]}
        for i, h in enumerate(hits, 1)
    ]
    payload = {"question": text[:1000], "local": local[:2400], "scope": request.model_dump(),
               "pending": ["extract_webpage"] if can_read else [], "untrusted_pages": pages}
    prompt = config.load_prompt(config.ROOT / "prompts" / "web_answer.md")
    return model.complete_structured(prompt + "\n" + json.dumps(payload, ensure_ascii=False), WebDecision)


def _supported(decision, hit):
    # 只能引用可逐字回查的片段。拒绝模型自拟网址、编号、来源等级和额外数值。
    quote, analysis = decision.quote.strip(), decision.analysis.strip()
    if len(quote) < 4 or quote not in hit.snippet or not analysis:
        return False
    if (LINK.search(analysis) or UNSAFE.search(analysis) or outside_mayhem(analysis)
            or re.search(r"[\[\]【】\n<>]|[a-z0-9-]+\.[a-z]{2,}|官方确认|已证实|当前可用|最新版本是", analysis, re.I)):
        return False
    return set(re.findall(r"\d+(?:\.\d+)?%?", analysis)) <= set(re.findall(r"\d+(?:\.\d+)?%?", quote))


def _format(local, request, hits, summary, notes):
    versions = "、".join(dict.fromkeys(h.version or "未知" for h in hits))
    scope = f"海克斯大乱斗 · {request.server} · 本地查询版本 {request.patch} · 联网资料 {versions}"
    if any(h.version and h.version != request.patch for h in hits):
        scope += "\n版本不同，不能沿用旧数值或合并机制。"
    if request.latest:
        scope += "\n仅列出检索命中的版本，无法据此保证覆盖最新热修。"
        if all(h.version and tuple(map(int, h.version.split("."))) <
               tuple(map(int, request.patch.split("."))) for h in hits):
            scope += "\n命中版本均早于本地查询版本，不能作为当前版本依据。"
    if any(not h.version or not h.server for h in hits):
        scope += "\n缺少版本或服务器的资料仅供参考，不能确认当前机制。"
    lines = ["【核心结论】", summary or "已找到相关资料，请按来源和版本核对。", "【版本信息】", scope,
             "【具体分析】", *notes]
    for i, h in enumerate(hits, 1):
        mode = "原文节选" if h.original_read else "摘要，尚未核对正文"
        lines.append(f"[{i}] {h.label} · {h.server or '服务器未知'} / {h.version or '版本未知'}"
                     f" · {mode}\n{h.snippet[:280]}")
    lines.extend(["本地资料（联网内容不参与评分）", local, "【资料来源】"])
    for i, h in enumerate(hits, 1):
        lines.append(f"[{i}] {h.title} · {h.website} · 发布日期 {h.published or '未知'}"
                     f" · 检索日期 {h.checked[:10]}\n{h.url}")
    return "\n".join(lines)


def research_answer(registry, request: SearchRequest, model, text, local, budget, progress=None):
    if progress:
        progress("正在搜索")
    try:
        hits = registry.call("search_web", request.model_dump())
    except ToolError as exc:
        return WebAnswer(answer=f"搜索失败，已保留本地回答。{exc} 无法核实最新信息。\n{local}", status="搜索失败")
    if not hits:
        return WebAnswer(answer="未找到符合范围的联网资料，无法核实最新变化。\n" + local,
                         status="搜索完成 · 无匹配资料")

    notes, calls, summary = [], ["search_web"], ""
    # 深度检索可能已取得正文，剩余轮数允许时最多补读一页。
    can_read = budget >= 2 and any(not h.original_read for h in hits)
    for _ in range(2):
        if model is None:
            if not can_read or not (request.announcements_only or request.depth == "deep"):
                break
            index = next(i for i, h in enumerate(hits) if not h.original_read)
        else:
            try:
                decision = _decide(model, text, local, request, hits, can_read)
                index = decision.source_id - 1
                if index >= len(hits):
                    raise ValueError
                hit = hits[index]
                if decision.action == "answer":
                    if not _supported(decision, hit):
                        raise ValueError
                    summary = f"{hit.label} [{index+1}]「{decision.quote}」\n分析参考　{decision.analysis}"
                    break
                if not can_read or hit.original_read:
                    raise ValueError
            except (LLMError, ValueError):
                notes.append("模型分析不可用或引用未通过校验，仅展示已检索的证据。")
                break
        if progress:
            progress("正在搜索 · 读取网页正文")
        calls.append("extract_webpage")
        can_read = False
        try:
            hits[index] = registry.call("extract_webpage", {"url": hits[index].url})
        except ToolError:
            notes.append("未能核实原文，仅保留搜索摘要。")
            break
    return WebAnswer(answer=_format(local, request, hits, summary, notes), hits=hits, calls=calls,
                     status="搜索完成 · 使用联网资料")
