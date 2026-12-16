"""重建国服 26.24 数据预览。只读取登记来源，不覆盖正式知识库。"""

import argparse
import hashlib
import json
import re
from pathlib import Path

import httpx

DATA = Path(__file__).resolve().parents[1] / "data"
CACHE = DATA / "raw" / "cache"
MANIFEST = json.loads((DATA / "processed" / "sources.json").read_text("utf8"))
SOURCES = {source["id"]: source for source in MANIFEST}
SCOPE = {"server": "CN", "mode": "ARAM: Mayhem", "patch": "26.24"}
CHECKED = "2026-12-15"
FILES = {
    "zh_CNchampionFull", "en_USchampionFull", "zh_CNitem", "en_USitem", "hero",
    "zh_cncherry-augments", "defaultcherry-augments", "kiwi", "heroes", "augments",
    "ghaug", "hero_item_holdings", "hero_items", "item_metadata", "builds", "tagdata",
}


def read(key):
    return json.loads((CACHE / key).read_text("utf8"))


def verify(download):
    CACHE.mkdir(parents=True, exist_ok=True)
    for key in sorted(FILES):
        path = CACHE / key
        source = SOURCES[key]
        if download and not path.exists():
            for attempt in range(2):
                try:
                    response = httpx.get(source["url"], timeout=30, follow_redirects=True)
                    response.raise_for_status()
                    if hashlib.sha256(response.content).hexdigest() != source["sha256"]:
                        raise ValueError(f"{key} 已更新，请重新核对版本，不能混用数据。")
                    path.write_bytes(response.content)
                    break
                except httpx.HTTPError:
                    if attempt:
                        raise
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != source["sha256"]:
            raise ValueError(f"缓存缺失或已变化：{key}。缺失时可使用 --download 补齐。")
    if read("tagdata")["patch"] != "16.24" or read("tagdata")["mode"] != "normal":
        raise ValueError("样本版本或队列错误")


def entity(key, cn, en, main, *evidence):
    return dict(**SCOPE, id=key, name_cn=cn, name_en=en, aliases=[], status="active",
                source_url=SOURCES[main]["url"], evidence_ids=list(evidence), verified_at=CHECKED)


def alias_rows(kind, row, labels):
    existing = {row["name_cn"].casefold(), row["name_en"].casefold()}
    for label in labels:
        text = label.strip()
        if text and text.casefold() not in existing:
            existing.add(text.casefold())
            yield dict(**SCOPE, kind=kind, target_id=row["id"], alias=text)


def terms(text):
    # 保留机制词索引，避免把共享英雄资料中的其他模式数值当作海斗修正。
    words = ("物理伤害 魔法伤害 真实伤害 范围伤害 持续伤害 击飞 击退 压制 定身 禁锢 沉默 "
             "减速 魅惑 嘲讽 恐惧 晕眩 眩晕 致盲 睡眠 缴械 护盾 治疗 回复生命 恢复生命 "
             "冲刺 闪烁 跃向 传送 潜行 隐形 隐身 伪装 无法被选取 免疫 无敌 复活 "
             "攻击特效 普通攻击 暴击 攻击速度 移动速度 攻击距离 叠加 层数 冷却时间 "
             "标记 额外伤害 斩杀 法术强度 攻击力 护甲 魔法抗性 法力值 视野 召唤 减伤 "
             "引导 蓄力 弹射 突进 穿透 灼烧 流血 最大生命值 额外生命值 生命偷取").split()
    return [w for w in words if w in text]


# 按本版 championFull 的被动和四个技能逐一复核。不能用“召唤”二字
# 判断是否有作战单位，也不能从持有样本缺失反推没有召唤物。
COMBAT_SUMMONS = {
    "Annie": ["提伯斯"], "Azir": ["黄沙士兵"], "Elise": ["小蜘蛛"],
    "Heimerdinger": ["炮台"], "Illaoi": ["触手"], "Ivern": ["小菊"],
    "Malzahar": ["虚灵"], "Maokai": ["树苗"], "Naafiri": ["狗群伙伴"],
    "Shaco": ["惊吓魔盒"], "Yorick": ["雾行者", "迷雾室女"], "Zyra": ["植物"],
    "Brand": [], "Ezreal": [], "Lux": [], "MissFortune": [], "Ryze": [],
    "Tristana": [], "Varus": [], "Veigar": [], "Xerath": [],
}


def champions(aliases):
    notes = (DATA / "raw" / "ability_notes.txt").read_text("utf8").splitlines()
    supplements = dict(line.split(" ", 1) for line in notes)
    cn = {v["key"]: v for v in read("zh_CNchampionFull")["data"].values()}
    en = read("en_USchampionFull")["data"]
    tx = {v["heroId"]: v for v in read("hero")["hero"]}
    roles = dict(Mage="法师", Fighter="战士", Tank="坦克", Marksman="射手",
                 Support="辅助", Assassin="刺客")
    for key, sample in read("heroes").items():
        zh = cn[key]
        if sample["games"] <= 0 or zh["name"] != sample["title"]:
            raise ValueError(f"英雄名称或样本异常 {key}")
        row = entity(key, sample["name"], en[zh["id"]]["name"], "zh_CNchampionFull",
                     "heroes", "hero", "en_USchampionFull")
        skills = []
        keywords = set()
        for slot, skill in zip(["被动", "Q", "W", "E", "R"], [zh["passive"], *zh["spells"]], strict=True):
            tags = terms(re.sub("<[^>]+>", "", skill["description"]))
            if "施放一次召唤师技能" in skill["description"]:
                # “召唤师技能”不能当成召唤作战单位。
                tags = [tag for tag in tags if tag != "召唤"] + ["施放召唤师技能"]
            keywords.update(tags)
            tag_text = "、".join(tags) or supplements[key + ("P" if slot == "被动" else slot)]
            skills.append(f"{slot} · {skill['name']} — {tag_text}")
        role = " / ".join(roles[t] for t in zh["tags"])
        desc = f"{zh['name']} · {role}。基础技能关键词：" + "、".join(sorted(keywords))
        row.update(description=desc, abilities=skills, balance_adjustments=[])
        if zh["partype"]:
            row["uses_mana"] = zh["partype"] == "法力"
        if zh["id"] in COMBAT_SUMMONS:
            row["combat_summons"] = COMBAT_SUMMONS[zh["id"]]
        labels = [zh["name"], zh["title"], zh["id"], *tx[key]["keywords"].split(",")]
        aliases.extend(alias_rows("champion", row, labels))
        yield row


AUG_ALIASES = {
    "1001": ["泰坦"], "1002": ["装备急速"], "1004": ["回归基础"],
    "1030": ["尤里卡！"], "1048": ["珠光", "法爆", "技能暴击"],
    "1103": ["Q急速"], "1150": ["W急速"], "1151": ["E急速"],
    "1152": ["心之钢任务"], "1154": ["金铲铲任务"], "1156": ["巫师帽任务"],
    "12317": ["潘多拉的盒子", "潘朵拉魔盒", "潘多拉魔盒"],
    "2141": ["九头蛇任务"], "2134": ["电涌"], "2143": ["升级焚天"],
    "1318": ["升级金身"], "1336": ["升级无尽"], "3055": ["大招急速"],
    "3004": ["罪恶快感飞弹"],
}


def augments(aliases):
    tx = {str(v["augmentID"]): v for v in read("kiwi")}
    en = {str(v["id"]): v for v in read("defaultcherry-augments")}
    zh = {str(v["id"]): v for v in read("zh_cncherry-augments")}
    sample = read("augments")
    official_names = {v["name"] for v in sample.values()}
    observed = {key for hero in read("ghaug").values() for key, v in hero.items() if v["games"] > 0}
    notes = (DATA / "raw" / "augment_notes.txt").read_text("utf8").splitlines()
    if len(notes) != len(sample) or {s.split()[0] for s in notes} != observed or observed != sample.keys():
        raise ValueError("强化注释与实际持有 ID 不一致")
    tiers = {"gold": "黄金", "silver": "白银", "prismatic": "棱彩"}
    for line in notes:
        key, detail = line.split(" ", 1)
        name, rarity = sample[key]["name"], sample[key]["rarity"]
        if ("KIWI" not in tx[key]["mode"].split(", ") or tx[key]["name_cn"] != name
                or zh[key]["nameTRA"] != name or en[key]["rarity"][1:].lower() != rarity):
            raise ValueError(f"请人工核对强化 {key}")
        refs = ["kiwi", "augments", "ghaug", "defaultcherry-augments", "zh_cncherry-augments"]
        if key in "1001 2141 2143 2134 3018 3052 3060 3071 3116".split():
            refs.insert(0, "t24")
        if key in ("2140", "2143"):
            refs.insert(0 if key == "2140" else 1, "strings")
        if key in ("2016", "2072", "1305"):
            refs.insert(0, "riot20")
        if key in ("3159", "3060"):
            refs.append("t22")
        if key in ("3262", "3263", "3264", "3265"):
            refs.insert(0, "t23")
        if key in ("3170", "3171", "3172", "3173"):
            refs.append("riot21")
        row = entity(key, name, en[key]["nameTRA"], *refs)
        desc, trigger, limit, cd = (detail.split("|") + ["", "", ""])[:4]
        tags = terms(desc.replace("召唤师技能", ""))
        tags += [t for t in ("急速", "召唤师技能", "大招", "位移", "攻速", "任务", "移速",
                             "法强", "魔伤", "真伤", "双抗", "适应之力", "灼烧", "普攻", "击杀")
                 if t in desc and t not in tags]
        row.update(description=desc, tier=tiers[rarity], trigger_conditions=[trigger] if trigger else [],
                   restrictions=[limit] if limit else [], cooldown=int(cd) if cd else None,
                   tags=tags, synergies=[], conflicts=[])
        labels = list(AUG_ALIASES.get(key, []))
        simplified = re.sub(r"[：！ ，、-]", "", name)
        if simplified not in official_names:
            labels.append(simplified)
        aliases.extend(alias_rows("augment", row, labels))
        yield row


ITEM_ALIASES = {
    "3084": ["心钢"], "3031": ["无尽"], "3078": ["三相", "三项"], "3157": ["金身", "中娅"],
    "3089": ["帽子", "大帽"], "3075": ["反甲"], "3083": ["狂徒"], "3153": ["破败"],
    "6653": ["大面具"], "3116": ["冰杖"], "3110": ["冰心"], "3065": ["绿甲", "振奋"],
    "3156": ["大饮魔刀"], "3135": ["法穿棒"], "3071": ["黑切"], "3047": ["布甲鞋"],
    "3111": ["水银鞋"], "3020": ["法穿鞋"], "3006": ["攻速鞋"], "3009": ["三速鞋"],
    "3158": ["CD鞋"], "3072": ["饮血"], "6673": ["盾弓"], "3100": ["巫妖"],
    "3165": ["鬼书"], "3094": ["火炮"], "3124": ["羊刀"], "6672": ["海妖"],
    "3068": ["日炎"], "3504": ["香炉"], "3748": ["巨九"], "3074": ["贪九"],
    "3046": ["绿叉"],
}
SPECIAL = {
    "3400": "派克处决分金", "3599": "誓约绑定", "3600": "誓约绑定",
    "994403": "任务奖励", "226668": "任务奖励", "223069": "任务奖励", "228002": "任务奖励",
    "3040": "叠层转化", "3042": "叠层转化", "3121": "叠层转化", "2421": "使用后形态",
    "2530": "转化形态",
}
CONSUMABLES = {
    "2003": "15秒回复120生命", "2031": "每次12秒回复100生命，商店补充",
    "2138": "3分钟获得300生命、25%韧性和体型加成", "2139": "3分钟获得50法强和15%法力回复",
    "2140": "3分钟获得30攻击力和对英雄的12%物理吸血",
    "3599": "指定一位友军作为誓约者", "3600": "绑定友军，需要卡莉丝塔终极技能",
    "3400": "与派克大招处决相关的金币凭证",
}


def items(aliases):
    notes = (DATA / "raw" / "item_notes.txt").read_text("utf8").splitlines()
    summaries = dict(line.split(" ", 1) for line in notes)
    cn, en = read("zh_CNitem")["data"], read("en_USitem")["data"]
    observed = {k for h in read("hero_item_holdings").values() for k, v in h.items() if v["games"] > 0}
    for key, meta in read("item_metadata").items():
        item = cn[key]
        if key not in observed or item["name"] != meta["name"]:
            raise ValueError(f"装备没有同版本证据 {key}")
        row = entity(key, item["name"], en[key]["name"], "zh_CNitem",
                     "en_USitem", "hero_item_holdings", "item_metadata")
        text = item["description"]
        block = re.search(r"<stats>(.*?)</stats>", text, re.S)
        stats = [re.sub("<[^>]+>", "", part).strip() for part in block[1].split("<br>")]
        stats = [s for s in stats if s]
        rest = text[block.end():]
        effects = [re.sub("<[^>]+>", "", x).strip() for x in re.findall(r"<(?:passive|active)>(.*?)</(?:passive|active)>", rest)]
        effects = list(dict.fromkeys(x for x in effects if x))
        tags = terms(re.sub("<[^>]+>", "", rest))
        if key in summaries:
            effects.append(summaries[key])
        elif tags:
            effects.append("机制关键词：" + "、".join(tags))
        if meta["category"] == "complete_equipment" and key not in summaries:
            raise ValueError(f"缺少成装机制简述 {key}")
        if key in CONSUMABLES:
            effects = [CONSUMABLES[key]]
        if key == "226668":
            effects.append("26.24 主动对主目标与其他目标分别按最大生命值的4%和7%计算，被动按60%攻击力加2%最大生命值计算")
            row["evidence_ids"].append("t24")
        availability = SPECIAL.get(key, "样本出现的成装" if meta["category"] == "complete_equipment" else "样本持有物品")
        desc = availability + " · " + "、".join(stats + effects)
        row.update(description=desc, stats=stats, effects=effects, availability=availability)
        aliases.extend(alias_rows("item", row, ITEM_ALIASES.get(key, [])))
        yield row


def augment_samples():
    """只保留本期常规模式通过样本量检查的组合，忽略已四舍五入的比率。"""
    meta = read("tagdata")
    if meta["low_sample_threshold"] != 3000:
        raise ValueError("样本阈值变化，请重新核对")
    heroes = read("heroes")
    for hero, rows in read("ghaug").items():
        base = heroes[hero]
        if base["low_sample"] or base["games"] < 3000:
            continue
        pairs = {key: [r["games"], r["wins"]] for key, r in rows.items()
                 if r["low_sample"] is False and r["games"] >= 3000}
        yield dict(**SCOPE, champion_id=hero, source_id="ghaug", baseline_source_id="heroes",
                   verified_at=CHECKED, games=base["games"], wins=base["wins"], holdings=pairs)


def builds():
    # 两套数据的统计对象不同，绝不能把单件持有次数合并为三件套。
    for key, rows in read("hero_items").items():
        choices = sorted(rows, key=lambda i: -rows[i]["games"])[:5]
        if choices:
            yield dict(**SCOPE, champion_id=key, source_id="hero_items", verified_at=CHECKED,
                       basis="individual_holdings", item_ids=choices,
                       sample_counts=[rows[i]["games"] for i in choices])
    for key, triples in read("builds").items():
        for triple in triples:
            if triple["ordered"]:
                yield dict(**(SCOPE | {"patch": "26.23"}), champion_id=key, source_id="builds",
                           verified_at=CHECKED, basis="ordered_triple", item_ids=triple["items"],
                           sample_counts=[triple["games"]])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true", help="下载缺失的已登记文件")
    verify(parser.parse_args().download)
    aliases = []
    output = CACHE / "preview"
    output.mkdir(exist_ok=True)
    tables = dict(augments=list(augments(aliases)), champions=list(champions(aliases)),
                  items=list(items(aliases)), aliases=aliases, builds=list(builds()),
                  augment_samples=list(augment_samples()))
    for table, records in tables.items():
        payload = json.dumps(records, ensure_ascii=False, indent=2)
        if table == "augment_samples":
            payload = "[\n" + ",\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n]"
        (output / f"{table}.json").write_text(payload + "\n", encoding="utf8")
        print(table, len(records))


if __name__ == "__main__":
    main()
