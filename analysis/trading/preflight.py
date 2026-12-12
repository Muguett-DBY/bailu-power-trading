"""Independent tests of submitted values, keyed to user-supplied market and equipment limits."""

from collections import defaultdict

from .book import ZERO, Report, delivery, end_label, period, plain, stamp
from .curves import check_draft, curve, holdings, snapshots, steps


def customers(book, cfg, day, cutoff, report):
    """Compare the effective account list with the platform default, including equal-count swaps."""
    if cfg["角色"] != "售电":
        return
    if "代理" not in book.names:
        report.notes.append("未提供代理明细，仅校验给定户数，无法识别等户数换户。")
        return
    current, preset, seen = set(), set(), set()
    changes = []
    for row in book.rows("代理"):
        if stamp(row["可用时间"]) > cutoff:
            continue
        key = plain(row["户号"])
        if key in seen:
            raise ValueError(f"{row.loc} 户号 {key} 重复。代理明细每户填一行决策时点有效记录。")
        seen.add(key)
        active = False
        if row.get("生效日") is not None or row.get("终止日") is not None:
            start, end = delivery(row["生效日"]), delivery(row["终止日"])
            if end < start:
                raise ValueError(f"{row.loc} 代理终止日早于生效日。")
            active = start <= day <= end
        default = row.choice("缺省关联", ("是", "否")) == "是"
        if active:
            current.add(key)
        if default:
            preset.add(key)
        if active != default:
            detail = "本期应计、缺省未含" if active else "已失效或无合同、缺省仍含"
            changes.append((key, detail, row.loc))
    report.table("代理变化", ("户号", "复核点", "原行"), changes)
    if changes:
        report.alert("复核", "代理变化", "缺省户号", f"本期与缺省曲线有 {len(changes)} 户不一致。核对变更后负荷。")
    for name, amount in (("有效代理户数", len(current)), ("缺省代理户数", len(preset))):
        report.summary[name] = amount
        if cfg.get(name) is not None and cfg.num(name) != amount:
            report.alert("复核", "参数", name, f"给定户数与代理表按交割日核出的 {amount} 户不一致。")
        cfg.fields[name] = amount


def offers(book, cfg, day, cutoff, count, report):
    """Review increments or cumulative MW without assuming a rule for every market."""
    latest = snapshots(book, "报价", day, cutoff, report)
    if not latest:
        raise ValueError("没有决策时点可用的报价。")
    when, rows = latest["报价"]
    report.summary["报价版本"] = when
    ascending = cfg.choice("报价顺序", ("非递增", "非递减")) == "非递减"
    cumulative = cfg.choice("分段口径", ("增量", "累计")) == "累计"
    low, high = cfg.num("价格下限(元/MWh)"), cfg.num("价格上限(元/MWh)")
    step = cfg.num("报价步长(元/MWh)")
    cap = cfg.num("最大功率(MW)", minimum=0)
    if high < low or step <= 0:
        raise ValueError("报价上下限或步长矛盾。")
    groups = defaultdict(list)
    for row in rows:
        pos = period(row["时段"], count, row.loc)
        groups[pos].append(row)
    output = []
    for pos in range(1, count + 1):
        if pos not in groups:
            report.alert("复核", "报价", "漏报时段", f"第 {pos} 时段无报价。")
            continue
        total, previous = ZERO, None
        for index, row in enumerate(groups[pos], 1):
            price, qty = row.num("报价(元/MWh)"), row.num("功率(MW)")
            change = qty - total if cumulative else qty
            total += change
            if row.num("段号") != index:
                report.alert("复核", row.loc, "段号", f"按原行应为第 {index} 段。")
            if not low <= price <= high or (price - low) % step:
                report.alert("复核", row.loc, "限价或步长", f"{plain(price)} 元/MWh 不在给定的价格网格内。")
            if previous is not None and (price < previous if ascending else price > previous):
                report.alert("复核", row.loc, "报价倒序", f"{plain(previous)} → {plain(price)} 元/MWh。")
            if previous == price:
                report.alert("提示", row.loc, "相邻同价", "核对市场是否允许相邻同价段。")
            if change <= 0 or total > cap:
                report.alert("复核", row.loc, "分段功率", "增量不为正或累计功率超上限。")
            output.append((pos, index, change, total, price, row.loc))
            previous = price
    report.table("报价核对", ("时段", "段号", "增量(MW)", "累计(MW)", "报价(元/MWh)", "原行"), output)


def storage(book, cfg, day, cutoff, count, report):
    rows = curve(book, "储能", day, cutoff, count, report)
    ceiling = cfg.num("额定容量(MWh)", minimum=0)
    p_in, p_out = (cfg.num(k + "功率上限(MW)", minimum=0) for k in ("充电", "放电"))
    lo, hi = (cfg.num(k + "SOC(%)", minimum=0, maximum=100) * ceiling / 100 for k in ("最低", "最高"))
    charge, discharge = (cfg.num(k + "效率(%)", minimum=0, maximum=100) / 100 for k in ("充电", "放电"))
    if not ceiling or lo > hi or not charge or not discharge:
        raise ValueError("请核对储能额定容量、运行上下界和充放电单程效率。")
    start = None if cfg.get("初始SOC(%)") is None else cfg.num("初始SOC(%)", minimum=0, maximum=100) * ceiling / 100
    if start is not None and not lo <= start <= hi:
        report.alert("复核", "参数", "初始SOC", "初始值超出运行区间。")
    # Keep the numerator for all energy comparisons. Dividing each discharge
    # independently can turn a feasible cycle into a spurious SOC violation.
    numerator, low, high = ZERO, lo * discharge, hi * discharge
    profile = []
    for i, r in enumerate(rows, 1):
        received, released = r.energy("充电", count), r.energy("放电", count)
        if received and released:
            report.alert("复核", r.loc, "同时充放", "同一时段有充电和放电计划。")
        if received * count > 24 * p_in or released * count > 24 * p_out:
            report.alert("复核", r.loc, "充放电功率", "交流侧计划超过给定功率。")
        numerator += received * charge * discharge - released
        delta = numerator / discharge
        low, high = max(low, lo * discharge - numerator), min(high, hi * discharge - numerator)
        end = None if start is None else start + delta
        if start is not None and not lo * discharge <= start * discharge + numerator <= hi * discharge:
            report.alert("复核", r.loc, "SOC越界", f"时段末能量 {plain(end)} MWh。")
        profile.append((i, end_label(i, count), received, released, delta, end,
                        end * 100 / ceiling if start is not None else None, r.loc))
    report.table("储能核对", ("序号", "时段止", "充电(MWh)", "放电(MWh)", "累计增量(MWh)",
                          "时段末能量(MWh)", "时段末SOC(%)", "原行"), profile)
    if cfg.get("目标期末SOC(%)") is not None:
        required = cfg.num("目标期末SOC(%)", minimum=0, maximum=100) * ceiling * discharge / 100 - numerator
        low, high = max(low, required), min(high, required)
        if start is not None and start * discharge != required:
            report.alert("复核", "参数", "期末SOC", "按原计划未达到目标期末 SOC。")
    if low > high:
        report.alert("复核", "储能", "初始SOC", "不存在满足全时段能量约束的初始值。")
    else:
        report.summary.update({"能量约束起始下界(MWh)": low / discharge, "能量约束起始上界(MWh)": high / discharge})
    if start is None:
        report.notes.append("未给初始 SOC，只反算能量约束对应的初始区间。")
    report.notes.append("交流侧充放电量分别乘充电效率、除放电效率。未计站用电、自放电和衰减。")


def check(book):
    cfg = book.settings()
    day, cutoff, count = delivery(cfg["交割日"]), stamp(cfg["决策时点"]), steps(cfg)
    report = Report("申报前检查，待人工确认")
    report.summary.update({k: cfg[k] for k in ("主体", "角色", "市场", "交割日", "决策时点", "口径来源")})
    cfg.choice("角色", ("售电", "批发用户", "发电", "储能"))
    tables = book.names.union(book.curve_sources)
    if not {"预测", "报价", "储能"}.intersection(tables):
        raise ValueError("至少需要预测、报价、储能中的一张表。")
    if "预测" in tables:
        rows = curve(book, "预测", day, cutoff, count, report)
        customers(book, cfg, day, cutoff, report)
        check_draft(rows, cfg, count, report)
        if "回执" in book.names:
            positions = holdings(book, cfg, day, cutoff, count, cfg["角色"] == "发电", report, "决策回执",
                                 price_required=False)
            detail = []
            for i, (row, held) in enumerate(zip(rows, positions), 1):
                load = row.energy("预测量", count)
                detail.append((i, end_label(i, count), load, held.net, held.fixed, load - held.net, load - held.fixed, row.loc))
            report.table("敞口", ("序号", "时段止", "预测(MWh)", "净合约(MWh)", "固定价持仓(MWh)",
                                "合同缺口(MWh)", "固定价缺口(MWh)", "原行"), detail)
            report.summary["固定价少签(MWh)"] = sum(max(ZERO, r[6]) for r in detail)
            report.summary["固定价多签(MWh)"] = sum(max(ZERO, -r[6]) for r in detail)
    if "报价" in book.names:
        offers(book, cfg, day, cutoff, count, report)
    if "储能" in tables:
        storage(book, cfg, day, cutoff, count, report)
    report.notes.append("检查仅针对本次输入，不包含提交动作、系统安全校核或交易结果。")
    return report
