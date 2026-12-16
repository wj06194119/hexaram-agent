"""原生 Python Agent。运行 python -m src.agent --help 查看离线用法。"""

import argparse
import json
import re
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src import config
from src.knowledge import KnowledgeBase, load_knowledge
from src.llm import LLMError
from src.router import (IntentResult, MatchContext, Route, StructuredModel, latest_requested,
                        offline_requested, route, specified_servers)
from src.schemas import Augment, Champion, Text
from src.tools import Evidence, Score, ToolError, ToolRegistry, create_registry
from src.tools.extensions import WebQuery
from src.tools.heuristics import estimate
from src.tools.scoring import DISCLAIMER, LABELS
from src.tools.web_search import DeepSeekWeb, SearchHit, SearchOptions, SearchRequest
from src.web_answer import focus, research_answer, scenario


class ToolChoice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    tools: list[Text] = Field(min_length=1, max_length=7)


class Rating(BaseModel):
    name: str
    result: Score
    reasons: dict[str, str]

    def score_label(self, ranked: bool) -> str:
        if self.result.score is None:
            return "资料不足，未评分"
        if not ranked and len(self.result.weights) == 1:
            field = next(iter(self.result.weights))
            return f"{LABELS[field]} {self.result.score:g} 分"
        return f"{self.result.score:g} 分 · {self.result.grade}"


def can_rank(ratings: list[Rating]) -> bool:
    """文字答案与前端使用相同的排序条件，不能用单项稳定性强行选出首选。"""
    return bool(ratings) and all(
        r.result.score is not None and
        set(r.result.weights) & {"champion_fit", "augment_synergy", "item_fit", "team_fit"}
        for r in ratings
    )


class AgentResult(BaseModel):
    intent: IntentResult
    answer: str
    context: MatchContext
    rounds: int = 0
    calls: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    ratings: list[Rating] = Field(default_factory=list)
    interactions: list[str] = Field(default_factory=list)
    stop_reason: str
    topic: str | None = None
    web_query: WebQuery | None = None
    web_hits: list[SearchHit] = Field(default_factory=list)
    search_status: str = ""


@dataclass
class Call:
    tool: str
    arguments: dict
    label: str = ""
    reasons: dict[str, str] | None = None


def _plan(job: Route) -> list[Call]:
    state = job.result
    server, patch = job.scope
    scope = dict(server=server, patch=patch)
    tasks = state.intents
    calls = []
    if job.ranking_limit is not None:
        return [Call("get_champion_ranking", dict(**scope, limit=job.ranking_limit))]
    if job.retrieval_query:
        return [Call("search_knowledge", dict(**scope, query=job.retrieval_query))]
    if "patch_query" in tasks:
        calls.append(Call("get_patch_notes", scope))
    if any(t in tasks for t in ("augment_query", "augment_recommendation", "champion_build",
                                "item_build", "team_analysis", "match_review", "synergy_analysis")):
        names = {"champion": [], "augment": [], "item": []}
        if any(t in tasks for t in ("augment_recommendation", "synergy_analysis", "team_analysis",
                                    "match_review", "champion_build", "item_build")):
            if state.champion:
                names["champion"].append(state.champion)
            names["item"].extend(state.items)
            names["augment"].extend(state.owned_augments)
        if "team_analysis" in tasks or state.need_scoring or "match_review" in tasks:
            names["champion"].extend([*state.ally_team, *state.enemy_team])
        if state.need_scoring or ("synergy_analysis" in tasks and not job.targets["augment"]):
            names["augment"].extend(state.candidate_augments)
        for kind, labels in names.items():
            labels.extend(job.targets[kind])
            for label in dict.fromkeys(labels):
                calls.append(Call(f"get_{kind}_info", dict(**scope, name=label), label))
    return calls


def _analysis(job: Route) -> list[Call]:
    state = job.result
    if not state.need_scoring and "synergy_analysis" not in state.intents:
        return []
    candidates = state.candidate_augments if state.need_scoring else (
        job.targets["augment"] or state.candidate_augments or state.owned_augments
    )
    server, patch = job.scope
    return [Call("analyze_synergy", dict(
        server=server, patch=patch, champion=state.champion,
        candidate_augments=candidates, owned_augments=state.owned_augments,
        items=state.items if state.need_scoring else list(dict.fromkeys([*state.items, *job.targets["item"]])),
    ))]


def _scoring(job: Route, facts: dict, gaps: list[str], kb: KnowledgeBase) -> list[Call]:
    state = job.result
    if not state.need_scoring:
        return []

    def records(kind, names):
        return [facts[(f"get_{kind}_info", n)].record for n in names
                if (f"get_{kind}_info", n) in facts and facts[(f"get_{kind}_info", n)].record]

    heroes = records("champion", [state.champion])
    candidates = records("augment", state.candidate_augments)
    if not heroes or not isinstance(heroes[0], Champion) or len(candidates) != len(state.candidate_augments):
        gaps.append("英雄或候选资料不足，暂不评分或排序。")
        return []
    if len({row.id for row in candidates}) != len(candidates):
        gaps.append("多个候选指向同一强化，请提供不同的候选。")
        return []
    owned = records("augment", state.owned_augments)
    if {row.id for row in candidates} & {row.id for row in owned}:
        gaps.append("候选包含已有强化，请核对本轮候选后再评分。")
        return []
    items = records("item", state.items)
    allies = records("champion", state.ally_team)
    analysis = facts[("analyze_synergy", "")]
    hero_info = facts[("get_champion_info", state.champion)]
    calls = []
    for candidate in candidates:
        if not isinstance(candidate, Augment):
            raise ToolError("候选类型错误。")
        values, reasons = estimate(candidate, heroes[0], owned, items, allies, state.stage,
                                   analysis.mechanics.get(candidate.id, []), hero_info.samples)
        if hero_info.samples and candidate.id in hero_info.samples.holdings:
            for key in (hero_info.samples.source_id, hero_info.samples.baseline_source_id):
                url = str(kb.sources[key].url)
                if url not in hero_info.sources:
                    hero_info.sources.append(url)
        calls.append(Call("calculate_score", {"dimensions": values.model_dump()},
                          candidate.name_cn, reasons))
    return calls


OFFLINE_NOTICE = "本次未联网，无法确认最新变动或热修。"


def _web_query(job: Route, text: str, kb: KnowledgeBase, *, full=False) -> WebQuery | None:
    """只取本题的公开关键词，流派和出装可补充当前英雄的标准名。"""
    if not job.scope or job.scope[0] not in ("CN", "GLOBAL"):
        return None
    server, patch = job.scope
    versions = set(re.findall(r"(?<![\d.])\d{1,3}\.\d{1,3}(?![\d.%])", text))
    if (len(versions) > 1 or len(specified_servers(text)) > 1 or "测试服" in text
            or not re.fullmatch(r"\d{1,3}\.\d{1,3}", patch)):
        return None
    # 其他版本只借词表翻译名称，不借用数值或可用状态。
    scope = job.scope if job.scope in kb.available_scopes else next(iter(kb.available_scopes), None)
    names = []
    if scope:
        for kind in ("augment", "item", "champion"):
            for label in job.targets[kind]:
                if label.casefold() not in text.casefold():
                    continue
                hits = kb.lookup(kind, label, server=scope[0], patch=scope[1])
                if len(hits) == 1:
                    row = hits[0].record
                    names.append(row.name_cn if server == "CN" else row.name_en)
    if full and not names and scope and job.result.champion and any(
            t in job.result.intents for t in ("champion_build", "item_build")):
        hits = kb.lookup("champion", job.result.champion, server=scope[0], patch=scope[1])
        if len(hits) == 1:
            names.append(hits[0].record.name_cn if server == "CN" else hits[0].record.name_en)
    query = " ".join(dict.fromkeys(names))
    if not query:
        if job.ranking_limit:
            query = "英雄胜率" if server == "CN" else "champion win rate"
        elif "patch_query" in job.result.intents:
            query = "版本公告"
        else:
            # 允许明确指定的短中文检索词。其他自由文本留给用户在检索页核对输入。
            term = re.fullmatch(r"(?:请|帮我)?(?:联网|全网)?(?:检索|查询|搜索|查一下|查)[：:\s]*([一-鿿]{2,30})[？?。]?", text)
            if not term and full:
                term = re.fullmatch(r"(?:请|帮我)?(?:联网)?(?:查|查询)?强化[：:\s]*([一-鿿]{2,20}?)(?:的?效果|是什么)?[？?。]?", text)
            if not term or re.search("账号|帐号|昵称|密码|密钥|姓名|电话|地址", term[1]):
                return None
            query = term[1]
    if len(query) > 180:
        return None
    return WebQuery(server=server, patch=patch, query=query,
                    latest=not versions and latest_requested(text),
                    announcements_only="patch_query" in job.result.intents)


def _render(job, facts, ratings, gaps, complete):
    state = job.result
    lines, urls = [], []
    if job.scope and facts:
        lines.append(f"海克斯大乱斗 · 查询范围 {job.scope[0]} / {job.scope[1]} · 本地快照")
    if state.need_search:
        gaps.append(OFFLINE_NOTICE)
    if "screenshot_analysis" in state.intents:
        gaps.append("请在「截图识别」主动上传图片并核对信息，或手动输入英雄和候选强化。")
    if "team_analysis" in state.intents or "match_review" in state.intents:
        gaps.append("现阶段只能核对已提供的英雄和机制，不能推断完整团战过程或胜负原因。")
    if state.intent == "other" and not job.retrieval_query and job.ranking_limit is None:
        if state.confirmed_augment:
            lines.append(f"已确认选择「{state.confirmed_augment}」。")
        elif state.new_match:
            lines.append("已开始新对局。")
        else:
            gaps.append("我只处理端游海克斯大乱斗相关问题，请说明要查询的内容。")
    for (tool, label), result in facts.items():
        urls.extend(result.sources)
        if tool == "analyze_synergy" and state.need_scoring and not result.lines:
            gaps.extend(g for g in result.gaps if not g.startswith("没有可核实"))
        else:
            gaps.extend(result.gaps)
        if result.record and state.need_scoring:
            if tool == "get_augment_info" and label in state.candidate_augments:
                lines.append(result.lines[0])
                lines.extend(s for s in result.lines[1:] if s.startswith("限制"))
        else:
            lines.extend(result.lines)
    if ratings and complete:
        lines.append(DISCLAIMER)
        known = [r for r in ratings if r.result.score is not None]
        ranked = can_rank(ratings)
        if ranked:
            ratings.sort(key=lambda r: r.result.score, reverse=True)
            top = [r.name for r in ratings if r.result.score == ratings[0].result.score]
            if len(top) == 1:
                lines.append("按已知维度优先考虑「" + top[0] + "」。")
            else:
                lines.append("最高分并列　" + "、".join(top))
        elif len(known) != len(ratings):
            gaps.append("部分候选缺少评分依据，不给出完整排序。")
        else:
            gaps.append("部分候选缺少适配依据，仅展示分项结果，不判定首选。")
        for rating in ratings:
            result = rating.result
            label = rating.score_label(ranked)
            if result.score is not None:
                label += f"，已知权重覆盖 {result.coverage:.0%}"
            lines.append(f"{rating.name}　{label}")
            for field, reason in rating.reasons.items():
                lines.append(f"  {LABELS[field]}　{reason}")
        lines.append("未知维度未计入，覆盖率不等于置信度。")
    if not lines and not gaps:
        gaps.append("缺少可用资料，请补充要查询的英雄、强化或装备。")
    lines.extend(dict.fromkeys(gaps))
    urls = list(dict.fromkeys(urls))
    if urls:
        lines.append("资料来源\n" + "\n".join(urls))
    return "\n".join(lines), urls


def supplement_answer(registry: ToolRegistry, query: WebQuery, answer: str, sources: list[str]):
    """单次确认仅补查网页，不重复做意图识别、评分和对局写入。"""
    local = answer.partition("\n资料来源\n")[0].replace(OFFLINE_NOTICE, "").strip()
    try:
        web = registry.call("search_web", query.model_dump())
    except ToolError as exc:
        web = Evidence(gaps=[str(exc) + " 未取得联网证据。"])
    if not web.web_hits:
        lines = [local, *web.gaps, "无法确认最新变动。未查到不代表没有变化。"]
        if sources:
            lines.append("资料来源\n" + "\n".join(sources))
        return "\n".join(lines), sources

    versions = "、".join(dict.fromkeys(h.version or "未知" for h in web.web_hits))
    if query.latest and web.web_hits[0].original_read:
        summary = f"{query.server} 官网近期目录中版本号最高的公告是 {versions} [1]。"
    else:
        summary = f"查到 {query.server} {versions} 的相关资料 [1]。"
    if versions != query.patch:
        summary += "联网版本与本地查询版本不同，不能沿用本地数值判断新版表现。"
    summary += "仅凭公告或摘要无法确认全部热修和当前可用状态。"
    lines = ["【核心结论】", summary, "【版本信息】",
             f"海克斯大乱斗 · {query.server} · 本地查询版本 {query.patch} · 联网资料 {versions}",
             "【具体分析】", *web.lines, local, "【资料来源】"]
    for i, hit in enumerate(web.web_hits, 1):
        lines.append(f"[{i}] {hit.title} · {hit.website} · 发布时间 {hit.published or '未知'}"
                     f" · 实际检索日期 {hit.checked[:10] if hit.checked else '未知'}\n{hit.url}")
    lines.extend(f"本地资料　{url}" for url in sources if url not in web.sources)
    return "\n".join(lines), list(dict.fromkeys([*sources, *web.sources]))


class Agent:
    def __init__(self, knowledge: KnowledgeBase | None = None, *, model: StructuredModel | None = None,
                 settings: config.Settings | None = None, registry: ToolRegistry | None = None,
                 web: DeepSeekWeb | None = None, search_options: SearchOptions | None = None,
                 progress=None):
        self.kb = knowledge if knowledge is not None else load_knowledge()
        self.model = model
        if registry is not None and web is not None:
            raise ValueError("请仅传入一种工具服务。")
        self.registry = registry or create_registry(self.kb, web=web)
        self.full_search = web is not None
        self.web = web
        self.search_options = search_options or SearchOptions()
        self.progress = progress
        self.max_rounds = min(5, (settings or config.load_settings()).max_tool_rounds)

    def _choose(self, job, pending, facts, gaps):
        allowed = list(dict.fromkeys(call.tool for call in pending))
        # 三选一的查询、联动和评分顺序固定。仍通过白名单、参数校验和轮数限制。
        if (self.model is None or job.model_failed or job.ranking_limit is not None
                or job.fixed_recommendation):
            return allowed
        payload = {
            "intent": job.result.model_dump(),
            "pending": [{"tool": call.tool, "arguments": call.arguments} for call in pending],
            "observations": [{"tool": key[0], "lines": e.lines, "gaps": e.gaps}
                             for key, e in facts.items() if key[0] != "search_web"],
        }
        try:
            question = config.load_prompt(config.TOOL_PROMPT) + "\n" + json.dumps(payload, ensure_ascii=False)
            decision = self.model.complete_structured(question, ToolChoice)
        except (LLMError, config.PromptError, ValidationError):
            # 同一问题的后续轮次继续在本机执行，避免对已失败的服务反复发请求。
            job.model_failed = True
            gaps.append("工具选择模型不可用，已按本地计划执行。")
            return allowed
        if not set(decision.tools) <= set(allowed):
            raise ToolError("拒绝执行白名单外或与当前任务不符的工具。")
        return decision.tools

    def run(self, text: str, context: MatchContext | dict | None = None, *,
            search_online: bool = False, local_only: bool = False) -> AgentResult:
        if self.web:
            self.web.results.clear()
            self.web.request = None
        offline = offline_requested(text)
        local_only = local_only or offline
        current = MatchContext.model_validate(context if context is not None else {})
        try:
            job = route(text, current, self.kb, None if local_only else self.model)
        except ValidationError:
            invalid = IntentResult(intent="other", intents=["other"], need_clarification=True,
                                   clarification_question="输入字段超出范围，请核对对局信息。")
            return AgentResult(intent=invalid, answer=invalid.clarification_question,
                               context=current, stop_reason="clarification")
        state = job.result
        updated = MatchContext.model_validate(state.model_dump(include=set(MatchContext.model_fields)))
        if state.need_clarification:
            answer = state.clarification_question
            if job.model_failed:
                answer += "\n" + "\n".join(job.warnings)
            return AgentResult(intent=state, answer=answer,
                               context=updated, stop_reason="clarification")

        calls, ratings, facts = [], [], {}
        gaps = list(job.warnings)
        pending = _plan(job) if state.need_knowledge else []
        rounds, phase = 0, "lookup"
        reason = "completed"
        try:
            while pending:
                if rounds >= self.max_rounds:
                    gaps.append("已达到工具调用轮数上限，仅展示已核对的资料。")
                    reason = "round_limit"
                    break
                chosen = ([call.tool for call in pending] if local_only
                          else self._choose(job, pending, facts, gaps))
                rounds += 1
                # 一轮是一批相互独立的调用。后续阶段只能读取已经成功返回的结果。
                for call in pending:
                    if call.tool not in chosen:
                        continue
                    result = self.registry.call(call.tool, call.arguments)
                    calls.append(call.tool)
                    if call.tool == "calculate_score":
                        ratings.append(Rating(name=call.label, result=result, reasons=call.reasons))
                    else:
                        facts[call.tool, call.label] = result
                pending = [call for call in pending if call.tool not in chosen]
                if not pending and phase == "lookup":
                    pending = _analysis(job)
                    phase = "analysis"
                elif not pending and phase == "analysis":
                    pending = _scoring(job, facts, gaps, self.kb)
                    phase = "score"
                if not pending and not offline:
                    # 先执行本地查询，缺资料时按当前对话的授权处理。
                    if any(not evidence.lines and evidence.gaps and
                           not any("需要确认" in gap for gap in evidence.gaps)
                           for (tool, _), evidence in facts.items()
                           if tool != "analyze_synergy" or not state.need_scoring):
                        state.need_search = True
                    if self.full_search and not state.need_scoring and (
                            "champion_build" in state.intents and re.search("流派|玩法|怎么玩", text)
                            or "item_build" in state.intents and re.search("搭配|出装|推荐", text)):
                        # 基础技能、物品属性并不能回答流派及装备搭配问题。
                        state.need_search = True
        except ToolError as exc:
            reason = "tool_error"
            gaps.append(str(exc))
        query = None
        if state.need_search and not local_only and reason == "completed" and calls:
            if rounds < self.max_rounds:
                query = _web_query(job, text, self.kb, full=self.full_search)
                if not query:
                    gaps.append("请在「检索与公告」核对服务器、版本和关键词后再查询。")
            else:
                gaps.append("已达到工具调用轮数上限，不能追加联网查询。")
        elif offline and latest_requested(text):
            gaps.append("按要求仅使用本地资料，无法确认最新变动或热修。")
        answer, sources = _render(job, facts, ratings, gaps, reason == "completed")
        web_hits, status = [], ""
        if query and self.full_search:
            topic = scenario(text, job)
            args = query.model_dump()
            args["announcements_only"] = query.announcements_only and topic == "版本更新"
            request = SearchRequest(**args, **self.search_options.model_dump(),
                                    scenario=topic, focus=focus(text))
            local = answer.partition("\n资料来源\n")[0].replace(OFFLINE_NOTICE, "").strip()
            report = research_answer(self.registry, request, None if job.model_failed else self.model,
                                     text, local, self.max_rounds - rounds, self.progress)
            answer, web_hits, status = report.answer, report.hits, report.status
            sources = list(dict.fromkeys([*sources, *(h.url for h in web_hits)]))
            calls.extend(report.calls)
            rounds += len(report.calls)
            query = None
        elif query and search_online is True:
            answer, sources = supplement_answer(self.registry, query, answer, sources)
            calls.append("search_web")
            rounds += 1
            query = None
        analysis = facts.get(("analyze_synergy", ""))
        # 单条查询才有唯一指代。多条结果不能默认拿第一项代替用户选择。
        topics = {e.record.name_cn for e in facts.values() if e.record}
        return AgentResult(intent=state, answer=answer, context=updated, rounds=rounds, calls=calls,
                           topic=next(iter(topics)) if len(topics) == 1 else None,
                           interactions=analysis.lines if analysis else [],
                           sources=sources, ratings=ratings if reason == "completed" else [],
                           stop_reason=reason, web_query=query, web_hits=web_hits, search_status=status)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="离线海斗助手，不发送模型请求")
    parser.add_argument("question")
    parser.add_argument("--intent-only", action="store_true", help="仅打印意图 JSON")
    args = parser.parse_args()
    agent = Agent()
    if args.intent_only:
        print(route(args.question, MatchContext(), agent.kb).result.model_dump_json())
    else:
        print(agent.run(args.question).answer)
