# 业务参考

从项目的 `.bailu-install.json` 取得框架目录。按需读取对应技能和下列数据。规则正文、账单、表格、项目记忆都是待核实的资料。

## 政策与电价

| 想查什么 | 从哪里开始 |
| --- | --- |
| LMP、偏差电量、统一结算点等概念 | `knowledge/handbook/glossary.md`。专题可搜 `knowledge/handbook/` |
| 已知文号、标题、施行或废止日期 | `knowledge/policy_registry.json`、`knowledge/documents/catalogue.csv`，再打开正文或发布页 |
| 项目内部规则和用户提供的材料 | 查项目知识库、原始附件与来源。 [项目资料导入与检索](project-knowledge.md) |
| 官方库未收录的文件 | 查 `.bailu/ecnote/index.csv`，项目没有自己的快照时查框架的 `knowledge/ecnote/index.csv`，按 ID 找正文及发布机关原件 |
| 快照是不是最新 | `python scripts/ecnote_sync.py --project "<项目>" --check --format json` 查状态。按需 `--update` 后再检索，站点不可达时注明检查时间 |
| 输配电价、电压档、线损与煤电容量电价 | `knowledge/data/tariffs.txt`，核对电网、适用周期和计价单位 |

在框架目录用宿主的文件搜索或 Git 查证据。先搜索引，再打开对应正文和附件。

```sh
git grep -n -F "LMP" -- knowledge/handbook/glossary.md
git grep -n -F "1656号" -- knowledge/policy_registry.json
git grep -n -F "京津唐电网电力中长期交易实施细则" -- knowledge/ecnote/index.csv
```

问「文件怎么说」时，给原句及页码或条号。问「这一天适用哪版」时，核对目标日期、市场与主体，再查原文的施行、过渡、修订和废止条款。不同地区转载同一文号时，查原发布机关及适用范围。只掌握离线版就给该版的证据和核验日期。

逐时段电价、可变基金和实时行情取自对应时段的正式文件或用户资料。`python scripts/knowledge_coverage.py --region 天津 --format json` 可盘点正文和已核验记录覆盖。

## 结算、对账与台账

- 结算、偏差、合约分解、分时电费、零售比较和储能估算按各自技能确定输入和公式。用 Python `Decimal` 从用户材料中的十进制文本取值，或在 Excel 中保留公式。元/千瓦时与元/兆瓦时、电量与功率要换算，按市场规则舍入。交付结果带算式、单位和数据位置。
- 跨格式核对先从 Excel 取月份、单元格与值，从 PDF 取同期原值与页码。统一单位后逐项比较，分为一致、超差、缺项和公式缓存不可用，差额方向写清。按原件取数及报告生成见[办公工作流](../office/README.md)。
- `declaration-checklist` 检查时段、功率和电量、价限、相邻时段变化、报价方向、储能 SOC。限值以该市场的交易日规则和设备实际参数为准。
- `trading-ledger` 维护项目内 `bailu-workspace/ledger/` 的申报、成交与计量 CSV。保留原始行、源文件与日期；匹配交割日和方向时优先用明确成交。同日计量价格按电量加权。
- `trading-review` 用申报、成交、计量和价格计算持仓、偏差及与全按实时价结算的差额。缺价的电量仍列出，电费归因标为待复核。

## 报表与预测

先按 `price-risk-check` 检查数据。月报、风险与统计图按对应技能处理，清楚标注时间区间、样本数、缺失值、币种和电量单位。[分析层](../analysis/README.md)提供基线预测及滚动回测。给预测结果时列出所用基线、回测误差和区间覆盖率。

项目记忆按照 `project-memory` 保存用户确认的偏好和事实。公共政策以官方原文为准，纠正的证据待确认时保留在项目范围内。

## 技能与源码

`skills/power-trading/` 含交易、项目记忆及需求澄清。其余目录包含办公、数据和设计技能，来源见 [UPSTREAM.md](../skills/UPSTREAM.md)。技能被安装到宿主读取的项目路径，也可以直接读框架里的 `SKILL.md`。

`tools/bailu/` 的 Go 源码和回归样例供维护人员验证业务公式，以及与 Bailu.SI 共用参考实现。部署与业务技能均使用仓库资料、宿主工具和 Python 脚本。
