# ECNote 政策快照

这批资料是框架早期收录的补充知识库。首次采集于 2026 年 11 月 27 日，当时包含 2,180 份资料；此后用 `python scripts/ecnote_sync.py --update` 增量补齐，索引、CSV 与 `docs/` 一起改写，最近一次检查时间记在 `.sync-state.json`。每份文档的头部保留 ECNote 收录地址及目录字段。资料原有权利由各自权利人保留。项目许可证覆盖框架自身内容。参见[第三方声明](../../NOTICE.md)和[来源站点](https://ecnote.alioc17.cn/)。

快照由 `index.json`、`index.csv` 和归一化的 `docs/` 组成。`evidence.json` 单独登记可用于复核的发布机关链接。两份文档里合计六个内网失效链接已清除。站点页面、代理留档、登录页面和抓取日志保存在原始归档中。

政策快照随公开仓库部署，可以离线检索。用宿主搜索工具在 `index.csv` 或 `index.json` 按地区、标题和文号筛选，按匹配的 `id` 打开 `docs/<id>.md` 核对正文。已知短语时，对筛出的正文文件搜索相关条款和上下文。

省份、日期、状态取自收录目录。索引中有历史通知、征求意见稿和解读文章，也有空白或未确认字段。需要判断某个交易日的适用规则时，请核对发布机关的原文及修订记录。框架独立核验的官方原文位于 `knowledge/documents/`。

在框架根目录运行 `python scripts/knowledge_coverage.py --check --format json` 可核对全部索引、正文头部和版本引用。输出的 `audit.warnings` 列出提取乱码、缺少状态，以及收录标签与已核验废止记录冲突的文档。引用受影响的条款、表格或公式时，打开发布机关原件核对文字、单位和符号。

定位单份快照后，可用 `python scripts/knowledge_coverage.py --archive-id <ID> --format json` 查询引用限制和版本证据。报告有抽取乱码时，该快照仅用于定位。效力以核验记录与官方原文判断。缺少证据的状态保留为未知。

| 受影响的快照 ID | 可核对的原件 |
| --- | --- |
| `BJ-BJPX-NOTI-2026-001` | [发改价格〔2026〕1077 号附件 1](https://www.ndrc.gov.cn/xxgk/zcfb/tz/202607/P020260710613207914509.pdf)提供原始表格。[已核验的离线电价表](../data/tariffs.txt)按省级电网列值。 |
| `HA-ZB-DETL-2026-001` | [河南能源监管办发布的《河南省电力中长期市场实施细则》](https://henb.nea.gov.cn/dtyw/tzgg/202606/t20260626_303656.html)含完整规则。官方文库目录也收录了该网页正文。 |
| `NX-NXPX-DISC-2026-012` | [宁夏发展改革委发布的 V2.0 通知与附件](https://fzggw.nx.gov.cn/tzgg/202603/t20260330_5205122.html)可用于查历史试运行方案。核算调节速率需要核对附件公式和目标交易日版本。 |
| `SN-SNPX-DISC-2026-127`、`SN-SNPX-DISC-2026-129` | [发改能源〔2026〕622 号原通知](https://www.ndrc.gov.cn/xxgk/zcfb/tz/202606/t20260601_1405606.html)及[国家能源局解读](https://www.ndrc.gov.cn/xxgk/jd/jd/202606/t20260601_1405604_ext.html)分别提供指南原件和答记者问。 |
| `HB-HBPX-DETL-2024-103` | [华中能源监管局修订通知和附件](https://hzj.nea.gov.cn/xxgk/zcfg/202508/t20250822_286059.html)用于核对新版及原规则的废止安排。 |
| `SX-SXPX-RULE-2024-001` | [山西能源监管办发布的 V15.0 正式文件](https://sxb.nea.gov.cn/dtyw/jggg/202501/P020250122517294268027.pdf)载明 2025 年 1 月 1 日施行。 |
