"""对局控件。回调在下一次绘制之前同步数据，避免改写已挂载的控件。"""

from html import escape
import re

import streamlit as st
from pydantic import ValidationError

from src.agent import Agent, can_rank
from src.dialogue import STAGES, STYLES
from src.llm import LLMClient, LLMConfigError
from src.memory import MatchSession
from src.router import MatchContext
from src.theme import banner, brand, emblem
from src.tools import create_registry
from src.tools.extensions import Extensions
from src.tools.scoring import DISCLAIMER, LABELS
from src.tools.web_search import DeepSeekWeb, SearchOptions

FIELDS = ("champion", "stage", "owned_augments", "items", "playstyle", "ally_team", "enemy_team")


def sync():
    session = st.session_state.match
    for field in FIELDS:
        value = getattr(session.context, field)
        st.session_state["game_" + field] = value.copy() if isinstance(value, list) else value
    for i in range(4):
        st.session_state[f"slot_{i}"] = session.slots[i] if i < len(session.slots) else None
    st.session_state["four_slots"] = len(session.slots) == 4


def clear_draft():
    # 仅 pop 会让浏览器继续显示旧控件的值，必须显式发送空字符串。
    for field in ("champion", "candidate_augments", "items", "owned_augments"):
        st.session_state["scan_" + field] = ""
    for field in ("scan_uncertain", "scan_message", "scan_hud", "scan_conflicts"):
        st.session_state.pop(field, None)


def clear_extensions():
    # 上传控件不接受写入值，切换 key 让 Streamlit 释放上一局的上传内容。
    clear_draft()
    st.session_state.pop("research_hits", None)
    for key in ("research_q", "research_web"):
        st.session_state[key] = ""
    if "research_mode" in st.session_state:
        st.session_state.research_mode = "知识检索"
        st.session_state.research_scope = st.session_state.game_scope
    st.session_state.upload_epoch = st.session_state.get("upload_epoch", 0) + 1


def reset_match():
    server, patch = st.session_state.game_scope
    st.session_state.match.reset(server, patch)
    st.session_state["library_name"] = ""
    st.session_state["library_kind"] = "强化"
    clear_extensions()
    sync()


def initialize(scopes):
    state = st.session_state
    if state.get("game_scope") not in scopes or "match" not in state:
        state.game_scope = scopes[0]
        state.match = MatchSession(MatchContext())
        reset_match()
        state.match.notice = ""
    return state.match


def edit_field(field):
    st.session_state.match.edit(**{field: st.session_state["game_" + field]})
    sync()


def edit_hero(kb):
    session = st.session_state.match
    typed = st.session_state.game_champion
    hero = session.canonical(kb, "champion", typed) if typed else None
    if typed and not hero:
        session.invalidate()
        session.error = "英雄名称不明确，请在列表中选择当前英雄。"
    else:
        session.edit(champion=hero)
    sync()


def change_slots():
    session = st.session_state.match
    session.slots = session.slots[:3] + ([None] if st.session_state.four_slots else [])
    session.edit(candidate_augments=[v for v in session.slots if v])
    sync()


def edit_slot(index):
    st.session_state.match.set_slot(index, st.session_state[f"slot_{index}"])


def action(method, *args):
    method(*args)
    sync()


def ask(agent, question=None):
    st.session_state.match.ask(question or st.session_state.chat_box, agent)
    if not st.session_state.match.history:
        st.session_state["library_name"] = ""
        st.session_state["library_kind"] = "强化"
        clear_extensions()
    sync()


def sidebar(agent: Agent, settings):
    kb = agent.kb
    scopes = kb.available_scopes
    choices = {kind: kb.names(kind, *st.session_state.game_scope)
               for kind in ("champion", "augment", "item")}
    with st.sidebar:
        brand()
        st.button("新建对局", key="new_match", icon=":material/add:", width="stretch",
                  on_click=reset_match)
        st.html('<div class="section-label">对局信息</div>')
        st.selectbox("服务器 / 版本", scopes, key="game_scope", required=True,
                     format_func=" / ".join, on_change=reset_match)
        st.selectbox("当前英雄", choices["champion"], index=None, key="game_champion",
                     accept_new_options=True, placeholder="选择英雄或输入别名",
                     on_change=edit_hero, args=(kb,))
        st.selectbox("选择阶段", STAGES, required=True, key="game_stage",
                     on_change=edit_field, args=("stage",))
        st.multiselect("已有强化", choices["augment"], key="game_owned_augments",
                       placeholder="添加已获得的强化", max_selections=12,
                       on_change=edit_field, args=("owned_augments",))
        st.multiselect("当前装备", choices["item"], key="game_items", placeholder="添加装备",
                       max_selections=6, on_change=edit_field, args=("items",))
        st.selectbox("玩法偏好", STYLES, index=None, key="game_playstyle", placeholder="不限",
                     on_change=edit_field, args=("playstyle",))
        with st.expander("双方阵容", icon=":material/groups:"):
            for field, title in [("ally_team", "己方英雄"), ("enemy_team", "敌方英雄")]:
                st.multiselect(title, choices["champion"], key="game_" + field,
                               placeholder="最多选择 5 位", max_selections=5,
                               on_change=edit_field, args=(field,))
        web_ready = settings.enable_search and settings.deepseek_chat
        st.html('<div class="section-label">对话检索</div>')
        use_web = st.toggle("全网搜索", key="use_web", disabled=not web_ready,
                            help="仅在 AI 对话提问时按需调用 DeepSeek Search 和 Fetch，可能产生费用。")
        if not web_ready:
            st.caption("需启用 ENABLE_SEARCH 并配置 DeepSeek Flash 官方地址、模型和密钥。")
        elif use_web:
            st.caption("按需将关键词和待核对的链接发给 DeepSeek，搜索与正文提取可能产生费用。")
        with st.expander("搜索设置", icon=":material/tune:"):
            st.selectbox("搜索深度", ["basic", "deep"], key="web_depth",
                         format_func={"basic": "基础 · 优先摘要", "deep": "深度 · 同时请求正文"}.get)
            st.slider("最大搜索结果数", 1, 10, 5, key="web_count")
            st.toggle("官方来源优先", value=True, key="web_official")
            st.toggle("展示搜索来源", value=True, key="web_show")
            if use_web and web_ready:
                st.text_input("限定网站域名", placeholder="可选，多个域名用逗号分隔",
                              key="web_domains", max_chars=300)
            st.caption("版本公告限定官网。关闭展示只隐藏对话下方的网页列表。")
        active = settings.deepseek_chat and st.session_state.get("use_deepseek", False)
        mode = "DeepSeek Flash" if active else "离线对话"
        st.html(f"""<div class="system-status">
            <div><i></i>知识库已加载 <span>{len(choices['augment'])} 条强化</span></div>
            <div><i></i>本地 Agent <span>{mode}</span></div></div>""")
        if settings.deepseek_chat:
            st.caption("DeepSeek 对话已启用 · 强化评分仍在本机完成。" if active
                       else "DeepSeek 已配置，可在「AI 对话」中启用。")
        elif settings.missing_llm_fields:
            st.caption("离线对话 · 未配置 " + "、".join(settings.missing_llm_fields))
        else:
            st.caption("尚未测试连接。网页对话目前仅支持 DeepSeek Flash 官方接口。")
    return choices


def sources(agent, urls):
    if not urls:
        return
    titles = {str(source.url): source.title for source in agent.kb.sources.values()}
    with st.expander("资料来源", icon=":material/link:"):
        for url in urls:
            st.markdown(f"[{titles.get(url, '参考资料')}]({url})")


def recommendation(agent, session, options):
    banner("强化三选一" if len(session.slots) == 3 else "强化四选一",
           "专属于海克斯大乱斗玩家的 AI 策略助手。")
    left, right = st.columns([1.2, 1], vertical_alignment="center")
    with left:
        st.subheader("分析结果" if session.analysis else "本轮候选")
    with right:
        mode = st.segmented_control("分析模式", ["快速决策", "深度分析"], required=True,
                                    default="快速决策", key="decision_mode", width="stretch",
                                    label_visibility="collapsed")
    if session.sample:
        st.caption("示例对局 · 使用本地资料计算。点击「新建对局」退出示例。")
    if session.error:
        st.warning(session.error)
    if session.notice:
        st.success(session.notice)
    if session.analysis:
        results(agent, session, mode == "深度分析")
    else:
        selection(agent, session, options)
    st.caption(DISCLAIMER + " 仅记录你的选择，不操作游戏。")


def selection(agent, session, options):
    for i, col in enumerate(st.columns(len(session.slots), gap="medium")):
        with col, st.container(key=f"pick_{i}"):
            emblem(i, f"候选  0{i + 1}")
            if f"slot_{i}" not in st.session_state:
                st.session_state[f"slot_{i}"] = session.slots[i]
            st.selectbox(f"候选强化 {i + 1}", options, index=None, placeholder="搜索或选择强化",
                         accept_new_options=True, key=f"slot_{i}", label_visibility="collapsed",
                         on_change=edit_slot, args=(i,))
    with st.container(key="actions"):
        a, b, c = st.columns([1, 2, 1], vertical_alignment="center")
        with a:
            st.toggle("四选一", key="four_slots", on_change=change_slots,
                      help="适用于音乐大师等特殊规则。")
        with b:
            st.button("开始分析", key="analyze", icon=":material/auto_awesome:", type="primary",
                      width="stretch", on_click=session.analyze, args=(agent,))
        with c:
            if any(session.slots) or len(session.slots) == 4:
                st.button("清空候选", key="clear", icon=":material/restart_alt:", width="stretch",
                          on_click=action, args=(session.clear_candidates,))
            elif st.session_state.game_scope == ("CN", "26.24") and not (
                session.context.champion or session.context.owned_augments or session.context.items
                or session.history or session.decisions or session.context.ally_team or session.context.enemy_team
            ):
                st.button("载入示例", key="demo", icon=":material/bolt:", width="stretch",
                          on_click=action, args=(session.example,))
    if not session.context.champion:
        st.caption("先在侧边栏选择英雄，再填入候选强化。")


def results(agent, session, deep):
    report = session.analysis
    ranked = can_rank(report.ratings)
    if not ranked:
        if all(r.result.score is None for r in report.ratings):
            st.info("当前规则没有找到可评分的维度。下方展示强化效果，暂不排序。")
        else:
            st.info("部分候选缺少适配依据。分项分数不能直接比较，按输入顺序展示。")
    for i, (col, rating) in enumerate(zip(st.columns(len(report.ratings)), report.ratings)):
        score = rating.result
        same = sum(r.result.score == score.score for r in report.ratings)
        rank = 1 + sum(r.result.score > score.score for r in report.ratings) if ranked else None
        label = (("并列 " if same > 1 else "") + f"第 {rank} 名") if ranked else f"候选 0{i+1}"
        value = rating.score_label(ranked)
        matches = agent.kb.lookup("augment", rating.name, server=report.context.server,
                                  patch=report.context.patch)
        row = matches[0].record if len(matches) == 1 else None
        with col, st.container(key=f"result_{i}"):
            emblem(i, label, compact=True)
            st.html(f'<div class="rating"><strong>{escape(rating.name)}</strong><b>{value}</b></div>')
            if row:
                st.caption(f"{row.tier} · 已知权重 {score.coverage:.0%}")
            if not deep and row:
                st.text(row.description)
                if rating.reasons:
                    st.caption(next(iter(rating.reasons.values())))
            if score.score is None and rating.name == "仆从大师":
                st.caption("尚未核实这位英雄的作战召唤物，不能据此判断为零分。")
            if row and not deep and row.restrictions:
                st.caption("限制　" + "、".join(row.restrictions))
            if deep and row:
                st.text(row.description)
                for field, weight in score.weights.items():
                    st.markdown(f"**{LABELS[field]}**　{getattr(score.dimensions, field):g} 分 · {weight:.1%}")
                    st.caption(rating.reasons[field])
                unknown = [label for key, label in LABELS.items() if key not in score.weights]
                if unknown:
                    st.caption("未计入　" + "、".join(unknown))
                if row.trigger_conditions:
                    st.text("触发　" + "、".join(row.trigger_conditions))
                if row.restrictions:
                    st.text("限制　" + "、".join(row.restrictions))
                relations = [s for s in report.interactions if rating.name in s]
                st.text("\n".join(relations) or "本局资料未发现已记录的直接联动。")
            st.button("确认选择", key=f"choose_{i}", width="stretch",
                      type="primary" if rank == 1 and same == 1 else "secondary",
                      on_click=action, args=(session.confirm, rating.name))
    st.button("修改候选", key="edit", icon=":material/edit:", on_click=action, args=(session.invalidate,))
    if deep:
        st.caption("权重已按有效维度重新归一化。覆盖率只说明哪些信息可用，不表示置信度。")
        sources(agent, report.sources)
    if "ghaug" in agent.kb.sources and str(agent.kb.sources["ghaug"].url) in report.sources:
        st.caption("统计参考 [AramHex](https://github.com/czgreat/aramhex-data) · "
                   "[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)。"
                   "同英雄结算持有样本须达 3,000 人次，仅反映相关性。机制与样本均可用时按 2∶1 合成英雄适配分。")


def confirm_chat_search(session, turn, kb, settings):
    # 绑定按钮最初展示的那条消息，防止延迟点击误授权下一题。
    tools = create_registry(kb, extensions=Extensions(settings, allow_real=True))
    session.resolve_search(turn, tools)


def chat_search(agent, session, settings):
    turn = session.history[-1]
    query = turn.web_query
    if not query:
        return
    if not settings.search_ready:
        st.caption("联网搜索未启用。可在 .env 设置 ENABLE_SEARCH=true 和 SEARCH_PROVIDER=official 查官方公告。")
        return
    direct = settings.search_provider == "official"
    if query.latest and not direct:
        st.caption("当前搜索接口需要指定版本。请在问题中提供版本号，或使用官方公告模式查询最新一期。")
        return
    target = "官网近期目录最新一期" if query.latest else query.patch
    st.caption(f"待核对　{query.server} / {target} · {query.query}")
    if direct:
        site = "腾讯国服" if query.server == "CN" else "Riot 全球英文版"
        st.caption(f"仅查{site}版本公告，关键词在本机匹配。不含独立热修帖，不发送对话或密钥。")
    else:
        st.caption("将向配置的搜索服务发送上方关键词、服务器、版本和站点限定，可能产生费用。")
    left, right = st.columns([2, 1])
    left.button("确认联网核对本题", key="chat_search_send", width="stretch",
                on_click=confirm_chat_search, args=(session, turn, agent.kb, settings))
    right.button("仅保留本地回答", key="chat_search_skip", width="stretch",
                 on_click=session.resolve_search, args=(turn,))


def chat(agent, session, settings):
    banner("AI 对话", "结合本局信息和本地资料回答，评分由本机计算。")
    model = None
    if settings.deepseek_chat:
        enabled = st.toggle("使用 DeepSeek Flash", key="use_deepseek")
        st.caption("明确的三选一、四选一和英雄胜率榜在本机处理。开启后，其他问题可能将提问、对局信息和"
                   "工具结果发至 api.deepseek.com，每题可能调用多次并产生费用。")
        if enabled:
            try:
                model = LLMClient(settings, allow_real=True)
            except LLMConfigError as exc:
                st.warning(f"{exc} 本次使用离线对话。")
    # 模型和搜索分别授权。其他标签页继续使用离线 Agent。
    web = None
    if settings.enable_search and settings.deepseek_chat and st.session_state.use_web:
        web = DeepSeekWeb(settings, allow_real=True)
        st.caption("已开启全网搜索 · " + ("DeepSeek 判断是否检索并分析资料。" if model else
                   "按本地规则调用搜索接口。开启上方对话模型可让 DeepSeek 判断并分析资料。"))
    if web or model:
        domains = st.session_state.get("web_domains", "").strip() if web else ""
        try:
            options = SearchOptions(depth=st.session_state.web_depth, max_results=st.session_state.web_count,
                                    official_first=st.session_state.web_official,
                                    domains=re.split(r"[\s,，、]+", domains) if domains else [])
        except ValidationError:
            st.warning("请在搜索设置中填写最多 8 个域名，例如 lol.qq.com。修正前全网搜索已暂停。")
            options, web = SearchOptions(), None
        agent = Agent(agent.kb, settings=settings, model=model, web=web, search_options=options,
                      progress=lambda message: st.toast(message, icon=":material/search:"))
    if not session.history:
        st.subheader("想了解什么？")
        examples = ["电涌力场有什么效果？", "钢化你心和心之钢能联动吗？", "本版本更新了什么？"]
        for i, (column, question) in enumerate(zip(st.columns(3), examples)):
            column.button(question, key=f"ask_{i}", width="stretch", on_click=ask, args=(agent, question))
    else:
        with st.container(height=360, autoscroll=True):
            for turn_id, turn in enumerate(session.history):
                with st.chat_message("user", avatar=":material/person:"):
                    st.text(turn.question)
                with st.chat_message("assistant", avatar=":material/diamond:"):
                    if turn.search_status:
                        st.caption(turn.search_status + ("" if turn.web_hits else " · 使用本地知识库"))
                    elif turn.sources and "【资料来源】" not in turn.answer:
                        st.caption("使用本地知识库")
                    st.text(turn.answer)
                    if turn.web_hits and st.session_state.web_show:
                        with st.expander(f"搜索来源 · {len(turn.web_hits)} 条", expanded=True):
                            for i, hit in enumerate(turn.web_hits, 1):
                                st.text(f"[{i}] {hit.title}")
                                st.caption(f"{hit.label} · {hit.website} · 发布日期 {hit.published or '未知'}"
                                           f" · 检索日期 {hit.checked[:10]}")
                                st.link_button("打开原文", hit.url, key=f"web_link_{turn_id}_{i}",
                                               icon=":material/open_in_new:")
                    web_urls = {h.url for h in turn.web_hits}
                    sources(agent, [url for url in turn.sources if url not in web_urls])
        chat_search(agent, session, settings)
    if session.pending_owned:
        st.caption("补录已有强化不会推进轮次。")
        left, right = st.columns([3, 1])
        left.button("确认补录「" + "、".join(session.pending_owned) + "」", key="chat_import_owned",
                    type="primary", on_click=action, args=(session.confirm_owned, agent))
        right.button("取消", key="chat_cancel", on_click=cancel_pending)
    elif session.pending:
        left, right = st.columns(2)
        left.button(f"确认选择「{session.pending}」", key="chat_confirm", type="primary",
                    on_click=action, args=(session.confirm, session.pending))
        right.button("取消", key="chat_cancel", on_click=cancel_pending)
    elif session.analysis:
        st.caption("按卡片顺序提问　" + "　·　".join(
            f"{i} {row.name}" for i, row in enumerate(session.analysis.ratings, 1)))
        for i, (col, q) in enumerate(zip(st.columns(3), ("比较前两个", "第二个有什么效果？", "查看本局信息"))):
            col.button(q, key=f"follow_{i}", on_click=ask, args=(agent, q), width="stretch")
    if session.notice:
        st.success(session.notice)
    placeholder = "本地优先 · DeepSeek 辅助理解复杂问题…" if agent.model else "问强化、出装、联动或版本变化…"
    st.chat_input(placeholder, key="chat_box",
                  on_submit=ask, args=(agent,), max_chars=1000)


def cancel_pending():
    session = st.session_state.match
    session.pending = None
    session.pending_owned.clear()
    session.notice = "已取消，已有强化未变更。"


def review(session):
    banner("对局复盘", "回看手动确认的选择与本局对话。")
    ctx = session.context
    st.subheader(ctx.champion or "尚未选择英雄")
    st.text("已有强化　" + ("、".join(ctx.owned_augments) or "未记录"))
    st.text("当前装备　" + ("、".join(ctx.items) or "未记录"))
    if session.decisions:
        st.markdown("**确认记录**")
        for stage, name in session.decisions:
            st.text(f"{stage}　{name}")
    else:
        st.info("确认选择后，这里会记录你每轮的决定。")
    if session.history:
        with st.expander(f"对话记录 · {len(session.history)} 条"):
            for turn in session.history:
                st.text(turn.question)
                st.text(turn.answer)
    st.caption("没有自动读取比赛过程或胜负信息。新建对局会清除本页记录。")
