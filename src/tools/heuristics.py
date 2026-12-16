"""把可复核的线索映射为策略分。规则值是项目假设，不是实测统计。"""

from src.schemas import MAYHEM, Augment, Champion, GameRecord, HeroSamples

from .augment_rules import RULES
from .scoring import Dimensions


RANGE_AUGMENTS = {"万用瞄准镜", "更万用的瞄准镜", "最万用的瞄准镜"}
ATTACK_AUGMENTS = {
    "灵巧", "台风", "踢踏舞", "大力", "火上浇油", "点亮他们！", "缩小射线",
    "狂热者", "双刀流", "暴击律动", "远射天资", "弹跳蜜蜂", "装甲冲击",
    "战争交响乐", "秘术冲拳", "双发快射", "灵魂虹吸",
}
GROWTH_IDS = {"1068", "1154", "1353", "1375", "1388", "1390", "2055", "2083", "2100",
              "2116", "2136", "3016", "3048", "3053", "3081", "3132"}
CONTROL = ("定身", "禁锢", "束缚", "击飞", "晕眩", "眩晕", "嘲讽", "魅惑", "压制", "恐惧")
ON_CAST_ATTACK = {"1054", "2005", "3048", "3049", "3078", "3129"}


def sample_fit(samples: HeroSamples | None, hero: Champion, candidate: Augment):
    """对同一英雄的结算持有表现做收缩，避免样本少的组合获得极端分数。"""
    if (not samples or samples.scope_key != hero.scope_key or samples.champion_id != hero.id
            or candidate.scope_key != hero.scope_key or candidate.id not in samples.holdings):
        return None
    count, wins = samples.holdings[candidate.id]
    gap = 100 * (wins / count - samples.wins / samples.games)
    # 70 为中性策略基准，增减幅度是产品假设。差值只表示相关性。
    points = round(max(40, min(95, 70 + 3 * gap * count / (count + 3000))), 2)
    reason = (f"{hero.name_cn}结算持有 {count:,} 人次，样本胜率比该英雄总体"
              f" {gap:+.2f} 个百分点。仅为统计关联。")
    return points, reason


def estimate(
    candidate: Augment,
    champion: Champion,
    owned: list[Augment],
    items: list[GameRecord],
    teammates: list[GameRecord],
    stage: str | int | None,
    mechanics: list[str],
    samples: HeroSamples | None = None,
) -> tuple[Dimensions, dict[str, str]]:
    values, reasons = {}, {}

    def mark(key, points, reason):
        values[key] = points
        reasons[key] = reason

    rule = RULES.get(candidate.id)
    if (not rule or candidate.scope_key != (MAYHEM.casefold(), "cn", "26.24")
            or champion.scope_key != candidate.scope_key or champion.status != "active"
            or candidate.status != "active"):
        return Dimensions(), {}
    name = candidate.name_cn
    # 标题可能含有“召唤”等字样，匹配时只使用机制摘要。
    abilities = " ".join(s.split(" — ")[-1] for s in champion.abilities)
    mage = "法师" in champion.description
    marksman = "射手" in champion.description
    melee_conversion = next((row.name_cn for row in owned if "转为近战" in row.restrictions), None)
    # 只使用能在英雄条目查到的定位或机制，不依据技能名称猜倍率。
    if name in ("炼狱导管", "魔法飞弹", "珠光护手", "双生火焰", "虚幻武器", "超凡邪恶",
                "急速之追求", "炽烈黎明", "小蜜蜂！！！"):
        count = sum("魔法伤害" in skill or "物理伤害" in skill for skill in champion.abilities)
        if count:
            mark("champion_fit", min(95, 65 + 10 * count), f"{count} 个技能槽有直接伤害关键词")
    elif candidate.id in ON_CAST_ATTACK and (marksman or "普通攻击" in abilities):
        cue = "技能含普攻机制" if "普通攻击" in abilities else "射手定位"
        mark("champion_fit", 80, f"{cue}，适合在施法后穿插普攻。")
    elif name in ("巫师式思考", "尤里卡", "巫妖大脑", "沃格勒特的巫师帽") and mage:
        mark("champion_fit", 80, "法师定位与法强方向吻合")
    elif name in RANGE_AUGMENTS and (marksman or "普通攻击" in abilities or "攻击速度" in abilities):
        reason = "射手定位" if marksman else "技能含普攻或攻速机制"
        reason += "，增加射程有利于普攻。"
        if melee_conversion:
            reason += f"已有「{melee_conversion}」转为近战，射程叠加方式未核实。"
        mark("champion_fit", 80, reason)
    elif name == "仆从大师" and champion.combat_summons is not None:
        if champion.combat_summons:
            units = "、".join(champion.combat_summons)
            mark("champion_fit", 85, f"{champion.name_cn}可召出{units}，具体增益需在局内核对。")
        else:
            mark("champion_fit", 0, f"{champion.name_cn}自身技能没有作战召唤物，仅评英雄自身适配。")
    elif name in ATTACK_AUGMENTS and marksman:
        mark("champion_fit", 80, "射手定位与普攻方向吻合")
    elif candidate.id in {"1056", "1311", "2016", "3051"} and champion.uses_mana:
        mark("champion_fit", 75, "英雄使用法力资源，收益受法力池或实际消耗影响。")
    elif candidate.id == "3051" and champion.uses_mana is False:
        mark("champion_fit", 0, "英雄基础资源不是法力，常规技能无法按法力消耗换盾。")
    elif candidate.id in {"1013", "1041", "1181", "1353", "2102", "3134"} and "坦克" in champion.description:
        mark("champion_fit", 75, "坦克定位，适合考虑承伤或近身作战。")
    elif name in ("全凭身法", "大地苏醒", "狂徒豪气", "快中求稳") and any(
        k in abilities for k in ("冲刺", "闪烁", "跳跃", "突进", "传送")
    ):
        mark("champion_fit", 80, "技能表有位移线索，具体适用技能仍需核对")
    elif candidate.id in {"1018", "1136", "1149", "1323", "1375"} and any(k in abilities for k in CONTROL):
        mark("champion_fit", 85, "技能表含控制效果")
    elif candidate.id == "1044" and "减速" in abilities:
        mark("champion_fit", 80, "技能表包含减速效果。")
    elif candidate.id in {"1116", "1187", "1348", "1401"} and "施放召唤师技能" in abilities:
        mark("champion_fit", 75, "自身有施放召唤师技能时的效果。请核对实际携带的技能及局内触发限制。")
    elif candidate.id == "2131" and "引导" in abilities:
        mark("champion_fit", 80, "技能表有持续引导线索，需核对具体技能。")
    elif candidate.id in {"1037", "1095", "1118", "2104"} and ("治疗" in abilities or "护盾" in abilities):
        mark("champion_fit", 75, "技能表含治疗或护盾，需核对受益对象。")
    elif candidate.id == "1092" and ("持续伤害" in abilities or "灼烧" in abilities):
        mark("champion_fit", 80, "技能表含持续伤害或灼烧线索。")
    elif name in ("关键暴击", "珠光手镯") and "暴击" in abilities:
        mark("champion_fit", 75, "英雄技能包含暴击机制")

    # 不能把单个强化的结算样本当作“转近战后加射程”的组合证据。
    range_unknown = name in RANGE_AUGMENTS and melee_conversion
    observation = sample_fit(samples, champion, candidate)
    if observation and not range_unknown and values.get("champion_fit") != 0:
        points, note = observation
        if "champion_fit" in values:
            # 机制为主，统计作补充。同一维度只计权一次。
            base = values["champion_fit"]
            note = f"{reasons['champion_fit']}（机制 {base} 分，样本 {points:g} 分）{note}"
            points = round((2 * base + points) / 3, 2)
        mark("champion_fit", points, note)

    if rule.stability is not None and not range_unknown and values.get("champion_fit") != 0:
        mark("trigger_stability", rule.stability, rule.condition)

    if "item" in mechanics:
        mark("item_fit", 90, "当前装备与候选有已登记的机制关联，仍需满足触发条件")
    elif name in ("巫师式思考", "尤里卡", "巫妖大脑") and any(
        any("法术强度" in stat for stat in item.stats) for item in items
    ):
        mark("item_fit", 80, "当前装备提供法术强度")
    if "augment" in mechanics or any(
        row.id in candidate.synergies or row.name_cn in candidate.synergies for row in owned
    ):
        mark("augment_synergy", 85, "有明确的强化联动记录")
    if any(row.id in candidate.conflicts or row.name_cn in candidate.conflicts for row in owned):
        mark("augment_synergy", 0, "知识库标注与已有强化冲突")

    if candidate.id in GROWTH_IDS:
        mark("growth", 85, "可通过后续任务或叠层积累收益。")
        if stage in (1, "第一轮", "第1轮", "前期"):
            mark("stage_value", 85, "较早选择有更多积累机会")
        elif stage in (4, "第四轮", "第4轮", "后期"):
            mark("stage_value", 45, "较晚选择可用积累时间有限")
    if name in ("风语者的祝福", "天音爆", "全心为你") and (
        "治疗" in abilities or "护盾" in abilities
    ) and any("射手" in row.description and row.id != champion.id for row in teammates):
        mark("team_fit", 70, "队伍有射手，英雄有治疗或护盾线索，需核对能否作用于友军")
    return Dimensions.model_validate(values), reasons
