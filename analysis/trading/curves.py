"""Before the bid gate: align one delivery book, receipts and time-stamped snapshots."""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from .book import HUNDRED, ZERO, D, delivery, end_label, period, plain, stamp
from .intake import assemble

COUNTS = (24, 48, 96)


def steps(row):
    value = row.num("时段数")
    if value not in COUNTS:
        raise ValueError(f"{row.loc} 时段数应为 24、48 或 96。")
    return int(value)


def snapshots(book, tab, day, asof, report):
    return timeline(book, tab, day, day, asof, report).get(day, {})


def timeline(book, tab, first, last, asof, report):
    """Select one whole revision per event or curve, never mix later rows into an earlier view."""
    days = defaultdict(dict)
    later = 0
    for row in book.rows(tab):
        day = delivery(row["交割日"])
        if not first <= day <= last:
            continue
        published = stamp(row["可用时间"])
        if published > asof:
            later += 1
            continue
        key = plain(row["单号"]) if tab == "回执" else tab
        chosen = days[day]
        if key not in chosen or published > chosen[key][0]:
            chosen[key] = published, []
        if published == chosen[key][0]:
            chosen[key][1].append(row)
    if later:
        report.notes.append(f"{tab} 表排除 {later} 行在 {asof.isoformat(' ')} 后才可见的记录。")
    return days


def curve(book, name, day, asof, count, report):
    if name in book.curve_sources:
        return assemble(book, name, day, asof, count, report)
    current = snapshots(book, name, day, asof, report)
    when, rows = ordered_curve(current, name, day, asof, count)
    report.summary[f"{name}版本"] = when
    return rows


def ordered_curve(current, name, day, asof, count):
    if not current:
        raise ValueError(f"{name} 未提供 {day} 在 {asof} 前可见的完整版本。")
    when, rows = current[name]
    ordered = [None] * count
    for row in rows:
        pos = period(row["时段"], count, row.loc)
        if ordered[pos-1] is not None:
            raise ValueError(f"{row.loc} 与 {ordered[pos-1].loc} 重复，{day} 第 {pos} 时段。")
        ordered[pos-1] = row
    gaps = [str(i) for i, row in enumerate(ordered, 1) if row is None]
    if gaps:
        raise ValueError(f"{name} 最新可见版本 {when} 缺 {len(gaps)} 点，序号 {'、'.join(gaps[:10])}。")
    return when, ordered


@dataclass
class Holding:
    net: Decimal = ZERO
    fixed: Decimal = ZERO
    value: Decimal = ZERO
    purchases: Decimal = ZERO
    sales: Decimal = ZERO
    pending_up: Decimal = ZERO
    pending_down: Decimal = ZERO

    def add(self, volume, locked, price, buy):
        self.net += volume
        self.fixed += locked
        if price is not None:
            self.value += locked * price
        if buy:
            self.purchases += abs(volume)
        else:
            self.sales += abs(volume)

    def spread(self, reference):
        return self.value - self.fixed * reference


def deal_positions(deals, settings, count, generator, *, price_required, pending=False):
    """Unfilled volume affects only the two pending limits. No fictitious price for quantity checks."""
    result = [Holding() for _ in range(count)]
    register = []
    counts = defaultdict(int)
    for order, (when, rows) in deals.items():
        statuses = {r.choice("状态", ("成交", "撤销", "委托", "草稿")) for r in rows}
        if len(statuses) != 1:
            raise ValueError(f"回执 {order} 同一版本状态冲突，请分开部分成交和剩余委托。")
        status = statuses.pop()
        counts[status] += 1
        if status != "成交" and not (pending and status == "委托"):
            register.append((order, when, status, None, None, None, None, None, None, rows[0].loc, None))
            continue
        native = steps(rows[0])
        if count % native or native != count and settings.get("合约分解") != "等功率":
            raise ValueError(f"回执 {order} 为 {native} 点，需同粒度曲线或明确允许等功率细分到 {count} 点。")
        multiple = count // native
        seen = set()
        for row in rows:
            pos = period(row["时段"], native, row.loc)
            if steps(row) != native or pos in seen:
                raise ValueError(f"{row.loc} 同笔回执版本粒度不一或时段重复。")
            seen.add(pos)
            buy = row.choice("方向", ("买入", "卖出")) == "买入"
            sign = 1 if buy != generator else -1
            traded = status == "成交"
            amount = row.energy("成交量" if traded else "委托量", native)
            price = row.num("成交价(元/MWh)") if traded and (price_required or row.get("成交价(元/MWh)") is not None) else None
            share = row.num("固定比例(%)", minimum=0, maximum=100) if traded else None
            signed = amount * sign / multiple
            locked = signed * share / HUNDRED if traded else None
            for offset in range((pos - 1) * multiple, pos * multiple):
                if traded:
                    result[offset].add(signed, locked, price, buy)
                elif signed >= 0:
                    result[offset].pending_up += signed
                else:
                    result[offset].pending_down -= signed
            register.append((order, when, status, row["方向"], native, pos, amount if traded else None,
                             price, share, row.loc, None if traded else amount))
    return result, register, counts


REGISTRY = ("单号", "可用时间", "状态", "方向", "原时段数", "原序号", "成交量(MWh)",
            "成交价(元/MWh)", "固定比例(%)", "原行", "委托量(MWh)")


def holdings(book, settings, day, asof, count, generator, report, name, *, price_required=True):
    deals = snapshots(book, "回执", day, asof, report)
    result, register, counts = deal_positions(deals, settings, count, generator, price_required=price_required)
    report.table(name, REGISTRY, register)
    report.summary[name + "成交单数"] = counts["成交"]
    report.summary[name + "未计入单数"] = len(deals) - counts["成交"]
    if deals:
        # Distinct orders, not one entry for every settlement period in an order.
        samples = {"成交": [], "未计入": []}
        for order, (_, rows) in deals.items():
            status = plain(rows[0]["状态"])
            bucket = samples["成交" if status == "成交" else "未计入"]
            if len(bucket) < 3:
                bucket.append([order, status, rows[0].loc])
        report.highlights[name + "样本(单号/状态/首行)"] = samples
    if not counts["成交"] and settings.get("确认空仓") != "是":
        report.alert("待核", name, "缺少成交", "没有可用成交回执。按零持仓展示，核实账本后再使用。")
    return result


def check_draft(rows, settings, count, report):
    """Check the submitted values rather than silently correcting suspicious volumes."""
    limits = ("最小功率(MW)", "最大功率(MW)", "相邻变动上限(MW)", "申报步长(MWh)", "偏离预警(%)")
    low, high, ramp, step, threshold = [
        settings.num(k, minimum=0) if settings.get(k) is not None else None for k in limits]
    skipped = [key for key in limits if settings.get(key) is None]
    if skipped:
        report.notes.append("未提供，未校验 " + "、".join(skipped))
    if low is not None and high is not None and low > high or step == 0:
        raise ValueError("请核对最小、最大功率及申报步长。")
    default_count = settings.get("缺省代理户数")
    current_count = settings.get("有效代理户数")
    if current_count is not None:
        current_count = settings.num("有效代理户数", minimum=0)
        if default_count is None or current_count != settings.num("缺省代理户数", minimum=0):
            report.alert("复核", "参数", "代理关系", "本期代理户数与缺省曲线对应户数不一致或未提供，核对户号和生效日。")
    elif settings["角色"] == "售电":
        report.alert("待核", "参数", "代理关系", "未提供有效代理户数，不能判断缺省曲线是否仍适用。")

    prior = settings.num("上期末功率(MW)") if settings.get("上期末功率(MW)") is not None else None
    if ramp is not None and prior is None:
        report.notes.append("缺少上期末功率，只检查日内相邻点。")
    no_default = 0
    draft = []
    for i, row in enumerate(rows, 1):
        predicted = row.energy("预测量", count)
        volume = row.energy("申报量", count)
        fallback = None
        if any(row.get(h) is not None for h in ("缺省量(MWh)", "缺省量(MW)")):
            fallback = row.energy("缺省量", count)
        else:
            no_default += 1
        power = volume * count / 24
        start = len(report.alerts)

        slot = end_label(i, count)

        def warn(label, detail, loc=row.loc, end=slot):
            report.alert("复核", loc, label, f"{end} 止，{detail}")

        for kind, qty in (("申报", volume), ("缺省", fallback)):
            if qty is None:
                continue
            if current_count == 0 and qty:
                warn(kind + "带量", f"有效代理户数为 0，仍有 {plain(qty)} MWh。")
            if qty == predicted:
                continue
            if not predicted:
                warn(kind + "偏离", f"预测为 0，{kind}为 {plain(qty)} MWh。")
            elif qty and (qty == predicted * 1000 or qty * 1000 == predicted):
                warn(kind + "量纲", f"{kind}量是预测的 {plain(qty / predicted)} 倍，核对 kWh 和 MWh。")
            elif threshold is not None and abs(qty - predicted) * 100 > predicted * threshold:
                warn(kind + "偏离", f"相对预测偏差 {plain(((qty / predicted - 1) * 100).quantize(D('0.01')))}%。")
        if high is not None and power > high or low is not None and power < low:
            warn("申报功率", f"{plain(power)} MW 超出已给限值。")
        if ramp is not None and prior is not None and abs(power - prior) > ramp:
            warn("相邻变动", f"变化 {plain(power - prior)} MW。")
        if step is not None and (volume - (low or ZERO) * 24 / count) % step:
            warn("申报步长", f"电量不在从已给下限起算的 {plain(step)} MWh 网格。")
        draft.append((i, slot, predicted, volume, fallback, power,
                      "、".join(a[2] for a in report.alerts[start:]) or "已检项无异常", row.loc))
        prior = power
    if no_default:
        report.notes.append(f"{no_default} 点缺省值未提供，未检查。")
    report.table("申报核对", ("序号", "时段止", "预测(MWh)", "申报原值(MWh)", "缺省(MWh)",
                         "申报折算(MW)", "逐点结果", "原行"), draft)
    report.summary["申报量(MWh)"] = sum(line[3] for line in draft)
    report.notes.append("申报核对保留原始填报值。草稿待人工确认，未提交，不等同于出清结果。")
