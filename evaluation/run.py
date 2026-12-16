"""在项目根目录运行 python -m evaluation.run。只使用本地资料和故障模拟。"""

import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from evaluation.review import render
from src.agent import Agent, ToolChoice, can_rank
from src.config import Settings
from src.knowledge import load_knowledge
from src.llm import LLMTimeoutError
from src.router import Intent, IntentResult, MatchContext
from src.schemas import Text
from src.tools import ALLOWED_TOOLS
from src.tools.scoring import DISCLAIMER

FOLDER = Path(__file__).resolve().parent
QUESTIONS = FOLDER / "questions.jsonl"


class Checks(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    contains: list[Text] = Field(min_length=1)
    exclude: list[Text] = Field(default_factory=list)
    stop: Literal["completed", "clarification", "tool_error"] = "completed"
    mock: Literal["timeout", "unauthorized", "local"] = "local"
    state: dict = Field(default_factory=dict)
    flags: dict = Field(default_factory=dict)
    count: int = Field(default=0, ge=0, le=4)
    top: str | None = None
    scores: dict[str, float | None] = Field(default_factory=dict)


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=r"^HA\d{2}$")
    type: Text
    difficulty: Literal["基础", "进阶", "挑战"]
    question: Text
    context: dict
    expected_intent: Intent
    expected_tools: list[Text]
    expected_behavior: Checks
    reference_answer: Text
    answerable: bool
    sources: list[Text]


def read_questions(kb):
    cases = [Question.model_validate_json(line) for line in QUESTIONS.read_text("utf8").splitlines()]
    if len(cases) != 40 or len({c.id for c in cases}) != 40 or len({c.question for c in cases}) != 40:
        raise ValueError("题库需有 40 道不同的问题和唯一编号")
    for case in cases:
        MatchContext.model_validate(case.context)
        check = case.expected_behavior
        if (not set(case.sources) <= kb.sources.keys()
                or not set(case.expected_tools) <= ALLOWED_TOOLS
                or not check.state.keys() <= MatchContext.model_fields.keys()
                or not check.flags.keys() <= IntentResult.model_fields.keys()):
            raise ValueError(f"{case.id} 使用了未登记的来源、工具或字段")
    return cases


class Fault:
    """两种负向测试都经过真实路由和工具循环，模拟对象不提供游戏答案。"""
    def __init__(self, mode):
        self.mode = mode

    def complete_structured(self, question, schema):
        if self.mode == "timeout":
            raise LLMTimeoutError("模拟超时")
        if schema is IntentResult:
            return IntentResult(intent="augment_query", intents=["augment_query"])
        return ToolChoice(tools=["unregistered_test_tool"])


def check_case(case, result, kb):
    check = case.expected_behavior
    problems = []
    answer = result.answer.partition("\n资料来源\n")[0]
    if case.expected_intent != result.intent.intent:
        problems.append("意图")
    if set(case.expected_tools) != set(result.calls) or result.rounds > 5:
        problems.append("工具")
    if result.stop_reason != check.stop or result.intent.need_clarification != (check.stop == "clarification"):
        problems.append("终止条件")
    if not all(t in answer for t in check.contains) or any(t in answer for t in check.exclude):
        problems.append("回答要点")
    for data, expected in [(result.context, check.state), (result.intent, check.flags)]:
        for key, value in expected.items():
            if getattr(data, key) != value:
                problems.append("字段 " + key)
    urls = {str(s.url): s.id for s in kb.sources.values()}
    observed = {urls.get(url) for url in result.sources}
    if (None in observed or not set(case.sources) <= observed or (not case.sources and observed)
            or any(url not in result.answer for url in result.sources)):
        problems.append("来源")
    scores = {r.name: r.result.score for r in result.ratings}
    if (len(scores) != check.count or result.calls.count("calculate_score") != check.count
            or any(k not in scores or scores[k] != value for k, value in check.scores.items())):
        problems.append("评分")
    if check.count:
        if (DISCLAIMER not in answer or (check.top and
                (not can_rank(result.ratings) or not scores or next(iter(scores)) != check.top))):
            problems.append("推荐")
        for r in result.ratings:
            weights = r.result.weights
            if set(weights) != set(r.result.dimensions.model_dump(exclude_none=True)) or (
                abs(sum(weights.values()) - (1 if weights else 0)) > 1e-8
            ):
                problems.append("有效权重")
    if not case.answerable and (scores or "优先考虑" in answer):
        problems.append("越界作答")
    return problems


def evaluate(case, kb):
    mode = case.expected_behavior.mock
    # 显式空设置，避免读取本机 .env 或为测试初始化真实客户端。
    agent = Agent(kb, settings=Settings(), model=Fault(mode) if mode != "local" else None)
    result = agent.run(case.question, case.context)
    return {"id": case.id, "problems": check_case(case, result, kb),
            "actual": result.model_dump(mode="json")}


def main():
    kb = load_knowledge()
    cases = read_questions(kb)
    results = []
    for case in cases:
        try:
            row = evaluate(case, kb)
        except Exception as exc:
            # 保留异常类别，继续跑完剩余题目。异常正文可能含外部服务细节。
            row = {"id": case.id, "problems": ["异常 " + type(exc).__name__], "actual": None}
        results.append(row)
        if row["problems"]:
            print(case.id, case.question, row["problems"])
    passed = sum(not r["problems"] for r in results)
    output = dict(time_utc=datetime.now(timezone.utc).isoformat(),
                  questions_sha256=hashlib.sha256(QUESTIONS.read_bytes()).hexdigest(),
                  total=len(cases), passed=passed, failures=dict(Counter(
                      issue for r in results for issue in r["problems"])), results=results)
    (FOLDER / "results.json").write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n",
                                        encoding="utf8")
    (FOLDER / "review.html").write_text(render(cases, output, kb), encoding="utf8")
    print(f"{passed}/{len(cases)} passed")
    return int(passed != len(cases))


if __name__ == "__main__":
    raise SystemExit(main())
