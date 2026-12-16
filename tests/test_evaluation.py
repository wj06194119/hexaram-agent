"""评估回归直接调用 Agent，不读取已保存的通过率。"""

from typing import get_args

import pytest

from evaluation.run import check_case, evaluate, read_questions
from evaluation.review import render
from src.agent import Agent
from src.config import Settings
from src.knowledge import load_knowledge
from src.router import Intent


@pytest.fixture(scope="module")
def suite():
    kb = load_knowledge()
    cases = read_questions(kb)
    assert {case.expected_intent for case in cases} == set(get_args(Intent))
    return kb, {case.id: case for case in cases}


@pytest.mark.parametrize("qid", [f"HA{i:02d}" for i in range(1, 41)])
def test_question(suite, qid):
    kb, cases = suite
    row = evaluate(cases[qid], kb)
    assert not row["problems"], (qid, row["problems"])


def test_checker_rejects_wrong_facts_tools_or_citations(suite):
    kb, cases = suite
    case = cases["HA01"]
    result = Agent(kb, settings=Settings()).run(case.question)
    wrong = result.model_copy(update={"sources": [], "answer": "无资料", "calls": []})
    assert set(check_case(case, wrong, kb)) == {"来源", "工具", "回答要点"}


def test_offline_review_displays_real_result_and_escapes_content(suite):
    kb, cases = suite
    case = cases["HA01"]
    row = evaluate(case, kb)
    row["actual"]["answer"] += "<script>test</script>"
    html = render([case], dict(results=[row], total=1, passed=1, time_utc="test"), kb)
    assert "技能伤害有机会暴击" in html and "get_augment_info" in html
    assert "&lt;script&gt;test&lt;/script&gt;" in html and "<script>test</script>" not in html
