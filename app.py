"""海斗助手网页入口。运行方式见 README.md。"""

import streamlit as st
from pydantic import ValidationError

from src.agent import Agent
from src.config import DATA_DIR, PromptError, load_settings, load_system_prompt
from src.knowledge import KnowledgeError, load_knowledge
from src.knowledge_view import show_details, show_reference
from src.extensions_view import research, screenshot
from src.match_view import chat, initialize, recommendation, review, sidebar
from src.theme import banner, theme


def session_knowledge():
    # Streamlit 每次交互都重跑入口。只复用校验过的资料，文件有变就重新加载。
    try:
        signature = {}
        for path in DATA_DIR.iterdir():
            if path.suffix in {".json", ".md"}:
                info = path.stat()
                signature[path.name] = (info.st_mtime_ns, info.st_size)
    except OSError:
        raise KnowledgeError("无法检查本地知识库文件。") from None
    cached = st.session_state.get("knowledge_snapshot")
    if cached is None or cached[0] != signature:
        cached = (signature, load_knowledge())
        st.session_state.knowledge_snapshot = cached
    return cached[1]


def clear_library_match():
    st.session_state.pop("library_match", None)


def show_knowledge(knowledge) -> None:
    scope = st.session_state.game_scope
    banner("资料库", f"本地资料查询　·　{scope[0]} / {scope[1]}")
    show_reference(knowledge)
    categories = {"强化": "augment", "英雄": "champion", "装备": "item"}
    category = st.selectbox("类型", list(categories), key="library_kind", on_change=clear_library_match)
    name = st.text_input("中文名、英文名或别名", max_chars=100, key="library_name",
                         on_change=clear_library_match)
    if not scope or not name.strip():
        return
    server, patch = scope
    matches = knowledge.lookup(categories[category], name, server=server, patch=patch, fuzzy=True)
    if not matches:
        st.info("该服务器和版本下无匹配的可用记录。")
        return
    if len(matches) > 1 or matches[0].matched_by == "fuzzy":
        st.warning("请核对名称，选择你要查的记录。")
        for match in matches:
            st.text(f"{match.record.name_cn} · {match.record.name_en} · {match.record.id}")
        selected = st.selectbox("确认候选", range(len(matches)), index=None,
                                format_func=lambda i: f"{matches[i].record.name_cn} · {matches[i].record.id}",
                                key="library_match")
        if selected is None:
            return
        hit = matches[selected]
    else:
        hit = matches[0]
    st.text(f"{hit.record.name_cn} · {hit.record.name_en}")
    st.text(hit.record.description)
    show_details(knowledge, categories[category], hit.record)
    st.text(f"来源：{hit.source.title} · 核验时间：{hit.record.verified_at}")
    st.link_button("查看原始资料", str(hit.source.url))
    with st.expander("完整记录"):
        st.json(hit.record.model_dump(mode="json"))


def main() -> None:
    st.set_page_config(page_title="海斗助手 · HexARAM Assistant", page_icon="🔷",
                       layout="wide", initial_sidebar_state="auto")
    theme()

    try:
        settings = load_settings()
        load_system_prompt()
    except ValidationError as exc:
        # 只显示出错字段，避免把配置值带到界面。
        fields = [str(error["loc"][0]).upper() for error in exc.errors()]
        st.error("请检查环境变量或 .env 中的配置项：" + "、".join(fields))
        return
    except PromptError as exc:
        st.error(str(exc))
        return
    except (OSError, UnicodeError):
        st.error("无法读取本地配置，请检查文件权限和 UTF-8 编码。")
        return

    try:
        knowledge = session_knowledge()
    except KnowledgeError as exc:
        st.error(f"知识库加载失败。{exc}")
        return
    if not knowledge.available_scopes:
        st.title("海斗助手")
        st.info("知识库资料尚未导入，或没有可用的海克斯大乱斗记录。")
        st.caption("离线预览 · 缺少配置 " + "、".join(settings.missing_llm_fields))
        return

    # 推荐、资料与扩展页始终使用本地 Agent。对话页单独控制模型授权。
    agent = Agent(knowledge, settings=settings)
    session = initialize(knowledge.available_scopes)
    choices = sidebar(agent, settings)
    tabs = st.tabs([":material/layers: 强化推荐", ":material/forum: AI 对话",
                    ":material/menu_book: 资料库", ":material/search: 检索与公告",
                    ":material/image_search: 截图识别", ":material/history: 对局复盘"])
    with tabs[0]:
        recommendation(agent, session, choices["augment"])
    with tabs[1]:
        chat(agent, session, settings)
    with tabs[2]:
        show_knowledge(knowledge)
    with tabs[3]:
        research(agent, settings)
    with tabs[4]:
        screenshot(agent, settings)
    with tabs[5]:
        review(session)


if __name__ == "__main__":
    main()
