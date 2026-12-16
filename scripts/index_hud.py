"""离线生成 26.24 技能与装备识别索引。输入来自项目缓存中的同版 Data Dragon。"""

import base64
import hashlib
import json
from functools import lru_cache

import numpy as np
from PIL import Image

from src.knowledge.hud import INDEX, SIZE, fingerprints
from scripts.rebuild_snapshot import CACHE, DATA, SOURCES, read


def build():
    hashes = {}

    @lru_cache(maxsize=None)
    def sheet(name):
        path = CACHE / name
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        with Image.open(path) as img:
            return img.convert("RGB")

    def icon(info):
        x, y = info["x"], info["y"]
        tile = sheet(info["sprite"]).crop((x, y, x + info["w"], y + info["h"]))
        return np.asarray(tile.resize((SIZE, SIZE), Image.Resampling.LANCZOS))

    features = {}
    for kind, key in (("champion", "zh_CNchampionFull"), ("item", "zh_CNitem")):
        if hashlib.sha256((CACHE / key).read_bytes()).hexdigest() != SOURCES[key]["sha256"]:
            raise ValueError("基础数据校验失败")
        data = read(key)["data"]
        if kind == "champion":
            data = {c["key"]: c for c in data.values()}
        ids, tiles = [], []
        for row in json.loads((DATA / "processed" / f"{kind}s.json").read_text("utf8")):
            if (row["server"], row["patch"], row["status"]) != ("CN", "26.24", "active"):
                continue
            ids.append(row["id"])
            record = data[row["id"]]
            blocks = record["spells"] if kind == "champion" else [record]
            tiles.extend(icon(block["image"]) for block in blocks)
        vectors = fingerprints(tiles, kind).reshape(len(ids), -1)
        quantized = np.round(vectors * 400).clip(-127, 127).astype(np.int8)
        features[kind] = {k: base64.b64encode(v.tobytes()).decode("ascii")
                          for k, v in zip(ids, quantized, strict=True)}
    return dict(format=1, scope=["CN", "26.24"], features=features, sha256=hashes,
                source="https://ddragon.leagueoflegends.com/cdn/16.24.1/img/sprite/")


if __name__ == "__main__":
    result = build()
    INDEX.parent.mkdir(exist_ok=True)
    INDEX.write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
    print({k: len(v) for k, v in result["features"].items()})
