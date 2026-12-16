"""生成可离线打开的逐题报告。内容只取自题库和本次实际执行记录。"""

from collections import Counter
from html import escape


def render(cases, output, kb):
    rows = []
    groups = Counter()
    for case, row in zip(cases, output["results"], strict=True):
        assert case.id == row["id"]
        actual = row["actual"] or {}
        checks = case.expected_behavior
        groups[case.type] += 1
        issues = row["problems"]
        outcome = "失败" if issues else "通过"
        tools = " → ".join(actual.get("calls", [])) or "无"
        expected = "、".join(case.expected_tools) or "无"
        sources = "　".join(
            f'<a href="{escape(str(kb.sources[key].url))}" target="_blank" rel="noreferrer">{escape(key)}</a>'
            for key in case.sources
        )
        reference = escape(case.reference_answer)
        question = escape(case.question)
        answer = escape(actual.get("answer", "本次无可用输出"))
        context = escape(str(case.context)) if case.context else "空"
        rows.append(f"""
<details data-group="{escape(case.type)}" data-status="{outcome}">
<summary><b>{case.id}</b>　{question}<strong>{outcome}</strong></summary>
<section>
<small>{escape(case.type)} · {case.difficulty} · {'可直接答复' if case.answerable else '需要保留、追问或拒答'} · {checks.mock}</small>
<p>输入上下文　{context}</p>
<h3>参考要点</h3><p>{reference}</p><p>{sources}</p>
<p>预期意图　{case.expected_intent}　　实际意图　{escape(actual.get('intent', {}).get('intent', '无'))}</p>
<p>预期工具　{escape(expected)}</p>
<p>实际调用　{actual.get('rounds', 0)} 轮　{escape(tools)}</p>
<h3>实际回答</h3><pre>{answer}</pre>
<p>{escape("、".join(issues))}</p></section></details>""")
    options = "".join(f'<option value="{escape(k)}">{escape(k)} · {v}</option>' for k, v in groups.items())
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>海斗助手 · 逐题评估</title>
<style>
*{{box-sizing:border-box}}body{{margin:auto;padding:32px 5%;max-width:1120px;background:#081224;color:#e0ebff;font:16px/1.7 system-ui,sans-serif}}
h1{{font-size:clamp(24px,4vw,34px);margin:8px 0}}b,a,h3{{color:#64deff}}strong{{float:right;color:#73ebbb}}
[data-status="失败"] strong{{color:#ffad86}}small,p{{color:#aec4e3}}small{{letter-spacing:1px}}
nav{{display:flex;gap:12px;flex-wrap:wrap;align-items:center;margin:26px 0}}
input,select,details{{background:#101f36;border:1px solid #254260;color:inherit;font:inherit;border-radius:10px}}
input,select{{padding:8px 14px;max-width:100%}}input{{flex:1;min-width:170px}}
details{{margin:10px 0;overflow-wrap:anywhere}}summary{{padding:14px 18px;cursor:pointer}}
section{{border-top:1px solid #254260;padding:16px 24px}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;background:#071424;padding:16px}}
</style><header><small>HEXARAM　/　离线评估　·　{output['time_utc'][:10]} UTC</small>
<h1>海斗助手　{output['passed']} / {output['total']} 题通过</h1>
<p>点击题目对照参考要点、工具记录与实际回答。通过表示满足预设检查，不能据此推断线上模型准确率或实战胜率。</p></header>
<nav><input id="q" aria-label="查找题目" placeholder="查找问题、英雄或工具">
<select id="group" aria-label="题型"><option value="">全部题型</option>{options}</select>
<select id="status" aria-label="结果"><option value="">全部结果</option><option>通过</option><option>失败</option></select>
<span id="count" aria-live="polite"></span></nav><main>{''.join(rows)}</main>
<script>
const byId = id => document.getElementById(id);
function filterRows(){{
  let count=0;
  for(const row of document.querySelectorAll("details")){{
    row.hidden = ["group","status"].some(k => byId(k).value && row.dataset[k] !== byId(k).value)
      || !row.textContent.toLowerCase().includes(byId("q").value.trim().toLowerCase());
    if(!row.hidden) count++;
  }}
  byId("count").textContent = count+" 题";
}}
document.querySelector("nav").addEventListener("input",filterRows);
filterRows();
</script></html>"""
