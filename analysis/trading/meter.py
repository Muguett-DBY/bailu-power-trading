"""Trace a settlement boundary from register deltas and intervals. Keep each flow separate."""

from collections import defaultdict
from datetime import date, datetime, time, timedelta

from .book import ZERO, Report, delivery, end_label, period, plain, stamp
from .curves import steps

REFERENCE = "https://zfxxgk.ndrc.gov.cn/web/iteminfo.jsp?id=20533"


def identity(row):
    return plain(row["计量点"]), row.choice("方向", ("上网", "下网"))


def register(rows, key, start, stop, report, detail, corrections):
    expected = start
    total = ZERO
    prior = None
    for begin, end, row in sorted(rows, key=lambda r: r[0]):
        if not start <= begin < end <= stop or begin < expected:
            raise ValueError(f"{row.loc} 抄表区间重叠、倒置或超出计量关系日期，请先分段。")
        if begin > expected:
            report.alert("待核", row.loc, "抄表断档", f"自 {expected} 至 {begin} 缺少抄表区间。")
            total = None
        meter = plain(row["表号"])
        initial, final = (row.num(name + "示数(MWh)", minimum=0) for name in ("起", "止"))
        multiplier = row.num("倍率", minimum=0)
        if not multiplier:
            raise ValueError(f"{row.loc} 倍率必须为正。已折算至一次侧的示数填 1。")
        if prior and meter == prior[0] and begin == expected and initial != prior[1]:
            report.alert("待核", row.loc, "同表读数不连续", f"前段止示数与本段起示数不一致，请核对 {prior[2]} 和换表记录。")
            total = None
        turnover = ZERO
        if final < initial or row.get("翻转量程(MWh)") is not None:
            if row.get("翻转量程(MWh)") is None or final >= initial:
                raise ValueError(f"{row.loc} 核对翻转记录。换表应分段，确认单次翻转才填量程。")
            turnover = row.num("翻转量程(MWh)")
            if turnover <= initial:
                raise ValueError(f"{row.loc} 翻转量程应大于起示数。")
        delta = final + turnover - initial
        amount = delta * multiplier
        if row.get("原计费倍率") is not None:
            old = row.num("原计费倍率", minimum=0)
            if not old:
                raise ValueError(f"{row.loc} 原计费倍率必须为正。")
            previous = delta * old
            corrections.append((*key, meter, begin, end, delta, old, multiplier, previous, amount,
                                amount - previous, row["更正依据"], row.loc, row["源位置"]))
        if total is not None:
            total += amount
        detail.append((*key, meter, begin, end, initial, final, turnover, multiplier, amount, row.loc, row["源位置"]))
        expected, prior = end, (meter, final, row.loc)
    if expected != stop:
        report.alert("待核", "抄表", "抄表断档", f"{' / '.join(key)} 未覆盖 {expected} 至 {stop}。")
        return None
    return total


def present(report, unit):
    """Convert output quantities only. Keep timestamps, factors, line numbers and point counts unchanged."""
    if unit == "kWh":
        for rows in report.sheets.values():
            columns = [i for i, name in enumerate(rows[0]) if name.endswith("(MWh)")]
            if not columns:
                continue
            rows[0] = tuple(name.replace("(MWh)", "(kWh)") for name in rows[0])
            for i in range(1, len(rows)):
                row = list(rows[i])
                for col in columns:
                    if row[col] is not None:
                        row[col] *= 1000
                rows[i] = tuple(row)
        report.summary = {name.replace("(MWh)", "(kWh)"): value * 1000 if name.endswith("(MWh)") else value
                          for name, value in report.summary.items()}
    for tab in ("电量复核", "倍率更正"):
        if tab in report.sheets:
            report.highlights[tab + "前四行"] = report.sheets[tab][:5]


def evaluate(book, *, unit="MWh"):
    scale = {"MWh": 1, "kWh": 1000}[unit]
    cfg = book.settings()
    report = Report("关口计量与结算电量核对")
    report.summary.update({k: cfg[k] for k in ("市场", "主体", "账期", "口径来源")})
    month = plain(cfg["账期"])
    date.fromisoformat(month + "-01")
    count = steps(cfg)
    bounds = {}
    for row in book.rows("计量关系"):
        key = identity(row)
        start, end = delivery(row["起日"]), delivery(row["止日"])
        if key in bounds or start > end or start.strftime("%Y-%m") != month or end.strftime("%Y-%m") != month:
            raise ValueError(f"{row.loc} 账期内每个计量点、方向只能有一段有效日期。")
        bounds[key] = row, start, end
    if not bounds:
        raise ValueError("计量关系表为空。")
    registers, curves = defaultdict(list), defaultdict(dict)
    for row in book.rows("抄表"):
        key = identity(row)
        if key not in bounds:
            raise ValueError(f"{row.loc} 抄表记录未找到相同计量点和方向的计量关系。")
        registers[key].append((stamp(row["起时"]), stamp(row["止时"]), row))
    for row in book.rows("分时"):
        key = identity(row)
        day = delivery(row["交割日"])
        if key not in bounds or not bounds[key][1] <= day <= bounds[key][2]:
            raise ValueError(f"{row.loc} 分时记录超出已给计量关系。")
        i = period(row["时段"], count, row.loc)
        if (day, i) in curves[key]:
            raise ValueError(f"{row.loc} 计量点和方向对应的时段重复，核实是否有重采版本。")
        curves[key][day, i] = row.energy("表计电量", count), row.loc
    summary, segments, days, gaps, corrections = [], [], [], [], []
    for key, (row, first, last) in bounds.items():
        n = (last - first).days + 1
        begin, end = datetime.combine(first, time()), datetime.combine(last + timedelta(days=1), time())
        measured = register(registers[key], key, begin, end, report, segments, corrections)
        actual = ZERO
        for offset in range(n):
            day = first + timedelta(days=offset)
            total, locations = ZERO, []
            for i in range(1, count + 1):
                if (day, i) not in curves[key]:
                    gaps.append((*key, day, i, end_label(i, count)))
                    continue
                value, loc = curves[key][day, i]
                total += value
                locations.append(loc)
            complete = len(locations) == count
            days.append((*key, day, len(locations), count-len(locations), total if complete else None,
                         "、".join(locations)))
            if not complete:
                actual = None
            elif actual is not None:
                actual += total
        if actual is None:
            report.alert("待核", row.loc, "分时缺点", f"{' / '.join(key)} 见缺点表。暂停比较分时合计。")
        adjustment = row.num("确认加减量(MWh)")
        basis = row["调整依据"] if adjustment else row.get("调整依据")
        invoice = row.num("结算量(MWh)", minimum=0)
        diff = actual - measured if measured is not None and actual is not None else None
        calculated = measured + adjustment if measured is not None else None
        balance = invoice - calculated if calculated is not None else None
        for item, value in (("分时减抄表", diff), ("结算减复算", balance)):
            if value:
                report.alert("复核", row.loc, item, f"{' / '.join(key)} 相差 {plain(value * scale)} {unit}。")
        summary.append((*key, measured, actual, diff, adjustment, calculated, invoice, balance, basis, row.loc, row["源位置"]))
    report.table("电量复核", ("计量点", "方向", "抄表(MWh)", "分时(MWh)", "分时减抄表(MWh)", "确认加减量(MWh)",
                           "按抄表复算(MWh)", "结算量(MWh)", "结算减复算(MWh)", "调整依据", "原行", "源位置"), summary)
    report.table("表计分段", ("计量点", "方向", "表号", "起时", "止时", "起示数(MWh)", "止示数(MWh)",
                           "翻转量程(MWh)", "倍率", "抄表(MWh)", "原行", "源位置"), segments)
    report.table("分时覆盖", ("计量点", "方向", "交割日", "已收点数", "缺点数", "表计电量(MWh)", "分时原行"), days)
    if gaps:
        report.table("缺点", ("计量点", "方向", "交割日", "序号", "时段止"), gaps)
    if corrections:
        report.table("倍率更正", ("计量点", "方向", "表号", "起时", "止时", "示数差(MWh)", "原计费倍率", "核定倍率",
                              "原计费量(MWh)", "核定量(MWh)", "核定减原计费(MWh)", "更正依据", "原行", "源位置"), corrections)
        report.summary["倍率更正分段差绝对值合计(MWh)"] = sum(abs(v[10]) for v in corrections)
        report.notes.extend(["倍率更正只列有原倍率和更正依据的分段，正数为电量增加。主表已使用核定倍率，不再叠加差额。",
                             "分段差绝对值仅表示核查规模，需按账期、方向与已入账明细核销后再复算费用。",
                             "《供电营业规则》第八十三条第（一）项 https://zfxxgk.ndrc.gov.cn/web/iteminfo.jsp?id=20347"])
    report.summary.update({"点向组数": len(summary), "分时缺点数": len(gaps),
                           "抄表不完整组数": sum(v[2] is None for v in summary),
                           "可比组结算差绝对值合计(MWh)": sum(abs(v[8]) for v in summary if v[8] is not None)})
    report.notes.extend(["同一计量点上网、下网分开核对。抄表区间左闭右开，逐段示数差乘倍率后合计。",
                         "分时表为加减前口径。结算复算仅加所填有依据的变线损、核准调整等，不推定损耗率或电量分配方式。",
                         "发改能源规〔2025〕976号第二十一至二十五条。疑义需由相关机构按规定核查。", REFERENCE])
    present(report, unit)
    return report
