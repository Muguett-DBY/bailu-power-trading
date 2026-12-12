"""Compare a single decision-time book against a multi-day delivery window, in one read per input."""

from datetime import datetime, time, timedelta

from .book import HUNDRED, ZERO, D, Report, delivery, end_label, plain, stamp
from .curves import REGISTRY, deal_positions, ordered_curve, steps, timeline

ONE_DAY = timedelta(days=1)


def percent(net, amount):
    return (HUNDRED * net / amount).quantize(D("0.01")) if amount else None


def evaluate(book):
    cfg = book.settings()
    first, last = delivery(cfg["起日"]), delivery(cfg["止日"])
    cutoff, count = stamp(cfg["决策时点"]), steps(cfg)
    if first > last:
        raise ValueError("请检查起日和止日。")
    measured = delivery(cfg["实绩截至日"]) if cfg.get("实绩截至日") is not None else None
    if measured is not None and not first <= measured <= last:
        raise ValueError("实绩截至日应在窗口内。全部采用预测时留空。")
    if measured is not None and measured >= cutoff.date():
        raise ValueError("只接收决策时点前已结束的完整实绩日，不得把未来实测量带入。")
    generator = cfg.choice("角色", ("发电", "售电", "批发用户")) == "发电"
    report = Report("多日合约覆盖及在途委托")
    summary = report.summary
    summary.update({k: cfg[k] for k in ("市场", "主体", "角色", "起日", "止日", "决策时点", "口径来源")})
    if measured:
        summary["实绩截至日"] = measured
    periods = {}
    if measured is not None:
        periods.update(timeline(book, "实绩", first, measured, cutoff, report))
    if last != measured:
        start = measured + ONE_DAY if measured else first
        periods.update(timeline(book, "预测", start, last, cutoff, report))
        if start < cutoff.date():
            report.notes.append("窗口含已交割但未明确改用实绩的日期。这些天仍按当时可见的预测核算。")
    ledger = timeline(book, "回执", first, last, cutoff, report)
    point_limit = cfg.num("单点敞口上限(MWh)", minimum=0) if cfg.get("单点敞口上限(MWh)") is not None else None
    floor, ceiling = (cfg.num(key, minimum=0) if cfg.get(key) is not None else None
                      for key in ("窗口覆盖下限(%)", "窗口覆盖上限(%)"))
    if floor is not None and ceiling is not None and floor > ceiling:
        raise ValueError("覆盖下限不能大于上限。")
    if floor is not None or ceiling is not None:
        summary["限额来源"] = cfg["限额来源"]
    details, dates, receipts, breaches = [], [], [], []
    for offset in range((last - first).days + 1):
        day = first + offset * ONE_DAY
        actual = measured is not None and day <= measured
        source = "实绩" if actual else "预测"
        version, inputs = ordered_curve(periods.get(day), source, day, cutoff, count)
        held, journal, counts = deal_positions(ledger.get(day, {}), cfg, count, generator, price_required=False, pending=True)
        if not counts["成交"] and cfg.get("确认空仓") != "是":
            report.alert("待核", "回执", "缺少成交", f"{day} 没有成交记录，按零持仓显示。确认账本是否齐全。")
        receipts.extend((day, *row) for row in journal)
        total = short = long = net = fixed = up = down = ZERO
        past = 0
        for i, (row, h) in enumerate(zip(inputs, held), 1):
            amount = row.energy("计量" if actual else "预测量", count)
            exposure = amount - h.fixed
            total += amount
            short += max(ZERO, exposure)
            long += max(ZERO, -exposure)
            net += h.net
            fixed += h.fixed
            if (h.pending_up or h.pending_down) and datetime.combine(day, time()) + timedelta(minutes=1440*(i-1)//count) <= cutoff:
                past += 1
                h.pending_up = h.pending_down = ZERO
            up += h.pending_up
            down += h.pending_down
            details.append((day, i, end_label(i, count), source, amount, h.net, h.fixed, exposure,
                            h.pending_up, h.pending_down, h.net-h.pending_down, h.net+h.pending_up, row.loc))
            if point_limit is not None and abs(exposure) > point_limit:
                breaches.append((day, end_label(i, count), exposure, point_limit, row.loc))
        if past:
            report.alert("待核", "回执", "委托状态待更新", f"{day} 有 {past} 个时段已开始或结束仍为委托，未计入潜在成交。")
        dates.append((day, source, version, total, net, percent(net, total), fixed, short, long, up, down,
                      counts["成交"], counts["委托"]))
    report.table("逐日", ("交割日", "口径", "版本", "电量(MWh)", "净合约(MWh)", "覆盖率(%)", "固定价持仓(MWh)",
                        "固定价少签(MWh)", "固定价多签(MWh)", "在途增仓(MWh)", "在途减仓(MWh)", "成交单数", "委托单数"), dates)
    report.table("逐点", ("交割日", "序号", "时段止", "口径", "电量(MWh)", "净合约(MWh)", "固定价持仓(MWh)",
                        "固定价缺口(MWh)", "在途增仓(MWh)", "在途减仓(MWh)", "潜在净量下界(MWh)", "潜在净量上界(MWh)", "原行"), details)
    report.table("窗口回执", ("交割日", *REGISTRY), receipts)
    if breaches:
        report.table("逐点预警", ("交割日", "时段止", "固定价缺口(MWh)", "敞口上限(MWh)", "原行"), breaches)
        report.alert("预警", "逐点预警", "时段敞口", f"{len(breaches)} 个时段的绝对敞口超过给定限额。")
    totals = [sum(item[i] for item in dates) for i in (3, 4, 6, 7, 8, 9, 10)]
    energy, net, fixed, short, long, up, down = totals
    summary.update({"实绩天数": sum(row[1] == "实绩" for row in dates), "预测天数": sum(row[1] == "预测" for row in dates),
                    "窗口电量(MWh)": energy, "净合约(MWh)": net, "净量覆盖率(%)": percent(net, energy),
                    "固定价持仓(MWh)": fixed, "固定价少签(MWh)": short, "固定价多签(MWh)": long,
                    "在途增仓(MWh)": up, "在途减仓(MWh)": down,
                    "潜在净量下界(MWh)": net - down, "潜在净量上界(MWh)": net + up})
    if not energy:
        report.alert("待核", "逐日", "分母为零", "窗口电量为零，未比较覆盖率上下限。")
    else:
        for label, limit, delta, sign in (("下限", floor, down, 1), ("上限", ceiling, up, -1)):
            if limit is None:
                continue
            boundary = limit * energy / HUNDRED
            margin = (net - boundary) * sign
            summary[label+"对应量(MWh)"] = boundary
            summary[label+"余量(MWh)"] = margin
            summary[label+"余量扣在途(MWh)"] = margin - delta
            if margin < 0:
                report.alert("复核", "逐日", "当前覆盖"+label, f"当前净量越过给定{label} {plain(-margin)} MWh。")
            elif margin < delta:
                report.alert("预警", "窗口回执", "在途触及"+label, f"只成交不利方向的在途委托时，可能越过{label} {plain(delta-margin)} MWh。")
    report.notes.extend([
        "发电净合约按卖出减买入。" if generator else "用电侧净合约按买入减卖出。",
        "每个交割日及单号只认截止前最新完整回执。委托未计入持仓。上下界假设只成交减仓或只成交增仓委托，未模拟排队和部分成交。",
        "覆盖率按全窗口总净合约除以电量合计，按未舍入值比较。余量为距给定边界的净电量，负数表示越界。分时少签、多签按固定价头寸分别累计。",
        "在途量须由用户确认仍在可交易窗口。限额以输入依据为准，未核市场交易日历、通道、信用或回收规则，不生成委托。",
    ])
    return report
