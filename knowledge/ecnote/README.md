# ECNote 政策快照

若旧版导出恰好停在 20 个单元，又没有页次，暂按仅供定位处理。20 是网页一页能显示的数量。核到总数、页次和连续编号后，即使全文正好 20 条也可以解除这项提示。

例行刷新发布前会检查正文和索引。遇到主分支有新提交时，如果快照没有变动，任务会自动接到新提交上，复查后再发布。若两边同时改了正文或索引，任务保留上次发布的游标，并把本次差异存成 `ecnote-unpublished`，可在 GitHub Actions 下载，保留五天。下一次例行刷新按新版本重算。Gitee 根据发布任务编号同步，预览、无变动和延期均不触发推送。

维护者获准复核缺页时，可在 GitHub 的 `Refresh ECNote snapshot` 手动任务中填 `review_ids`，用空格分隔已收录的 ID。任务直连源站，每次请求至少间隔 65 秒。收到限流响应会停止请求，后续任务至少等一小时并遵守更长的服务端等待时间。连续三份无法核验时结束本批次，并写入半小时的暂停时间。复核和例行刷新共用暂停记录。中断时单独缓存已核验的分页，重跑前先比对首页。任务只生成保留两天的 `ecnote-review` 复核包。`review.json` 列出未完成的 ID 和原因，`docs/` 只含页数、顺序和单元数一致的正文。核对新旧版本及缺字后再合入。此路径没有仓库写入权限，不改变已部署项目。日常刷新留空该项。

这批资料是框架收录的补充知识库。2026 年 11 月 27 日首次收录 2,180 篇，v0.8.6 随附 3,076 篇。已部署项目将增量更新写入自己的 `.bailu/ecnote/`，该目录也记录最后一次检查。每篇文档的头部保留 ECNote 收录地址和目录字段。资料原有权利由各自权利人保留。项目许可证覆盖框架自身内容。参见[第三方声明](../../NOTICE.md)和[来源站点](https://ecnote.alioc17.cn/)。

快照由 `index.json`、`index.csv` 和归一化的 `docs/` 组成。`evidence.json` 单独登记复核过的发布机关链接。转录中的 Word 内网链接域代码已清除，保留法规标题。站点页面、登录页面和抓取日志不随框架发布。

遇到扫描件、低质量文字或缺页时，`lookup.py` 和 `knowledge_coverage.py --archive-id` 会尽量显示收录页标注的原件入口。`source_hint` 只随正文头部保存，读取目录时无需加载。它来自收录页，链接可访问性和文件版本均未核实，不计作 `evidence.json` 中的证据。先核对发布机关、文号和附件名称，再引用正文。检索过程不会自动访问这些链接。

政策快照随公开仓库部署，可以离线检索。在框架根目录运行 `python scripts/lookup.py 1656号第98条 --source ecnote --limit 2`，或用宿主搜索工具在 `index.csv` 中按地区、标题和文号筛选，按匹配的 `id` 打开 `docs/<id>.md` 核对正文。

长文分多页展示。新采集的分页记录用 `pages` 标记页数，`clauses` 记录站点划分的文本单元数。`U0096` 一类锚点表示网页单元，法规条号以正文为准。同步会核对文件、页次、单元顺序与总数。中断时保留已验证的分段，下次核对首页后续取，整篇齐备后才更新索引。旧项目缺页时，检索优先采用已补齐的内置副本。

站点可能同一天补登旧文件、下架其他文件，篇数没有变化。仓库定时更新会轮查历史目录，每轮最多 4 页，保留历史副本。本地运行 `--update` 时可加 `--history-pages 4`，默认只在总量短缺时按年份补查。`ecnote_original_only` 表示需要找原件，`ecnote_incomplete` 提示分页或长度不符，`ecnote_extraction_damage` 提示乱码，`ecnote_missing_number` 表示发现只有年份、缺少序号的文号，`ecnote_low_quality` 表示站方标记了文字质量问题。此类材料仅用于定位。站点没有收录的文件仍需到发布机关查询。

新部署的项目在 `.bailu/ecnote/` 只保存变化的正文和索引。该目录中的 `.overlay-v1` 用于区分增量和旧版整库副本。查项目总数用 `python scripts/knowledge_coverage.py --project <项目目录> --check --summary --format json`，直接数增量目录里的文件会漏掉内置文档。

省份、日期、状态取自收录目录。索引中有历史通知、征求意见稿和解读文章，也有空白或未确认字段。需要判断某个交易日的适用规则时，请核对发布机关的原文及修订记录。框架独立核验的官方原文位于 `knowledge/documents/`。

在框架目录运行 `python scripts/knowledge_coverage.py --check --format json` 可核对内置索引、正文头部和版本引用。加 `--project <项目目录>` 可核对增量快照。`audit.warnings` 列出提取乱码、缺少原文或关键参数、未标状态、与官方废止记录冲突的文档。引用受影响的条款、表格或公式时，打开发布机关原件核对文字、单位和符号。

定位单份快照后，可用 `python scripts/knowledge_coverage.py --archive-id <ID> --format json` 查询引用限制和版本证据。仅收录扫描件说明、平台登录通知、网页导航，或出现提取乱码和关键参数缺失的快照用于定位。效力以核验记录与官方原文判断。缺少证据的状态保留为未知。

| 受影响的快照 ID | 可核对的原件 |
| --- | --- |
| `JS-JSPEC-NOTI-2025-004` | [国务院令第 722 号《优化营商环境条例》](https://www.beijing.gov.cn/zhengce/gwywj/201910/t20191024_449051.html)为完整的 72 条。引用时按[官方正文](../documents/国家/国务院令第722号-优化营商环境条例.md)查条次，勿将网页的 66 个单元当成 66 条法规。 |
| `BJ-BJPX-NOTI-2026-011`、`CN-CNPX-NOTI-2026-005`、`FJ-FJPX-DISC-2026-112` | [发改能源〔2026〕884 号](https://www.ndrc.gov.cn/xxgk/zcfb/tz/202606/t20260625_1406079_ext.html)及[规划原件](https://www.ndrc.gov.cn/xxgk/zcfb/tz/202606/P020260625612978907651.pdf)。三个地区的目录指向同一份规划。 |
| `QH-QHPX-DISC-2024-010` | [青发改价格〔2024〕179 号](https://pmos.qh.sgcc.com.cn/px-settlement-infpubmeex/fileService/download?fileId=n55872b098cc44ea3a8d5627dfd202133)原件为 OFD。请按原页核对时段和浮动基数，勿从缺字的分条快照提取数值。 |
| `BJ-BJPX-NOTI-2026-001` | [发改价格〔2026〕1077 号附件 1](https://www.ndrc.gov.cn/xxgk/zcfb/tz/202607/P020260710613207914509.pdf)提供原始表格。[已核验的离线电价表](../data/tariffs.txt)按省级电网列值。 |
| `CN-HBJ-ZCFG-2026-018` | [国家能源局华北监管局转载的正式通知及附件](https://hbj.nea.gov.cn/zxbs/dlywzzxkhnyhyxyyw/flfgjxggd/202612/t20261210_314119.html)可查承装（修、试）电力设施许可证注销管理办法。 |
| `HA-ZB-DETL-2026-001` | [河南能源监管办发布的《河南省电力中长期市场实施细则》](https://henb.nea.gov.cn/dtyw/tzgg/202606/t20260626_303656.html)含完整规则。官方文库目录也收录了该网页正文。 |
| `NX-NXPX-DISC-2026-012` | [宁夏发展改革委发布的 V2.0 通知与附件](https://fzggw.nx.gov.cn/tzgg/202603/t20260330_5205122.html)可用于查历史试运行方案。核算调节速率需要核对附件公式和目标交易日版本。 |
| `SN-SNPX-DISC-2026-127`、`SN-SNPX-DISC-2026-129` | [发改能源〔2026〕622 号原通知](https://www.ndrc.gov.cn/xxgk/zcfb/tz/202606/t20260601_1405606.html)及[国家能源局解读](https://www.ndrc.gov.cn/xxgk/jd/jd/202606/t20260601_1405604_ext.html)分别提供指南原件和答记者问。 |
| `HB-HBPX-DETL-2024-103` | [华中能源监管局修订通知和附件](https://hzj.nea.gov.cn/xxgk/zcfg/202508/t20250822_286059.html)用于核对新版及原规则的废止安排。 |
| `SX-SXPX-RULE-2024-001` | [山西能源监管办发布的 V15.0 正式文件](https://sxb.nea.gov.cn/dtyw/jggg/202501/P020250122517294268027.pdf)载明 2025 年 1 月 1 日施行。 |
