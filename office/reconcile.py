"""Reconcile monthly, labelled settlement PDFs against a workbook in one pass."""

import argparse
from collections import Counter
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, localcontext
from functools import lru_cache
import json
from pathlib import Path
import re
import sys
from unicodedata import normalize
from zipfile import BadZipFile

from openpyxl.utils import get_column_letter
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from read_file import excel
from report import RENDERERS, settlement_report, write_reports

DEFAULT_SPEC = Path(__file__).with_name("examples") / "settlement-spec.json"
UNITS = {
    unit: (dimension, power)
    for dimension, offsets in {
        "金额": {0: "元", 4: "万元", 8: "亿元"},
        "电量": {-3: "wh 瓦时", 0: "kwh 千瓦时 度", 3: "mwh 兆瓦时", 4: "万千瓦时 万kwh 万度",
               6: "gwh 吉瓦时", 8: "亿千瓦时 亿kwh 亿度"},
    }.items()
    for power, aliases in offsets.items()
    for unit in aliases.split()
}
UNIT = r"[a-zA-Z\u4e00-\u9fff][a-zA-Z\u4e00-\u9fff·⋅. \t]*"
SUFFIX = re.compile(r"[\[(](" + UNIT + r")[\])]$")
NUMBER = re.compile(r"([+-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+))\s*(" + UNIT + r")?")
ACCOUNTING = re.compile(r"\(\s*([\d,.]+)\s*\)\s*(" + UNIT + r")?")
BLANK = {"", "-", "—", "–"}


def label(text):
    return "".join(normalize("NFKC", str(text)).split())


def month(value):
    if isinstance(value, date):
        return value.strftime("%Y-%m")
    text = normalize("NFKC", str(value)).strip()
    if re.match(r"^\d{4}-\d\d-\d\d[ T]", text):
        return datetime.fromisoformat(text.replace("Z", "+00:00")).strftime("%Y-%m")
    text = label(text)
    if re.fullmatch(r"\d{6}", text):
        text = text[:4] + "-" + text[4:]
    for pattern in (r"(\d{4})[-./](\d{1,2})(?:[-./](\d{1,2}))?", r"(\d{4})年(\d{1,2})月(?:(\d{1,2})日)?"):
        if match := re.fullmatch(pattern, text):
            return date(*map(int, match.groups(default="1"))).strftime("%Y-%m")
    raise ValueError(f"无法识别月份 {value!r}")


def unit_key(unit):
    return re.sub(r"(?<=w)[·⋅.](?=h)", "", label(unit).lower())


def heading(text):
    name = label(text)
    if (suffix := SUFFIX.search(name)) and unit_key(suffix[1]) in UNITS:
        return name[:suffix.start()], suffix[1]
    return name, ""


def unit_power(source, target):
    a = UNITS.get(unit_key(source))
    b = UNITS.get(unit_key(target))
    if not a or not b or a[0] != b[0]:
        raise ValueError(f"不支持单位换算 {source} → {target}")
    return a[1] - b[1]


@lru_cache(maxsize=128)
def format_unit(fmt):
    """Read literal units in Excel number formats, never a rounded display value."""
    numeric = re.sub(r'"[^"]*"|\\.|_.|\*.', "", fmt)
    if "%" in numeric or re.search(r"[0#?],+(?![,0#?])", numeric):
        raise ValueError(f"数字格式含比例或缩放，请先确认原始单位 {fmt}")
    # Excel/WPS may quote, escape, or directly append Chinese unit characters.
    display = re.sub(r"\[[^\]]*\]|_.|\*.", " ", normalize("NFKC", fmt)).replace('"', "").replace("\\", "")
    if re.search(r"元\s*/", display):
        raise ValueError(f"数字格式标注单价，不能当作金额或电量 {fmt}")
    literals = re.findall(UNIT, display)
    units = [u.strip() for u in literals if unit_key(u) in UNITS]
    if not units:
        return ""
    if any(unit_power(u, units[0]) != 0 for u in units[1:]):
        raise ValueError(f"数字格式单位冲突 {fmt}")
    return units[0]


def load_spec(path):
    spec = json.loads(path.read_text(encoding="utf-8-sig"), parse_float=str)

    def require_text(obj, keys):
        for key in keys:
            if not isinstance(obj, dict) or not isinstance(obj.get(key), str) or not obj[key].strip():
                raise ValueError(f"核对配置中的 {key} 必须是非空文本")

    require_text(spec, ("sheet", "workbook_period", "pdf_period"))
    if not isinstance(spec.get("pdf_next_line", False), bool):
        raise ValueError("pdf_next_line 使用 true 或 false")
    if type(spec.get("header_row")) is not int or spec["header_row"] < 1:
        raise ValueError("请指定从 1 开始的表头行 header_row")
    if not isinstance(spec.get("fields"), list) or not spec["fields"]:
        raise ValueError("请在 fields 数组中配置待核对字段")
    for field in spec["fields"]:
        require_text(field, ("name", "workbook_column", "pdf_label", "pdf_unit", "workbook_unit", "unit"))
    for key, first in (("name", None), ("workbook_column", "workbook_period"), ("pdf_label", "pdf_period")):
        names = [label(f[key]) for f in spec["fields"]]
        if first:
            names.append(label(spec[first]))
        if not all(names) or len(set(names)) != len(names):
            raise ValueError(f"配置中的 {key} 为空或重复")
    for field in spec["fields"]:
        for source in ("pdf_unit", "workbook_unit"):
            unit_power(field[source], field["unit"])
        try:
            tolerance = Decimal(str(field.get("tolerance", 0)))
        except InvalidOperation:
            raise ValueError(f"{field['name']} 的容差必须是非负有限小数") from None
        if not tolerance.is_finite() or tolerance < 0 or abs(tolerance.as_tuple().exponent) > 1000:
            raise ValueError(f"{field['name']} 的容差必须是非负有限小数")
        field["tolerance"] = format(tolerance, "f")
    return spec


def quantity(value, assumed, target, location, heading_unit=""):
    if value is None or str(value).strip() in BLANK:
        return location
    text = normalize("NFKC", str(value)).strip().replace("−", "-")
    if isinstance(value, float):
        text = format(Decimal(text), "f")
    accounting = ACCOUNTING.fullmatch(text)
    if accounting:
        text = "-" + accounting[1] + (accounting[2] or "")
    match = NUMBER.fullmatch(text)
    if not match:
        raise ValueError(f"需要单一数值和单位，收到 {text!r}")
    raw, printed = match.groups()
    if printed and heading_unit and unit_power(printed, heading_unit) != 0:
        raise ValueError(f"单位冲突，数值标注 {printed}，字段标注 {heading_unit}")
    fmt_unit = format_unit(location["number_format"]) if "number_format" in location else ""
    if fmt_unit and heading_unit and unit_power(fmt_unit, heading_unit) != 0:
        raise ValueError(f"单位冲突，数字格式标注 {fmt_unit}，表头标注 {heading_unit}")
    unit = printed or heading_unit or fmt_unit or assumed
    source = "format" if fmt_unit else "spec"
    if heading_unit:
        source = "header" if "unit_cell" in location else "label"
    if printed:
        source = "printed"
    number = Decimal(raw.replace(",", ""))
    scaled = number.scaleb(unit_power(unit, target))
    if accounting:
        raw = f"({accounting[1]})"
    return {**location, "raw": raw, "unit": unit, "unit_source": source,
            "normalized": format(scaled, "f")}


def workbook_rows(path, spec):
    sheet = spec["sheet"]
    names = list(dict.fromkeys([spec["workbook_period"], *(f["workbook_column"] for f in spec["fields"])]))
    units = {}

    def select(header):
        labels = [label(v) if v is not None else "" for v in header]
        split = [heading(v) for v in labels]
        used = set()
        for name in names:
            key = label(name)
            matches = [i for i, text in enumerate(labels) if key == text or key == split[i][0]]
            if len(matches) != 1 or matches[0] in used:
                raise ValueError(f"{sheet} 中缺少或重复列 {name}")
            col = matches[0]
            used.add(col)
            units[name] = split[col][1]
            yield col

    data = excel(path, spec["header_row"], None, sheet, include_formula_cache=True, select_columns=select)
    rows = iter(data["rows"])
    if next(rows, None) is None:
        raise ValueError(f"{sheet} 中没有表头行")
    columns = {name: (i, get_column_letter(col + 1)) for i, (name, col) in enumerate(zip(names, data["column_indices"]))}
    formulas = {item["cell"]: item for item in data["formulas"]}
    errors = data.get("cell_errors", {})
    formats = data.get("number_formats", {})
    result, unresolved = {}, []
    for row in rows:
        def read(name):
            index, letter = columns[name]
            cell = f"{letter}{row['row']}"
            location = {"source": str(path), "sheet": sheet, "cell": cell}
            if cell in errors:
                return None, {**location, "cell_error": errors[cell]}
            if cell in formulas:
                cached = formulas[cell]
                location["formula"] = cached["formula"]
                if cached["cache_status"] == "error":
                    location["cell_error"] = cached["cached_value"]
                    return None, location
                return cached["cached_value"], location
            return row["cells"][index], location

        value, where = read(spec["workbook_period"])
        if (value is None or not str(value).strip()) and not any(x not in ("", None) for x in row["cells"]):
            continue
        if value is None or not str(value).strip():
            reason = "单元格错误" if "cell_error" in where else "公式无缓存" if "formula" in where else "为空"
            unresolved.append({"period": "月份待核", "field": spec["workbook_period"], "unit": "", "tolerance": "",
                               "status": "missing", "missing": ["总表月份" + reason], "workbook_evidence": where})
            continue
        if label(value) in ("总计", "小计", "合计", "全年合计"):
            continue
        try:
            period = month(value)
            if period in result:
                raise ValueError(f"月份 {period} 重复")
            result[period] = {}
            for field in spec["fields"]:
                name = field["workbook_column"]
                value, where = read(name)
                if isinstance(value, (int, float)) and where["cell"] in formats:
                    where["number_format"] = formats[where["cell"]]
                if units[name]:
                    where["unit_cell"] = f"{columns[name][1]}{spec['header_row']}"
                result[period][field["name"]] = quantity(value, field["workbook_unit"], field["unit"], where, units[name])
        except ValueError as exc:
            raise ValueError(f"{sheet}!{where['cell']} · {exc}") from exc
    if not result and not unresolved:
        raise ValueError(f"{sheet} 中没有可核对的月份")
    return result, unresolved


def pdf_pages(path):
    with path.open("rb") as stream:
        for page in PdfReader(stream).pages:
            yield page.extract_text()


def labelled_values(lines, pattern, next_line):
    """Split repeated label/value pairs in the same PDF row, without inferring column order."""
    for i, line in enumerate(lines):
        line = line.strip()
        matches = list(pattern.finditer(line))
        if not matches or matches[0].start():
            continue
        for j, match in enumerate(matches):
            end = matches[j + 1].start() if j + 1 < len(matches) else len(line)
            value = line[match.end():end].strip().removeprefix(":").strip(" \t;|")
            if not value and next_line and len(matches) == 1 and i + 1 < len(lines):
                following = lines[i + 1].strip()
                if not pattern.match(following):
                    value = following
            name = label(match[1])
            yield name, value, (match[2] or heading(name)[1]).strip()


def bills(paths, spec):
    fields = {label(f["pdf_label"]): f for f in spec["fields"]}
    key = label(spec["pdf_period"])
    # Match a whole label only, even when individual Chinese glyphs have gaps.
    patterns = [r"\s*".join(map(re.escape, name)) for name in sorted([key, *fields], key=len, reverse=True)]
    line_re = re.compile(r"(?<![^\s;|])(" + "|".join(patterns) + r")(?:\s*[\[(]\s*(" + UNIT + r")[\])])?(?=[:\s;|]|$)")
    result = {}
    for path in paths:
        period, values, has_text = None, {}, False
        for page, text in enumerate(pdf_pages(path), 1):
            if text.strip():
                has_text = True
            lines = normalize("NFKC", text).splitlines()
            for name, value, heading_unit in labelled_values(lines, line_re, spec.get("pdf_next_line")):
                try:
                    if name == key:
                        parsed = month(value)
                        if period and parsed != period:
                            raise ValueError(f"同一账单的月份不一致 {period}、{parsed}")
                        period = parsed
                        continue
                    field = fields[name]
                    title = field["name"]
                    if title in values:
                        raise ValueError(f"{name} 标签重复，首次在第 {values[title]['page']} 页")
                    where = {"source": str(path), "page": page}
                    values[title] = quantity(value, field["pdf_unit"], field["unit"], where, heading_unit)
                except ValueError as exc:
                    raise ValueError(f"{path} 第 {page} 页 · {exc}") from exc
        if not has_text:
            raise ValueError(f"{path} 没有可提取文字，请先对扫描件做 OCR")
        if not period:
            raise ValueError(f"{path} 未找到月份标签 {key}")
        if period in result:
            raise ValueError(f"{path} 的账单月份 {period} 重复")
        for field in spec["fields"]:
            values.setdefault(field["name"], {"source": str(path), "absent_label": field["pdf_label"]})
        result[period] = values
    return result


def expected_periods(start, end):
    def serial(value):
        year, number = map(int, month(value).split("-"))
        return year * 12 + number - 1

    first, last = serial(start), serial(end)
    if first > last:
        raise ValueError("预期起始月份晚于截止月份")
    return {f"{i // 12:04d}-{i % 12 + 1:02d}" for i in range(first, last + 1)}


def reconcile(workbook, pdfs, spec, *, expect_months=None):
    required = expected_periods(*expect_months) if expect_months else set()
    with localcontext() as ctx:
        ctx.prec = 64
        table, findings = workbook_rows(workbook, spec)
        invoices = bills(pdfs, spec)
        for period in sorted(table.keys() | invoices.keys() | required):
            for field in spec["fields"]:
                name, tol = field["name"], field["tolerance"]
                item = {"period": period, "field": name, "unit": field["unit"], "tolerance": tol}
                missing = []
                for key, source, kind in (("workbook", table, "总表"), ("pdf", invoices, "账单")):
                    value = source.get(period, {}).get(name)
                    if value and "normalized" in value:
                        item[key] = value
                    elif value:
                        item[key + "_evidence"] = value
                        reason = next((text for tag, text in (("cell_error", "单元格错误"), ("formula", "公式无缓存"),
                                                            ("absent_label", "缺少字段")) if tag in value), "空值")
                        missing.append(kind + reason)
                    else:
                        missing.append(kind + ("缺少月份" if period not in source else "缺少字段"))
                if missing:
                    item.update(status="missing", missing=missing)
                else:
                    delta = Decimal(item["pdf"]["normalized"]) - Decimal(item["workbook"]["normalized"])
                    item.update(status="match" if abs(delta) <= Decimal(tol) else "different",
                                delta_pdf_minus_workbook=format(delta, "f"))
                findings.append(item)
    counts = Counter(item["status"] for item in findings)
    return {"summary": {key: counts[key] for key in ("match", "different", "missing")}, "findings": findings}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="逐月核对 Excel 和 PDF，保留页码、格位与超差明细。")
    parser.add_argument("workbook", type=Path)
    parser.add_argument("bills", nargs="+", type=Path, help="单月 PDF 文件或含多份 PDF 的目录")
    parser.add_argument("--spec", default=DEFAULT_SPEC, type=Path)
    parser.add_argument("--expect-months", metavar=("起始月", "截止月"), nargs=2,
                        help="额外核验连续账期，包含首尾两月，例如 2025-01 2025-12")
    parser.add_argument("--output", required=True, type=Path, help="新文件前缀，始终写出证据 JSON")
    parser.add_argument("--formats", choices=RENDERERS, nargs="*", default=["xlsx"])
    args = parser.parse_args()
    try:
        pdfs = []
        for path in args.bills:
            if path.is_dir():
                children = sorted(p for p in path.iterdir() if p.suffix.lower() == ".pdf" and p.is_file())
                if not children:
                    raise ValueError(f"{path} 中没有 PDF 文件")
                pdfs.extend(children)
            else:
                pdfs.append(path)
        data = reconcile(args.workbook, pdfs, load_spec(args.spec), expect_months=args.expect_months)
        outputs = write_reports(settlement_report(data), args.output, args.formats, reconciliation=data)
        issues = [item for item in data["findings"] if item["status"] != "match"]
        print(json.dumps({"summary": data["summary"], "issues": issues[:5], "remaining": max(0, len(issues) - 5),
                          "outputs": list(map(str, outputs))}, ensure_ascii=False))
    except (OSError, KeyError, ValueError, InvalidOperation, BadZipFile, PyPdfError) as exc:
        parser.exit(1, f"核对失败：{exc}\n")


if __name__ == "__main__":
    main()
