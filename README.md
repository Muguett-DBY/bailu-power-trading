[![Bailu Power Trading · 模拟售电组合，午间多签 40 MWh，晚峰少签 40 MWh](docs/assets/bailu-position.svg)](#分时持仓复盘)

**简体中文** · [English](README.en.md)　｜　[部署到项目](#一句话部署) · [接入机器人](#聊天机器人接入) · [使用指南](docs/user-guide.md) · [更新日志](CHANGELOG.md) · [Gitee 镜像](https://gitee.com/Muguett/bailu-power-trading)

# 白露电力交易框架

白露（Bailu）是面向中国电力市场的开源 Agent 框架。交易员可以用申报截止前收到的成交回执还原分时持仓，结算人员可以从一笔差额追到结算单页码和 Excel 单元格。

你现有的 AI Agent 负责读文件、选择工具和解释结果。白露提供交易技能、政策原文和可独立运行的计算脚本。**申报只生成草稿，由有权限的交易员复核、提交。**

## 分时持仓复盘

在这笔模拟交易中，售电公司签了 **960 MWh**，代理用户全天也用了 **960 MWh**。按日算，合约覆盖率为 100%。按 15 分钟拆成 96 个时段，午间多签 40 MWh，晚峰少签 40 MWh。

| 交割时段 | 合约量 − 计量电量 | 参考价预期 → 实际（元/MWh） | 损益较预计变动 |
| :--- | ---: | ---: | ---: |
| 11:00–13:00 | +40 MWh | 200 → 100 | −4,000 元 |
| 18:00–20:00 | −40 MWh | 500 → 700 | −8,000 元 |

午间的余量每兆瓦时少收 100 元，晚峰的缺口每兆瓦时多付 200 元。批发电能量费比预计多了 **12,000 元**，零售收入不变，当日电能量价差损益从 **+7,200 元** 变为 **−4,800 元**。

<details>
<summary><strong>复算这笔交易</strong> · 生成 96 点模拟数据和 Excel 复盘底稿</summary>

合约价 380 元/MWh，零售价 400 元/MWh。假设日前出清量等于计量电量，日前价等于合约参考价，其他费用暂不计入。实际批发电能量费为 `960 × 380 − 40 × 100 + 40 × 700 = 388,800` 元。

在框架根目录用 uv 运行，输出文件名不能与已有文件重名。复算过程无需调用模型。

```sh
uv run --project analysis --locked python analysis/desk.py example shift shift.xlsx
uv run --project analysis --locked python analysis/desk.py close shift.xlsx --out review.xlsx
```

打开 `review.xlsx` 的「区间复盘」看各时段损益，再从「变动归因」核对预测和实绩的原始行。[底稿字段与计算口径](analysis/desk.md#一次跑通交班和复盘) · [模拟数据源码](analysis/trading/examples.py)

</details>

## 一句话部署

在 Agent 里打开工作文件夹，复制整段发送。需要 Git、Python 3.10+ 和项目读写、命令执行权限。只想给群聊机器人查政策，可以直接[导入公开知识包](#聊天机器人接入)。

```text
请在当前项目部署白露电力交易框架，使用已有的 Git 和 Python 3.10+。
把 bootstrap.py 下载到项目内的临时目录。
每个地址最多等 15 秒，失败、超时或返回网页就换下一个。
https://raw.githubusercontent.com/Muguett-DBY/bailu-power-trading/main/scripts/bootstrap.py
https://gitee.com/Muguett/bailu-power-trading/raw/main/scripts/bootstrap.py

两个地址都不可用时，从下面任一仓库浅克隆 main，使用其中的 scripts/bootstrap.py。
https://github.com/Muguett-DBY/bailu-power-trading.git
https://gitee.com/Muguett/bailu-power-trading.git
首次克隆到当前项目的 bailu-power-trading 目录。
已部署或目录已存在时，另用项目内的新临时目录。

用 Python 运行脚本，--project 传当前项目绝对路径。
--mirror 按下载来源传 github 或 gitee。
按当前 Agent 选择 --host，例如 codex、workbuddy、claude-code 或 doubao-work。
项目根目录已有 .bailu-install.json 时加 --update。
保留已有文件。完成后报告部署结果、技能目录和知识库检查结果。
```

默认安装到项目的 `.agents/skills/`。WorkBuddy、Claude Code 等可用 `--host` 补齐各自的目录。豆包工作本地电脑模式可以直接读取项目文件。若只想在技能列表中显示 8 个常用入口，部署时加 `--skill-group core`，其他技能仍可按需读取。

[各客户端的目录与参数](docs/agent-hosts.md) · [按项目选装技能](docs/user-guide.md#按项目选装) · [已部署项目升级](#已部署项目升级)

部署后可以先用模拟数据试一次，无需提供客户资料。

> 用白露的 shift 样例，按申报前能看到的回执查晚峰敞口。再用实绩复盘，解释哪两个时段影响了批零价差，给我一份 Excel 底稿。

## 交易与结算

| 工作环节 | 交给 Agent 的任务 | 核对依据 |
| :--- | :--- | :--- |
| 申报前 | 按今天 09:30 已收到的回执重算持仓，未成交委托单列。 | [预测版本、代理关系、缺省曲线](analysis/desk.md#曲线回执与价格) |
| 月内滚动 | 如果买单全成、卖单都没成，未来七天的合约覆盖率会超上限吗？ | [交割窗口与在途委托](analysis/desk.md#月内滚动下单前还有多少空间) |
| 合约分解 | 月度总量一致，找出下发曲线与成交单不符的时段。 | [日历权重、时段电量与尾差](analysis/desk.md#合同月总量对了分时曲线还差在哪) |
| 省间交易 | 按通道把受端买价折回送端，再和卖方报价比较。 | [分段网损与输电价](analysis/desk.md#省间报价和下发曲线) |
| 月度结算 | 对比初版、修订版和入账记录，列出尚未入账的追退补。 | [日清月结与异议底稿](analysis/desk.md#月结问询与履约) |
| 电费复核 | 用电量下降了，哪些时段或收费项目推高了电费？ | [用量、分时结构和单价](analysis/desk.md#电量降了电费怎么涨了) |

**地区底稿**　[北京差额资金](analysis/desk.md#北京偏差率一样怎么两个月分摊的钱不一样) · [江西分时结算](analysis/desk.md#江西签约和分时结算) · [广西签约与零售](analysis/desk.md#广西签约和零售) · [天津小时级绿电](analysis/desk.md#天津小时级绿电合同都对上了怎么少结了六兆瓦时) · [山东零售及机制差价](analysis/desk.md#地方规则单独核对)

[全部底稿与输入字段](analysis/desk.md#选择任务) · [交班核对表](docs/practitioner-workflows.md) · [预测与滚动回测](analysis/README.md#基线预测) · [履约保障试算](analysis/README.md#售电履约保障) · [申报与复盘流程](docs/trading-workflows.md)

<details>
<summary><strong>试跑月度对账</strong> · 从 12 份模拟 PDF 中定位一笔 1,280 元的差额</summary>

在框架根目录运行，使用尚未创建的 `demo` 目录。

```sh
uv run --project office --locked --extra pdf-tools python office/examples/monthly_case.py demo
uv run --project office --locked python office/reconcile.py demo/总表.xlsx demo/结算单 --output demo/check --formats xlsx docx pptx
```

24 项核对结果中，23 项相符。9 月结算单第 3 页为 746,320 元，汇总表 `月度汇总!C10` 为 745,040 元，汇总表少记 1,280 元。原值、单位和位置可在 `demo/check.json` 中复查。

[实际账单的字段映射](office/examples/settlement-spec.json) · [对账与报告导出](office/README.md#核对结算总表)

</details>

## 政策检索

按交易日、地区和市场主体确定适用版本。项目规则要求每次答复附上官方发布页，条款在附件中时同时给出原件链接。追问也要列出处。只有收录记录、缺少有效依据时，答复应标明「待核」。

```sh
python scripts/lookup.py 1656号第98条 --date 2026-03-01 --limit 1
python scripts/lookup.py 京环发〔2026〕7号附件1 --also 京环发〔2026〕7号附件3 --limit 1
```

| 资料 | 收录范围与用途 |
| :--- | :--- |
| [交易手册](knowledge/handbook) | 54 份手册、1,082 个专题，用于查概念、公式和业务口径。 |
| [官方文库](knowledge/documents) | 303 份原件对应 373 条索引，另有 220 条[版本核验记录](knowledge/policy_registry.json)。 |
| [电价参数](knowledge/data) | 两个监管周期各 34 张输配电价表，按账期和电网查原页。 |
| [ECNote 快照](knowledge/ecnote/README.md) | 用于定位文件。仓库每天定时检查两次，增量通过校验后发布。政策效力以发布机关原文为准。 |

将本地文件或网页交给 Agent，注明「导入项目知识库」。原件、来源和历史版本保存在项目的 `.bailu-knowledge/`，可与内置资料一起检索。[导入与检索](docs/project-knowledge.md) · [核对答复中的链接](docs/agent-reference.md#核对答复里的政策链接) · [快照同步记录](https://github.com/Muguett-DBY/bailu-power-trading/actions/workflows/ecnote-freshness.yml)

## 聊天机器人接入

现有机器人负责收发消息和调用模型。白露提供公开资料及只读检索，群聊接入使用独立的公开副本。客户账单、私有规则和项目记忆留在业务工作区。

| 后台支持 | 接入方式 |
| :--- | :--- |
| 上传文档 | 下载 [Markdown 手册](https://github.com/Muguett-DBY/bailu-power-trading/releases/download/v1.1.0/bailu-bot-handbook.zip) 或 [纯文本手册](https://github.com/Muguett-DBY/bailu-power-trading/releases/download/v1.1.0/bailu-bot-text.zip)。解压后只上传 `knowledge/` 内的文件，把 `instructions.md` 的内容复制到系统提示词。 |
| 批量导入 | 选择 [完整 Markdown 包](https://github.com/Muguett-DBY/bailu-power-trading/releases/download/v1.1.0/bailu-bot-full.zip) 或 [JSONL 包](https://github.com/Muguett-DBY/bailu-power-trading/releases/download/v1.1.0/bailu-bot-jsonl.zip)，含手册、版本登记、官方原文转录和 ECNote 目录。 |
| 调用工具 | 用 Python 3.11+ 和 uv 部署[只读服务](bot/server.py)，通过 [MCP](docs/chatbots.md#本地-mcp)、[HTTP / OpenAPI](docs/chatbots.md#http-查询) 或 [Dify 外部知识库](docs/chatbots.md#外部知识库) 接入。 |

例如，群里有人先问北京绿电的排放核算，接着问「那配额呢？」。调用方只传同一会话、同一发言人上次的问题，检索工具据此查配额核定方案。可以在公开仓库根目录试查。

```sh
python scripts/bot_search.py "那配额呢？" --previous "北京绿电能抵多少碳排？"
```

[机器人指令](BOT.md) · [接入与验收](docs/chatbots.md) · [从 Gitee 源码导出知识包](docs/chatbots.md#上传资料)

## 已部署项目升级

在原项目里发送 **「更新框架」**。Agent 从 GitHub 或 Gitee 检查 `main` 分支，核验候选版本后执行快进更新。结果写入 `.bailu/update-last.md`，列出版本或提交号变化、来源和变更摘要。

升级保留项目知识库、记忆、自定义规则、技能选择和业务文件。**第三方平台上已上传的知识包需要重新导入。** 独立检索服务更新公开副本后重启。

[旧版升级与故障处理](skills/power-trading/framework-maintenance/SKILL.md) · [项目目录与文件归属](docs/architecture.md) · [镜像同步记录](https://github.com/Muguett-DBY/bailu-power-trading/actions/workflows/gitee-mirror.yml)

## 开发与复验

[![Verify framework](https://github.com/Muguett-DBY/bailu-power-trading/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/Muguett-DBY/bailu-power-trading/actions/workflows/verify.yml)

Agent 按 [AGENTS.md](AGENTS.md) 中的任务表选择[交易技能](skills/power-trading)。[交易底稿工具](analysis/desk.py)读取 Excel 或按工作表拆分的 CSV，向 Agent 返回 JSON 摘要。传入 `--out` 可另存完整底稿。[分析模块](analysis/README.md)、[办公工具](office/README.md)和[机器人服务](docs/chatbots.md)各自使用独立的 uv 环境。

<details>
<summary>本地检查命令 · 知识库、Python 模块和 Go 计算工具</summary>

```sh
uv run python scripts/knowledge_coverage.py --check --summary --format json
uv run python -m unittest discover -s scripts
uv run --project analysis --locked python -m unittest discover -s analysis
uv run --project office --locked python -m unittest discover -s office
uv run --project bot --locked --python 3.13 python -m unittest discover -s bot
go -C tools/bailu test ./...
go -C tools/bailu vet ./...
```

</details>

[性能与复验数据](docs/performance.md) · [报告缺陷与提交修复](docs/framework-repair.md) · [MIT 许可证](LICENSE) · [第三方声明](NOTICE.md)
