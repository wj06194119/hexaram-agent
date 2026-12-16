"""用临时目录中的副本检查坏数据，不更改固定样例或正式 JSON。"""

import json
import shutil

import pytest

from src.knowledge import KnowledgeError, load_knowledge, loader


@pytest.fixture
def data_dir(tmp_path, fixture_dir):
    return shutil.copytree(fixture_dir, tmp_path / "copy")


def test_synthetic_requires_explicit_test_directory(fixture_dir, monkeypatch):
    with pytest.raises(KnowledgeError, match="合成"):
        load_knowledge(fixture_dir)
    monkeypatch.setattr(loader, "DATA_DIR", fixture_dir)
    with pytest.raises(KnowledgeError, match="合成"):
        load_knowledge(fixture_dir, allow_synthetic=True)


def test_missing_file(tmp_path):
    with pytest.raises(KnowledgeError, match="sources.json"):
        load_knowledge(tmp_path)


@pytest.mark.parametrize("contents", ["{", "null", "{}", "[42]", '["bad"]'])
def test_bad_json(empty_dir, contents):
    (empty_dir / "items.json").write_text(contents, encoding="utf-8")
    with pytest.raises(KnowledgeError, match="items.json"):
        load_knowledge(empty_dir)


def test_duplicate_json_field(empty_dir):
    path = empty_dir / "augments.json"
    path.write_text('[{"patch":"a","patch":"b"}]', encoding="utf-8")
    with pytest.raises(KnowledgeError, match="重复"):
        load_knowledge(empty_dir)


def test_timestamp_with_timezone(data_dir):
    path = data_dir / "augments.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows[0]["verified_at"] = "2020-01-01T00:00:00+08:00"
    path.write_text(json.dumps(rows), encoding="utf-8-sig")
    kb = load_knowledge(data_dir, allow_synthetic=True)
    hit, = kb.lookup("augment", "外部甲", server="TEST-A", patch="test-1.10")
    assert hit.record.verified_at.isoformat() == rows[0]["verified_at"]


@pytest.mark.parametrize(
    "table, changes, expected",
    [
        ("augments", {"name_cn": "  "}, "name_cn"),
        ("augments", {"patch": 1.1}, "patch"),
        ("augments", {"status": "unknown"}, "status"),
        ("augments", {"verified_at": None}, "verified_at"),
        ("augments", {"verified_at": 20261215}, "verified_at"),
        ("augments", {"verified_at": "20261215"}, "verified_at"),
        ("augments", {"verified_at": "2020-01-01T00:00:00"}, "verified_at"),
        ("augments", {"verified_at": "2020-02-31"}, "verified_at"),
        ("augments", {"cooldown": -1}, "cooldown"),
        ("augments", {"source_url": "https://missing.invalid/"}, "source_url"),
        ("champions", {"abilities": "单个字符串"}, "abilities"),
        ("items", {"unexpected": "多余字段"}, "unexpected"),
        ("sources", {"url": "file:///local"}, "url"),
        ("aliases", {"patch": "test-wrong"}, "同范围"),
    ],
)
def test_invalid_row(data_dir, table, changes, expected):
    path = data_dir / f"{table}.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows[0].update(changes)
    path.write_text(json.dumps(rows), encoding="utf-8-sig")
    with pytest.raises(KnowledgeError, match=expected) as error:
        load_knowledge(data_dir, allow_synthetic=True)
    assert path.name in str(error.value) and "第 1 条" in str(error.value)


@pytest.mark.parametrize("table", ["sources", "augments", "items", "champions"])
def test_duplicate_identity_fails(data_dir, table):
    path = data_dir / f"{table}.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps([*rows, rows[0]]), encoding="utf-8")
    with pytest.raises(KnowledgeError, match="唯一|重复"):
        load_knowledge(data_dir, allow_synthetic=True)
