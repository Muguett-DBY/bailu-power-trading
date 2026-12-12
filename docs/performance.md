# 一年 35,040 个时段，回测要多久？

在同一台 Windows 笔记本上，全年电价回测读 Excel、计算并写出结果，新版中位耗时 **0.57 秒**。CSV 输入为 **0.44 秒**。时间从启动 Python 开始计算，未计入 Agent 的推理、首次装包和联网等待。

## 自己复测

在框架根目录运行。生成器用固定随机种子生成 365 天的模拟曲线，每天 96 个时段，包含负电价。输出均使用新路径。

```sh
uv run --project analysis --locked python analysis/examples/annual_curve.py 示例.xlsx
uv run --project analysis --locked python analysis/backtest.py 示例.xlsx --load 1000 --price-unit 元/兆瓦时 --periods-per-day 96 --power 100 --capacity 400 --efficiency 90 --out 回测.csv
```

换用 CSV 时，把两行里的 `示例.xlsx` 都换成 `示例.csv`，并更换结果文件名。只想先看汇总时加 `--summary`。每天的购电量设为 1,000 MWh，按当日 96 个时段的模拟负荷占比分配。缺少负荷列时才均分到各时段。历史价格全知的储能情景用于比较算法，无法代表实际收益。

## 同输入、同输出对照

基线为 `ae90322`，新版为 v1.0.0。系统为 Windows，处理器 Intel Core i9-13980HX，Python 3.15.3，pandas 3.1.1。两版共用同一套依赖，用相同参数交替运行，各取四次中位数。每次启动独立 Python 进程，BLAS 与 OpenMP 线程数各为 1。文件系统允许缓存。

| 操作 | 基线 | v1.0.0 | 提速 |
| --- | ---: | ---: | ---: |
| 读入 CSV，回测并写出 21 档结果 | 1,922 ms | 443 ms | 4.3 倍 |
| 读入 Excel，回测并写出 21 档结果 | 2,660 ms | 571 ms | 4.7 倍 |

每组比较了 21 行、6 列。数值使用相对误差 `1e-12`、绝对误差 `1e-8` 作为比对门限。另用逐日算法对照分批算法，365 天的储能结果逐项相同。计算沿用 40 档荷电状态，保留时段顺序。程序将多天组成小批次计算，避免逐日重复构造同一个状态转移表。

单独比较表格读取时，openpyxl 3.1.5 与 python-calamine 0.10.0 读取同一工作表分别为 770 ms 和 165 ms。日期、时段与数值逐列比对。分析层使用 Calamine，核对工作簿时继续读取公式、缓存与错误单元格。

## Agent 可以少做哪些事

| 工作 | 最短路径 | 验证办法 |
| --- | --- | --- |
| 核对一年的账单 | 一次调用 [reconcile.py](../office/reconcile.py)，同时生成 JSON、Excel、Word 和 PowerPoint | [模拟账单](../office/README.md#核对结算总表)共 24 项，23 项相符，9 月差 1,280 元 |
| 定位指定条文 | `python scripts/lookup.py 1217号第92条 --source official --limit 1` | 命中登记文件、原文位置和发布机关链接 |
| 多次跨地区全文检索 | 在查询中加 `--full-text --cache` | 首次创建缓存，重复检索复用它。限定地区时直接读候选文件 |
| 同步项目增量 | `python scripts/ecnote_sync.py --update --summary --format json` | 本地模拟已有 3,082 篇再增加一篇，首轮写入正文数从 3,083 降至 1，项目合并计数仍为 3,083 |
| 部署到两种技能目录 | 沿用默认技能组，重复执行原地升级 | 两套各 42 个技能都没有改变时，技能备份从 84 份减到 0 份。发生变化的受管文件仍按需备份 |

上述增量和部署用例不含网络下载。仅处理模拟数据，未调用外部模型。设备、磁盘、表格样式和输入规模都会影响实际耗时。
