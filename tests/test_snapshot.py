"""验证已归档的国服快照。全程离线，不修改正式资料。"""

import json

import pytest

from src.config import DATA_DIR
from src.knowledge import KnowledgeError, load_knowledge
from src.schemas import MAYHEM

SCOPE = dict(server="CN", patch="26.24")


def rows(name):
    return json.loads((DATA_DIR / f"{name}.json").read_text("utf8"))


@pytest.fixture(scope="module")
def kb():
    return load_knowledge()


def test_release_coverage(kb):
    assert kb.available_scopes == [("CN", "26.24")]
    for name, size in [("champions", 173), ("augments", 238), ("items", 197)]:
        table = rows(name)
        assert len({x["id"] for x in table}) == len(table) == size
        for row in table:
            assert row["mode"] == MAYHEM and row["server"] == "CN"
            assert row["patch"] == "26.24" and row["evidence_ids"]
            assert row["status"] == "active"
            assert not any(x in str(row) for x in ("{{", "@", "fixtures.invalid", "合成测试"))
    assert all(len(c["abilities"]) == 5 and all(" — " in s for s in c["abilities"])
               for c in rows("champions"))
    assert all(i["stats"] or i["effects"] for i in rows("items"))
    assert not any(s.synthetic or not s.checked_at for s in kb.sources.values())
    assert "四选一" in kb.rules


@pytest.mark.parametrize("kind, label, expected", [
    ("champion", "火男", "布兰德"),
    ("champion", "EZ", "伊泽瑞尔"),
    ("item", "金身", "中娅沙漏"),
    ("augment", "法爆", "珠光护手"),
    ("augment", "Surge Field", "电涌力场"),
    ("augment", "潘多拉魔盒", "潘朵拉的盒子"),
])
def test_aliases_and_scope(kb, kind, label, expected):
    hit, = kb.lookup(kind, label, **SCOPE)
    assert hit.record.name_cn == expected
    assert not kb.lookup(kind, label, **SCOPE, mode="ARAM")
    assert not kb.lookup(kind, label, patch="26.23", server="CN")
    assert not kb.lookup(kind, label, patch="26.24", server="NA")


def test_conflicting_sources(kb):
    field, = kb.lookup("augment", "电涌力场", **SCOPE)
    assert field.source.id == "t24"
    assert field.record.cooldown == 60
    assert "召唤师技能" in field.record.description and "终极技能" not in field.record.description
    chain, = kb.lookup("augment", "连锁反应", **SCOPE)
    assert chain.record.tier == "黄金"
    assert not kb.lookup("augment", "尊我为王", **SCOPE)
    assert kb.lookup("item", "金铲铲", **SCOPE)[0].record.availability == "任务奖励"


def test_names_and_aliases_resolve_to_expected_ids(kb):
    for kind in ("augment", "champion", "item"):
        for row in rows(kind + "s"):
            for field in ("name_cn", "name_en"):
                results = kb.lookup(kind, row[field], **SCOPE)
                assert row["id"] in {r.record.id for r in results}, row[field]
    for alias in rows("aliases"):
        results = kb.lookup(alias["kind"], alias["alias"], **SCOPE)
        assert alias["target_id"] in {r.record.id for r in results}, alias
    assert kb.lookup("augment", "罪恶快感", **SCOPE)[0].record.id == "1322"
    assert kb.lookup("augment", "罪恶快感飞弹", **SCOPE)[0].record.id == "3004"


def test_build_samples_keep_their_original_version(kb):
    current = [b for b in kb.builds if b.basis == "individual_holdings"]
    historic = [b for b in kb.builds if b.basis == "ordered_triple"]
    assert len(current) == 173 and all(b.patch == "26.24" for b in current)
    assert len(historic) == 514 and all(b.patch == "26.23" for b in historic)
    assert all(kb.sources[b.source_id].patch == b.patch for b in kb.builds)
    assert {p.patch for p in kb.patches} == {f"26.{n}" for n in range(20, 25)}
    assert all(b.patch != "26.24" for b in kb.balance)


def test_interactions_are_traceable_in_both_directions(kb):
    champ, = kb.lookup("champion", "火男", **SCOPE)
    aug, = kb.lookup("augment", "三重射击", **SCOPE)
    shared = set(kb.related("champion", champ.record)) & set(kb.related("augment", aug.record))
    link, = shared
    assert link.source_id == "t24" and link.relation == "bugfix"
    item, = kb.lookup("item", "心之钢", **SCOPE)
    assert kb.related("item", item.record)[0].augment_id == "1152"


def test_broken_reference_rejected(empty_dir):
    (empty_dir / "sources.json").write_text(json.dumps(rows("sources")), "utf8")
    (empty_dir / "synergies.json").write_text(json.dumps(rows("synergies")[:1]), "utf8")
    with pytest.raises(KnowledgeError, match="联动目标"):
        load_knowledge(empty_dir)
