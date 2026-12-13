"""One portfolio, one reference point. All legs use the same settlement boundary."""

from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import groupby

from settle import portfolio

from .book import HUNDRED, ZERO, D, Report, delivery, end_label, plain, stamp
from .curves import check_draft, curve, holdings, steps
from .preflight import customers


@dataclass(frozen=True)
class Market:
    energy: Decimal
    cleared: Decimal
    ahead: Decimal
    realtime: Decimal
    reference: Decimal
    retail: Decimal | None

    @classmethod
    def read(cls, row, count, realtime_only, seller, plan):
        energy = row.energy("预测量" if plan else "计量", count)
        real = row.num("实时价(元/MWh)")
        # In a one-settlement market the cleared leg is zero.
        ahead = real if realtime_only else row.num("日前价(元/MWh)")
        volume = ZERO if realtime_only else row.energy("预计出清量" if plan else "日前出清量", count)
        return cls(energy, volume, ahead, real, row.num("参考价(元/MWh)"),
                   row.num("零售价(元/MWh)") if seller else None)

    def fees(self, holding, method, realtime_only):
        return portfolio(holding.net, holding.spread(self.reference), (self.cleared, self.ahead),
                         self.energy, self.realtime, method, realtime_only)

    def income(self):
        return self.retail * self.energy if self.retail is not None else None


def windows(values):
    """Half-open ranges. A flat position can still carry basis or imbalance cost."""
    start = stop = 0
    for sign, group in groupby(values, key=lambda x: (x[0] > 0) - (x[0] < 0)):
        amount = cash = ZERO
        for gap, price in group:
            stop += 1
            amount += gap
            cash += gap * price
        yield start, stop, {-1: "多签", 0: "持平", 1: "少签"}[sign], abs(amount), cash
        start = stop


def attribution(report, intervals, changes, expected, markets, count, seller):
    """Explain the whole day by contiguous realized positions, including flat periods."""
    header = ("起", "止", "固定价持仓", "敞口(MWh)", "按参考价计(元)", "预计电能量费(元)",
              "实际电能量费(元)", "费用变动(元)", "出清量影响(元)", "零售收入变化(元)", "价差损益变化(元)")
    rows = []
    for start, stop, side, volume, cash in intervals:
        part = changes[start:stop]
        prior = sum(r[2] for r in part)
        actual = sum(r[10] for r in part)
        cleared = sum(r[6] for r in part)
        delta = actual - prior
        revenue = sum(markets[i].income() - expected[i].income() for i in range(start, stop)) if seller else None
        rows.append((end_label(start, count), end_label(stop, count), side, volume, cash, prior, actual, delta,
                     cleared, revenue, revenue - delta if seller else None))
    report.table("区间复盘", header, rows)
    key = 10 if seller else 7
    top = sorted((r for r in rows if r[key]), key=lambda r: abs(r[key]), reverse=True)[:3]
    if top:
        report.highlights["区间复盘按" + header[key] + "绝对值取前三"] = [header, *top]
    largest = max(changes, key=lambda r: abs(r[6]))
    if largest[6]:
        i = largest[0] - 1
        report.highlights["出清量影响绝对值最大点"] = {
            "区间": end_label(i, count) + "–" + largest[1], "影响(元)": largest[6],
            "出清变化(MWh)": markets[i].cleared - expected[i].cleared,
            "日前减实时(元/MWh)": markets[i].ahead - markets[i].realtime, "实绩行": largest[12]}


def bridge(old, new, first, last):
    """Reprice the forecast book, then move cleared and metered volumes, then deals."""
    return (first.fixed * (old.reference - new.reference),
            old.cleared * (new.ahead - old.ahead),
            (old.energy - old.cleared) * (new.realtime - old.realtime),
            (new.cleared - old.cleared) * (new.ahead - new.realtime),
            (new.energy - old.energy) * new.realtime,
            last.spread(new.reference) - first.spread(new.reference))


def scenarios(book, cutoff, report, markets, contracts, method, realtime_only, count, seller):
    """Stress one or several periods jointly while holding deals and cleared forecasts fixed."""
    if "压力" not in book.names:
        return
    # Only the stressed interval needs repricing. The other slots retain the original book.
    fees = [m.fees(h, method, realtime_only)[3] for m, h in zip(markets, contracts)]
    forecast = sum(fees)
    income = sum(m.income() for m in markets) if seller else ZERO
    gaps = [m.energy - h.fixed for m, h in zip(markets, contracts)]
    shortage = sum(max(ZERO, g) for g in gaps)
    excess = sum(max(ZERO, -g) for g in gaps)
    output = []
    for row in book.rows("压力"):
        if stamp(row["可用时间"]) > cutoff:
            report.alert("排除", row.loc, "情景时点", "情景在决策时点后才可见。")
            continue
        start, end = row.num("起始序号"), row.num("结束序号")
        if not (1 <= start <= end <= count and start == int(start) and end == int(end)):
            raise ValueError(f"{row.loc} 压力区间不属于当日时段。")
        factor = 1 + row.num("电量变化(%)", minimum=-100) / HUNDRED
        da, rt, ref = (row.num(h + "变化(元/MWh)") for h in ("日前价", "实时价", "参考价"))
        if realtime_only and da:
            raise ValueError(f"{row.loc} 仅实时市场不能设置日前价变化。")
        delta, revenue, short, long = ZERO, income, shortage, excess
        for i in range(int(start) - 1, int(end)):
            base, held = markets[i], contracts[i]
            case = replace(base, energy=base.energy * factor, ahead=base.ahead + da,
                           realtime=base.realtime + rt, reference=base.reference + ref)
            delta += case.fees(held, method, realtime_only)[3] - fees[i]
            gap = case.energy - held.fixed
            short += max(ZERO, gap) - max(ZERO, gaps[i])
            long += max(ZERO, -gap) - max(ZERO, -gaps[i])
            if seller:
                revenue += case.income() - base.income()
        cash = forecast + delta
        output.append((row["情景"], int(start), int(end), short, long, cash, delta,
                       revenue - cash if seller else None, row.loc))
    if output:
        report.table("压力情景", ("情景", "起始序号", "结束序号", "固定价少签(MWh)", "固定价多签(MWh)",
                               "电能量费(元)", "相对预计变化(元)", "售电价差损益(元)", "原行"), output)
        if seller:
            worst = min(output, key=lambda item: item[7])
            report.summary.update({"价差损益最低的情景": worst[0], "该情景电能量损益(元)": worst[7],
                                   "情景中批零倒挂数": sum(item[7] < 0 for item in output)})
        report.notes.append("情景为全日合计。只在指定区间改变电量和价格，固定成交、预计出清量与输入的零售价。未赋概率。")


def evaluate(book, close=False):
    cfg = book.settings()
    role = cfg.choice("角色", ("售电", "批发用户", "发电"))
    seller, generator = role == "售电", role == "发电"
    method = {"方式一": 1, "方式二": 2}[cfg.choice("分解方式", ("方式一", "方式二"))]
    rt = cfg.choice("现货结构", ("日前+实时", "仅实时")) == "仅实时"
    day, cutoff, count = delivery(cfg["交割日"]), stamp(cfg["决策时点"]), steps(cfg)
    now = stamp(cfg["复盘时点"]) if close else cutoff
    if now < cutoff:
        raise ValueError("复盘时点早于决策时点。")
    report = Report("交割日费用复盘" if close else "申报前持仓复核")
    summary = report.summary
    for name in ("主体", "角色", "市场", "计量点", "参考点", "交割日", "时段数", "决策时点", "现货结构", "分解方式", "口径来源"):
        summary[name] = cfg[name]
    summary["时段数"] = count
    if close:
        summary["复盘时点"] = now
    rows = curve(book, "预测", day, cutoff, count, report)
    customers(book, cfg, day, cutoff, report)
    check_draft(rows, cfg, count, report)
    first = holdings(book, cfg, day, cutoff, count, generator, report, "决策回执")
    expected = [Market.read(r, count, rt, seller, True) for r in rows]
    scenarios(book, cutoff, report, expected, first, method, rt, count, seller)
    if close:
        actual_rows = curve(book, "实绩", day, now, count, report)
        markets = [Market.read(r, count, rt, seller, False) for r in actual_rows]
        deals = holdings(book, cfg, day, now, count, generator, report, "复盘回执")
    else:
        actual_rows, markets, deals = rows, expected, first
    volume_label = "计量" if close else "预测"
    volume = sum(m.energy for m in markets)
    net = sum(d.net for d in deals)
    fixed = sum(d.fixed for d in deals)
    gaps = [(m.energy - d.fixed, m.reference) for m, d in zip(markets, deals)]
    short = sum(max(ZERO, gap) for gap, _ in gaps)
    long = sum(max(ZERO, -gap) for gap, _ in gaps)
    summary.update({volume_label + "电量(MWh)": volume, "净合约(MWh)": net,
                    "净合约覆盖率(%)": (net * 100 / volume).quantize(D(".01")) if volume else None,
                    "固定价净持仓(MWh)": fixed, "固定价少签(MWh)": short, "固定价多签(MWh)": long,
                    "剩余按参考价计(元)": sum(g * p for g, p in gaps)})
    limit = cfg.num("单点敞口上限(MWh)", minimum=0) if cfg.get("单点敞口上限(MWh)") is not None else None
    intervals = list(windows(gaps))
    bands = [(side, end_label(start, count), end_label(stop, count), amount, cash)
             for start, stop, side, amount, cash in intervals if amount]
    bands.sort(key=lambda x: x[3], reverse=True)
    report.table("敞口区间", ("方向", "起", "止", "固定价敞口(MWh)", "按参考价计(元)"), bands)
    for side in ("少签", "多签"):
        window = next((w for w in bands if w[0] == side), None)
        if window:
            summary["最大连续" + side] = f"{window[1]}–{window[2]}，{plain(window[3])} MWh"
    details, items, changes = [], [], []
    for i, (held, data, row) in enumerate(zip(deals, markets, actual_rows), 1):
        pos = i - 1
        gap = gaps[pos][0]
        end = end_label(i, count)
        if limit is not None and abs(gap) > limit:
            report.alert("预警", row.loc, "单点敞口", f"{end} 止，固定价缺口 {plain(gap)} MWh，绝对值超过 {plain(limit)} MWh。")
        details.append((i, end, data.energy, held.purchases, held.sales, held.net, held.fixed, data.energy - held.net,
                        gap, data.reference, gap * data.reference, held.value, row.loc))
        contract, ahead, real, bill, comparison, _ = data.fees(held, method, rt)
        retail = data.income()
        # A single identity works for either bill presentation and signed offsetting deals.
        basis = data.energy * (data.ahead - data.reference)
        balance = (data.energy - data.cleared) * (data.realtime - data.ahead)
        if held.value + gap * data.reference + basis + balance != bill:
            raise ArithmeticError(f"{row.loc} 电能量分解未闭合。")
        items.append((i, end, contract, ahead, real, bill, retail, retail - bill if seller else None,
                      comparison, basis, balance, data.cleared if not rt else None, data.ahead if not rt else None,
                      data.realtime, row.loc))
        if close:
            prior = expected[pos].fees(first[pos], method, rt)[3]
            parts = bridge(expected[pos], data, first[pos], held)
            if sum(parts) != bill - prior:
                raise ArithmeticError(f"{row.loc} 复盘变动未闭合。")
            changes.append((i, end, prior, *parts, bill - prior, bill, rows[pos].loc, row.loc))

    report.table("持仓", ("序号", "时段止", volume_label + "量(MWh)", "买入(MWh)", "卖出(MWh)", "净合约(MWh)",
                        "固定价持仓(MWh)", "合同缺口(MWh)", "固定价缺口(MWh)", "参考价(元/MWh)",
                        "剩余按参考价计(元)", "固定部分金额(元)", "原行"), details)
    labels = ("序号", "时段止", "合约项(元)", "日前项(元)", "实时项(元)", "电能量费(元)", "零售收入(元)",
              "售电价差损益(元)", "全量实时对照(元)", "基差项(元)", "偏差价差项(元)", "出清(MWh)",
              "日前价(元/MWh)", "实时价(元/MWh)", "原行")
    report.table("电能量", labels, items)
    summary["固定部分金额(元)"] = sum(d.value for d in deals)
    for col in (9, 10, 5, 6, 7) if seller else (9, 10, 5):
        summary[labels[col]] = sum(row[col] for row in items)
    if seller and summary[labels[7]] < 0:
        report.alert("预警", "电能量", "批零倒挂", "给定零售电能量收入未覆盖批发电能量费，核对分时持仓及零售结算口径。")
    if close:
        hdr = ("序号", "时段止", "预计电能量费(元)", "参考价变动(元)", "日前价变动(元)", "实时价变动(元)",
               "出清量变动(元)", "计量与预测差(元)", "后续成交与修订(元)", "费用变动(元)", "实际电能量费(元)", "预测行", "实绩行")
        report.table("变动归因", hdr, changes)
        attribution(report, intervals, changes, expected, markets, count, seller)
        summary.update((hdr[i], sum(v[i] for v in changes)) for i in range(2, 10))
        if seller:
            projected = sum(m.income() for m in expected)
            expected_margin = projected - summary["预计电能量费(元)"]
            summary.update({"预计零售收入(元)": projected, "预计价差损益(元)": expected_margin,
                            "零售收入变化(元)": summary["零售收入(元)"] - projected,
                            "价差损益变化(元)": summary["售电价差损益(元)"] - expected_margin})
            report.notes.append("价差损益变化等于零售收入变化减批发费用变化。预计与复盘分别使用对应的量价版本。")
        report.notes.append("按决策快照依次替换价格、出清量、实测量和回执，量价交叉项归入后替换的一项。实际指输入实绩，待结算单确认。")
    report.notes.extend([
        "每个账本限一个交割日、主体、计量点及参考点。净合约按卖出减买入。" if generator else
        "每个账本限一个交割日、主体、计量点及参考点。净合约按买入减卖出。",
        "联动部分假定按同一现货参考点结算。固定价缺口为交割电量减固定价净持仓，正为少签，负为多签。",
        "电能量费等于固定部分金额、剩余按参考价计、基差项和偏差价差项之和。仅实时结构下基差取实时价与参考价之差。",
        "仅核电能量，未计辅助服务、偏差考核、回收分摊、输配、绿证或其他损益。"
    ])
    if seller:
        report.notes.append("零售收入按输入的各时段折算电能量结算价乘交割电量，非整张账单或净利润。")
    return report
