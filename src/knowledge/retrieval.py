"""本地检索增强问答。只从命中的资料片段抽取内容，不生成新的机制或数值。"""

import math
import re
from collections import Counter
from functools import lru_cache
from unicodedata import normalize

from pydantic import BaseModel, ConfigDict

from src.schemas import MAYHEM, Augment, Champion, outside_mayhem
from .query import KnowledgeBase


class Passage(BaseModel):
    model_config = ConfigDict(frozen=True)
    key: str
    title: str
    text: str
    source: str
    url: str
    checked: str
    server: str
    patch: str


def _documents(kb, server, patch):
    scope = (MAYHEM.casefold(), server.casefold(), patch)

    def make(key, title, text, source, verified, aliases=()):
        doc = Passage(key=key, title=title, text=text, source=source.title, url=str(source.url),
                      checked=str(verified), server=server, patch=patch)
        return doc, aliases

    for kind, row in kb.active_records(server, patch):
        body = [row.description]
        if isinstance(row, Augment):
            body.extend(row.trigger_conditions)
            body.extend(row.restrictions)
            if row.cooldown is not None:
                cd = f"{row.cooldown:g} 秒" if isinstance(row.cooldown, float) else row.cooldown
                body.append(f"冷却时间 {cd}")
        if isinstance(row, Champion):
            body.extend(row.abilities)
        yield make(f"{kind}/{row.id}", row.name_cn, " · ".join(body),
                   kb.source_for(row), row.verified_at, (row.name_en, *row.aliases))
    for note in (*kb.patches, *kb.balance):
        if note.scope_key != scope:
            continue
        hero_id = getattr(note, "champion_id", None)
        title = kb.name_of("champion", hero_id) + " · 英雄调整" if hero_id else "版本公告"
        for i, change in enumerate(note.changes):
            yield make(f"patch/{note.source_id}/{hero_id or 'all'}/{i}", title, change,
                       kb.sources[note.source_id], note.verified_at)
    for i, link in enumerate(kb.interactions):
        if link.scope_key == scope:
            title = kb.name_of("augment", link.augment_id) + " × " + kb.name_of(link.target_kind, link.target_id)
            prefix = "修复记录，不代表正向联动。 " if link.relation == "bugfix" else ""
            yield make(f"interaction/{i}", title, prefix + link.description,
                       kb.sources[link.source_id], link.verified_at)
    # 规则文件只归属已核验的国服快照，不向其他版本借用。
    if server.upper() == "CN" and patch == "26.24" and "wiki" in kb.sources:
        section = kb.rules.split("## 如何选择强化")[-1].split("## ")[0]
        for i, line in enumerate(section.splitlines()):
            if line.startswith("- "):
                source = kb.sources["wiki"]
                yield make(f"rules/{i}", "模式规则", line[2:], source, source.checked_at)


def _normal(text):
    text = normalize("NFKC", text).casefold()
    for word in ("普通攻击", "攻击距离", "普攻距离", "攻击射程"):
        text = text.replace(word, "普攻" if word == "普通攻击" else "普攻射程")
    return text.replace("普攻普攻", "普攻")


def _terms(text):
    for word in re.findall(r"[a-z0-9.]+|[\u3400-\u9fff]+", _normal(text)):
        if word.isascii():
            yield word
        else:
            for i in range(len(word) - 1):
                yield word[i:i+2]


@lru_cache(maxsize=6)
def _index(kb, server, patch):
    # 只缓存公开材料，不缓存用户输入。
    entries, df = [], Counter()
    for doc, aliases in _documents(kb, server, patch):
        names = {_normal(x) for x in (doc.title, *aliases)}
        counts = Counter(_terms(doc.title + " " + doc.text + " " + " ".join(aliases)))
        df.update(counts.keys())
        entries.append((doc, names, counts, counts.total()))
    avg = sum(row[-1] for row in entries) / max(1, len(entries))
    return entries, df, avg or 1


def retrieve(kb: KnowledgeBase, query: str, server: str, patch: str, limit: int = 5,
             kind: str | None = None):
    if outside_mayhem(query):
        return []
    scope_patch = re.search(r"(\d{1,3}\.\d{1,3})", query)
    if scope_patch and scope_patch[1] != patch:
        return []
    if ("国服" in query and server.upper() != "CN") or ("全球" in query and server.upper() != "GLOBAL"):
        return []
    if re.search("美服|韩服|台服|欧服|手游", query):
        return []
    cleaned = re.sub(r"海克斯大乱斗|海斗助手|知识库|检索|联网搜索|请问|有哪些|哪些|可以|能够|什么|怎么|如何|查询|国服|强化|装备|英雄|版本|\d+\.\d+", " ", query)
    cleaned = cleaned.strip(" ：:？?。")
    if re.search("几级|多少级|第几轮", query) and re.search("强化|解锁", query):
        cleaned = "模式规则 解锁"
    target = kind or next((key for word, key in (("强化", "augment"), ("英雄", "champion"), ("装备", "item"))
                          if re.search("哪些" + word, query)), None)
    terms = set(_terms(cleaned))
    entries, df, avg = _index(kb, server, patch)
    results = []
    for doc, names, counts, length in entries:
        if target and not doc.key.startswith(target + "/"):
            continue
        exact = _normal(query.strip()) in names or _normal(cleaned.strip()) in names
        common = terms.intersection(counts)
        # 短问题允许一处匹配，长问题拒绝只有零散重叠的片段。
        if not exact and (not common or len(common) < len(terms) * .35):
            continue
        score = 1000 if exact else 0
        for term in common:
            freq = counts[term]
            idf = math.log(1 + (len(entries) - df[term] + .5) / (df[term] + .5))
            score += idf * freq * 2.2 / (freq + 1.2 * (.25 + .75 * length / avg))
        results.append((score, doc))
    results.sort(key=lambda hit: (-hit[0], hit[1].key))
    if not results:
        return []
    return [doc for score, doc in results[:limit] if score >= results[0][0] * .25]
