# Bailu 电力交易 Agent 框架

**把交易数据、政策原文和办公交付放进同一个 Agent 工作区。**

[English](README.en.md) · [使用指南](docs/user-guide.md) · [宿主接入](docs/agent-hosts.md) · [交易工作流](docs/trading-workflows.md) · [更新日志](CHANGELOG.md)

Bailu 面向电力交易人员和办公 Agent。它把项目规则、技能、政策库和可复算的 Python 脚本部署到当前项目。用本地资料和公开只读来源准备策略情景、核对账单或生成申报草稿，交付时保留数据、计算口径和规则出处。

## 一句话部署

在 Agent 中打开要工作的项目目录，复制这段话。GitHub 和 Gitee 共用一套步骤。

```
请把当前文件夹部署为 Bailu 电力交易工作区。用已有 Git 和 Python 3.10+。先下载 https://raw.githubusercontent.com/Muguett-DBY/bailu-power-trading/main/scripts/bootstrap.py ，失败、超时或返回网页时换 https://gitee.com/Muguett/bailu-power-trading/raw/main/scripts/bootstrap.py 。每次最多等 15 秒。两个文件入口均不可用时，从 https://github.com/Muguett-DBY/bailu-power-trading.git 或 https://gitee.com/Muguett/bailu-power-trading.git 浅克隆 main 到项目内的 bailu-power-trading 目录，使用其中的 scripts/bootstrap.py。如已部署或该目录已存在，克隆到项目内新临时目录取脚本，保留原有文件。运行脚本时传入 --project 当前工作区绝对路径、--mirror github 或 gitee（与成功的镜像一致）。根据宿主加 --host，例如 workbuddy、codex、claude-code、zcode 或 opencode。工作区已有 .bailu-install.json 时加 --update。完成后报告技能目录和知识库验收结果。
```

所有项目都安装到 `.agents/skills/`。Claude Code、WorkBuddy 代码开发项目等需要专用路径时，通过 `--host` 一并部署。豆包工作或其他能读取本机工作区的客户端可按提示直接读取框架规则和技能。详情见[宿主接入表](docs/agent-hosts.md)。

部署后可直接问 **「怎么用 Bailu？我想先查政策或核对账单」**。如果工作区只用部分功能，可以选装技能组。例如 `--skill-group power-trading --skill-group office`。 [任务示例与模块配置](docs/user-guide.md)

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
| 多地区数据采集与治理 | `market-data-intake` 登记来源、观测时间、文件指纹、市场和交割口径 |
| 电价、价差、负荷、风电、光伏和供需分析 | `market-forecasting` 与 [滚动回测脚本](analysis/README.md)，报告误差和预测区间覆盖率 |
| 现货结算、偏差、分时电费、零售方案和储能 | 对应交易技能、规则引用与可复算公式 |
| 持仓监控、收益测算、策略比较 | `position-monitoring`，按指定时点核查风险阈值、情景和成本归因 |
| 申报准备、日志、档案、人工确认和复盘 | `trading-workflow`，草稿与实际台账分开保管 |
| 核对 Excel、PDF，交付 Word、Excel 和 PowerPoint | `office-workflow` 和[办公脚本](office/README.md) |
| 记录项目偏好和更正、遇到关键问题时提问 | `project-memory`、`clarify-request`，使用项目记忆和宿主提问入口 |
| 导入地方规则、内部制度或参考资料 | `project-knowledge` 保存原件和来源，`policy-lookup` 在查规则时一并检索 |

首个业务任务可以这样发起：

> 用项目里的日前价格、实时价格、负荷和风光出力，准备下一个交易日的申报。核对地区规则、时段和价格单位，给出带回测误差的基线和风险情景，生成待人工确认的草稿与决策记录。

基线由历史数据计算。天气、供需变化和市场报价需要可追溯的输入，交易由有权限的业务人员确认执行。[工作流与输入合同](docs/trading-workflows.md)

## 已部署项目升级

在已部署的项目中对 Agent 说 **「更新框架」**。旧版项目也在原目录更新，Agent 在同一轮处理兼容并核对结果。升级成功时会显示 **v0.8.4 → v0.8.8** 这样的版本变更，以及源码提交、来源镜像和本次变更。 [更新日志](CHANGELOG.md) · [Gitee 同步记录](https://github.com/Muguett-DBY/bailu-power-trading/actions/workflows/gitee-mirror.yml)

命令行运行方式如下。框架目录从项目根目录的 `.bailu-install.json` 读取。

```text
python "<框架目录>/scripts/bootstrap.py" --project "<项目绝对路径>" --update
```

只查版本用 `--check-update`。检查不应用升级，验证快进关系时可能下载 Git 对象或解除浅克隆。补装宿主用 `--update --host <宿主>`。升级先核验候选框架和知识库，再快进应用。结果保存在 `.bailu/update-last.md`，失败时会报告回滚结果。导入资料和项目记忆继续由项目管理。 [文件归属与布局](docs/architecture.md)

Windows 会先查可用的 Git，再查 Git for Windows 的安装位置。已有自己的 Git 路径时可以加 `--git "<git.exe 的绝对路径>"`。

本地缺少更新脚本或版本早于 v0.8.2 时，Agent 直接从 GitHub 或 Gitee 获取官方更新器。旧脚本退出后缺少本轮报告或部署提交记录时，Agent 也会用新版更新器完成这轮请求。宿主需能读取工作区和官方更新入口，并执行 Git 与 Python。 [Agent 更新步骤](skills/power-trading/framework-maintenance/SKILL.md)

## 遇到故障时

在宿主里说 **「修复这个框架错误，通过测试后提交 GitHub 和 Gitee PR」**。Agent 先恢复当前任务，确认是框架缺陷后在独立副本修复。通过验证的补丁按授权提交，维护者合并后可用「更新框架」取得修复。 [框架修复指南](docs/framework-repair.md)

## 知识库

在项目内可以直接说 **「把这个政策文件导入项目知识库」** 或 **「把这个网页作为项目资料导入」**。导入内容存到项目自己的 `.bailu-knowledge/`，保留原件、来源和版本记录，随该项目的文件管理。查询规则时可同时查项目资料和下表的框架内置资料。 [导入、检索与版本说明](docs/project-knowledge.md)

| 本地内容 | 覆盖 |
| --- | --- |
| 电力交易手册 | 47 个文件，892 个主题，主题条目标注文件与条款 |
| 官方政策文库 | 151 份全文及目录，18 条已核验版本记录 |
| ECNote 补充快照 | 离线正文、JSON 与 CSV 索引，篇数随定时同步更新 |
| 电价参数 | 34 张电网输配电价表、33 条煤电容量电价 |

政策结论按地区、交易日、主体与发文机关原文判断。对快照乱码、缺失状态与冲突标签，请查[来源说明](knowledge/ecnote/README.md)和官方文件。

ECNote 会持续收录新文件。GitHub 每天两次增量刷新内置快照，校验通过后才提交正文和索引。项目中仍可随时检查和同步，新增内容写入 `.bailu/ecnote/`。检查结论默认复用 24 小时。站点不可达时使用当前快照并注明日期。 [同步技能](skills/power-trading/ecnote-sync/SKILL.md) · [同步记录](https://github.com/Muguett-DBY/bailu-power-trading/actions/workflows/ecnote-freshness.yml)

```text
python scripts/ecnote_sync.py --project "<项目>" --check --format json
python scripts/ecnote_sync.py --project "<项目>" --update --format json
python scripts/knowledge_coverage.py --project "<项目>" --check --format json
python scripts/knowledge_coverage.py --check --format json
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
