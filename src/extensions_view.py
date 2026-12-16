"""检索、公告与截图核对。切换页面和重绘不会触发任何外部请求。"""

import re

import streamlit as st

from src.match_view import clear_draft, sources, sync
from src.router import latest_requested, specified_scope
from src.theme import banner
from src.tools import ToolError, create_registry
from src.tools.extensions import Extensions, clean_image


def research(agent, settings):
    banner("检索与公告", "查机制、追溯版本变动。检索范围独立于当前对局。")
    scopes = set(agent.kb.available_scopes) | {(p.server, p.patch) for p in agent.kb.patches}
    left, right = st.columns([2, 1])
    mode = left.segmented_control("查询方式", ["知识检索", "版本公告", "联网搜索"],
                                  default="知识检索", required=True, key="research_mode",
                                  width="stretch", label_visibility="collapsed")
    options = [st.session_state.game_scope] + sorted(scopes - {st.session_state.game_scope}, reverse=True)
    server, patch = right.selectbox("查询范围", options, format_func=" / ".join,
                                    key="research_scope", label_visibility="collapsed")
    scope = dict(server=server, patch=patch)
    if mode == "版本公告":
        result = agent.registry.call("get_patch_notes", scope)
        st.subheader(f"{server} · {patch} 版本公告")
        st.caption("本地归档摘要，不代表实时热修。全球公告与国服分开查询。")
        for line in result.lines:
            st.text(line)
        for gap in result.gaps:
            st.info(gap)
        sources(agent, result.sources)
        return
    if mode == "知识检索":
        q = st.text_input("搜索本地资料", placeholder="例如，哪些强化能增加普攻射程？",
                          max_chars=180, key="research_q").strip()
        if not q:
            st.caption("按名称、别名或机制查找。试试下面的问题。")
            for col, example in zip(st.columns(3), ("哪些强化能增加普攻射程", "几级选强化", "电涌力场")):
                col.button(example, key="research_try_" + example, width="stretch",
                           on_click=st.session_state.update, args=({"research_q": example},))
            return
        result = agent.registry.call("search_knowledge", dict(**scope, query=q))
        for gap in result.gaps:
            st.info(gap)
        for i, doc in enumerate(result.passages, 1):
            with st.container(border=True):
                st.markdown(f"**{i}　{doc.title}**")
                st.text(doc.text)
                st.caption(f"{doc.server} / {doc.patch} · 核验 {doc.checked} · {doc.key}　"
                           f"[{doc.source}]({doc.url})")
        return

    direct = settings.search_provider == "official"
    if direct:
        site = "腾讯 · 国服" if server == "CN" else "Riot · 全球英文版"
        st.subheader(f"官方公告联网检索 · {site}")
        st.caption("点击后实时读取官网的海克斯大乱斗小节，关键词在本机匹配。仅查版本公告，不含独立热修帖或全网结果。")
    query = st.text_input("联网关键词", key="research_web", max_chars=180,
                          placeholder=(("例如 电涌力场，留空查看概览" if server == "CN" else "例如 Surge Field，留空查看概览")
                                       if direct else "输入查询词")).strip()
    latest = direct and st.checkbox("从官网目录查找最新一期", key="research_latest")
    if direct and not latest and latest_requested(query) and not specified_scope(query)[1]:
        latest = True
        st.caption("检测到时效性问题，本次将查询官网近期目录。")
    if latest:
        st.caption("只使用上方的服务器选择。版本以官网近期目录中的最高正式版本号为准。")
    version = patch if latest else st.text_input(
        "联网查询版本", value=patch, key=f"research_version_{server}_{patch}", max_chars=7).strip()
    only = direct or st.checkbox("仅查官方公告", key="research_only")
    if not settings.search_ready:
        st.info("联网搜索未启用。可使用知识检索或版本公告，当前不会发送请求。")
    elif not direct:
        st.caption("点击后仅向配置的搜索服务发送本次关键词、服务器和版本，可能产生费用。")
    if direct and not query:
        query = "版本公告"
    args = dict(query=query, server=server, patch=version, announcements_only=only, latest=latest)
    search_key = (settings.search_provider, args)
    if st.button("确认联网搜索", disabled=not settings.search_ready or not query,
                 key="research_send", type="primary"):
        st.session_state.pop("research_hits", None)
        try:
            tools = create_registry(agent.kb, extensions=Extensions(settings, allow_real=True))
            with st.spinner("正在读取官方公告…" if direct else "正在联网搜索…"):
                st.session_state.research_hits = (search_key, tools.call("search_web", args))
        except ToolError as exc:
            st.error(str(exc))
    saved = st.session_state.get("research_hits")
    if saved and saved[0] == search_key and settings.search_ready:
        for gap in saved[1].gaps:
            st.info(gap)
        for i, hit in enumerate(saved[1].web_hits):
            with st.container(border=True):
                if hit.original_read:
                    st.caption(f"官网原文节选 · {server} / {hit.version} · 发布于 {hit.published or '日期未标明'}")
                    st.caption(f"联网读取时间 {hit.checked} · 未写入知识库或评分")
                else:
                    st.caption("官方域名 · 摘要待核对" if hit.official else "第三方资料 · 摘要待核对")
                    st.caption(f"{server} / {hit.version} · 发布于 {hit.published or '未知'} · 检索时间 {hit.checked}")
                st.text(hit.title)
                st.text(hit.snippet)
                st.link_button("打开原文", hit.url, key=f"research_source_{i}")


LABELS = {"champion": "英雄", "candidate_augments": "候选强化",
          "owned_augments": "已有强化", "items": "当前装备"}


def _fill_hud(agent, raw):
    state = st.session_state
    server, patch = state.game_scope
    match = agent.registry.call("identify_hud", dict(image=raw, server=server, patch=patch))
    state.scan_hud = match
    if not state.get("scan_champion") and match.champion:
        state.scan_champion = match.champion
    if not state.get("scan_items") and match.items:
        state.scan_items = "、".join(match.items)


def _merge_vision(fields):
    # 模型空值不得清空本地匹配、用户编辑或上次成功识别的强化。
    state = st.session_state
    uncertain = set(fields.uncertain_fields)
    conflicts = []
    for key, label in LABELS.items():
        value = getattr(fields, key)
        text = "、".join(value) if isinstance(value, list) else value or ""
        old = state.get("scan_" + key, "").strip()
        if not old:
            state["scan_" + key] = text
        elif text and text != old:
            conflicts.append(f"{label}的模型读数为「{text}」，已保留输入框中的内容。")
            uncertain.add(key)
        elif not text and key in ("champion", "items"):
            uncertain.discard(key)
    state.scan_conflicts = conflicts
    state.scan_uncertain = [label for key, label in LABELS.items() if key in uncertain]


def _apply(kb):
    state = st.session_state
    def names(field):
        return [s.strip() for s in re.split("[、，,]", state["scan_" + field]) if s.strip()]

    try:
        state.match.confirm_import(kb, state.scan_champion.strip(), names("candidate_augments"),
                                   names("owned_augments"), names("items"))
    except ValueError as exc:
        state.scan_message = (False, str(exc))
        return
    sync()
    clear_draft()
    state.upload_epoch = state.get("upload_epoch", 0) + 1
    state.scan_message = (True, state.match.notice)


def screenshot(agent, settings):
    banner("截图识别", "仅处理你主动上传的图片。请先遮挡昵称和聊天内容，核对后再导入。")
    state = st.session_state
    left, right = st.columns(2, gap="large")
    with left:
        st.subheader("上传截图")
        uploaded = st.file_uploader("PNG、JPEG 或 WebP · 最大 6 MB", type=["png", "jpg", "jpeg", "webp"],
                                    key=f"upload_{state.get('upload_epoch', 0)}", on_change=clear_draft,
                                    max_upload_size=6)
        raw = uploaded.getvalue() if uploaded else None
        if raw:
            try:
                st.image(clean_image(raw), width="stretch")
                if "scan_hud" not in state:
                    _fill_hud(agent, raw)
            except ToolError as exc:
                st.error(str(exc))
                raw = None
        if settings.enable_vision and settings.deepseek_vision and not settings.vision_ready:
            st.info("DeepSeek Flash 还缺 API Key。请双击项目里的「配置DeepSeek密钥.cmd」，"
                    "保存后点击下方按钮。图片目前仅在本机预览。")
            st.button("重新检查本地配置", key="vision_check", width="stretch")
        elif not settings.vision_ready:
            st.caption("视觉服务未启用。可在本机匹配英雄与装备，强化请手动输入。")
        elif settings.deepseek_vision:
            st.caption("DeepSeek Flash 配置已填写。确认后本张截图将发送至 api.deepseek.com，可能产生费用。")
        else:
            st.caption("点击后将把本次图片发送至已配置的视觉模型，可能产生费用。")
        if st.button("确认发送并识别", key="vision_send", width="stretch",
                     disabled=not settings.vision_ready or not raw):
            try:
                tools = create_registry(agent.kb, extensions=Extensions(settings, allow_real=True))
                with st.spinner("正在识别截图，请稍候…"):
                    fields = tools.call("analyze_image", {"image": raw})
                _merge_vision(fields)
            except ToolError as exc:
                st.error(str(exc))
    with right:
        st.subheader("核对或手动输入")
        hud = state.get("scan_hud")
        if hud:
            if hud.champion or hud.items:
                st.caption(f"本地图标比对 · {hud.champion or '英雄待核对'} · 匹配 {len(hud.items)} 件装备")
                st.caption("请核对装备是否齐全。空格和无法确认的图标均跳过，导入后将替换原装备栏。")
            else:
                st.caption("本地未匹配到图标。请上传保留底部技能和装备栏的完整游戏原图。")
        if "scan_uncertain" in state:
            st.caption("视觉结果仅作草稿，尚未修改对局。")
            for conflict in state.get("scan_conflicts", []):
                st.text(conflict)
            if state.scan_uncertain:
                st.warning("请重点核对" + "、".join(state.scan_uncertain))
        st.text_input("英雄", key="scan_champion", placeholder=state.match.context.champion or "可用英雄别名",
                      max_chars=80)
        st.text_input("候选强化", key="scan_candidate_augments", placeholder="三项或四项，用顿号分隔",
                      max_chars=340)
        st.text_input("补充已有强化", key="scan_owned_augments", placeholder="留空保留现有记录",
                      max_chars=1000)
        st.text_input("当前装备", key="scan_items", placeholder="填写后替换装备栏，留空不变", max_chars=500)
        st.caption("已有强化和装备也用顿号分隔。候选不会自动记为已选。")
        st.button("确认信息并导入本局", key="import_fields", type="primary", width="stretch",
                  on_click=_apply, args=(agent.kb,))
        message = state.pop("scan_message", None)
        if message:
            (st.success if message[0] else st.warning)(message[1])
