# Bailu 电力交易 Agent 框架

**把交易数据、政策原文和办公交付放进同一个 Agent 工作区。**

[English](README.en.md) · [使用指南](docs/user-guide.md) · [宿主接入](docs/agent-hosts.md) · [交易工作流](docs/trading-workflows.md) · [更新日志](CHANGELOG.md)

Bailu 面向电力交易人员和办公 Agent。它把项目规则、技能、政策库和可复算的 Python 脚本部署到当前项目。用本地资料和公开只读来源准备策略情景、核对账单或生成申报草稿，交付时保留数据、计算口径和规则出处。

## 一句话部署

在 Agent 中打开要工作的项目目录，复制这段话。GitHub 和 Gitee 共用一套步骤。

```
请把当前文件夹部署为 Bailu 电力交易工作区。先从 https://raw.githubusercontent.com/Muguett-DBY/bailu-power-trading/main/scripts/bootstrap.py 下载部署脚本到项目内，失败、超时或返回网页时换 https://gitee.com/Muguett/bailu-power-trading/raw/main/scripts/bootstrap.py 。每次下载最多等 15 秒。确认是 Python 脚本后，用已有的 Git 和 Python 3.10+ 运行 bootstrap.py，传入 --project 当前目录的绝对路径、--mirror github 或 gitee（与下载成功的镜像一致）。根据当前宿主添加 --host，例如 workbuddy、codex、claude-code、zcode 或 opencode。完成后读取项目规则，报告技能目录和知识库验收结果。只在当前项目内写入。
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

## 更新已有项目

在已部署的项目中对 Agent 说 **「更新框架」**。应用成功时，报告会列出版本迁移，例如 **v0.8.0 → v0.8.1**，下方是源码提交、镜像和本次变更。未发布的提交按提交号识别。已部署项目沿用原镜像偏好，失效时切换到另一个公开镜像。 [更新日志](CHANGELOG.md)

命令行运行方式如下。框架目录从项目根目录的 `.bailu-install.json` 读取。

```text
python "<框架目录>/scripts/bootstrap.py" --project "<项目绝对路径>" --update
```

只查版本用 `--check-update`，补装宿主用 `--update --host <宿主>`。更新沿用项目所选技能组。升级先核验候选框架，再快进应用。更新结果保存在 `.bailu/update-last.md`，应用失败时会报告回滚结果。导入资料和项目记忆继续由项目管理。 [文件归属与布局](docs/architecture.md)

Windows 会先查可用的 Git，再查 Git for Windows 的安装位置。已有自己的 Git 路径时可以加 `--git "<git.exe 的绝对路径>"`。

如果旧版更新器在 WorkBuddy 里遇到临时目录清理或技能目录改名错误，先按[一句话部署](#一句话部署)的镜像顺序下载最新版 `bootstrap.py`，使用这个脚本对原项目运行 `--update`。更新日志会区分升级结果、临时文件清理和实际回滚情况。卸载技能和部署规则用 `python scripts/deploy.py --uninstall --project "<项目绝对路径>"`。

## 知识库

在项目内可以直接说 **「把这个政策文件导入项目知识库」** 或 **「把这个网页作为项目资料导入」**。导入内容存到项目自己的 `.bailu-knowledge/`，保留原件、来源和版本记录，随该项目的文件管理。查询规则时可同时查项目资料和下表的框架内置资料。 [导入、检索与版本说明](docs/project-knowledge.md)

| 本地内容 | 覆盖 |
| --- | --- |
| 电力交易手册 | 47 个文件，892 个主题，主题条目标注文件与条款 |
| 官方政策文库 | 151 份全文及目录，18 条已核验版本记录 |
| ECNote 补充快照 | 2,180 篇正文、JSON 与 CSV 索引 |
| 电价参数 | 34 张电网输配电价表、33 条煤电容量电价 |

政策结论按地区、交易日、主体与发文机关原文判断。对快照乱码、缺失状态与冲突标签，请查[来源说明](knowledge/ecnote/README.md)和官方文件。

```text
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
