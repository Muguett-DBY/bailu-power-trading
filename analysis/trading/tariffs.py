"""Price the billed determinants against the original provincial grid tables."""

import re
from collections import defaultdict
from datetime import date
from functools import lru_cache
from pathlib import Path
from unicodedata import normalize

from .book import ZERO, D, Report, plain

DATA = Path(__file__).resolve().parents[2] / "knowledge" / "data"
RATES = {"电量": (4, "元/kWh"), "需量": (5, "元/kW·月"), "容量": (6, "元/kVA·月")}
SCALES = {"电量": {"kWh": 1, "千瓦时": 1, "MWh": 1000, "兆瓦时": 1000},
          "需量": {"kW·月": 1, "千瓦·月": 1}, "容量": {"kVA·月": 1, "千伏安·月": 1}}


def label(s):
    return "".join(normalize("NFKC", plain(s)).split()).replace("kV", "千伏")


@lru_cache(maxsize=2)
def prices(history):
    lines = (DATA / ("tariffs-526.txt" if history else "tariffs.txt")).read_text(encoding="utf8").splitlines()
    grids = {}
    for line in lines:
        if line.startswith("@coal"):
            break
        if line.startswith("@doc "):
            document = line[5:]
        elif line.startswith("@source "):
            url = line[8:]
        elif line.startswith("@grid "):
            _, grid, page = line[6:].split("|")
            rows, notes = [], []
            grids[grid] = (document, f"{url}#page={page}", rows, notes)
        elif line.startswith("!"):
            notes.append(line[1:])
        elif line and not line.startswith("@"):
            cells = line.split("|")
            rows.append((tuple(map(label, cells[:4])), cells))
    return grids


def voltage_matches(ask, printed):
    if ask == printed:
        return True
    # A generic 10 kV declaration cannot distinguish high-side and low-side metering.
    if "高供" in printed or not re.fullmatch(r"\d+(?:\.\d+)?千伏", ask):
        return False
    kv = D(ask[:-2])
    if kv <= 0:
        return False
    if printed.startswith("不满1千伏"):
        return kv < 1
    levels = [int(n) for n in re.findall(r"\d+", printed)]
    return (kv in levels or printed.endswith("及以上") and kv >= max(levels)
            or printed.endswith("及以下") and kv <= max(levels))


def rate(record, kind, day, refs):
    if day < date(2023, 6, 1):
        return None, "未收录该月表价，请按当期原件复核。", ""
    grid = plain(record["电网"])
    table = prices(day < date(2026, 8, 1)).get(grid)
    if table is None:
        return None, "请填原表电网全名，不能用省名代替。", ""
    doc, url, rows, notes = table
    refs.setdefault(url, (grid, doc, url, "\n".join(notes)))
    filters = [label(record.get(k)) for k in ("用电类别", "计费方式", "档次")]
    voltage = label(record["电压档"])
    col = RATES[kind][0]
    options = []
    for names, cells in rows:
        if not cells[col] or not voltage_matches(voltage, names[3]):
            continue
        if all(not ask or ask == actual for ask, actual in zip(filters, names[:3])):
            options.append(cells)
    if len(options) != 1:
        return None, f"匹配 {len(options)} 行。请按原页核对用电类别、计费方式、档次和电压档。", url
    selected, = options
    return D(selected[col]), " / ".join(s for s in selected[:4] if s), url


def audit(book, report, bills=None):
    refs, detail, seen = {}, [], set()
    unresolved, absolute, total, checked = 0, ZERO, ZERO, ZERO
    grouped = defaultdict(lambda: ZERO)
    for r in book.rows("输配明细"):
        month, unit, line = (plain(r[k]) for k in ("账期", "对比单元", "行号"))
        day = date.fromisoformat(month + "-01")
        if (month, unit, line) in seen:
            raise ValueError(f"{r.loc} 同期同一对比单元下行号重复，请按原账单标明唯一行号。")
        seen.add((month, unit, line))
        kind = r.choice("项目", RATES)
        dimension = r.choice("单位", SCALES[kind])
        quantity = r.num("计费量", minimum=0)
        coefficient = r.num("已核系数", minimum=0)
        amount = r.num("金额(元)")
        name = plain(r["费用项"])
        price, match, url = rate(r, kind, day, refs)
        expected = gap = None
        if price is None:
            report.alert("待核", r.loc, "价表未唯一匹配", match)
            unresolved += 1
        else:
            expected = quantity * SCALES[kind][dimension] * price * coefficient
            gap = amount-expected
            total += gap
            absolute += abs(gap)
            checked += expected
            if gap:
                report.alert("待核", r.loc, "表价复算差", f"账单减复算为 {plain(gap)} 元。核对折算、优惠和进位。")
        grouped[month, unit, name] += amount
        detail.append((month, unit, line, name, kind, amount, expected, gap, r["电网"], match, quantity, dimension,
                       price, RATES[kind][1], coefficient, r["计费依据"], r.loc, r["源位置"], url))
    if not detail:
        raise ValueError("输配明细没有数据。")
    if bills is not None:
        for (month, unit, name), amount in grouped.items():
            invoice = bills.get((month, unit))
            if not invoice or name not in invoice.fees:
                report.alert("待核", f"{month} {unit}", "输配科目未匹配", f"其他费用没有对应的{name}。")
            elif amount != invoice.fees[name][0]:
                report.alert("待核", invoice.fees[name][1], "输配明细与账单不符",
                             f"{name} 明细合计 {plain(amount)} 元。核对是否漏行或拆错计费段。")
    report.table("输配复算", ("账期", "对比单元", "行号", "费用项", "项目", "账单(元)", "按表复算(元)",
                 "账单减复算(元)", "电网", "原表档位或待核原因", "计费量", "单位", "表价", "价格单位", "已核系数",
                 "计费依据", "输入行", "源位置", "原件页"), detail)
    report.table("价表依据", ("电网", "通知", "原件页", "表注"), refs.values())
    report.summary.update({"输配已匹配行": len(detail)-unresolved, "输配待定位行": unresolved,
                           "已匹配行按表复算(元)": checked if unresolved < len(detail) else None,
                           "已匹配行账单减复算(元)": total if unresolved < len(detail) else None,
                           "已匹配行差额绝对值合计(元)": absolute if unresolved < len(detail) else None})
    report.notes.append("仅核对表价乘已核计费量和系数，未代判计费资格、需量优惠或超限规则。按原件页和账单分段核对。")


def evaluate(book):
    cfg = book.settings()
    report = Report("输配电价与基本电费分段复算")
    report.summary.update({k: cfg[k] for k in ("主体", "市场", "口径来源")})
    audit(book, report)
    return report
