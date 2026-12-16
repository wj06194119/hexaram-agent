"""底部技能与装备栏的本地图标匹配。只给出供核对的建议，不读取游戏进程。"""

import base64
import json
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from PIL import Image

from src.config import DATA_DIR

INDEX = DATA_DIR.parent / "vision" / "hud.json"
SIZE = 14
FEATURES = 256
# 以屏幕底边中点为原点，单位为 1080 高度下的像素，分辨率和界面缩放另算。
SKILLS = [(-135 + 45 * i, 69, 19) for i in range(4)]
SLOTS = [(x, y, 13) for y in (76, 44) for x in (128, 161, 193)]


@dataclass(frozen=True)
class HudResult:
    champion: str | None = None
    slots: tuple[str | None, ...] = ()

    @property
    def items(self):
        return [name for name in self.slots if name]


@lru_cache(maxsize=1)
def _projection():
    # 固定随机投影只保留可比较的特征，不在正式数据中存放原始图标或截图。
    return np.random.default_rng(2624).standard_normal((SIZE * SIZE * 3, FEATURES), dtype=np.float32)


def fingerprints(patches, kind):
    pixels = np.stack(patches).astype(np.float32)
    y, x = np.ogrid[:SIZE, :SIZE]
    # 屏蔽技能快捷键、蓝耗、物品层数和边缘装饰。
    mask = (x + y < 21) if kind == "item" else (abs(x - y) < 8)
    valid = pixels[:, mask].std(axis=1).mean(axis=1) > 5
    pixels -= pixels[:, mask].mean(axis=(1, 2))[:, None, None, None]
    pixels[:, ~mask] = 0
    vec = pixels.reshape(len(patches), -1) @ _projection()
    vec[~valid] = 0
    return vec / np.maximum(np.linalg.norm(vec, axis=1, keepdims=True), 1e-6)


@lru_cache(maxsize=1)
def _banks():
    data = json.loads(INDEX.read_text("utf8"))
    if data["scope"] != ["CN", "26.24"] or data["format"] != 1:
        raise ValueError("图标索引版本不匹配")
    result = {}
    for kind, rows in data["features"].items():
        blobs = [base64.b64decode(value, validate=True) for value in rows.values()]
        bank = np.frombuffer(b"".join(blobs), np.int8).reshape(len(rows), -1, FEATURES)
        bank = bank.astype(np.float32)
        bank /= np.maximum(np.linalg.norm(bank, axis=2, keepdims=True), 1e-6)
        result[kind] = (tuple(rows), bank)
    return result


def _patches(image, slots, scales, shifts):
    patches = []
    for scale in scales:
        for x, y, radius in slots:
            for dx, dy in shifts:
                # 小分辨率下取整会偏半个像素，按浮点边界直接重采样。
                cx = image.width / 2 + (x + dx) * scale
                cy = image.height - (y + dy) * scale
                r = radius * scale
                box = (cx - r, cy - r, cx + r, cy + r)
                patches.append(np.asarray(image.resize((SIZE, SIZE), Image.Resampling.LANCZOS, box=box)))
    return patches


def _scores(image, kind, scales, shifts, bank):
    slots = SKILLS if kind == "champion" else SLOTS
    patches = _patches(image, slots, scales, shifts)
    probes = fingerprints(patches, kind).reshape(len(scales), len(slots), len(shifts), FEATURES)
    scores = np.einsum("nsdf,msf->nsdm", probes, bank)
    return scores.max(axis=2)


def _hero(scores):
    # 同一缩放下的数个技能须共同支持一个英雄。死亡、皮肤和倒计时会干扰头像。
    combined = scores.mean(axis=1)
    best = combined.max(axis=0)
    hero, second = best.argsort()[-2:][::-1]
    scale = combined[:, hero].argmax()
    row = scores[scale]
    votes = (row.argmax(axis=1) == hero) & (row[:, hero] >= .50)
    if best[hero] >= .56 and best[hero] - best[second] >= .10 and votes.sum() >= 2:
        return hero, scale
    return None, None


def _items(scores, hero_scale):
    # 六格共用一个网格。独立搜索每格的最佳缩放会把饰品和空格边框误识别成装备。
    top = np.partition(scores, -2, axis=2)
    peak, gap = top[:, :, -1], top[:, :, -1] - top[:, :, -2]
    reliable = (peak >= .68) & (gap >= .10)
    support = (reliable * peak).sum(axis=1)
    if hero_scale is not None:
        support[np.abs(np.arange(len(scores)) - hero_scale) > 2] = 0
    scale = support.argmax()
    if not support[scale] or (hero_scale is None and reliable[scale].sum() < 2):
        return [None] * 6
    return [s.argmax() if ok else None for s, ok in zip(scores[scale], reliable[scale])]


def identify(image: Image.Image, kb, server: str, patch: str) -> HudResult:
    if ((server.upper(), patch) != ("CN", "26.24") or image.width < max(800, image.height)
            or image.height < 480):
        return HudResult()
    try:
        banks = _banks()
    except (OSError, KeyError, ValueError):
        return HudResult()
    heroes, hero_bank = banks["champion"]
    items, item_bank = banks["item"]
    scales = np.arange(65, 136, 1) * image.height / 108000
    shifts = [(0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)]
    hero, scale = _hero(_scores(image, "champion", scales, shifts, hero_bank))
    slots = _items(_scores(image, "item", scales, shifts, item_bank), scale)
    names = {(kind, row.id): row.name_cn for kind, row in kb.active_records(server, patch)}
    return HudResult(
        names.get(("champion", heroes[hero])) if hero is not None else None,
        tuple(names.get(("item", items[i])) if i is not None else None for i in slots),
    )
