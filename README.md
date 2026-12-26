# 白露电力交易系统 · Bailu

**一天签了 960 兆瓦时，客户也用了 960。晚高峰还缺多少？**

[English](README.en.md) · [使用指南](docs/user-guide.md) · [宿主接入](docs/agent-hosts.md) · [交易工作流](docs/trading-workflows.md) · [交班核对表](docs/practitioner-workflows.md) · [更新日志](CHANGELOG.md)

白露是一个项目级电力交易 Agent 框架。打开自己的 Agent，用预测、合同、成交回执和结算依据，查分时持仓、复核申报、算电能量损益。政策可以回查发布机关，账单差异能追到原页和单元格。行情使用本地文件与公开只读来源，申报由有权限的人确认执行。

[用 12 份模拟结算单试一遍](office/README.md#核对结算总表) · [按时段复算电能量费](analysis/README.md#复算电能量费) · [全年回测与耗时对照](docs/performance.md) · [查看一次完整升级](skills/power-trading/framework-maintenance/SKILL.md)

## 给群里的机器人查政策

同事在群里问“北京绿电能抵多少碳排？”，接着问“那配额呢？”。机器人要能换到配额核定方案，在本轮重新列出发布页和附件。缺了适用地区时先问清楚。

- **后台能上传知识库**　下载 [手册包](https://github.com/Muguett-DBY/bailu-power-trading/releases/download/v1.1.0/bailu-bot-handbook.zip) 或 [纯文本包](https://github.com/Muguett-DBY/bailu-power-trading/releases/download/v1.1.0/bailu-bot-text.zip)，解压后只上传 `knowledge` 里的文件。把 [BOT.md](BOT.md) 放到机器人指令里。
- **能调工具**　接入只读 MCP、HTTP/OpenAPI 或 Dify 外部知识库。服务只查公开副本，不读取项目账单、记忆或导入资料。
- **只拿到通知地址**　需要先有能收消息、能回复的机器人。飞书、其他群聊平台和已有工作流共用同一套检索入口。

[机器人接入与验收](docs/chatbots.md) · [完整资料包](https://github.com/Muguett-DBY/bailu-power-trading/releases/download/v1.1.0/bailu-bot-full.zip) · [JSONL](https://github.com/Muguett-DBY/bailu-power-trading/releases/download/v1.1.0/bailu-bot-jsonl.zip) · [国内镜像导出方法](docs/chatbots.md#上传资料)

## 一句话部署

在 Agent 中打开要工作的项目目录，复制这段话。GitHub 和 Gitee 共用一套步骤。

```
请把当前文件夹部署为 Bailu 电力交易工作区。用已有 Git 和 Python 3.10+。先下载 https://raw.githubusercontent.com/Muguett-DBY/bailu-power-trading/main/scripts/bootstrap.py ，失败、超时或返回网页时换 https://gitee.com/Muguett/bailu-power-trading/raw/main/scripts/bootstrap.py 。每次最多等 15 秒。两个文件入口均不可用时，从 https://github.com/Muguett-DBY/bailu-power-trading.git 或 https://gitee.com/Muguett/bailu-power-trading.git 浅克隆 main 到项目内的 bailu-power-trading 目录，使用其中的 scripts/bootstrap.py。如已部署或该目录已存在，克隆到项目内新临时目录取脚本，保留原有文件。运行脚本时传入 --project 当前工作区绝对路径、--mirror github 或 gitee（与成功的镜像一致）。根据宿主加 --host，例如 workbuddy、codex、claude-code、zcode 或 opencode。工作区已有 .bailu-install.json 时加 --update。完成后报告技能目录和知识库验收结果。
```

所有项目都安装到 `.agents/skills/`。Claude Code、WorkBuddy 代码开发项目等需要专用路径时，通过 `--host` 一并部署。豆包工作或其他能读取本机工作区的客户端可按提示直接读取框架规则和技能。详情见[宿主接入表](docs/agent-hosts.md)。

部署后可直接问 **「怎么用 Bailu？我想先查政策或核对账单」**。默认安装全部技能。希望缩短宿主的技能列表，可在部署提示中加上 **「只装核心入口，传 `--skill-group core`」**。宿主只发现 8 个常用入口，其他技能仍可从源码按需读取。 [任务示例与模块配置](docs/user-guide.md)

## 用一笔模拟交易交班

> 用白露的 shift 样例还原决策时点的持仓。午间和晚峰各多签或少签多少？用实绩复盘，告诉我哪一项让批零价差变了，交付分时底稿。

| 模拟售电组合 | 申报前预计 | 盘后实绩 |
| --- | ---: | ---: |
| 午间 11–13 时，多签 40 MWh | −8,000 元 | −4,000 元 |
| 晚峰 18–20 时，少签 40 MWh | 20,000 元 | 28,000 元 |
| 批发电能量费，含 364,800 元固定合约金额 | 376,800 元 | 388,800 元 |
| 零售电能量收入 | 384,000 元 | 384,000 元 |
| **电能量价差损益** | **7,200 元** | **−4,800 元** |

这两段单独按参考点价格算。模拟中日前量和计量相同，基差为零，未计其他费用。[查看复算过程、横表导入和模拟输入](analysis/desk.md)。

## 试一笔有差异的账

> 用框架提供的模拟结算单和总表做月度核对。先告诉我哪一笔差了多少，列出账单页码和总表格位，再交付明细和简报。

示例里，9 月账单第 3 页是 746,320 元，总表 `月度汇总!C10` 是 745,040 元。电量换算到同一单位后相等，金额相差 **1,280 元**。其余 23 项相符。换成实际文件时，先让 Agent 确认字段、月份和单位，再按[对账配置](office/examples/settlement-spec.json)执行。

## 能做什么

```mermaid
flowchart LR
    A["项目文件与公开资料"] --> B["数据核验与规则定位"]
    B --> C["基线预测与策略情景"]
    C --> D["申报草稿与决策档案"]
    D --> E["人工确认、结算与复盘"]
    E --> F["项目记忆"]
```

| 任务 | 入口 |
| --- | --- |
| 代理户增减、缺省值、阶梯报价、漏点和储能计划 | [申报前检查](analysis/desk.md#曲线回执与价格)，无价格也能核对电量曲线 |
| 省间比价、送受端折算、华中省间整点曲线 | [按通道核价、按刻钟核电力](analysis/desk.md#省间报价和下发曲线)，逐段列网损与输电价 |
| 混合时标、不同版本和 96 点横表 | [导出表对齐](analysis/desk.md#交易中心导出的横表怎么对齐)，查看每个时段的原表列和可用时刻 |
| 月内滚动、在途委托和签约余量 | [多日覆盖](analysis/desk.md#月内滚动下单前还有多少空间)，用指定时点的成交回报复核上下限 |
| 合同月总量和日总量都对，晚峰却少了 | [逐日逐时段查下发差额](analysis/desk.md#合同月总量对了分时曲线还差在哪)，按差异点回到原表 |
| 厂里用电少了，电费却涨了 | [拆开用量、分时结构和单价](analysis/desk.md#电量降了电费怎么涨了)，按账期回查电网原表 |
| 关口换表、上下网电量、虚拟电厂调节差额 | [分户与计量核对](analysis/desk.md#响应复核和关口电量)，区分内部复算与机构认定 |
| 对比初版、修订版与已入账追退补 | [月结与问询](analysis/desk.md#月结问询与履约)，逐笔拆量变和价变，按接收对象拟草稿 |
| 山东套餐比价和解约、天津零售、山东新能源差价、绿电环境价值 | [按地区核对](analysis/desk.md#地方规则单独核对)，先限定交易年度、主体与分配关系 |
| 江西用户整月签够了，为什么某天还有 500 元偏差回收 | [复算合同与机制电量](analysis/desk.md#江西签约和分时结算)，看 48 段差额在当日怎么抵消 |
| 广西年度分月差 30 MWh，月度及以上差 50 MWh，该按哪个回收 | [分开核签约、零售与履约](analysis/desk.md#广西签约和零售)，先看中长期减日前的价差方向 |
| 天津小时级绿电签了 48 MWh，环境价值只结 42 MWh | [逐小时分到合同](analysis/desk.md#天津小时级绿电合同都对上了怎么少结了六兆瓦时)，分别查发用两端的短量和赔付方向 |
| 多地区数据采集与治理 | `market-data-intake` 登记来源、观测时间、文件指纹、市场和交割口径 |
| 电价、价差、负荷、风电、光伏和供需分析 | `market-forecasting` 与 [滚动回测脚本](analysis/README.md)，报告误差和预测区间覆盖率 |
| 现货结算、偏差、分时电费、零售方案和储能 | 对应交易技能、规则引用与可复算公式 |
| 售电履约保障和补缴缺口 | [按业务日试算](analysis/README.md#售电履约保障)，区分 1595 号历史复算和 1741 号新办法 |
| 年度保供签约和合同变更 | [按批次核签约缺口](analysis/desk.md#保供合同离签约目标还差多少)，列出未确认的申请和被替代的旧回执 |
| 持仓监控、收益测算、策略比较 | `position-monitoring`，按指定时点核查风险阈值、情景和成本归因 |
| 申报准备、日志、档案、人工确认和复盘 | `trading-workflow`，草稿与实际台账分开保管 |
| 核对 Excel、PDF，交付 Word、Excel 和 PowerPoint | `office-workflow` 和[办公脚本](office/README.md) |
| 记录项目偏好和更正、遇到关键问题时提问 | `project-memory`、`clarify-request`，使用项目记忆和宿主提问入口 |
| 导入地方规则、内部制度或参考资料 | `project-knowledge` 保存原件和来源，`policy-lookup` 在查规则时一并检索 |

首个业务任务可以这样发起：

> 用项目里的日前价格、实时价格、负荷和风光出力，准备下一个交易日的申报。核对地区规则、时段和价格单位，给出带回测误差的基线和风险情景，生成待人工确认的草稿与决策记录。

基线由历史数据计算。天气、供需变化和市场报价需要可追溯的输入，交易由有权限的业务人员确认执行。[工作流与输入合同](docs/trading-workflows.md)

## 已部署项目升级

在已部署的项目中对 Agent 说 **「更新框架」**。旧版项目也在原目录更新，Agent 在同一轮处理兼容并核对结果。升级成功时会显示 **v1.0.0 → v1.0.1** 这样的版本变更，以及源码提交、来源镜像和本次变更。 [更新日志](CHANGELOG.md) · [Gitee 同步记录](https://github.com/Muguett-DBY/bailu-power-trading/actions/workflows/gitee-mirror.yml)

旧版 WorkBuddy 会补齐 `.workbuddy/skills/`，原目录和本地编辑继续保留。项目知识库、记忆、用户规则和业务底稿留在原处。框架托管的规则随版本更新，自己写过的入口由你管理。升级后可直接追问 **「北京绿电抵多少碳排？那配额怎么核定？」**，核对两次答复是否分别列出核算要求与配额方案的附件。[查看链接与漏项检查方法](docs/agent-reference.md#核对答复里的政策链接)

命令行运行方式如下。框架目录从项目根目录的 `.bailu-install.json` 读取。

```text
python "<框架目录>/scripts/bootstrap.py" --project "<项目绝对路径>" --update
```

只查版本用 `--check-update`。检查不应用升级，验证快进关系时可能下载 Git 对象或解除浅克隆。补装宿主用 `--update --host <宿主>`。升级先核验候选框架和知识库，再快进应用。结果保存在 `.bailu/update-last.md`，失败时会报告回滚结果。导入资料和项目记忆继续由项目管理。 [文件归属与布局](docs/architecture.md)

Windows 会先查可用的 Git，再查 Git for Windows 的安装位置。已有自己的 Git 路径时可以加 `--git "<git.exe 的绝对路径>"`。

本地缺少更新脚本或版本早于 v0.8.2 时，Agent 直接从 GitHub 或 Gitee 获取官方更新器。旧脚本退出后缺少本轮报告或部署提交记录时，Agent 也会用新版更新器完成这轮请求。宿主需能读取工作区和官方更新入口，并执行 Git 与 Python。 [Agent 更新步骤](skills/power-trading/framework-maintenance/SKILL.md)

## 遇到故障时

在宿主里说 **「修复这个框架错误，通过测试后提交 GitHub 和 Gitee PR」**。Agent 先恢复当前任务，确认是框架缺陷后在独立副本修复。按授权提交后，面向 GitHub `main` 的非草稿 PR 通过 Windows 和 Linux 检查且可合并时自动合并。主分支复检通过后同步 Gitee。在项目里发送「更新框架」取得修复。 [框架修复指南](docs/framework-repair.md)

## 知识库

在项目内可以直接说 **「把这个政策文件导入项目知识库」** 或 **「把这个网页作为项目资料导入」**。导入内容存到项目自己的 `.bailu-knowledge/`，保留原件、来源和版本记录，随该项目的文件管理。查询规则时可同时查项目资料和下表的框架内置资料。 [导入、检索与版本说明](docs/project-knowledge.md)

| 本地内容 | 覆盖 |
| --- | --- |
| 电力交易手册 | 54 个文件，1082 个主题，含[北京碳核算与配额](knowledge/handbook/beijing-carbon.md) |
| 官方政策文库 | 373 条索引对应 303 份原件。108 份 PDF 和 1 份 OFD 可按原页查找，220 条版本记录注明核验范围 |
| ECNote 补充快照 | 离线正文、JSON 与 CSV 索引，篇数随定时同步更新 |
| 电价参数 | 两个监管周期各 34 张输配电价表，按账期和电网定位到原页。另有 33 条 2024–2025 年煤电容量电价 |

在框架目录用一个命令定位版本登记、官方文库、项目资料、手册和 ECNote。默认先查索引和已知文号，没命中时再读正文。用 `--full-text` 扩大搜索，用 `--limit` 控制回传篇数。

```sh
python scripts/lookup.py 1656号第98条 --date 2026-03-01 --limit 3
python scripts/lookup.py "绿电成交后没发够，绿证怎么结？" --source handbook --limit 2
python scripts/lookup.py 津工信电力〔2026〕19号附件5第6条 --source official --limit 1
python scripts/lookup.py 1217号第92条 --also 976号第56条 --source official --limit 1
python scripts/lookup.py 中长期 交易周期 --region 山东 --full-text --limit 3
```

政策结论按地区、交易日、主体与发文机关原文判断。对快照乱码、缺失状态与冲突标签，请查[来源说明](knowledge/ecnote/README.md)和官方文件。

ECNote 会持续收录新文件。GitHub 每天两次增量刷新内置快照，校验通过后才提交正文和索引。项目中仍可随时检查和同步，新增内容写入 `.bailu/ecnote/`。检查结论默认复用 24 小时。站点不可达时使用当前快照并注明日期。 [同步技能](skills/power-trading/ecnote-sync/SKILL.md) · [同步记录](https://github.com/Muguett-DBY/bailu-power-trading/actions/workflows/ecnote-freshness.yml)

```text
python scripts/ecnote_sync.py --project "<项目>" --check --format json
python scripts/ecnote_sync.py --project "<项目>" --update --format json
python scripts/knowledge_coverage.py --project "<项目>" --check --format json
python scripts/knowledge_coverage.py --check --summary --format json
python scripts/knowledge_coverage.py --region 天津
```

## 开发与复验

办公与分析可选依赖由 uv 管理。`tools/bailu/` 的 Go 源码用于验证业务公式，并与桌面项目同步。

```sh
uv run python -m unittest discover -s scripts
uv run --project office --locked python -m unittest discover -s office
uv run --project analysis --locked python -m unittest discover -s analysis
go -C tools/bailu test ./...
```

[业务参考](docs/agent-reference.md) · [MIT 许可证](LICENSE) · [第三方声明](NOTICE.md)
