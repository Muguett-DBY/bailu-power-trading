[![Bailu Power Trading · Sample retail portfolio long 40 MWh at midday and short 40 MWh during the evening peak](docs/assets/bailu-position.svg)](#interval-positions-and-retail-margin)

[简体中文](README.md) · **English**　｜　[Set up a workspace](#deploy-in-one-prompt) · [Connect a chatbot](#chatbot-integration) · [User guide](docs/user-guide.md) · [Changelog](CHANGELOG.md) · [Gitee mirror](https://gitee.com/Muguett/bailu-power-trading)

# Bailu Power Trading

Bailu is an open-source agent framework for China's electricity markets. Traders can reconstruct their positions at gate closure from the trade confirmations available at the time. Settlement analysts can trace a discrepancy back to a PDF page and a spreadsheet cell.

Your AI agent reads the files, selects a tool and explains the results. Bailu supplies the market rules, source documents and calculation scripts. **Bailu prepares draft bids. An authorized trader reviews and submits them.**

The source material, detailed guides and workbook labels are in Chinese. The chatbot replies in Chinese by default.

## Interval positions and retail margin

In the sample portfolio, a retailer contracted **960 MWh** for the day. Its customers consumed exactly that amount. The daily totals conceal two open positions across the 96 quarter-hour intervals. The retailer was long at midday and short during the evening peak.

| Delivery window | Contract − load | Reference price, forecast → actual (CNY/MWh) | Margin change (CNY) |
| :--- | ---: | ---: | ---: |
| 11:00–13:00 | +40 MWh | 200 → 100 | −4,000 |
| 18:00–20:00 | −40 MWh | 500 → 700 | −8,000 |

The midday surplus earned CNY 100/MWh less than expected. Covering the evening shortfall cost an extra CNY 200/MWh. Wholesale energy costs rose **CNY 12,000** against forecast while retail revenue held steady. A projected **CNY 7,200 margin** became a **CNY 4,800 loss**.

<details>
<summary><strong>Reproduce the calculation</strong> · Generate the 96-interval dataset and Excel workbook</summary>

The contract price is CNY 380/MWh and the retail price is CNY 400/MWh. In this example, day-ahead cleared volumes equal metered consumption. Day-ahead prices equal the contract reference prices. Wholesale energy costs total `960 × 380 − 40 × 100 + 40 × 700 = 388,800` CNY before other charges.

Run these commands from the repository root with uv. Choose unused file names. Neither command requires a model.

```sh
uv run --project analysis --locked python analysis/desk.py example shift shift.xlsx
uv run --project analysis --locked python analysis/desk.py close shift.xlsx --out review.xlsx
```

Open `review.xlsx`. The `区间复盘` sheet breaks down margin by delivery window. Use `变动归因` to trace forecast and actual values to their source rows. [Calculation notes](analysis/desk.md#一次跑通交班和复盘) · [Sample data generator](analysis/trading/examples.py)

</details>

## Deploy in one prompt

Open the destination folder in your agent and send the following prompt. The agent needs Git, Python 3.10+, permission to read and write project files, and a way to run commands. For a chatbot that only answers policy questions, go straight to [chatbot integration](#chatbot-integration).

```text
Set up Bailu Power Trading in the current project with the installed Git and Python 3.10+.
Download bootstrap.py to a temporary directory inside this project.
Try each URL for up to 15 seconds. On failure, timeout or an HTML response, try the next URL.
https://raw.githubusercontent.com/Muguett-DBY/bailu-power-trading/main/scripts/bootstrap.py
https://gitee.com/Muguett/bailu-power-trading/raw/main/scripts/bootstrap.py

If both fail, shallow-clone main from either repository and use its scripts/bootstrap.py.
https://github.com/Muguett-DBY/bailu-power-trading.git
https://gitee.com/Muguett/bailu-power-trading.git
For a new install, clone into bailu-power-trading under the project root.
If already installed or that directory exists, use a fresh temporary directory in the project.

Run the script with --project set to the absolute project path.
Set --mirror to github or gitee to match the source.
Select --host for this agent, e.g. codex, workbuddy, claude-code or doubao-work.
Add --update if .bailu-install.json exists at the project root.
Preserve existing files. Report the result, installed skill paths and knowledge checks.
```

The installer puts skills in the project's `.agents/skills/` directory. Use `--host` to add locations for clients such as WorkBuddy and Claude Code. Doubao Work in local computer mode can read project files directly. Pass `--skill-group core` to expose eight common skills in the agent's list. The rest remain available from source.

[Host paths and flags](docs/agent-hosts.md) · [Select skill groups](docs/user-guide.md#按项目选装) · [Update an existing workspace](#update-an-existing-workspace)

Try this first with the sample portfolio. No customer data is required.

> Use Bailu’s shift example to reconstruct the evening peak position from the confirmations available before gate closure. Compare the forecast with actuals, identify the two windows that drove the change in retail margin and export the analysis to Excel.

## Trading and settlement workflows

| Task | What to ask your agent | What to check |
| :--- | :--- | :--- |
| Pre-bid checks | Rebuild the position as of 09:30. Show unfilled orders separately. | [Forecast versions, customer changes and default profiles](analysis/desk.md#曲线回执与价格) |
| Rolling procurement | If all buy orders fill and all sell orders stay open, will we exceed our coverage limit for the next seven days? | [Delivery window and open orders](analysis/desk.md#月内滚动下单前还有多少空间) |
| Contract allocation | Monthly totals agree. Which intervals differ from the exchange schedule? | [Allocation weights and rounding](analysis/desk.md#合同月总量对了分时曲线还差在哪) |
| Interprovincial trading | Convert the receiving-end bid to a sending-end price and compare it with the offer. | [Losses and transmission charges by route](analysis/desk.md#省间报价和下发曲线) |
| Month-end settlement | Compare the original statement, the revision and the ledger. Which adjustments remain unposted? | [Daily and monthly settlement records](analysis/desk.md#月结问询与履约) |
| Bill review | Consumption fell. Which hours or charges drove the bill up? | [Volume, load shape and unit prices](analysis/desk.md#电量降了电费怎么涨了) |

**Regional examples**　[Beijing](analysis/desk.md#北京偏差率一样怎么两个月分摊的钱不一样) · [Jiangxi](analysis/desk.md#江西签约和分时结算) · [Guangxi](analysis/desk.md#广西签约和零售) · [Tianjin](analysis/desk.md#天津小时级绿电合同都对上了怎么少结了六兆瓦时) · [Shandong](analysis/desk.md#地方规则单独核对)

[Workbook schemas](analysis/desk.md#选择任务) · [Shift handover](docs/practitioner-workflows.md) · [Rolling backtests](analysis/README.md#基线预测) · [Collateral estimates](analysis/README.md#售电履约保障) · [Bid preparation and review](docs/trading-workflows.md)

<details>
<summary><strong>Reconcile a year of statements</strong> · Trace a CNY 1,280 discrepancy across 12 sample PDFs</summary>

Run from the repository root. The first command creates `demo`, so choose a path that does not already exist.

```sh
uv run --project office --locked --extra pdf-tools python office/examples/monthly_case.py demo
uv run --project office --locked python office/reconcile.py demo/总表.xlsx demo/结算单 --output demo/check --formats xlsx docx pptx
```

Of 24 comparisons, 23 match. Page 3 of the September statement shows CNY 746,320. The summary workbook records CNY 745,040 in `月度汇总!C10`, understating the amount by CNY 1,280. The file `demo/check.json` preserves both values, units and source locations.

[Map your own fields](office/examples/settlement-spec.json) · [Reconciliation and reports](office/README.md#核对结算总表)

</details>

## Policy research

Check the trading date, jurisdiction and market participant before choosing a version. The project instructions call for a link to the issuing authority's notice in every answer, including follow-ups. If a provision appears in an annex, cite that file too. Flag the answer as `待核` (pending verification) when the evidence is incomplete.

```sh
python scripts/lookup.py 1656号第98条 --date 2026-03-01 --limit 1
python scripts/lookup.py 京环发〔2026〕7号附件1 --also 京环发〔2026〕7号附件3 --limit 1
```

| Collection | Scope and use |
| :--- | :--- |
| [Market handbook](knowledge/handbook) | 1,082 topics in 54 files covering market terminology, formulas and conventions. |
| [Official documents](knowledge/documents) | 373 index entries for 303 source files, plus 220 [version checks](knowledge/policy_registry.json). |
| [Grid tariffs](knowledge/data) | 34 transmission and distribution tariff tables for each of two regulatory periods, with source pages. |
| [ECNote snapshot](knowledge/ecnote/README.md) | A discovery index. Scheduled checks run twice a day and publish validated changes. Check the original notice for applicability. |

Ask your agent to import a local file or a webpage into project knowledge. Originals, provenance and earlier versions live under `.bailu-knowledge/` in the workspace. Search them alongside the bundled collections. [Import guide](docs/project-knowledge.md) · [Check citations](docs/agent-reference.md#核对答复里的政策链接) · [Snapshot runs](https://github.com/Muguett-DBY/bailu-power-trading/actions/workflows/ecnote-freshness.yml)

## Chatbot integration

The host handles messaging and model access. Use a separate public checkout for shared retrieval. Keep customer statements, internal rules and project memory in the private workspace.

| Host capability | Integration |
| :--- | :--- |
| Document upload | Download the [Markdown handbook](https://github.com/Muguett-DBY/bailu-power-trading/releases/download/v1.1.0/bailu-bot-handbook.zip) or [plain text edition](https://github.com/Muguett-DBY/bailu-power-trading/releases/download/v1.1.0/bailu-bot-text.zip). Extract it, upload only the files inside `knowledge/` and paste the contents of `instructions.md` into the system prompt. |
| Bulk import | Choose the [full Markdown archive](https://github.com/Muguett-DBY/bailu-power-trading/releases/download/v1.1.0/bailu-bot-full.zip) or [JSONL archive](https://github.com/Muguett-DBY/bailu-power-trading/releases/download/v1.1.0/bailu-bot-jsonl.zip). Both include the handbook, version records, official document transcriptions and ECNote index entries. |
| Tool calls | Use Python 3.11+ and uv to run the [read-only service](bot/server.py) over [MCP](docs/chatbots.md#本地-mcp), [HTTP / OpenAPI](docs/chatbots.md#http-查询) or the [Dify external knowledge API](docs/chatbots.md#外部知识库). |

For follow-ups, pass only the previous question from the same participant in the same conversation. This example switches from green power accounting in Beijing to carbon allowance allocation. Run it from the root of the public checkout.

```sh
python scripts/bot_search.py "那配额呢？" --previous "北京绿电能抵多少碳排？"
```

[Bot instructions](BOT.md) · [Setup and verification](docs/chatbots.md) · [Export from the Gitee mirror](docs/chatbots.md#上传资料)

## Update an existing workspace

Send **更新框架** (“Update the framework”) in the original workspace. The agent checks `main` on GitHub or Gitee, validates the candidate and applies a fast-forward update. The report in `.bailu/update-last.md` lists the previous and new versions or commit IDs, the source mirror and the changes.

Updates preserve project knowledge, memory, custom rules, skill selections and business files. **Reimport uploaded archives separately.** For a retrieval service, update its public checkout and restart the service.

[Older installations and recovery](skills/power-trading/framework-maintenance/SKILL.md) · [Workspace layout](docs/architecture.md) · [Mirror runs](https://github.com/Muguett-DBY/bailu-power-trading/actions/workflows/gitee-mirror.yml)

## Development and verification

[![Verify framework](https://github.com/Muguett-DBY/bailu-power-trading/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/Muguett-DBY/bailu-power-trading/actions/workflows/verify.yml)

[AGENTS.md](AGENTS.md) maps tasks to [skills](skills/power-trading). The [workbook CLI](analysis/desk.py) reads Excel files or a directory of CSV files, one per sheet. It returns a JSON summary to the agent. Use `--out` for a detailed workbook. The [analysis module](analysis/README.md), [office tools](office/README.md) and [bot service](docs/chatbots.md) each have a separate uv environment.

<details>
<summary>Local checks for the document index, Python modules and Go calculations</summary>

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

[Benchmarks](docs/performance.md) · [Bug reports and fixes](docs/framework-repair.md) · [MIT license](LICENSE) · [Third-party notices](NOTICE.md)
