# 海斗助手 · HexARAM Assistant

**为《英雄联盟》端游海克斯大乱斗（ARAM: Mayhem）玩家提供强化选择建议，解释每个选项的收益、限制和依据。**

[GitHub 仓库](https://github.com/wj06194119/hexaram-agent) · [产品界面](#产品界面展示) · [功能状态](#功能状态) · [技术架构](#技术栈与系统架构) · [快速开始](#快速开始) · [安装说明](#安装说明) · [配置与授权](#配置与授权)

> “我玩火男，第一轮拿到炼狱导管、珠光护手和尤里卡，该怎么选？”
>
> 海斗助手会结合英雄技能、已有强化和装备比较候选。你可以接着问“第二个为什么比第三个好？”，也可以打开深度分析核对分项。证据不足时会指出缺少什么，只有你确认后才记录选择。

| 对局中做什么 | 海斗助手如何帮忙 |
| --- | --- |
| 快速做决定 | 用 Python 在本地比较三个或四个候选，展示推荐理由、限制和已知权重 |
| 查清楚机制 | 用名称、别名或效果检索资料，回查同服同版的来源，按需核对官方公告 |
| 延续本局信息 | 通过侧栏、对话或经核对的截图录入信息，追问卡片、确认选择、查看本局记录 |

**本地快照**　国服 26.24，收录 238 条强化、173 位英雄和 197 条物品记录。快照有明确的时间范围，当前版本请以正式服为准。

**首次运行无需密钥。** 克隆仓库并安装依赖后，即可在本机使用强化推荐、资料查询、单局对话记忆和截图图标比对。模型对话与联网搜索均为可选功能。

[安装并启动](#安装说明) · [产品需求](docs/PRD.md) · [Agent 与评分](docs/agent.md) · [数据来源](docs/snapshot.md) · [测试与评估](#测试与评估)

**开发状态**　V1.0 核心功能已在本地实现，V1.5 联网增强正在验证。以上为迭代规划，尚未发布正式版本。核心技术包括 Python 3.13、Streamlit、Pydantic 和可选的 DeepSeek 服务。

## 产品界面展示

以下五张原图来自实际操作，展示同一版界面的不同步骤。图中全网搜索已开启，新会话默认关闭。点击图片可在仓库中查看原图。

### 01　强化推荐

布兰德在第一轮比较炼狱导管、尤里卡和不祥契约。三张卡的已知权重相同，分数和限制各不相同。这组手动候选与「载入示例」不同。

![布兰德的三个候选强化、启发式分数、覆盖权重与确认按钮](docs/images/01-augment-choice.png)

<details>
<summary><strong>02　资料库 · 查亚索的技能和常见成装</strong></summary>

侧边栏仍是布兰德。单独查阅亚索不会切换本局英雄。右侧的单件持有次数不能用来推断出装顺序。

![查询亚索的技能、单件装备样本和原始来源](docs/images/02-champion-library.png)

</details>

<details>
<summary><strong>03　知识检索 · 从本地快照回查电涌力场</strong></summary>

结果卡同时显示范围、核验日期、记录标识和公告出处，可从命中片段回到原始资料。

![本地检索电涌力场并显示记录标识与来源](docs/images/03-knowledge-search.png)

</details>

<details>
<summary><strong>04　官方公告联网检索 · 核对远射天资</strong></summary>

这次检索直连腾讯国服公告。结果分别标记公告发布日期和读取时间。该图仅展示官方公告路径，不能作为 DeepSeek 全网搜索的实测证据。

![腾讯国服 26.24 公告中远射天资的节选及原文入口](docs/images/04-official-notes.png)

</details>

<details>
<summary><strong>05　截图识别 · 导入前核对英雄和装备</strong></summary>

右侧草稿识别到奥莉安娜和五件装备，左侧当前英雄仍为布兰德。先核对所属对局，再补齐候选。英雄冲突时系统会阻止导入。

![奥莉安娜和五件装备的本地比对结果，候选强化待补充](docs/images/05-screenshot-import.png)

</details>

## 功能状态

开发与验收按以下 14 项能力跟踪。已完成指所列范围的代码及对应测试通过。部分完成表示有明确缺口，待验证表示仍缺关键运行证据。详见[产品需求与验收标准](docs/PRD.md)和[文档审查记录](docs/document_review.md)。

| 编号 | 模块 | 状态 | 已支持的操作与限制 |
| --- | --- | --- | --- |
| F-001 | AI 智能问答 | 已完成 | 本地意图、缺参追问和工具调度可用。DeepSeek 辅助理解需单独开启。 |
| F-002 | 海克斯强化百科 | 已完成 | 按正式名或别名查效果、限制、适用范围和来源。 |
| F-003 | 强化三选一推荐 | 已完成 | 支持四选一、分项依据、权重覆盖和手动确认。证据不足时不强排。 |
| F-004 | 英雄流派构建 | 部分完成 | 可查英雄技能、模式调整与装备样本，尚无完整流派构建器。 |
| F-005 | 装备搭配推荐 | 部分完成 | 可查属性、持有统计和已登记联动，不能据此确定最优购买顺序。 |
| F-006 | 强化联动分析 | 部分完成 | 能区分机制与修复记录，未覆盖所有强化组合。 |
| F-007 | 阵容及团战分析 | 部分完成 | 能记录双方阵容，少量规则参考己方英雄。未实现全面克制分析。 |
| F-008 | 全网搜索 | 待验证 | DeepSeek Search、Fetch 和证据分析已通过 Mock，真实端到端效果待验证。 |
| F-009 | 官方版本更新查询 | 已完成 | 可查归档，按确认读取腾讯或 Riot 公告的模式小节。独立热修可能缺失。 |
| F-010 | 多轮对话记忆 | 已完成 | 会话内指代、卡片追问、对局同步及重置可用。 |
| F-011 | 截图识别 | 部分完成 | 本地识别英雄和装备，候选强化可手填或发给视觉模型。跨布局准确性待验证。 |
| F-012 | 对局复盘 | 部分完成 | 回看本局选择和问答，尚无完整战报或胜负归因。 |
| F-013 | 本地知识检索 | 已完成 | 从快照检索文本片段，返回对应范围、来源及核验日期。 |
| F-014 | 英雄样本胜率榜 | 已完成 | 从同版样本计算英雄胜场占比，不预测个人胜负。 |

## 快速开始

**已安装依赖**　双击 [启动海斗助手.cmd](启动海斗助手.cmd)，或在项目根目录运行以下命令。首次使用请先看[安装说明](#安装说明)。

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address=127.0.0.1 --server.port=8501
```

服务启动后，在本机浏览器打开 `http://127.0.0.1:8501/`，保留服务终端。按 `Ctrl+C` 可停止自己启动的服务。

1. 在空白对局点击「载入示例」和「开始分析」。示例使用布兰德、炼狱导管、珠光护手和尤里卡。
2. 切换到「深度分析」，核对分项证据、未知维度和限制。卡片颜色区分位置，品质看文字。
3. 在「AI 对话」追问“第二个为什么比第三个好？”。序号默认按当前卡片顺序，问“原来的第二个”则按输入顺序。
4. 点击「确认选择」才会记录本轮决定。体验结束后点「新建对局」。

> **如何读分数**　策略分为 0–100。已知权重 45% 表示能评价的维度合计占原始权重的 45%。缺失项不计分，已知项重新分配权重。分数和覆盖率都不能当作获胜概率。例如，仅英雄适配（30%）和触发稳定性（15%）有依据时，二者按 2∶1 计入总分。

## 安装说明

已验证环境为 Windows、PowerShell、Python 3.13.9。建议使用 Python 3.13.x 和项目独立虚拟环境。Git 用于克隆及协作，直接解压项目可跳过克隆。首次安装依赖需访问 Python 包源。其他操作系统未做完整验收。

### 获取项目

在 PowerShell 中进入存放项目的父目录，执行以下命令。使用 ZIP 包的用户可直接解压并进入包含 `app.py` 的目录。

```powershell
git --version
git clone https://github.com/wj06194119/hexaram-agent.git
Set-Location -LiteralPath .\hexaram-agent
```

仓库包含 [Streamlit 入口](app.py)、[Agent 源码](src/)、[正式知识库](data/processed/)、[图标索引](data/vision/hud.json)、[提示词](prompts/)、[自动化测试](tests/)与[评估题库](evaluation/questions.jsonl)。首次启动无需下载原始数据或重建快照。

### 创建环境并启动

先确认 `python --version` 为 3.13.x。多版本环境可用 `py -3.13 -m venv .venv` 创建环境。已有可用的 `.venv` 可跳过创建步骤。

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip check
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
python -m streamlit run app.py --server.address=127.0.0.1 --server.port=8501
```

若执行策略阻止激活，改用 `.\.venv\Scripts\python.exe` 代替后续命令中的 `python` 即可。无需修改系统执行策略。初次加载应能看到「强化推荐」和 CN / 26.24。

## 配置与授权

默认值取自 [.env.example](.env.example)，模板中的密钥为空。需要外部服务时只在本机 `.env` 填写，进程环境变量优先。使用 UTF-8 保存后重启服务。离线使用可以跳过复制模板。

仓库不包含 `.env`、虚拟环境、私人对局截图、下载缓存、数据库或日志。提交前请检查暂存区，避免把密钥写入代码、模板、文档或截图。

```dotenv
LLM_BASE_URL=
LLM_MODEL=
LLM_API_KEY=
LLM_TIMEOUT_SECONDS=30
LLM_MAX_RETRIES=2
MAX_TOOL_ROUNDS=5
ENABLE_SEARCH=false
SEARCH_PROVIDER=api
SEARCH_API_URL=
SEARCH_API_KEY=
ENABLE_VISION=false
VISION_MODEL=
```

| 我要使用 | 在本机设置 | 触发条件与数据去向 |
| --- | --- | --- |
| 本地问答、评分、资料库、图标比对 | 无需填写 | 不需要模型账号或联网 |
| 官方公告直连 | `ENABLE_SEARCH=true`、`SEARCH_PROVIDER=official` | 在「检索与公告 → 联网搜索」确认，或对话中逐题确认。访问腾讯或 Riot，关键词在本机匹配，不需要 API Key |
| DeepSeek 对话 | `LLM_BASE_URL=https://api.deepseek.com`、`LLM_MODEL=deepseek-flash`、`LLM_API_KEY` 填本机密钥 | 打开「AI 对话 → 使用 DeepSeek Flash」。提交问题或点击示例可能发送问题、结构化对局及工具结果 |
| DeepSeek 全网搜索 | 上述官方对话配置，另设 `ENABLE_SEARCH=true` | 侧边栏打开「全网搜索」后，对话按需发送公开关键词及待提取的结果 URL。对话模型关闭时由本地规则判断，两项都开时模型也可参与判断与分析 |
| 第三方搜索接口 | `ENABLE_SEARCH=true`、`SEARCH_PROVIDER=api`、`SEARCH_API_URL` 填兼容接口的完整 HTTPS 地址、`SEARCH_API_KEY` 填其密钥 | 手动确认后发送关键词、服务器及版本。需兼容现有请求和结果结构，见[扩展实现](src/tools/extensions.py) |
| 云端截图识别 | `ENABLE_VISION=true`、`VISION_MODEL` 填支持图像的模型，如 `deepseek-flash`。复用 `LLM_BASE_URL` 与 `LLM_API_KEY` | 只有点击「确认发送并识别」才会把图片发送给视觉服务。请先遮挡昵称与聊天内容 |

搜索服务配置与对话全网搜索开关相互独立。可保留 `SEARCH_PROVIDER=official`，同时在对话中启用 DeepSeek 搜索。无需第二把 DeepSeek 密钥。模型、搜索和网页提取可能分别收费，配置非空不能证明账号有调用权限。只想离线使用时关闭两个对话开关并避免点击外部服务的确认按钮。

`LLM_TIMEOUT_SECONDS` 为正数，`LLM_MAX_RETRIES` 为非负整数。对话 SDK 默认允许两次重试，DeepSeek 搜索和提取的超时上限为 15 秒，每个临时故障最多重试一次。`MAX_TOOL_ROUNDS` 取 1–5，按工具批次计数，不等于 API 请求次数。

## 常用操作

| 场景 | 操作 | 核对结果 |
| --- | --- | --- |
| 查强化 | 在「资料库」选择强化，输入“电涌力场”。也可在「检索与公告 → 知识检索」问“哪些强化能增加普攻射程” | 同名时按 ID 确认，查看来源和核验时间 |
| 本局三选一 | 在「AI 对话」输入“我玩火男，当前装备：金身，敌方：盖伦，第一轮三选一：炼狱导管、珠光护手、尤里卡，怎么选？” | 侧栏同步正式名。切到「强化推荐」查看卡片，四个候选时打开「四选一」 |
| 查英雄玩法 | 在「资料库」选英雄，搜索“亚索”，展开历史出装与平衡调整。也可在对话中问“亚索有什么流派？” | 区分基础机制、当版常见单件和历史三件套 |
| 查联动与装备 | 询问“钢化你心和心之钢能联动吗？”或在「资料库」查装备“金身” | 查适配条件与交互类型。修复记录不能直接证明有额外收益 |
| 维护对局 | 说“当前装备：金身”替换，使用“我出了”追加、“我卖了”移除。说“我选第二个”后再确认 | 修改候选或装备会使旧分析失效。补录已有强化不推进轮次 |
| 查样本榜 | 询问“国服 26.24 英雄胜率前 5 名” | 以该版样本胜场除以出场人次。常规榜单直接在本机计算 |
| 查版本 | 「检索与公告 → 版本公告」查本地归档。直连官方时在「联网搜索」选服、填写版本或勾选最新一期，再确认 | 最新一期按近期目录的最高正式版本号确定。只读模式小节，未命中不代表无改动 |
| 全网核实 | 启用侧边栏开关，展开「搜索设置」，在「AI 对话」问“最新版本有哪些强化调整？” | 基础优先摘要，深度同时请求正文。结果数 1–10，可限制域名、调整官方优先和来源展示。点「打开原文」复核 |
| 从截图录入 | 上传保留底部技能与装备栏的 PNG、JPEG 或 WebP 原图，最大 6 MB。核对英雄、三或四项候选及装备，点击「确认信息并导入本局」 | 多项用顿号分隔。装备留空保留原值，填入则替换。候选不会自动记为已选 |
| 复盘与重开 | 在「对局复盘」查看本局记录，再点「新建对局」 | 保留当前范围，清空本局信息、选择、追问、截图和分析。刷新或关闭页面也可能丢失会话 |

### 命令行体验

以下两次调用各自独立，第一条仅输出意图 JSON，第二条执行本地 Agent。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.agent --intent-only "火男三选一：炼狱导管、珠光护手、魔法飞弹"
.\.venv\Scripts\python.exe -X utf8 -m src.agent "国服26.24，火男三选一：炼狱导管、珠光护手、魔法飞弹"
```

## 技术栈与系统架构

- **应用**　Python 3.13、Streamlit、Pydantic 和 python-dotenv 负责页面、数据验证及配置。Pillow 与 NumPy 处理截图和本地图标比对。
- **Agent**　Python 实现 Function Calling 风格的工具选择和执行。OpenAI 兼容 SDK 获取结构化 JSON，应用校验待选工具、绑定参数并执行。当前没有依赖模型原生 `tool_calls` 协议。
- **知识与联网**　正式资料使用 JSON 和 Markdown，加载后在内存中做精确查询和词项检索。HTTPX 直连公告及 DeepSeek Search / Fetch。会话状态由 Streamlit 保存，当前运行路径未使用 SQLite 或向量数据库。
- **测试**　pytest、HTTPX MockTransport 和 Streamlit AppTest。版本约束见 [requirements.txt](requirements.txt)。

```mermaid
flowchart TB
    UI["交互层 · Streamlit 六个标签页"] --> A["Agent · 意图、上下文与任务计划"]
    A <-->|可选结构化判断| M["模型层 · DeepSeek Flash"]
    A --> T["工具层 · 白名单、参数校验、最多五轮"]
    T --> K["本地 JSON 和 Markdown · 查询与检索"]
    T --> W["按授权访问官网或 DeepSeek 搜索与提取"]
    T --> S["Python 机制分析和评分"]
    UI --> H["截图草稿 · 本地图标比对或已授权视觉模型"]
    H -->|用户核对导入| A
    K --> R["答案层 · 核对证据和来源"]
    W --> R
    S --> R
    M -.联网证据分析.-> R
    R --> V["回答、评分卡、来源与确认操作"]
```

普通推荐可跳过模型。联网资料只补充回答，不改写正式知识库、Python 评分或已选强化。详见 [Agent 说明](docs/agent.md)、[系统提示词](prompts/system_prompt.md)和[联网与本地检索规则](docs/PRD.md#联网与本地检索规则)。

## 项目结构

以下为仓库的主要目录和文件，省略部分子目录。

```text
.
├── app.py                     Streamlit 入口
├── 启动海斗助手.cmd           Windows 启动脚本
├── 配置DeepSeek密钥.cmd       本机密钥配置入口
├── .streamlit/config.toml     主题及本机监听地址
├── .env.example               空密钥配置模板
├── requirements.txt           依赖约束
├── AGENTS.md                  开发规范
├── assets/                    主题样式与图形
├── prompts/                   意图、工具、联网、视觉等提示词
├── src/
│   ├── config.py              配置与提示词加载
│   ├── schemas.py             知识模型
│   ├── router.py              意图识别与范围解析
│   ├── agent.py               工具循环及本地回答
│   ├── llm.py                 OpenAI 兼容客户端
│   ├── web_answer.py          联网证据分析与引用校验
│   ├── dialogue.py            指代消解与显式变更
│   ├── memory.py              会话、选择与重置
│   ├── match_view.py          侧栏、对话、推荐与复盘
│   ├── knowledge_view.py      资料展示
│   ├── extensions_view.py     检索、公告及截图
│   ├── knowledge/             加载、查询、词项检索、图标识别
│   └── tools/                 工具注册、评分、搜索和视觉扩展
├── data/
│   ├── raw/                   整理笔记
│   ├── processed/             正式快照与模式规则
│   └── vision/                本地图标索引
├── scripts/                   快照重建、图标索引及本机设置
├── tests/                     自动化测试和独立 fixtures
├── evaluation/                40 题、执行器、历史结果及报告
└── docs/                      PRD、审查记录、设计说明及界面截图
```

## 知识库维护

[国服快照](docs/snapshot.md)于 2026-12-15 核对。公告版本 26.24 对应客户端资料 16.24。当前正式库含 238 条强化、173 位英雄、197 条物品记录、1,319 个额外别名及 27 项来源。物品包含组件、消耗品和转化物。强化记录包含特殊升级，不能全部视为普通候选。

1. 先读[知识库字段与导入说明](docs/knowledge.md)。把腾讯或 Riot 公告、Data Dragon、CommunityDragon、AramHex 等资料登记到 [sources.json](data/processed/sources.json)，保留地址、版本、核验日期及可取得的摘要值。
2. 按 `mode + server + patch` 将实体、别名和关系分开。`patch` 使用字符串。默认查询 `active`，其他状态为 `disabled`、`removed`、`unverified`。已出现过的条目仍可能在热修后变化。
3. 手工导入时核对 ID、引用及来源。重建既有快照时可在原始缓存齐备的条件下运行 `python scripts/rebuild_snapshot.py`，缺失时加 `--download` 会联网下载并核对摘要。预览写入 `data/raw/cache/preview/`，仅生成六张表，不会自动升级版本或覆盖正式库。
4. 人工比较差异，单独核实公告、平衡、联动和规则后再更新正式目录。保留旧版归属。使用下方命令校验可用范围并跑回归。合成资料只放在 `tests/fixtures/knowledge/`，正式库禁止载入。

```powershell
.\.venv\Scripts\python.exe -c "from src.knowledge import load_knowledge; print(load_knowledge().available_scopes)"
```

## 测试与评估

2026-12-17 在 Windows、Python 3.13.9 执行全量回归，**432 项通过**。其中含 40 道固定 Agent 题，单独复跑 40 项通过。依赖检查通过。外部 API 使用 Mock，尚未实测本轮 DeepSeek 全网搜索。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest tests/test_evaluation.py::test_question -q
```

激活虚拟环境后，用 `python -m pytest tests/ -v` 逐项查看。测试涉及数据隔离、评分遍历、越权拦截、模型与搜索失败、对话记忆、图片和界面。`python -m evaluation.run` 会重新写入评估结果和 HTML，如需保留既有报告请先备份。

[第七阶段报告](evaluation/report.md)保留当时 290 项回归的历史基线。[逐题查看页](evaluation/review.html)可下载后在本机浏览器打开，查看各题的实际回答、工具记录和来源。

## 常见问题

| 现象 | 排查方法 |
| --- | --- |
| 提示密钥缺失 | 核对根目录 `.env` 文件名、`LLM_API_KEY` 和同名进程变量。不要把密钥粘贴到问题中 |
| 模型连接失败 | 确认官方根地址、模型名、账号权限和网络。根地址不含 `/chat/completions`，关闭模型可继续本地查询 |
| DeepSeek 搜索失败 | 核对 `ENABLE_SEARCH`、侧边栏授权和账号额度。确认域名限制与所选服务器一致，可先用官方公告路径 |
| 本地知识库为空 | 检查 `data/processed/` 是否完整，运行加载校验。缺失或引用错误请恢复经验证的快照 |
| 版本不匹配 | 先核对服务器与公告版本。历史公告单独查，不能把 GLOBAL 或其他版本当成本局数据 |
| 结果不准确 | 使用正式名称、限定域名、检查原文与日期。来源不明时保留未知，不依据摘要推断禁用或移除 |
| 无法访问 8501 | 保持终端运行，检查报错和端口占用。必要时用 `--server.port=8502` 启动并访问对应端口 |
| 依赖冲突 | 检查 Python 版本和解释器路径。在独立环境按依赖文件重装后运行 `python -m pip check` |

## 版本规划

| 里程碑 | 当前基础 | 计划功能或待办 |
| --- | --- | --- |
| V1.0 核心 AI Agent | 本地资料、问答、推荐、记忆和固定题库可用 | 固化验收基线，确认发布号与许可 |
| V1.5 联网搜索及知识库增强 | 公告查询、DeepSeek 搜索与正文提取已有实现 | 真实联调、引用抽检、扩充有证据的联动和历史版本 |
| V2.0 多模态与高级策略 | 已有截图草稿、图标比对和基础复盘 | 跨分辨率识别评测、自动生成资料更新候选、人工复核发布、流派与团战分析 |

## 贡献与许可

参与开发前先读 [AGENTS.md](AGENTS.md) 和[开发计划](docs/plan.md)。在独立分支上修改，使用中文说明容易误用的逻辑。数据变更附适用版本、服务器和出处。新工具需白名单、参数模型和异常测试。提交前执行全量测试、依赖检查、`git status --short --untracked-files=all` 和 `git diff --cached --name-only`，附复现步骤和结果。

**代码许可证待确定。** 统计资料来自 [AramHex 数据集](https://github.com/czgreat/aramhex-data)，按[快照说明](docs/snapshot.md)标注 [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)。该说明不涵盖全部代码、游戏素材或截图，分发前应分别核对。

海斗助手是独立开发的 AI 游戏辅助分析工具，与《英雄联盟》官方无隶属关系。仅服务端游海克斯大乱斗，不提供召唤师峡谷分路、对线、符文、打野或排位攻略。不开发外挂、游戏脚本、进程读取、代选强化或自动操作。机制和版本会变化，最终以对应服务器正式服实际内容为准。
