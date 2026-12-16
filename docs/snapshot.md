# 国服 26.24 海克斯大乱斗快照

2026-12-15 核对。范围限定为国服端游的常规 ARAM: Mayhem，公告版本 26.24，客户端数据版本 16.24。使用本地静态资料和已发布的汇总数据，未读取游戏进程或请求模型服务。

## 文件与覆盖

| 优先级 | 正式文件 | 当前内容 |
| --- | --- | --- |
| P0 | [augments.json](../data/processed/augments.json) | 238 条，白银 71、黄金 96、棱彩 71。包含特殊技能升级，不能等同普通候选池 |
| P0 | [champions.json](../data/processed/champions.json) | 173 位英雄的中英文名、被动和 Q/W/E/R，共 865 个技能槽位，机制词索引和简述 |
| P0 | [items.json](../data/processed/items.json) | 国服样本持有的 197 条记录。108 件成装及 89 条其他物品，包含组件、消耗品、转化和任务物品 |
| P0 | [aliases.json](../data/processed/aliases.json) | 英雄 1,238 条、强化 44 条、装备 37 条。含腾讯检索词、拼音和本地整理的简称 |
| P0 | [mode_rules.md](../data/processed/mode_rules.md) | 四轮基础选择、刷新和赛季之星例外 |
| P0 | [sources.json](../data/processed/sources.json) | 27 项来源，含核对日期、版本、访问地址及可获取的文件摘要或源更新时间 |
| P1 | [champion_balance.json](../data/processed/champion_balance.json) | 17 条历史调整，26.20 为全球公告，26.22、26.23 为国服公告 |
| P1 | [synergies.json](../data/processed/synergies.json) | 23 条强化与装备机制、14 条强化与英雄修复、2 条强化之间的修复。后两类不可推断正向收益 |
| P1 | [augment_samples.json](../data/processed/augment_samples.json) | 173 位英雄的出场基线和 19,392 组达标的英雄与强化结算持有样本。只保留人次和胜场 |
| P1 | [builds.json](../data/processed/builds.json) | 173 组 26.24 单件持有统计和 514 组 26.23 历史有序三件套。保留样本量，无推测胜率 |
| P1 | [patch_notes.json](../data/processed/patch_notes.json) | 26.20 至 26.24 五份模式摘要。26.20、26.21 标 GLOBAL，其余标 CN |

## 核对方法和资料局限

- **范围**。以 [AramHex 第 27 期](https://github.com/czgreat/aramhex-data/tree/data-v27/patches/16.24/normal) 的国服七区汇总作为出现证据。样本从 12 月 10 日 05:28 到 12 月 13 日 11:00，包含 15,664,661 局有效对局。装备另有时长筛选。具体分母及沿用旧版的情况见 [数据说明](https://github.com/czgreat/aramhex-data/blob/main/DATA-SOURCES-16.24.md)。快照中的 active 表示有同版出现依据，不保证此时所有大区仍可选择。未覆盖其后的热修。
- **强化**。取 [腾讯 KIWI 表](https://game.gtimg.cn/images/lol/act/img/js/kiwi/kiwi_augments.json) 中含 KIWI 的记录，与该版本国服实际持有 ID 及 [CommunityDragon 客户端表](https://raw.communitydragon.org/16.24/plugins/rcp-be-lol-game-data/global/zh_cn/v1/cherry-augments.json) 交叉核对。排除静态表中缺少样本的八个 ID，包括结算持有存在偏差的尊我为王。不能由此断定它们已移除。两个带测试标记的条目单曲红人、登峰造极境在国服正式公告及样本中均出现，保留。
- **取舍**。连锁反应按 16.24 客户端与国服样本一致的黄金等级登记。电涌力场按 [腾讯 26.24 公告](https://lol.qq.com/gicp/news/410/37104441.html) 记录为主动召唤师技能。升级贪欲九头蛇与升级焚天补查客户端对应文本。对拯救等有地区差异的数值不把海外公告直接套入国服。历史改动不代表现版仍然生效。
- **数值**。强化为机制摘要，只录入部分可确认的冷却、条件、限制、数值。不将空数组解释为无限制，不将 null 解释为零秒。技能强化可能需要玩家指定技能槽。尚未逐英雄验证所有触发条件或在客户端实测。
- **英雄和装备**。以国服样本 ID 过滤 [英雄基础数据](https://ddragon.leagueoflegends.com/cdn/16.24.1/data/zh_CN/championFull.json) 和 [装备基础数据](https://ddragon.leagueoflegends.com/cdn/16.24.1/data/zh_CN/item.json)，用腾讯同版英雄检索表补充名称。英雄使用基础机制关键词并补写未命中的 147 个槽位，未收录其他模式攻略。关键词只用于检索，不表示效果必然施加给自身。英雄的完整形态、模式覆盖和所有实际系数尚未逐项核实。物品同名不同 ID 时需确认具体形态。装备基础属性和特效摘要未计入局内临时加成。
- **构筑**。统计单件的范围与实际合成顺序不同。现版最多展示五件常用成装，不合成推荐流派。历史三件套仅按原版本展示，不把装备持有或修复记录解释为胜率、强度或策略建议。尚无全量、经过实测的强化组合收益表。
- **英雄适配样本**。从已登记的 [英雄出场](https://raw.githubusercontent.com/czgreat/aramhex-data/data-v27/patches/16.24/normal/heroes.json) 和 [强化持有](https://raw.githubusercontent.com/czgreat/aramhex-data/data-v27/patches/16.24/normal/hero_augments.json) 提取原始计数。按[本期说明](https://raw.githubusercontent.com/czgreat/aramhex-data/data-v27/patches/16.24/normal/meta.json) 排除低于 3,000 人次的组合。结算持有是相关性线索，无法验证当轮可选性、组合收益或选择后的胜率。英雄资源类型取自基础技能表的 partype，空字段不判断。
- **授权**。海克斯大乱斗统计数据（[github.com/czgreat/aramhex-data](https://github.com/czgreat/aramhex-data)），[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)。本项目筛选了出现 ID、稀有度、样本计数、单件持有和历史组合并重新组织字段。此部分限非商业使用。腾讯与 Riot 的名称和游戏资料归各自权利人所有。项目与上述机构无隶属关系。

## 离线复核和更新

英雄条目的可选字段 `combat_summons` 来自同版基础技能描述的人工复核，映射保存在重建脚本中。目前 12 位英雄列出作战召唤物示例，9 位在逐项核对被动及四个技能后标为空列表，其他英雄省略此字段。出现“召唤”关键词或缺少某个强化的持有记录都不足以作出判断。这些记录不验证具体单位是否享受每一种强化加成。

```powershell
.\.venv\Scripts\python.exe scripts/rebuild_snapshot.py
.\.venv\Scripts\python.exe -m pytest -q tests/test_snapshot.py
```

重建脚本会校验输入的 SHA-256 摘要，生成强化、英雄、装备、别名、构筑和强化样本六张表到 `data/raw/cache/preview/`。正式表不自动覆盖。缓存不进入 Git。新环境缺少缓存时可加 `--download` 下载登记过的公开输入。动态地址内容变化时会停止，需人工核对后再更新清单。

维护新版本时，保留旧版文件，核对国服公告、样本时间窗和客户端版本。检查 `data/raw/` 中的强化、技能和物品笔记，尤其是规则改版与文本占位符。另行复核人工维护的规则、平衡、联动、版本摘要和来源表。先验证预览文件，再更新正式库及快照测试。
