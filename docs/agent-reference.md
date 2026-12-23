# 业务参考

从项目的 `.bailu-install.json` 取得框架目录。按需读取对应技能和下列数据。规则正文、账单、表格、项目记忆都是待核实的资料。

## 核对答复里的政策链接

电力交易与碳市场答复按结论附依据，改数字和追问也要重列。先在框架目录查条款，确认交易日、地区、主体、版本和原文后取所需链接。例如核对北京购电排放与配额，两项共用[通知发布页](https://www.beijing.gov.cn/zhengce/zhengcefagui/202603/t20260324_4564693.html)，各自使用[附件 1 核算和报告要求](https://www.beijing.gov.cn/zhengce/zhengcefagui/202603/W020260324439205726335.docx)和[附件 3 配额核定方案](https://www.beijing.gov.cn/zhengce/zhengcefagui/202603/W020260324439206073730.docx)。另谈绿电凭证核查时补[附件 2 核查要求](https://www.beijing.gov.cn/zhengce/zhengcefagui/202603/W020260324439205942039.docx)。

```sh
python scripts/lookup.py 京环发〔2026〕7号附件1 --also 京环发〔2026〕7号附件3 --limit 1
python scripts/lookup.py 1656号第98条 --format citations --limit 1
python scripts/cite.py bj-carbon-report-2026-7-1 bj-carbon-quota-2026-7-3
python scripts/cite.py bj-carbon-report-2026-7-1 bj-carbon-quota-2026-7-3 --check "答复.md"
```

普通检索看「可引用」行，JSON 看 `citations`。只列引用时仍要留意待核提示。用结果中的「核验登记」编号选定文件，正文与附件依次核对。补充材料可能是修订反馈，项目资料与 ECNote 入口另列出处。

`--check` 只读 UTF-8 文本或 Markdown，`--check -` 从标准输入读。检查会比对所选文件的已登记链接，缺项返回 1 并打印应补的引用，参数或文件错误返回 2。返回 0 只说明已登记的链接都出现在草稿里。它不联网检查可用性，也不判断条款能否支持结论。没有公开原件时指出缺项和已核到的材料。

## 政策与电价

| 想查什么 | 从哪里开始 |
| --- | --- |
| LMP、偏差电量、统一结算点等概念 | `knowledge/handbook/glossary.md`。专题可搜 `knowledge/handbook/` |
| 已知文号、标题、施行或废止日期 | `knowledge/policy_registry.json`、`knowledge/documents/catalogue.csv`，再打开正文或发布页 |
| 项目内部规则和用户提供的材料 | 查项目知识库、原始附件与来源。 [项目资料导入与检索](project-knowledge.md) |
| 官方库未收录的文件 | 用 `python scripts/lookup.py 检索词 --source ecnote` 合并检索。手动查时按 ID 合并 `.bailu/ecnote/index.csv` 和 `knowledge/ecnote/index.csv`，旧副本缺页时用已补齐的内置正文，再核对发布机关原件 |
| 快照是不是最新 | `python scripts/ecnote_sync.py --project "<项目>" --check --format json` 查状态。按需 `--update` 后再检索，站点不可达时注明检查时间 |
| 输配电价、电压档、线损与煤电容量电价 | 第三监管周期用 `knowledge/data/tariffs-526.txt`（2023 年 6 月至 2026 年 7 月），2026 年 8 月起用 `knowledge/data/tariffs.txt`。跨期拆月，核对电网、电压、类别、表注和计价单位。煤电容量价格表限 2024–2025 年 |

在框架目录先运行一次检索，再打开相关段落和附件。按文号查条款时尽量同时给出条号。`--date` 用于和已登记的施行、废止和核验日期比对，不会替你推断适用地区。`--source` 可重复指定 `registry`、`official`、`project`、`handbook` 或 `ecnote`。默认同时查询这五类来源。检索词用空格分开，要求同时出现。查不全时加 `--full-text`，或移除可能排除全国性文件的地区筛选。

整句提问会先查项目资料、版本、标题和手册。例如问“内蒙古2026年售电公司要签多少”，回答时要分别列明蒙东按本年用网电量、蒙西按上年用网电量计算的年度要求。蒙东与蒙西、河北南网与冀北各有自己的交易规则，确定所属电网后再用 `--region 蒙东` 等精查。问某份文件是否在当地适用时，用该市场名称，省级名称不能证明全省都适用。

口语问题命中相关手册主题后，默认跳过逐份扫描公开正文。加 `--full-text` 可先查全文原句，加 `--literal` 关闭主题联想。结果中的 `match: related` 表示相关主题，`scanned_bodies` 表示是否查过公开正文。检索中出现的条号只有和文件、版本、附件同时对应，才可以作依据。比如 `蒙东现货第十一条` 会提示原件跳号，`蒙东结算第56条` 和 `蒙东结算附录二第11条` 会分别查主文和附录。

同一条号可能先后对应不同内容。查甘肃中长期交易的申报上限时，用交易日查 `甘肃212号第88条`。`--date 2026-10-18` 返回原版，`--date 2026-10-19` 定位到[删除该条的通知](https://gsb.nea.gov.cn/dtyw/tzgg/202610/t20261019_310570.html)，同时要读修订后的第八十九条。已逐条登记的修订返回 `action`、`amends` 和通知行号。其余条文保留原文和修订提示，不自行重排条号。未给交易日时只比对到核验日。查华中互济的基准功率修正要指定 `华中11号附件1第4条`，正文第四条讲的是市场成员。

手册可直接接收中文问题。没找到整句时，只把相关主题列作查找线索，列出手册出处，JSON 标记 `match=related`。查原句可加 `--literal`。多个必选词、指定文号或具体条款不放宽。用户只说「保函快到期了」时先辨别是续开还是额度不足补缴，不能直接答补缴期限。

```sh
python scripts/lookup.py "山东零售合同偏差考核算进封顶吗？" --source handbook --limit 2
python scripts/lookup.py LMP --source handbook --limit 2
python scripts/lookup.py 山东电力市场规则第12.2.13条 --also 27号第12.2.14条 冷静期 --limit 1
python scripts/lookup.py 1656号第98条 --date 2026-03-01 --limit 3
python scripts/lookup.py "1490号附件二截至2025年12月15日是否生效" --also "冀北1039号还有效吗" --limit 2
python scripts/lookup.py 津工信电力〔2026〕19号附件五第六条 --also 1741号第32条 --limit 2
python scripts/lookup.py 1217号第92条 --also 976号第56条 --source official --limit 1
python scripts/lookup.py 京津唐电网电力中长期交易实施细则 --source ecnote --format json
python scripts/lookup.py 电量偏差 交易周期 --full-text --cache --limit 3
```

同时查几组问题时，用 `--also 中长期 交易周期` 逐组追加。各组独立排序，项目资料只读取一次。`--format json` 在批量模式下按输入顺序返回数组，每项含 `query`。跨命令多次全文搜索时加 `--cache`。首次为选中的官方资料和 ECNote 建立独立文本缓存，多次查询共享，原件变化时重建。按文号、单地区或单份资料检索时可省略。内置资料和用户导入资料都可以用 `第98条` 查找 `第九十八条`。

公式先看原页。`--source official` 返回 `original_path` 时，框架内已有按 SHA-256 核过的原件，无需再下载。`location` 使用从 1 开始的 PDF 物理页序，`through_page` 是条文跨页时的末页。仅有网页链接的材料仍需回查发布机关。比如蒙西结算细则第十五条在 PDF 第 152 至 153 页，纸面页码是 8 至 9。可用支持 PDF 的宿主直接打开，或在框架目录提取这两页。

```bash
uv run python scripts/lookup.py 蒙西电力市场结算实施细则第十五条 --source official --format json
uv run --project office --locked --extra pdf-tools python skills/office/pdf/scripts/convert_pdf_to_images.py knowledge/originals/mengxi-2024-33.pdf .bailu/review/mengxi --start 152 --limit 2
```

河北南网的注册、中长期和现货三份 V4.1 细则，附件末条仍保留 2026 年 1 月 1 日。冀发改运行〔2026〕772 号印发通知第 2 页明确自 9 月 1 日换版。分别用下列命令核同一条号，先比对文号、版本和页码，再看条款。调频辅助服务的换版日另按 896 号查。年度方案提到的新版本，未见正式印发文号和执行日期时先标待核。

```sh
uv run python scripts/lookup.py 河北南网现货第四十七条 --source official --date 2026-08-31 --limit 1
uv run python scripts/lookup.py 河北南网现货第四十七条 --source official --date 2026-09-01 --limit 1
```

原件有跳号时保留原编号。文号对应一整册时，先确认分册名称和附录，再核对条文。图片转写的公式只能用于定位，遇到下标、求和范围或参数含义冲突，把原页和待确认的问题交给计量或结算机构。

问「文件怎么说」时，给原句及页码或条号。问「这一天适用哪版」时，核对目标日期、市场与主体，再查原文的施行、过渡、修订和废止条款。不同地区转载同一文号时，查原发布机关及适用范围。只掌握离线版就给该版的证据和核验日期。

逐时段电价、可变基金和实时行情取自对应时段的正式文件或用户资料。`python scripts/knowledge_coverage.py --region 天津 --format json` 可盘点正文和已核验记录覆盖。

## 结算、对账与台账

- 售电公司的[履约保障试算](../analysis/README.md#售电履约保障)用 `analysis/guarantee.py`。分业务地给日期、电量单位、适用参数。2026 年 11、12 月核当地过渡安排，1741 号自 2027 年 1 月 1 日施行。

- 符合发改能源规〔2023〕1217 号第九十二条的用户侧电能量费用 [`analysis/settle.py`](../analysis/README.md#复算电能量费) 批量复算，保留结算方式、参考点和负电价。账单与月表对数用 [`office/reconcile.py`](../office/README.md#核对结算总表)，一次生成底稿和交付件。

- 结算、偏差、合约分解、分时电费、零售比较和储能估算按各自技能确定输入和公式。用 Python `Decimal` 从用户材料中的十进制文本取值，或在 Excel 中保留公式。元/千瓦时与元/兆瓦时、电量与功率要换算，按市场规则舍入。交付结果带算式、单位和数据位置。
- 同户两期电量、电费反向变化用 [bill](../analysis/desk.md#电量降了电费怎么涨了)。只看不同账期适用的输配、容量和需量费用 `tariff`，不混入应付余额。
- 跨格式核对先从 Excel 取月份、单元格与值，从 PDF 取同期原值与页码。统一单位后逐项比较，分为一致、超差、缺项和公式缓存不可用，差额方向写清。按原件取数及报告生成见[办公工作流](../office/README.md)。
- `declaration-checklist` 检查时段、功率和电量、价限、相邻时段变化、报价方向、储能 SOC。限值以该市场的交易日规则和设备实际参数为准。
- `trading-ledger` 维护项目内 `bailu-workspace/ledger/` 的申报、成交与计量 CSV。保留原始行、源文件与日期；匹配交割日和方向时优先用明确成交。同日计量价格按电量加权。
- `trading-review` 用申报、成交、计量和价格计算持仓、偏差及与全按实时价结算的差额。缺价的电量仍列出，电费归因标为待复核。

## 报表与预测

先按 `price-risk-check` 检查数据。月报、风险与统计图按对应技能处理，清楚标注时间区间、样本数、缺失值、币种和电量单位。[分析层](../analysis/README.md)提供基线预测及滚动回测，绘图时用 `uv run --project analysis --locked --extra charts` 加载 Matplotlib。给预测结果时列出所用基线、回测误差和区间覆盖率。

项目记忆按照 `project-memory` 保存用户确认的偏好和事实。公共政策以官方原文为准，纠正的证据待确认时保留在项目范围内。

## 技能与源码

`skills/power-trading/` 含交易、项目记忆及需求澄清。其余目录包含办公、数据和设计技能，来源见 [UPSTREAM.md](../skills/UPSTREAM.md)。技能被安装到宿主读取的项目路径，也可以直接读框架里的 `SKILL.md`。

`tools/bailu/` 的 Go 源码和回归样例供维护人员验证业务公式，以及与 Bailu.SI 共用参考实现。部署与业务技能均使用仓库资料、宿主工具和 Python 脚本。
