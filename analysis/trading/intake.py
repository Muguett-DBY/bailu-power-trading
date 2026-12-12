"""Join exported horizontal curves and interval records using the desk's explicit sheet map."""

from collections import defaultdict
from datetime import datetime, timedelta
from itertools import islice
from unicodedata import normalize

from .book import CLOCK, Row, column, delivery, end_label, number, period, plain, stamp

VOLUMES = {"预测": ("预测量", "申报量", "缺省量", "预计出清量"), "实绩": ("计量", "日前出清量"), "储能": ("充电", "放电")}
PRICES = ("日前价", "实时价", "参考价", "零售价")


def integer(row, key):
    value = row.num(key, minimum=1)
    if value != int(value):
        raise ValueError(f"{row.loc} {key} 应为正整数。")
    return int(value)


def slot(value, mode, day, count, loc):
    if isinstance(value, datetime):
        if value in (datetime(1900, 1, 1), datetime.combine(day + timedelta(days=1), datetime.min.time())):
            value = "24:00"
        elif value.date() == day:
            value = value.time()
    text = normalize("NFKC", plain(value))
    if mode == "序号" and text.isdecimal():
        return period(text, count, loc)
    if mode == "区间" and any(s in text for s in ("-", "至", "~", "—")):
        return period(text, count, loc)
    match = CLOCK.fullmatch(text)
    if match and mode in ("起点", "终点", "零点收尾"):
        if mode == "起点":
            h, m = int(match[1]), int(match[2])
            step = 1440 // count
            if h < 24 and m < 60 and m % step == 0:
                return (60 * h + m) // step + 1
        else:
            if mode == "零点收尾" and int(match[1]) == int(match[2]) == 0:
                return count
            return period(text, count, loc)
    raise ValueError(f"{loc} 的 {text} 和 {mode} 时标不一致，请核对首尾时刻。")


def data_column(spec, key, headers):
    field = plain(spec[key])
    if headers.count(field) != 1:
        raise ValueError(f"{spec.loc} {spec['原表']} 表头中找不到唯一的 {field} 列。")
    return headers.index(field)


def source(spec, headers, raw, day, count):
    """Compile one map line. Positions in wide headers can be in any order."""
    mode = spec.choice("时标", ("起点", "终点", "零点收尾", "区间", "序号"))
    check = data_column(spec, "筛选列", headers) if spec.get("筛选列") else None
    expected = plain(spec["筛选值"]) if check is not None else None
    if check is None and spec.get("筛选值") is not None:
        raise ValueError(f"{spec.loc} 有筛选值但缺少筛选列。")
    metadata = []
    for label in ("交割日", "可用时间"):
        if spec.get(label + "列"):
            if spec.get(label):
                raise ValueError(f"{spec.loc} {label} 和 {label}列只能填一项。")
            metadata.append((data_column(spec, label + "列", headers), None))
        else:
            metadata.append((None, spec[label]))
    (di, date), (ti, available) = metadata
    if spec.get("横表首列") is not None:
        if spec.get("时段列") or spec.get("数值列"):
            raise ValueError(f"{spec.loc} 请在横表首列和纵表时段列、数值列中选一种。")
        start = integer(spec, "横表首列") - 1
        if start + count > len(headers):
            raise ValueError(f"{spec.loc} 从第 {start+1} 列起不够 {count} 个时段。")
        indices = [(i, slot(raw[i], mode, day, count, f"{spec['原表']} 表头第{i+1}列"))
                   for i in range(start, start + count)]
        if len({s for _, s in indices}) != count:
            raise ValueError(f"{spec.loc} {spec['原表']} 表头有重复时段。")
        axis = measure = None
    else:
        indices = None
        axis, measure = (data_column(spec, col, headers) for col in ("时段列", "数值列"))

    def select(line, loc, asof):
        if check is not None and plain(line[check]) != expected:
            return
        if delivery(line[di] if di is not None else date) != day:
            return
        when = stamp(line[ti] if ti is not None else available)
        if when <= asof:
            cells = indices or [(measure, slot(line[axis], mode, day, count, loc))]
            return when, cells

    return select


def assemble(book, name, day, asof, count, report):
    """Pick the newest eligible complete revision per field. Never fill gaps from older rows."""
    series = {}
    groups = defaultdict(list)
    allowed = {f"{key}({unit})" for key in VOLUMES[name] for unit in ("MW", "MWh")}
    if name != "储能":
        allowed.update(f"{key}(元/MWh)" for key in PRICES)
    for row in book.curve_sources[name]:
        field, scale = column(row["目标列"])
        if field not in allowed or field in series:
            raise ValueError(f"{row.loc} {name} 的目标列 {field} 不支持或重复。")
        series[field] = {}
        groups[row["原表"], integer(row, "表头行")].append((row, field, scale))
    for (sheet, header), specs in groups.items():
        lines = islice(book.lines(sheet), header - 1, None)
        raw = next(lines, ())
        headers = list(map(plain, raw))
        selectors = [(field, scale, source(row, headers, raw, day, count)) for row, field, scale in specs]
        for n, line in enumerate(lines, header + 1):
            if not any(v not in (None, "") for v in line):
                continue
            loc = f"{sheet}!R{n}"
            if len(line) != len(headers):
                raise ValueError(f"{loc} 行宽与表头不一致。")
            for field, scale, select in selectors:
                selected = select(line, loc, asof)
                if selected is None:
                    continue
                when, cells = selected
                values = series[field]
                if values and when < values["version"]:
                    continue
                if not values or when > values["version"]:
                    values.clear()
                    values["version"] = when
                for index, k in cells:
                    cell = f"{loc}C{index + 1}"
                    if k in values:
                        values[k] = (None, cell + " 与 " + values[k][1])
                    else:
                        values[k] = ((line[index], scale), cell)
    versions = []
    for spec in book.curve_sources[name]:
        key, scale = column(spec["目标列"])
        values = series[key]
        if not values:
            raise ValueError(f"{spec.loc} {key} 在 {day}、{asof} 截止前没有符合条件的版本。")
        when = values["version"]
        gaps = [str(i) for i in range(1, count+1) if i not in values]
        if gaps:
            raise ValueError(f"{key} 最新可见版本 {when} 缺 {len(gaps)} 点，序号 {'、'.join(gaps[:10])}。")
        versions.append((key, spec["目标列"], scale, spec["原表"], when, spec["时标"], spec.loc))
    rows, cells = [], []
    for i in range(1, count+1):
        fields, locations = {}, []
        for key, values in series.items():
            pair, address = values[i]
            if pair is None:
                raise ValueError(f"{address} 时段 {i} 重复，请核实主体和筛选条件。")
            val, scale = pair
            fields[key] = number(val, address) * scale
            locations.append(address)
        rows.append(Row(f"{name}定位!{i+1}", fields))
        cells.append((i, end_label(i, count), *locations))
    report.summary[name + "版本"] = max(line[4] for line in versions)
    report.table(name + "版本", ("标准列", "原量纲列", "换算系数", "原表", "可用时间", "时标", "索引行"), versions)
    report.table(name + "定位", ("序号", "时段止", *series), cells)
    report.notes.append(f"{name}各列独立选取截止前最新版本，摘要列最晚时刻。R 表示原表行号，C 表示原表列号，从 1 计。")
    return rows
