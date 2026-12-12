"""Reconcile monthly, labelled settlement PDFs against a workbook in one pass."""

import argparse
from collections import Counter
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, localcontext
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
        "电量": {-3: "wh 瓦时", 0: "kwh 千瓦时 度", 3: "mwh 兆瓦时", 4: "万千瓦时", 6: "gwh 吉瓦时", 8: "亿千瓦时"},
    }.items()
    for power, aliases in offsets.items()
    for unit in aliases.split()
}
NUMBER = re.compile(r"([+-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+))\s*([a-zA-Z\u4e00-\u9fff]*)")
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


def unit_power(source, target):
    a = UNITS.get(source.lower())
    b = UNITS.get(target.lower())
    if not a or not b or a[0] != b[0]:
        raise ValueError(f"不支持单位换算 {source} → {target}")
    return a[1] - b[1]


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


def quantity(value, assumed, target, location):
    if value is None or str(value).strip() in BLANK:
        return location
    text = normalize("NFKC", str(value)).strip().replace("−", "-")
    if isinstance(value, float):
        text = format(Decimal(text), "f")
    accounting = re.fullmatch(r"\(\s*([\d,.]+)\s*\)\s*([a-zA-Z\u4e00-\u9fff]*)", text)
    if accounting:
        text = "-" + accounting[1] + accounting[2]
    match = NUMBER.fullmatch(text)
    if not match:
        raise ValueError(f"需要单一数值和单位，收到 {text!r}")
    raw, printed = match.groups()
    unit = printed or assumed
    number = Decimal(raw.replace(",", ""))
    scaled = number.scaleb(unit_power(unit, target))
    if accounting:
        raw = f"({accounting[1]})"
    return {**location, "raw": raw, "unit": unit, "unit_source": "printed" if printed else "spec",
            "normalized": format(scaled, "f")}


def workbook_rows(path, spec):
    sheet = spec["sheet"]
    names = list(dict.fromkeys([spec["workbook_period"], *(f["workbook_column"] for f in spec["fields"])]))

    def select(header):
        labels = [label(v) if v is not None else "" for v in header]
        for name in names:
            key = label(name)
            if labels.count(key) != 1:
                raise ValueError(f"{sheet} 中缺少或重复列 {name}")
            yield labels.index(key)

    data = excel(path, spec["header_row"], None, sheet, include_formula_cache=True, select_columns=select)
    rows = iter(data["rows"])
    if next(rows, None) is None:
        raise ValueError(f"{sheet} 中没有表头行")
    columns = {name: (i, get_column_letter(col + 1)) for i, (name, col) in enumerate(zip(names, data["column_indices"]))}
    formulas = {item["cell"]: item for item in data["formulas"]}
    errors = data.get("cell_errors", {})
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
                value, where = read(field["workbook_column"])
                result[period][field["name"]] = quantity(value, field["workbook_unit"], field["unit"], where)
        except ValueError as exc:
            raise ValueError(f"{sheet}!{where['cell']} · {exc}") from exc
    if not result and not unresolved:
        raise ValueError(f"{sheet} 中没有可核对的月份")
    return result, unresolved


def pdf_pages(path):
    with path.open("rb") as stream:
        for page in PdfReader(stream).pages:
            yield page.extract_text()


def bills(paths, spec):
    fields = {label(f["pdf_label"]): f for f in spec["fields"]}
    key = label(spec["pdf_period"])
    # Match a whole label only, even when individual Chinese glyphs have gaps.
    patterns = [r"\s*".join(map(re.escape, name)) for name in [key, *fields]]
    line_re = re.compile(r"^\s*(" + "|".join(patterns) + r")(?:\s*:\s*|\s+|$)(.*)$")
    result = {}
    for path in paths:
        period, values, has_text = None, {}, False
        for page, text in enumerate(pdf_pages(path), 1):
            if text.strip():
                has_text = True
            lines = normalize("NFKC", text).splitlines()
            for i, line in enumerate(lines):
                match = line_re.match(line)
                if not match:
                    continue
                name, value = label(match[1]), match[2].strip()
                if (not value and spec.get("pdf_next_line") and i + 1 < len(lines)
                        and not line_re.match(lines[i + 1])):
                    value = lines[i + 1].strip()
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
                    values[title] = quantity(value, field["pdf_unit"], field["unit"], where)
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


def reconcile(workbook, pdfs, spec):
    with localcontext() as ctx:
        ctx.prec = 64
        table, findings = workbook_rows(workbook, spec)
        invoices = bills(pdfs, spec)
        for period in sorted(table.keys() | invoices.keys()):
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
        data = reconcile(args.workbook, pdfs, load_spec(args.spec))
        outputs = write_reports(settlement_report(data), args.output, args.formats, reconciliation=data)
        issues = [item for item in data["findings"] if item["status"] != "match"]
        print(json.dumps({"summary": data["summary"], "issues": issues[:5], "remaining": max(0, len(issues) - 5),
                          "outputs": list(map(str, outputs))}, ensure_ascii=False))
    except (OSError, KeyError, ValueError, InvalidOperation, BadZipFile, PyPdfError) as exc:
        parser.exit(1, f"核对失败：{exc}\n")


if __name__ == "__main__":
    main()
