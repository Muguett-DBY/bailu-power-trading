"""Explain changes in two payable bills without turning a missing item into a zero rate."""

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP

from . import tariffs
from .book import ZERO, D, Report, plain

CAUSES = ("电量", "分时结构", "分时单价", "不可比分时", "分时复算差", "同名其他费用", "单边费用", "未列差额", "单边账单")
PATHS = ("基期分时加权单价 × 用电量变化", "按基期各时段单价，重算本期负荷分布", "本期分时电量 × 两期对应时段单价差",
         "时段、分时量或计量边界有变化，见账单勾稽", "两期账单与量乘价的差值变化，见分时复算",
         "按同名科目逐项比较，见其他费用变动", "仅一侧列有科目，核对是否漏行或改名",
         "应付减已列费用，两期分别核对账单勾稽", "仅一侧提供账单，先核对是否有增减户")


@dataclass
class Bill:
    schedule: str
    quantity: D
    due: D
    source: str
    bands: dict = field(default_factory=dict)
    fees: dict = field(default_factory=dict)
    measured: D = ZERO
    energy: D = ZERO
    calculated: D = ZERO
    remainder: D = ZERO


def identity(row):
    return plain(row["账期"]), plain(row["对比单元"])


def source(row):
    return f"{row.loc} · {plain(row['源位置'])}"


def statements(book, months, report):
    bills = {}
    for row in book.rows("账单"):
        key = identity(row)
        if key[0] not in months or key in bills:
            raise ValueError(f"{row.loc} 仅填本次两期账单，每期每个对比单元一行。")
        bills[key] = Bill(plain(row["分时口径"]), row.num("电量(MWh)", minimum=0), row.num("应付(元)"), source(row))
    if {m for m, _ in bills} != set(months):
        raise ValueError("账单表须分别列出基期和本期账单。")
    bands = []
    for row in book.rows("电能量"):
        key = identity(row)
        if key not in bills:
            raise ValueError(f"{row.loc} 电能量明细找不到对应账单。")
        bill, band = bills[key], plain(row["时段"])
        if band in bill.bands:
            raise ValueError(f"{row.loc} 时段重复。分段计量请按结算边界拆开对比单元。")
        q, p, amount = row.num("电量(MWh)", minimum=0), row.num("单价(元/MWh)"), row.num("电能量费(元)")
        bill.bands[band] = q, p
        bill.measured += q
        bill.energy += amount
        bill.calculated += q * p
        bands.append((*key, band, q, p, amount, q * p, amount - q * p, source(row)))
        if amount != q * p:
            report.alert("待核", row.loc, "分时复算差", f"账单减量乘价为 {plain(amount-q*p)} 元，核对单价精度与计费明细。")
    if "其他费用" in book.names:
        for row in book.rows("其他费用"):
            key, name = identity(row), plain(row["费用项"])
            if key not in bills or name in bills[key].fees or name in ("电能量", "电能量费"):
                raise ValueError(f"{row.loc} 每期每单元每个其他科目限一行，核对所属账单且不要重复计入电能量。")
            bills[key].fees[name] = row.num("金额(元)"), source(row)
    totals = []
    for key, b in bills.items():
        other = sum((v for v, _ in b.fees.values()), ZERO)
        b.remainder = b.due - b.energy - other
        if not b.bands or b.measured != b.quantity:
            report.alert("待核", b.source, "分时电量", "明细缺失或与总电量不符，暂停该单元的量价拆分。")
        if b.remainder:
            report.alert("待核", b.source, "未列差额", f"应付减已列费用为 {plain(b.remainder)} 元。")
        totals.append((*key, b.schedule, b.quantity, b.measured, b.quantity-b.measured, b.due, b.energy,
                       other, b.remainder, b.source))
    report.table("账单勾稽", ("账期", "对比单元", "分时口径", "总量(MWh)", "分时合计(MWh)", "量差(MWh)",
                 "应付(元)", "电能量费(元)", "其他费用(元)", "未列差额(元)", "取数"), totals)
    report.table("分时复算", ("账期", "对比单元", "时段", "电量(MWh)", "单价(元/MWh)", "账单(元)",
                 "量乘价(元)", "账单减复算(元)", "取数"), bands)
    return bills


def split(old, new, report):
    if not (old.schedule == new.schedule and old.bands.keys() == new.bands.keys()
            and old.quantity == old.measured > 0 and new.quantity == new.measured > 0):
        report.alert("待核", new.source, "不可比分时", "核对时段划分、两期明细和零电量。只保留电能量费变动。")
        return None, None, None, new.energy-old.energy, None
    # Reprice the actual current mix at base prices. Rounding the scale effect
    # only for recurring decimals keeps its complementary share additive.
    revalued = sum(q * old.bands[t][1] for t, (q, _) in new.bands.items())
    scale = (new.quantity-old.quantity) * old.calculated / old.quantity
    if scale.as_tuple().exponent < -8:
        scale = scale.quantize(D("0.00000001"), rounding=ROUND_HALF_UP)
    mix = (revalued - old.calculated) - scale
    price = new.calculated - revalued
    residual = (new.energy-new.calculated) - (old.energy-old.calculated)
    return scale, mix, price, ZERO, residual


def evaluate(book):
    cfg = book.settings()
    report = Report("两期用户电费变动")
    report.summary.update({k: cfg[k] for k in ("主体", "市场", "口径来源")})
    months = tuple(plain(cfg[k]) for k in ("基期", "本期"))
    if date.fromisoformat(months[0]+"-01") >= date.fromisoformat(months[1]+"-01"):
        raise ValueError("基期应早于本期，同账期的版本修订用 revisions。")
    report.summary["账期"] = " → ".join(months)
    bills = statements(book, months, report)
    comparisons, lines = [], []
    totals = [ZERO] * len(CAUSES)
    comparable = 0
    for unit in sorted({unit for _, unit in bills}):
        old, new = (bills.get((m, unit)) for m in months)
        if not old or not new:
            only = old or new
            change = -only.due if old else only.due
            effects = [None] * (len(CAUSES)-1) + [change]
            report.alert("待核", only.source, "单边账单", f"{unit} 仅见于{'基' if old else '本'}期。先核实增减户、过户或漏表。")
        else:
            change = new.due - old.due
            effects = list(split(old, new, report))
            comparable += effects[0] is not None
            paired = single = ZERO
            for name in sorted(old.fees.keys() | new.fees.keys()):
                a, left = old.fees.get(name, (None, ""))
                b, right = new.fees.get(name, (None, ""))
                matched = a is not None and b is not None
                if matched:
                    value = b-a
                    paired += value
                else:
                    value = -a if b is None else b
                    single += value
                    report.alert("待核", left or right, "单边费用", f"{name} 仅一侧列示，核对科目变更或漏项。")
                lines.append((unit, name, a, b, value, "同名" if matched else "单边待核", left, right))
            effects += [paired, single, new.remainder-old.remainder, ZERO]
        for i, amount in enumerate(effects):
            if amount is not None:
                totals[i] += amount
        comparisons.append((unit, old.due if old else None, new.due if new else None, change, *effects,
                            old.source if old else "", new.source if new else ""))
    report.table("逐户变动", ("对比单元", "基期应付(元)", "本期应付(元)", "变动(元)",
                 *(name+"影响(元)" for name in CAUSES), "基期取数", "本期取数"), comparisons)
    report.table("其他费用变动", ("对比单元", "费用项", "基期(元)", "本期(元)", "账面变动(元)", "配对",
                 "基期取数", "本期取数"), lines)
    base, now = ([b for (m, _), b in bills.items() if m == month] for month in months)
    delta = sum(b.due for b in now) - sum(b.due for b in base)
    report.summary.update({"基期用电量(MWh)": sum(b.quantity for b in base), "本期用电量(MWh)": sum(b.quantity for b in now),
                           "基期应付(元)": sum(b.due for b in base), "本期应付(元)": sum(b.due for b in now),
                           "费用变动(元)": delta, "可拆分单元": comparable, "对比单元总数": len(comparisons)})
    for name, total in zip(CAUSES, totals):
        report.summary[name+"影响(元)"] = total if comparable or name not in ("电量", "分时结构", "分时单价", "分时复算差") else None
    changes = []
    fees = {}
    for _, name, _, _, value, relation, *_ in lines:
        if relation == "同名":
            fees[name] = fees.get(name, ZERO) + value
    for name, value, note in zip(CAUSES, totals, PATHS):
        if name == "同名其他费用":
            changes.extend(("科目 · "+k, v, note) for k, v in fees.items() if v)
        elif value:
            changes.append((name, value, note))
    changes.sort(key=lambda r: abs(r[1]), reverse=True)
    report.table("应付拆解", ("变动项", "影响(元)", "核对口径"), changes)
    if changes:
        report.summary["绝对变动最大项"] = f"{changes[0][0]} {plain(changes[0][1])} 元"
    report.summary["分解核对差(元)"] = delta-sum(totals)
    report.summary["未列差额绝对值合计(元)"] = sum(abs(b.remainder) for b in bills.values())
    if "输配明细" in book.names:
        tariffs.audit(book, report, bills)
    report.notes.extend(["本期减基期，正数表示应付增加。可比单元先改总量，再按基期价格替换分时量，最后换单价。",
                         "单边项按已列账面方向归集，缺失的一侧待核。分时单价变化不能直接认定为政策或套餐调整。",
                         "本期应付限本期费用。余额、预存与实缴另核。分解核对差为零只表示变动加总一致。"])
    return report
