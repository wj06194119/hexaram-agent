"""在离线查询结果中展示机制、来源和独立的历史记录。"""

import streamlit as st

from src.knowledge import KnowledgeBase
from src.schemas import Augment, Champion, GameRecord, Kind


def reference(kb: KnowledgeBase, key: str) -> str:
    source = kb.sources[key]
    return f"[{source.title}]({source.url})"


def show_reference(kb: KnowledgeBase) -> None:
    if not kb.rules:
        return
    with st.expander("模式规则与版本历史"):
        st.markdown(kb.rules)
        for patch in reversed(kb.patches):
            area = "国服" if patch.server == "CN" else "全球公告"
            st.markdown(f"**{area} {patch.patch}** · {reference(kb, patch.source_id)}")
            for change in patch.changes:
                st.write(change)
    st.caption(
        "国服样本用于确认出现记录，未覆盖所有对局或热修。"
        "统计来源 [AramHex](https://github.com/czgreat/aramhex-data) · "
        "[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/) · 已筛选整理，仅限非商业使用。"
    )


def show_details(kb: KnowledgeBase, kind: Kind, row: GameRecord) -> None:
    if isinstance(row, Augment):
        st.write(f"**{row.tier}**")
        if row.trigger_conditions:
            st.write("触发条件　" + "、".join(row.trigger_conditions))
        if row.restrictions:
            st.write("适用限制　" + "、".join(row.restrictions))
        if row.cooldown is not None:
            value = f"{row.cooldown:g} 秒" if isinstance(row.cooldown, float) else row.cooldown
            st.write(f"冷却时间　{value}")
        st.caption("仅列出已整理的机制。未标出的冷却或限制仍需核对。")
    if isinstance(row, Champion):
        for ability in row.abilities:
            st.text(ability)
        if row.combat_summons is not None:
            st.text("自身技能的作战召唤物　" + ("、".join(row.combat_summons) or "无"))
        st.caption("技能关键词来自基础资料，模式修正另列。")
        show_champion_history(kb, row)
    links = kb.related(kind, row)
    if links:
        st.markdown("**有来源的交互记录**")
        for link in links:
            left = kb.name_of("augment", link.augment_id)
            right = kb.name_of(link.target_kind, link.target_id)
            note = "修复记录" if link.relation == "bugfix" else "机制"
            st.write(f"{left} × {right} · {note}")
            st.text(link.description)
            st.caption(reference(kb, link.source_id))
    if row.evidence_ids:
        with st.expander("交叉核对资料"):
            for key in row.evidence_ids:
                st.markdown(reference(kb, key))


def show_champion_history(kb: KnowledgeBase, row: Champion) -> None:
    records = [b for b in kb.builds if b.champion_id == row.id and b.server == row.server]
    for build in records:
        if build.basis != "individual_holdings" or build.scope_key != row.scope_key:
            continue
        st.markdown("**本版常见成装 · 按单件持有次数排列**")
        st.write("　".join(f"{kb.name_of('item', i)}（{n:,}）"
                          for i, n in zip(build.item_ids, build.sample_counts)))
        st.caption("各件单独统计，不能据此确定出装顺序。 " + reference(kb, build.source_id))

    history = [b for b in records if b.basis == "ordered_triple"]
    balance = [b for b in kb.balance if b.champion_id == row.id]
    if history or balance:
        with st.expander("历史出装与平衡调整（按原版本记录）"):
            for build in history:
                names = " → ".join(kb.name_of("item", i) for i in build.item_ids)
                st.text(f"{build.server} {build.patch} · {names} · {build.sample_counts[0]:,} 次")
            if history:
                st.caption(reference(kb, history[0].source_id))
            for change in balance:
                st.text(f"{change.server} {change.patch} · " + "、".join(change.changes))
                st.caption(reference(kb, change.source_id))
