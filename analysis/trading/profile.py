"""Reconcile a single contract month without moving energy across a locked hour."""

from calendar import monthrange
from datetime import date

from .book import ZERO, Report, delivery, end_label, period, plain
from .curves import steps


def spread(total, weights, tick, loc):
    """Largest remainders in integer ticks, chronological priority on ties."""
    units, remainder = divmod(total, tick)
    if remainder:
        raise ValueError(f"{loc} 的电量不能按最小电量 {plain(tick)} MWh 精确表示。")
    scale = sum(weights)
    if not scale:
        if total:
            raise ValueError(f"{loc} 有电量但可分配权重全为零，请核对检修和日历。")
        return [(ZERO, ZERO)] * len(weights)
    split = [divmod(units * w, scale) for w in weights]
    left = int(units - sum(n for n, _ in split))
    order = sorted(range(len(split)), key=lambda i: split[i][1], reverse=True) if left else []
    extra = set(order[:left])
    return [((n + (i in extra)) * tick, tick if i in extra else ZERO) for i, (n, _) in enumerate(split)]


def evaluate(book):
    cfg = book.settings()
    key = plain(cfg["合同号"])
    first = date.fromisoformat(plain(cfg["交割月"]) + "-01")
    count = steps(cfg)
    days = [first.replace(day=i+1) for i in range(monthrange(first.year, first.month)[1])]
    slots = range(1, count+1)
    mode = cfg.choice("合同口径", ("月分时电量", "月总量"))
    locked = mode == "月分时电量"
    total = cfg.num("合同总量(MWh)", minimum=0)
    tick = cfg.num("最小电量(MWh)")
    if tick <= 0:
        raise ValueError("最小电量必须大于零。")
    cfg.choice("尾差分配", ("最大余数",))
    report = Report("合同曲线分解与下发核对")
    report.summary.update({"主体": cfg["主体"], "市场": cfg["市场"], "合同号": key, "交割月": cfg["交割月"],
                           "合同口径": mode, "合同总量(MWh)": total, "最小电量(MWh)": tick,
                           "时段数": count, "分解依据": cfg["分解依据"]})

    def day_of(row):
        d = delivery(row["交割日"])
        if d.replace(day=1) != first:
            raise ValueError(f"{row.loc} 日期 {d} 不在交割月内。")
        return d

    calendar = {}
    for row in book.rows("日历"):
        d = day_of(row)
        if d in calendar:
            raise ValueError(f"{row.loc} 重复交割日 {d}。")
        calendar[d] = row.num("日权重", minimum=0), row["依据"], row.loc
    if len(calendar) != len(days):
        raise ValueError(f"日历缺少 {next(d for d in days if d not in calendar)}，整日检修也应显式填零。")
    shape = {}
    field, other = ("分时电量(MWh)", "时段权重") if locked else ("时段权重", "分时电量(MWh)")
    for row in book.rows("分时"):
        i = period(row["时段"], count, row.loc)
        if i in shape or row.get(other) is not None:
            raise ValueError(f"{row.loc} 时段重复或同时提供两种合同口径。")
        shape[i] = row.num(field, minimum=0), row.loc
    if len(shape) != count:
        raise ValueError(f"分时表应逐项列出 {count} 个时段。")
    if locked and sum(value for value, _ in shape.values()) != total:
        raise ValueError("逐时段成交量加总与合同总量不符，不调整原成交曲线。")

    adjustments = {}
    if "局部修正" in book.names:
        for row in book.rows("局部修正"):
            pos = day_of(row), period(row["时段"], count, row.loc)
            if pos in adjustments:
                raise ValueError(f"{row.loc} 同一时段重复修正。")
            adjustments[pos] = row.num("系数", minimum=0), row["依据"], row.loc
    given = {}
    compare = "下发曲线" in book.names
    if compare:
        for row in book.rows("下发曲线"):
            pos = day_of(row), period(row["时段"], count, row.loc)
            if pos in given or plain(row["合同号"]) != key:
                raise ValueError(f"{row.loc} 下发点重复或合同号不符，请先确认合同和版本。")
            given[pos] = row.num("下发电量(MWh)", minimum=0), row.loc
        if len(given) != len(days) * count:
            d, i = next((d, i) for d in days for i in slots if (d, i) not in given)
            raise ValueError(f"下发曲线缺少 {d} 末时标 {end_label(i, count)}，不得以零代替。")

    unchanged = (1, "", "")
    allocation = {}
    day_ticks = {}
    if locked:
        for i in slots:
            weights = [calendar[d][0] * adjustments.get((d, i), unchanged)[0] for d in days]
            column = spread(shape[i][0], weights, tick, shape[i][1])
            allocation.update(((d, i), value) for d, value in zip(days, column))
        report.notes.append("各月分时成交量分别按日权重乘局部系数拆到同一时段，不跨时段调量。")
    else:
        day_ticks = dict(zip(days, spread(total, [calendar[d][0] for d in days], tick, "合同总量")))
        for d in days:
            weights = [shape[i][0] * adjustments.get((d, i), unchanged)[0] for i in slots]
            row_values = spread(day_ticks[d][0], weights, tick, str(d))
            allocation.update(((d, i), value) for i, value in zip(slots, row_values))
        report.notes.append("月总量先按日权重分至每日，再按时段权重乘局部系数分配。局部修正保留当日合计。")

    details, differences, daily = [], [], []
    grid = []
    by_slot = [[ZERO, ZERO, ZERO] for _ in slots]
    for d in days:
        direction = [0] * 24
        day_total = day_sent = day_abs = ZERO
        weight, reason, day_loc = calendar[d]
        for i in slots:
            value, residual = allocation[d, i]
            factor, note, loc = adjustments.get((d, i), unchanged)
            sent, origin = given.get((d, i), (None, ""))
            delta = sent - value if compare else None
            label = end_label(i, count)
            day_total += value
            sums = by_slot[i-1]
            sums[0] += value
            if compare:
                day_sent += sent
                day_abs += abs(delta)
                sums[1] += sent
                sums[2] += abs(delta)
                if delta:
                    differences.append((d, label, value, sent, delta, origin))
                    direction[(i-1)*24//count] |= 1 if delta > 0 else 2
            details.append((d, label, value, sent, delta, residual, weight, shape[i][0], factor,
                            note, day_loc, shape[i][1], loc, origin))
        daily.append((d, day_total, day_sent if compare else None, day_sent-day_total if compare else None,
                      day_abs if compare else None, day_ticks[d][1] if not locked else None, weight, reason, day_loc))
        if compare:
            grid.append((d, *(("", "多", "少", "双")[mask] for mask in direction)))
    assigned = sum(r[0] for r in by_slot)
    report.summary.update({"分解点数": len(details), "分解合计(MWh)": assigned, "回合计差(MWh)": assigned-total,
                           "下发核对": "已逐点比对" if compare else "未提供下发曲线，仅试算"})
    if compare:
        positive = sum((r[4] for r in differences if r[4] > 0), ZERO)
        negative = sum((-r[4] for r in differences if r[4] < 0), ZERO)
        net = positive-negative
        report.summary.update({"下发合计(MWh)": assigned+net, "差异点数": len(differences), "月净差(MWh)": net,
                               "高于试算(MWh)": positive, "低于试算(MWh)": negative, "逐点绝对差(MWh)": positive+negative})
        if differences:
            top = max(differences, key=lambda r: abs(r[4]))
            report.alert("复核", top[-1], "合计相同，分时有差异" if not net else "下发与试算有差异",
                         f"共 {len(differences)} 点，最大差出现在 {top[0]} 末时标 {top[1]}，下发减试算 {plain(top[4])} MWh。")
            report.table("差异分布", ("交割日 / 起时", *(f"{hour:02}" for hour in range(24))), grid)
            report.notes.append("差异分布按小时起时看下发与试算的差别。多、少指单方向，双指同一小时内两个方向都有。差异点表用末时标。")
            report.table("差异点", ("交割日", "末时标", "试算(MWh)", "下发(MWh)", "差额(MWh)", "下发原行"), differences)
    report.table("逐日", ("交割日", "试算(MWh)", "下发(MWh)", "净差(MWh)", "绝对差合计(MWh)", "分日补尾差(MWh)",
                        "日权重", "依据", "原行"), daily)
    report.table("逐时段", ("末时标", "试算(MWh)", "下发(MWh)", "净差(MWh)", "绝对差合计(MWh)", field, "原行"),
                 ((end_label(i, count), a, b if compare else None, b-a if compare else None,
                   c if compare else None, *shape[i]) for i, (a, b, c) in enumerate(by_slot, 1)))
    report.table("分解明细", ("交割日", "末时标", "试算(MWh)", "下发(MWh)", "差额(MWh)", "本步补尾差(MWh)",
                          "日权重", field, "修正系数", "修正依据", "日历行", "分时行", "修正行", "下发行"), details)
    report.notes += ["每步先取整到最小单位，再按余数从大到小补齐，同余按时间先后。实际以合同和机构下发口径为准。",
                     "差额为下发减试算。高于与低于分别计正值。对照交易日历、检修、尾差规则和曲线版本后再认定原因。"]
    return report
