# 本地知识库

## 导入顺序

正式目录是 `data/processed/`。当前有十份 UTF-8 JSON 对象数组和一份 Markdown 模式规则。导入前先备份原文件。应用只读这些文件。任一文件校验失败时，整批资料暂停查询。现有国服资料的来源、生成步骤与已知缺口见 [快照说明](snapshot.md)。

1. 在 `sources.json` 登记来源。每条包含唯一的 `id`、标题 `title` 和唯一的 HTTP 或 HTTPS 地址 `url`。合成来源必须声明 `synthetic: true`，正式库拒绝加载。程序只检查格式及引用关系，资料的真实性和适用版本需要人工核对。
2. 在 `augments.json`、`champions.json` 和 `items.json` 中录入有来源的记录。各条的 `source_url` 必须对应已登记的 `url`。同类记录在同模式、服务器、版本下不得重复使用 ID。
3. 常见别名可直接写入记录的 `aliases` 数组。额外别名写入 `aliases.json`，每条填写 `kind`、`target_id`、`alias`、`mode`、`server`、`patch`。目标必须存在于同一范围内。类别取 `augment`、`champion` 或 `item`。
4. 在 `synergies.json` 记录有证据的交互，`champion_balance.json` 记录平衡改动，`builds.json` 记录单件持有或有序三件套，`patch_notes.json` 存储公告摘要。四表必须带来源 ID、版本、模式、服务器与核验日期。更新 `mode_rules.md` 时保留适用范围与引用。
5. `augment_samples.json` 由重建脚本从同版本英雄基线和强化结算持有表生成。按英雄分组，`holdings` 的键为强化 ID，值依次为持有人次和胜场。省略低样本组合，查询缺失时保持未知。
6. 在项目根目录运行以下命令检查导入结果，再刷新页面。输出为可查询的服务器和版本组合，空列表表示没有可用资料。

```powershell
.\.venv\Scripts\python.exe -c "from src.knowledge import load_knowledge; print(load_knowledge().available_scopes)"
```

## 字段约定

完整模型位于 [src/schemas.py](../src/schemas.py)。所有字段名称区分大小写，不接受额外字段。以下三种资料均需填写以下公共字段。

| 字段 | 填写要求 |
| --- | --- |
| id、name_cn、name_en、description | 非空字符串，分别为稳定标识、中文名、英文名和描述 |
| aliases | 字符串数组，没有别名时填空数组 |
| mode、server、patch | 模式使用 `ARAM: Mayhem`。服务器使用一致的标识。版本保留完整字符串，不能填成数字 |
| status | active 可用、disabled 禁用、removed 已移除、unverified 待核实 |
| source_url、verified_at | 登记过的来源地址及核验日期。日期使用 YYYY-MM-DD 或带时区的 ISO 时间。只有待核实的记录可将时间填为 null |

| 类型 | 专属必填字段 |
| --- | --- |
| 强化 Augment | 等级 tier，冷却 cooldown（非负秒数、文字说明或 null）。trigger_conditions、restrictions、tags、synergies、conflicts 均为字符串数组 |
| 英雄 Champion | abilities、balance_adjustments 均为字符串数组 |
| 装备 Item | stats、effects 均为字符串数组 |

## 查询规则

调用 `load_knowledge()` 加载正式目录，再调用 `lookup(kind, name, server=..., patch=...)`。服务器和版本必须显式指定。模式固定限定为海克斯大乱斗，默认只查 active。需要单独核对失效记录时可显式传入其他 status。不会回退到其他版本或服务器。

查询会统一全角字母、大小写和多余空白，按中英文正式名、别名的顺序匹配。同级冲突会返回所有命中项。返回列表中的每一项保留记录、来源、命中方式及命中的名称。无结果返回空列表。

只有开启 `fuzzy=True` 且没有精确结果时，才用标准库 SequenceMatcher 计算名称相似度。当前阈值为 0.75，最多返回五个候选。候选需要玩家核对。该阈值尚未用真实资料评估。

## 用合成样例试查

以下代码仅用于本地测试，使用专门的测试目录和显式开关。样例中的名称、服务器、版本、来源和日期都没有真实游戏含义。

```python
from pathlib import Path
from src.knowledge import load_knowledge

kb = load_knowledge(Path("tests/fixtures/knowledge"), allow_synthetic=True)
matches = kb.lookup("augment", "外部甲", server="TEST-A", patch="test-1.10")
for hit in matches:
    print(hit.record.name_cn, hit.matched_by, hit.source.title)
```
