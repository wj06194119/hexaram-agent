"""用合成图块验证识别算法，不保存玩家截图，也不发送网络请求。"""

from io import BytesIO

import httpx
import numpy as np
import pytest
from PIL import Image
from streamlit.testing.v1 import AppTest

from src import config, extensions_view
from src.knowledge import hud, load_knowledge
from src.tools import ToolError, create_registry
from src.tools.extensions import Extensions


@pytest.fixture(scope="module")
def kb():
    return load_knowledge()


def test_release_index_scope_and_empty_image(kb):
    banks = hud._banks()
    for kind, count, width in [("champion", 173, 4), ("item", 197, 1)]:
        ids, vectors = banks[kind]
        assert set(ids) == {r.id for k, r in kb.active_records("CN", "26.24") if k == kind}
        assert vectors.shape == (count, width, hud.FEATURES)
    blank = Image.new("RGB", (1920, 1080), (10, 25, 35))
    result = hud.identify(blank, kb, "CN", "26.24")
    assert not result.champion and not result.items
    with pytest.raises(ToolError):
        create_registry(kb).call("identify_hud", {"image": b"broken", "server": "CN", "patch": "26.24"})


@pytest.fixture
def synthetic_hud(monkeypatch):
    rng = np.random.default_rng(19)
    image = Image.new("RGB", (1920, 1080))
    banks = {}
    for kind, ids, positions in [("champion", ("81", "63"), hud.SKILLS),
                                ("item", ("1036", "1042"), hud.SLOTS[:1])]:
        tiles = rng.integers(0, 255, (2 * len(positions), 14, 14, 3), dtype=np.uint8)
        banks[kind] = ids, hud.fingerprints(tiles, kind).reshape(2, len(positions), -1)
        for i, (x, y, radius) in enumerate(positions):
            dim = Image.fromarray(tiles[i] // 2).resize((radius * 2, radius * 2))
            image.paste(dim, (960 + x - radius, 1080 - y - radius))
    monkeypatch.setattr(hud, "_banks", lambda: banks)
    return image


def test_scaled_hud_and_missing_slots(kb, synthetic_hud):
    for size in [(1920, 1080), (1280, 720), (2560, 1440)]:
        result = hud.identify(synthetic_hud.resize(size), kb, "CN", "26.24")
        assert result.champion == "伊泽瑞尔"
        assert result.slots == ("长剑", None, None, None, None, None)
    assert not hud.identify(synthetic_hud, kb, "CN", "26.23").items
    assert not hud.identify(synthetic_hud, kb, "NA", "26.24").champion


def test_no_decision_from_single_spell_or_ambiguous_items():
    scores = np.zeros((1, 4, 3))
    scores[0, 0, 1] = 1
    assert hud._hero(scores) == (None, None)
    scores[:] = .85
    assert hud._hero(scores) == (None, None)
    assert not any(i is not None for i in hud._items(np.full((1, 6, 3), .88), 0))


def test_upload_before_cloud_and_merge(synthetic_hud, monkeypatch):
    cfg = config.Settings(enable_vision=True, vision_model="test", llm_base_url="https://mock.invalid",
                          llm_api_key="mock-only")
    sent = []

    def handler(request):
        sent.append(request)
        fields = dict(champion=None, items=[], candidate_augments=["灵巧", "珠光护手", "大力"],
                      owned_augments=[], uncertain_fields=["champion", "items"])
        if len(sent) == 2:
            fields.update(champion="布兰德", items=["短剑"], candidate_augments=[])
        import json
        return httpx.Response(200, json={"choices": [{"index": 0, "finish_reason": "stop",
            "message": {"role": "assistant", "content": json.dumps(fields)}}]})

    monkeypatch.setattr(config, "load_settings", lambda: cfg)
    monkeypatch.setattr(extensions_view, "Extensions", lambda *a, **kw: Extensions(
        cfg, mock_transport=httpx.MockTransport(handler)))
    buffer = BytesIO()
    synthetic_hud.save(buffer, format="PNG")
    page = AppTest.from_file(str(config.ROOT / "app.py"), default_timeout=20).run()
    page.file_uploader[0].set_value(("synthetic.png", buffer.getvalue(), "image/png")).run()
    assert not page.exception and not sent
    assert page.text_input(key="scan_champion").value == "伊泽瑞尔"
    assert page.text_input(key="scan_items").value == "长剑"
    for count in [1, 2]:
        page.button(key="vision_send").click().run()
        assert not page.exception and len(sent) == count
        assert page.text_input(key="scan_champion").value == "伊泽瑞尔"
        assert page.text_input(key="scan_items").value == "长剑"
        assert page.text_input(key="scan_candidate_augments").value == "灵巧、珠光护手、大力"
        assert page.session_state.match.context.champion is None
    assert any("模型读数" in t.value for t in page.text)
    page.file_uploader[0].clear().run()
    assert not page.exception and not page.text_input(key="scan_champion").value
    assert not page.text_input(key="scan_items").value and "scan_hud" not in page.session_state
