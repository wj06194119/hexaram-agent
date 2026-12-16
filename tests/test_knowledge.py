"""查询只依赖独立的合成 fixtures。"""

import pytest

from src.knowledge import load_knowledge
from src.schemas import Augment, Champion, Item, MAYHEM

SCOPE = {"server": "TEST-A", "patch": "test-1.10"}


@pytest.mark.parametrize(
    "kind, name, model, method, target",
    [
        ("augment", "测试方块甲", Augment, "name", "synthetic-a"),
        ("augment", "  ＴｅｓＴ  BLOCK alpha ", Augment, "name", "synthetic-a"),
        ("augment", "甲块", Augment, "alias", "synthetic-a"),
        ("augment", "外部甲", Augment, "alias", "synthetic-a"),
        ("champion", "测试角色丙", Champion, "name", "synthetic-c"),
        ("champion", "角色丙", Champion, "alias", "synthetic-c"),
        ("item", "Test Object Delta", Item, "name", "synthetic-d"),
        ("item", "外部丁", Item, "alias", "synthetic-d"),
    ],
)
def test_lookup_and_trace_source(knowledge, kind, name, model, method, target):
    # 正式名称与另一条记录的别名相同时，正式名称优先。
    hit, = knowledge.lookup(kind, name, **SCOPE, fuzzy=True)
    assert isinstance(hit.record, model)
    assert hit.record.id == target
    assert hit.matched_by == method
    assert hit.source.id == "fixture-source"
    assert hit.source.synthetic
    assert hit.record.source_url == hit.source.url
    assert hit.record.verified_at.isoformat() == "2020-01-01"


def test_ambiguous_alias_is_not_guessed(knowledge):
    results = knowledge.lookup("augment", "共享别名", **SCOPE)
    assert {m.record.id for m in results} == {"synthetic-a", "synthetic-b"}


@pytest.mark.parametrize("name", ["", "   ", "完全未知", "外部丁", "其他模式专用", "乙服专用", "旧版专用"])
def test_no_unrelated_matches(knowledge, name):
    assert knowledge.lookup("augment", name, **SCOPE) == []


def test_fuzzy_is_optional_and_scoped(knowledge):
    assert not knowledge.lookup("augment", "Test Block Alpa", **SCOPE)
    guesses = knowledge.lookup("augment", "Test Block Alpa", **SCOPE, fuzzy=True)
    assert guesses[0].matched_name == "Test Block Alpha"
    assert all(m.matched_by == "fuzzy" and m.record.mode == MAYHEM for m in guesses)
    assert all(m.record.server == "TEST-A" and m.record.patch == "test-1.10" for m in guesses)
    assert not knowledge.lookup("augment", "完全未知", **SCOPE, fuzzy=True)


@pytest.mark.parametrize("status", ["disabled", "removed", "unverified"])
def test_inactive_records_are_excluded_by_default(knowledge, status):
    name = status + "别名"
    assert not knowledge.lookup("augment", name, **SCOPE, fuzzy=True)
    hit, = knowledge.lookup("augment", name, **SCOPE, status=status)
    assert hit.record.status == status


def test_mode_isolation_even_when_requested(knowledge):
    for mode in ["OTHER_TEST_MODE", "ARAM"]:
        assert not knowledge.lookup("augment", "测试方块甲", mode=mode, **SCOPE, fuzzy=True)
    hit, = knowledge.lookup("augment", "测试方块甲", **SCOPE)
    assert hit.record.mode == MAYHEM


def test_versions_are_exact_and_aliases_do_not_leak(knowledge):
    old = {"server": "TEST-A", "patch": "test-1.1"}
    hit, = knowledge.lookup("augment", "测试方块甲", **old)
    assert hit.record.patch == "test-1.1"
    assert "旧版专用" in hit.record.aliases
    assert not knowledge.lookup("augment", "外部甲", **old)
    assert not knowledge.lookup("augment", "测试方块甲", server="TEST-A", patch="test-1")


def test_server_isolation(knowledge):
    hit, = knowledge.lookup("augment", "测试方块甲", server="test-b", patch="test-1.10")
    assert hit.record.server == "TEST-B"
    assert "乙服专用" in hit.record.aliases
    assert not knowledge.lookup("augment", "外部甲", server="TEST-B", patch="test-1.10")
    assert not knowledge.lookup("augment", "测试方块甲", server="TEST-C", patch="test-1.10")


def test_empty_knowledge_has_no_fallback(empty_dir):
    empty = load_knowledge(empty_dir)
    assert empty.available_scopes == []
    assert not empty.lookup("augment", "测试方块甲", **SCOPE)
