"""An Excel workbook or a directory of equally named CSV sheets, read on demand."""

import csv
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from functools import cached_property, lru_cache
from hashlib import sha256
from itertools import islice
from pathlib import Path
from unicodedata import normalize

D = Decimal
ZERO = D(0)
HUNDRED = D(100)
CHINA = timezone(timedelta(hours=8))
LABELS = {"兆瓦时": "MWh", "千瓦时": "kWh", "兆瓦": "MW", "千瓦": "kW"}


def plain(value):
    if isinstance(value, Decimal):
        if not value:
            return "0"
        return format(value, "f").rstrip("0").rstrip(".") if value.as_tuple().exponent < 0 else format(value, "f")
    if isinstance(value, timedelta) and value == timedelta(days=1):
        return "24:00"
    if isinstance(value, (date, time)):
        return value.isoformat()
    return "" if value is None else str(value).strip()


def number(value, loc):
    try:
        result = D(plain(value))
    except InvalidOperation:
        result = None
    if result is None or not result.is_finite():
        raise ValueError(f"{loc} 需要数值，公式请先在副本中重算并粘贴为数值。")
    return result


@lru_cache(maxsize=128)
def percent_format(fmt):
    # A quoted or escaped % is a literal. Excel scales only a bare percent sign.
    return "%" in re.sub(r'"[^"]*"|\\.|_.|\*.', "", fmt).split(";", 1)[0]


def stamp(value):
    label = plain(value)
    if ":" not in label:
        raise ValueError(f"时点 {label} 需同时填写日期和时分，不能只凭日期推定开市前已知。")
    moment = datetime.fromisoformat(label[:-1] + "+00:00" if label.endswith("Z") else label)
    if moment.tzinfo:
        moment = moment.astimezone(CHINA).replace(tzinfo=None)
    return moment


def delivery(value):
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else date.fromisoformat(plain(value))


def title(value):
    name = "".join(normalize("NFKC", plain(value)).split())
    for full, unit in LABELS.items():
        name = name.replace(full, unit)
    return name


def column(header):
    """Store standard units in the key. MW is an interval mean, never an energy amount."""
    name = title(header)
    if name.endswith("(元/kWh)"):
        return name.replace("(元/kWh)", "(元/MWh)"), D(1000)
    if name.endswith("(kWh)"):
        return name.replace("(kWh)", "(MWh)"), D("0.001")
    if name.endswith("(kW)"):
        return name.replace("(kW)", "(MW)"), D("0.001")
    return name, D(1)


@dataclass
class Row:
    loc: str
    fields: dict

    def get(self, col, default=None):
        val = self.fields.get(col)
        return default if val in ("", None) else val

    def __getitem__(self, col):
        val = self.get(col)
        if val is None:
            raise ValueError(f"{self.loc} 缺少 {col}")
        return val

    def num(self, col, *, minimum=None, maximum=None):
        raw = self[col]
        if col.endswith("(%)") and isinstance(raw, str) and raw.endswith(("%", "％")):
            raw = raw[:-1].strip()
        value = number(raw, f"{self.loc} {col}")
        if minimum is not None and value < minimum or maximum is not None and value > maximum:
            raise ValueError(f"{self.loc} {col} 超出范围，原值 {plain(value)}")
        return value

    def energy(self, name, count):
        energy, power = name + "(MWh)", name + "(MW)"
        if self.get(power) is None:
            return self.num(energy, minimum=0)
        if self.get(energy) is not None:
            raise ValueError(f"{self.loc} {name} 同时包含功率和电量，请指定唯一口径。")
        return self.num(power, minimum=0) * 24 / count

    def choice(self, key, choices):
        value = plain(self[key])
        if value not in choices:
            raise ValueError(f"{self.loc} {key} 应选 {'、'.join(choices)}，收到 {value}")
        return value


class Book:
    def __init__(self, path):
        self.path = Path(path)
        self.hashes = {}
        self.workbook = None
        if self.path.is_dir():
            self.names = {p.stem for p in self.path.glob("*.csv")}
        else:
            if self.path.suffix.lower() != ".xlsx":
                raise ValueError("请传入 .xlsx 或各表同名的 CSV 文件夹。")
            from openpyxl import load_workbook
            self.fingerprint(self.path)
            self.workbook = load_workbook(self.path, read_only=True, data_only=False, keep_links=False)
            self.names = set(self.workbook.sheetnames)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        if self.workbook:
            self.workbook.close()

    def fingerprint(self, path):
        if path.name in self.hashes:
            return
        digest = sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        self.hashes[path.name] = digest.hexdigest()

    def lines(self, name, header=1):
        if name not in self.names:
            raise ValueError(f"缺少表 {name}，可先生成样例查看表头。")
        if self.workbook:
            sheet = self.workbook[name]
            # Some exports report A1 or an old last row. Read the actual XML once,
            # padding omitted trailing cells to the width of the selected header.
            sheet.reset_dimensions()
            rows = sheet.iter_rows(min_row=header)
            labels = [cell.value for cell in next(rows, ())]
            while labels and labels[-1] is None:
                labels.pop()
            yield labels
            width = len(labels)
            names = [title(label) for label in labels]
            ratios = [i for i, key in enumerate(names) if key.endswith("(%)")]
            # Only explicitly marked fields use percentage points. Weights and
            # coefficients without (%) continue to use their stored fractions.
            param = names.index("参数") if name == "参数" and "参数" in names and "值" in names else None
            if param is not None:
                ratios.append(names.index("值"))
            for row in rows:
                line = [cell.value for cell in row]
                if len(line) < width:
                    line.extend([None] * (width - len(line)))
                elif len(line) > width and all(v is None for v in line[width:]):
                    del line[width:]
                for i in ratios:
                    if line[i] is None or (param is not None and not title(line[param]).endswith("(%)")):
                        continue
                    cell = row[i]
                    if cell.data_type == "n" and percent_format(cell.number_format):
                        line[i] = D(str(line[i])) * HUNDRED
                yield line
        else:
            path = self.path / (name + ".csv")
            self.fingerprint(path)
            with path.open(encoding="utf-8-sig", newline="") as stream:
                yield from islice(csv.reader(stream, strict=True), header - 1, None)

    def rows(self, name):
        lines = self.lines(name)
        headers = list(map(column, next(lines, ())))
        keys = [key for key, _ in headers]
        if not keys or "" in keys or len(set(keys)) != len(keys):
            raise ValueError(f"{name} 存在空列名、重复列名或单位换算后重名。")
        for index, line in enumerate(lines, 2):
            if not any(v not in ("", None) for v in line):
                continue
            loc = f"{name}!{index}"
            if len(line) != len(keys):
                raise ValueError(f"{loc} 长度与表头不符。")
            data = {}
            for (key, scale), val in zip(headers, line):
                if isinstance(val, str):
                    val = val.strip()
                    if val.startswith("="):
                        raise ValueError(f"{loc} {key} 含公式，请先在原表重算，在输入副本中粘贴为数值。")
                if val not in (None, "") and scale != 1:
                    val = number(val, f"{loc} {key}") * scale
                data[key] = val
            yield Row(loc, data)

    def settings(self):
        table = {}
        for item in self.rows("参数"):
            name, scale = column(item["参数"])
            if name in table:
                raise ValueError(f"{item.loc} 参数 {name} 重复。")
            value = item.get("值")
            if value is not None and scale != 1:
                value = number(value, item.loc) * scale
            table[name] = value
        return Row("参数", table)

    @cached_property
    def curve_sources(self):
        sources = {}
        if "曲线索引" in self.names:
            for row in self.rows("曲线索引"):
                target = row.choice("目标表", ("预测", "实绩", "储能"))
                if target in self.names:
                    raise ValueError(f"{row.loc} 已有 {target} 明细表，请在明细和索引中仅留一种来源。")
                sources.setdefault(target, []).append(row)
        return sources


@dataclass
class Report:
    topic: str
    summary: dict = field(default_factory=dict)
    sheets: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    alerts: list = field(default_factory=list)
    highlights: dict = field(default_factory=dict)

    def alert(self, level, loc, rule, detail):
        self.alerts.append((level, loc, rule, detail))

    def table(self, name, header, records):
        self.sheets[name] = [tuple(header), *records]

    def result(self, hashes):
        status = "需复核" if self.alerts else "未发现已检项目异常"
        return {"任务": self.topic, "状态": status, "结果": self.summary,
                **({"定位": self.highlights} if self.highlights else {}),
                "问题数": len(self.alerts), "问题示例": self.alerts[:5], "口径": self.notes, "输入SHA256": hashes}

    def export(self, hashes):
        summary = self.result(hashes)
        first = [("项目", "值"), ("任务", self.topic), ("状态", summary["状态"]), ("问题数", len(self.alerts))]
        if self.alerts:
            _, location, key, text = self.alerts[0]
            first.append(("复核提示", f"{location} · {key}　{text}"))
        ordered = self.summary.copy()
        for key in ("主体", "市场", "账期", "交割日", "决策时点", "复盘时点", "价差损益变化(元)",
                    "预计价差损益(元)", "售电价差损益(元)", "电能量费(元)", "零售收入(元)", "费用变动(元)",
                    "净合约覆盖率(%)", "最大连续少签", "最大连续多签", "逐组差额绝对值合计(元)", "结算差额(元)"):
            if key in ordered:
                first.append((key, ordered.pop(key)))
        first.extend(ordered.items())
        first.extend(("口径", note) for note in self.notes)
        output = {"交班摘要": first}
        if self.alerts:
            output["待复核"] = [("级别", "原行", "检查项", "说明"), *self.alerts]
        return {**output, **self.sheets, "来源": [("原文件", "SHA256"), *hashes.items()]}


CLOCK = re.compile(r"([0-9]{1,2}):([0-9]{2})(?::00)?")


def end_label(pos, count):
    h, m = divmod(1440 * pos // count, 60)
    return f"{h:02d}:{m:02d}"


def period(value, count, loc):
    """1-based slot, end label or explicit equal-width time range on the delivery day."""
    raw = normalize("NFKC", plain(value))
    if raw.isdecimal() and len(raw) <= 3 and 1 <= int(raw) <= count:
        return int(raw)
    if value == datetime(1900, 1, 1):  # Excel serial 1 displayed as 24:00 with a time-only format.
        raw = "24:00"
    step = 1440 // count
    bounds = re.split(r"\s*(?:-|至|~|—)\s*", raw)
    minutes = []
    for part in bounds:
        match = CLOCK.fullmatch(part)
        if not match or int(match[2]) >= 60:
            break
        minutes.append(int(match[1]) * 60 + int(match[2]))
    else:
        right_width = len(minutes) == 1 or len(minutes) == 2 and minutes[1] - minutes[0] == step
        if right_width and 0 < minutes[-1] <= 1440 and minutes[-1] % step == 0:
            return minutes[-1] // step
    raise ValueError(f"{loc} 时段 {raw} 不属于 {count} 点日，使用序号、结束时间（末点 24:00）或起止区间。")
