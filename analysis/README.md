# 分析层

交易交班、持仓复盘和月结先看[交易底稿](desk.md)。`analysis/desk.py` 接受 Excel 或按表命名的 CSV 目录，提供横表、纵表混合映射和多套模拟输入，支持不带价格的申报检查。

可选 Python 工具提供历史基线预测、滚动回测和交易情景计算。基础部署后按需运行，依赖锁定在 `analysis/uv.lock`，环境在项目的 `analysis/.venv/`。只有绘图时才需要 `uv run --project analysis --locked --extra charts python 绘图脚本.py`。

使用 `--out` 导出时请提供新文件名。目标已存在时脚本会报错并保留该文件。

## 复算电能量费

用 Python 3.10+ 标准库按[发改能源规〔2023〕1217 号第九十二条](https://zfxxgk.ndrc.gov.cn/web/iteminfo.jsp?id=20272)复算用户侧电能量费。先核实交易日、适用地区、市场是否运行日前结算、当地采用的结算方式和参考点。这里只计算电能量费，账单中的输配、考核、税费等应另核。

```sh
python analysis/settle.py --csv analysis/examples/settlement.csv --method 1
python analysis/settle.py --method 2 --row "T1,100,350,380,105,390,108,420" --out 复算.json
python analysis/settle.py --real-time-only --method 1 --row "T1,100,350,380,108,420"
uv run --project office --locked python office/report.py 复算.json --output 交付/复算 --formats xlsx
```

按[示例 CSV](examples/settlement.csv)提供时段、合约电量、合约价、参考点价、日前出清量、日前价、实际用电量和实时价。CSV 以表头中的单位为准，允许 kWh 或 MWh 并换算对应电价。`--row` 依次输入同样的字段，单位固定为 MWh 和元/MWh，可重复传入。仅运行实时市场时省略两项日前数据。跨日时用含日期的唯一时段标识。

方式 1 先算合约差价，再计日前和实时部分。方式 2 把合约覆盖量对应的现货费用计入合约项，从现货项扣除。示例的两个时段包含负电价，两种方式合计均为 66,695 元，分项口径不同。明细按输入精度相加，地方舍入规则另核。

## 售电履约保障

按业务地分开试算。以元填已提交金额，以 `--unit` 统一各项电量。业务日用 `--date`，指定口径的情景试算改用 `--rule 1741` 或 `--rule 1595`。脚本只依赖 Python 3.10+ 标准库。

```sh
python analysis/guarantee.py --date 2027-01-01 --unit 万千瓦时 --annual 15000 --factor 2 --posted 2000000
python analysis/guarantee.py --rule 1741 --unit 亿千瓦时 --annual 1.5 --factor 2 --round-trip 0.4 --max-factor 10
python analysis/guarantee.py --rule 1595 --unit MWh --wholesale-12 3600 --recent-max 600 --posted 35000
```

[1741 号](https://zfxxgk.ndrc.gov.cn/web/iteminfo.jsp?id=20683)自 2027 年 1 月 1 日施行。第一例常规额度 300 万元，已提交 200 万元，缺口 100 万元。第二例假设符合月度及以下周期内同时允许买卖的集中式交易条件，往复交易量项提高至 400 万元。调整系数和最大值须按业务地文件提供。数值示例仅用于演示。

第三例按 [1595 号](https://www.ndrc.gov.cn/xxgk/zcfb/ghxwj/202111/t20211122_1304658.html)历史复算，按两个国家下限取大得 3 万元，已交高出 5,000 元。近两个月的大值和上调标准按当地口径填，`--rate-12` 和 `--rate-2` 的单位为元/千瓦时。2026 年 11、12 月等版本交界期先查当地通知。输出保留分项，省略已交金额时不推算缺口。退还需另核申请条件。

## 基线预测

在框架根目录运行：

```sh
uv sync --project analysis --locked --cache-dir .cache/uv
uv run --project analysis --locked --cache-dir .cache/uv python analysis/forecasts.py 价格表.csv --column 价差 --periods-per-day 96 --horizon 192 --out 价差预测.csv
uv run --project analysis --locked --cache-dir .cache/uv python analysis/forecasts.py 供需.xlsx --sheet 实测 --column 净负荷 --periods-per-day 24 --horizon 24
```

CSV 支持 UTF-8 和 GB18030。分析脚本通过 [pandas 的 Calamine 引擎](https://pandas.pydata.org/docs/reference/api/pandas.read_excel.html)读取工作簿。默认用首张工作表，多表文件用 `--sheet` 指定。计算使用表中保存的值，遇到公式先确认已重算。逐个单元格核对公式和缓存用[办公读取器](../office/README.md)。

| `--column` | 输入与单位 |
| --- | --- |
| 日前、实时 | 对应价格，统一到元/兆瓦时 |
| 价差 | 同一市场和交割点的日前价减实时价，统一到元/兆瓦时 |
| 负荷、风电、光伏、新能源、可用供应 | 对应的观测功率序列，输出兆瓦 |
| 净负荷 | 同一口径的负荷减新能源观测功率，输出兆瓦 |

提供日期和时段，或完整时间戳。整点 `24:00` 归入次日零点。时段编号不完整时传 `--periods-per-day`，例如 96 表示 15 分钟。价格列优先采用明确的单位，省略单位时可加 `--price-unit 元/兆瓦时` 或 `--price-unit 元/千瓦时`。未声明单位时脚本沿用旧版数值推断，低价或负价样本宜传明确单位。功率用 MW，也支持列头标注 kW 自动换算。若只给电量，先按时段长度换算成功率。

时间列使用交割时点，价格列使用实际观测。若表有多个候选，可用 `--time-column`、`--date-column`、`--ahead-column` 或 `--realtime-column` 精确指定列名。负荷用 `--load-column`，风电、光伏、新能源合计和可用供应用 `--wind-column`、`--solar-column`、`--renewable-column`、`--supply-column`。净负荷取总负荷减新能源，不将原表的净负荷再扣一次。日前和实时须用各自的价格列，价差列不能代替原价。表尾观测缺失时，预测起点仍在表内最后一个交割时段之后。

三种基线为持续上一值、同一时段的历史均值和上周同期。报告先在共用窗口比较 MAE、RMSE 和平均偏差，再按每天相同的观测截止时刻回放选模。选取当时已完整观测的各历史窗口平均绝对误差最低的基线，用它的历史绝对误差分位数估计区间半宽。最后汇总各次实际选中基线的误差和区间覆盖率。历史不足时区间留空。[滚动预测起点评估](https://otexts.com/fpppy/05-toolbox.html)

### 申报前只拿得到上午九点的数据，怎样回放次日全天

假设原表时标是时段起点，11 月 12 日做次日申报时已拿到 09:00 这行。只用这行及更早的历史。目标从次日 00:00 开始，历史各次也跳过同样长度的空档。若原表标的是时段终点，首个目标应写次日 00:15。

```sh
uv run --project analysis --locked python analysis/forecasts.py 历史负荷.csv --column 负荷 --periods-per-day 96 --last-observed "2026-11-12 09:00" --start "2026-11-13 00:00" --horizon 96 --out 负荷基线.csv --replay-out 每日回放.csv
```

回放文件保留当时能用的完整窗口数、所选基线、最大绝对误差所在时标及带方向的预测偏差。`--last-observed` 是最后可用的**交割时标**，与数据发布时间要区分。事后回填、迟报和修订先按版本整理，截止筛选无法逆推原始发布版本。对价格序列明确写单位，便于跨期比较。

## 历史情景

没有真实行情也可以练习。用 `uv run --project analysis --locked python analysis/examples/annual_curve.py 电价表.csv` 生成一年 35,040 行模拟数据，或把后缀改成 `.xlsx`。详见[性能复测](../docs/performance.md)。

```sh
uv run --project analysis --locked --cache-dir .cache/uv python analysis/backtest.py 电价表.csv --load 1000 --price-unit 元/兆瓦时 --power 100 --capacity 400 --efficiency 90 --out 回测.csv
```

- 日前减实时的价差分布使用已配对的时段。
- 申报比例和储能的日均结果只用价格齐全的交割日。申报回测按用户提供的日用电量、考核标准和负荷形状计算，输出不同申报比例的日前、实时和偏差费用。
- 日期和时钟采用区间终点、末段写成次日 00:00 的表，传 `--time-label end`。起点标记用 `--time-label start`，含明确 24:00 的终点表可自动识别。脚本报告完整交割日数和被排除的日期数，整日缺测也计入。
- 储能按交流侧功率、电池侧可用容量和 40 档 SOC 回算。`--efficiency 90` 代表充放电各 90%，等价于 `--roundtrip-efficiency 81`。两者只填一项。只有往返效率时按两程相同折算，均未填时按无损耗。循环次数按电池侧放电总量除以可用容量计算。单时段充电量不足一档会提示，可改 `--soc-levels 120`。这是已知全天历史日前价格的情景，不能当作预测收益。
- 对话里先用 `--summary` 取摘要，配合 `--out` 留下各申报比例的完整明细。遇到省略单位的价格列，先核对脚本输出的推断依据。跨午夜时段如 `23:45-00:00` 以区间起点归日。
- 天气、供需变化和节点价格比较按[交易工作流](../docs/trading-workflows.md)分别记录出处、发布时间、交割时刻和假设。

```sh
uv run --project analysis --locked python -m unittest discover -s analysis
```
