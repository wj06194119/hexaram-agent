"""本地图形与配色。所有来自对局的文字在 HTML 中均需转义。"""

from base64 import b64encode
from html import escape

import streamlit as st

from src.config import ROOT


def theme():
    st.html(ROOT / "assets" / "theme.css")


def banner(title, subtitle):
    image = b64encode((ROOT / "assets" / "hexcore.svg").read_bytes()).decode()
    st.html(f"""
    <section class="banner" style="--scene:url(data:image/svg+xml;base64,{image})">
      <div class="overline">ARAM &nbsp; / &nbsp; MAYHEM</div>
      <h1>{escape(title)}</h1><p>{escape(subtitle)}</p>
    </section>""")


def _art(svg: str, name: str) -> str:
    # 用本地背景图承载 SVG，避免浏览器清理内嵌图形，也不启用脚本。
    data = b64encode(svg.strip().encode()).decode()
    return f'<span aria-hidden="true" class="{name}" style="background-image:url(data:image/svg+xml;base64,{data})"></span>'


def brand():
    logo = _art("""
    <svg xmlns="http://www.w3.org/2000/svg" width="47" height="51" viewBox="0 0 48 52" fill="none">
      <path d="M24 2 45 14V38L24 50 3 38V14Z" stroke="#f2cb7f" stroke-width="2"/>
      <path d="M24 8 38 17 35 34 24 45 13 34 10 17Z" stroke="#56dfff" fill="#163c5a"/>
      <path d="M24 7 16 24 24 44 32 24Z" fill="#4be6fc"/>
      <path d="M24 7 24 25 16 24Z" fill="#d9ffff"/>
      <path d="M24 44 24 25 32 24Z" fill="#1283c4"/>
      <path d="M0 18 15 25 0 31 7 25ZM48 18 33 25 48 31 41 25Z" fill="#efc270"/>
    </svg>""", "logo")
    st.html(f"""<div class="brand">{logo}
    <div>海斗助手<small>HEXARAM ASSISTANT</small></div></div>""")


GLYPHS = [
    '<path d="M57 13 27 55 46 55 39 88 75 41 54 41 65 13Z" fill="currentColor"/>'
    '<path d="M27 43 21 50 24 65 35 65M73 56 80 48 76 31 65 31" stroke="currentColor" stroke-width="2"/>',
    '<g stroke="currentColor" stroke-width="2.2"><ellipse cx="50" cy="50" rx="38" ry="14" transform="rotate(35 50 50)"/>'
    '<ellipse cx="50" cy="50" rx="38" ry="14" transform="rotate(-35 50 50)"/></g>'
    '<path d="M50 12 57 42 75 50 57 58 50 88 43 58 25 50 43 42Z" fill="currentColor"/>'
    '<path d="M50 35 54 50 50 65 46 50Z" fill="white"/>',
    '<path d="M50 14 76 25 72 56Q69 69 50 84Q31 69 28 56L24 25Z" stroke="currentColor" stroke-width="4"/>'
    '<path d="M50 22 68 30 65 55 50 73 35 55 32 30Z" fill="currentColor" opacity=".3"/>'
    '<path d="M50 23 55 42 66 47 55 52 50 71 45 52 34 47 45 42Z" fill="currentColor"/>',
    '<path d="M50 10 58 41 90 50 58 59 50 90 42 59 10 50 42 41Z" fill="currentColor"/>',
]


def emblem(index: int, label: str, compact: bool = False):
    color = ("#5fe7ff", "#c09aff", "#f8cf7c", "#6fe8c7")[index]
    symbol = _art(f"""
      <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 140 126" fill="none" color="{color}">
        <g stroke="currentColor" transform="translate(70 63)">
          <circle r="57" opacity=".26" stroke-dasharray="1 5" stroke-width="2"/>
          <circle r="48" opacity=".65" stroke-dasharray="37 13"/>
          <path d="M0-53 46-26V26L0 53-46 26V-26Z" fill="currentColor" fill-opacity=".055" opacity=".68"/>
          <path d="M0-59 52-29V29L0 59-52 29V-29Z" opacity=".22"/>
          <path d="M-65 0-53-5-43 0-53 5ZM65 0 53-5 43 0 53 5Z" fill="currentColor"/>
          <path d="M0-61 4-53 0-45-4-53ZM0 61 4 53 0 45-4 53Z" fill="currentColor"/>
        </g>
        <g class="glyph" transform="translate(20 13)">{GLYPHS[index]}</g>
      </svg>""", "sigil")
    st.html(f"""
    <div class="insignia {'small' if compact else ''}">
      <div class="slot-number">{escape(label)}</div>
      {symbol}
    </div>""")
