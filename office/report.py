"""Render one set of findings as Word, Excel, and PowerPoint files."""

import argparse
from decimal import Decimal
import json
from math import ceil
import os
from pathlib import Path
import sys
import tempfile

if __package__:
    from .brief import FONT, INK, HIGHLIGHTS, slides, width
else:
    from brief import FONT, INK, HIGHLIGHTS, slides, width

PAPER = "F1F6F4"


def load_report(path, from_reconcile=False):
    report = json.loads(path.read_text(encoding="utf-8-sig"), parse_float=str)
    if from_reconcile:
        report = settlement_report(report)
    else:
        report.pop("_findings", None)
    if not isinstance(report.get("title"), str) or not report["title"].strip():
        raise ValueError("缺少报告标题 title")
    for field in ("summary", "notes", "sources"):
        values = report.setdefault(field, [])
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            raise ValueError(f"{field} 必须是文本数组")
    for table in report.setdefault("tables", []):
        columns = table["columns"]
        if not isinstance(columns, list) or not columns or any(not isinstance(col, str) for col in columns):
            raise ValueError(f"{table['title']} 的列标题必须是文本")
        rows = table["rows"]
        if any(not isinstance(row, list) or len(row) != len(columns) for row in rows):
            raise ValueError(f"{table['title']} 的数据行与列标题宽度不一致")
        table["rows"] = [["" if value is None else str(value) for value in row] for row in rows]
    return report


def evidence(value, location, refs=None):
    source = value or location
    if not source:
        return ""
    address = source["source"]
    if refs is not None:
        address = refs[address]
    if source.get("sheet"):
        address += f" · {source['sheet']}!{source['cell']}"
    elif source.get("page"):
        address += f" · 第 {source['page']} 页"
    text = [address]
    if value:
        text = [str(value["normalized"]), address, f"原值 {value['raw']} {value['unit']}"]
        if value.get("unit_source") == "spec":
            text[-1] += "（单位按配置）"
        elif value.get("unit_source") == "header":
            text[-1] += f"（单位见表头 {value['unit_cell']}）"
        elif value.get("unit_source") == "label":
            text[-1] += "（单位见标签）"
        elif value.get("unit_source") == "format":
            text[-1] += "（单位见格式）"
    if source.get("absent_label"):
        text.append(f"未找到标签 {source['absent_label']}")
    if source.get("formula"):
        label = "公式（使用文件内缓存）" if value else "公式（无可用缓存）"
        text.append(f"{label} {source['formula']}")
    if source.get("cell_error"):
        text.append(f"单元格错误值 {source['cell_error']}")
    return "\n".join(text)


def settlement_report(data):
    labels = {"match": "一致", "different": "超差", "missing": "缺项"}
    rows, notes, sources = [], [], {}
    for finding in data["findings"]:
        period, field = finding["period"], finding["field"]
        status, unit = finding["status"], finding["unit"]
        workbook, pdf = finding.get("workbook"), finding.get("pdf")
        workbook_location, pdf_location = finding.get("workbook_evidence"), finding.get("pdf_evidence")
        delta = finding.get("delta_pdf_minus_workbook", "")
        tolerance = finding["tolerance"]
        missing = "、".join(finding.get("missing", []))
        note = f"差额 {delta} {unit}，容差 {tolerance} {unit}" if status == "different" else missing
        if status != "match":
            notes.append(f"{period} · {field} · {labels[status]} · {note}")
        rows.append([period, f"{field}（{unit}）" if unit else field, labels[status], evidence(workbook, workbook_location),
                     evidence(pdf, pdf_location), delta, tolerance, missing])
        for value in (workbook or workbook_location, pdf or pdf_location):
            if value:
                sources[value["source"]] = None
    counts = data["summary"]
    return {
        "_findings": data["findings"],
        "title": "月度结算核对报告",
        "summary": [f"{label} {counts.get(status, 0)} 项" for status, label in labels.items()],
        "notes": notes,
        "tables": [{"title": "对账明细", "columns": ["月份", "字段", "结果", "总表换算值、位置与原值", "账单换算值、位置与原值", "差额（账单减总表）", "容差", "缺项"], "rows": rows}],
        "sources": list(sources),
    }


def word(report, target):
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

    doc = Document()
    doc.core_properties.title = report["title"]
    section = doc.sections[0]
    wide = any(len(table["columns"]) > 6 for table in report["tables"])
    if wide:
        section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = (Mm(297), Mm(210)) if wide else (Mm(210), Mm(297))
    section.left_margin = section.right_margin = Mm(15)
    section.top_margin = section.bottom_margin = Mm(16)
    section.footer_distance = Mm(7)
    for name, size in (("Normal", 10), ("Heading 1", 14)):
        style = doc.styles[name]
        style.font.name = FONT
        style.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string(INK)
        style.paragraph_format.space_after = Pt(4)
        style.paragraph_format.line_spacing = 1.12
    footer = section.footer.paragraphs[0]
    footer.add_run(report["title"] + "     /     ").font.size = Pt(8)
    page = OxmlElement("w:fldSimple")
    page.set(qn("w:instr"), "PAGE")
    footer._p.append(page)
    title = doc.add_paragraph().add_run(report["title"])
    title.font.size = Pt(23)
    title.bold = True
    monthly = "_findings" in report
    sources = {path: f"[S{i:02}]" for i, path in enumerate(report["sources"], 1)}
    for heading, items in (("摘要", report["summary"]), ("复核事项", report["notes"])):
        if items:
            doc.add_heading(heading, level=1)
            if monthly and heading == "摘要":
                doc.add_paragraph("       /       ".join(items)).runs[0].bold = True
            else:
                for item in items:
                    doc.add_paragraph(item, style="List Bullet")
    for data in report["tables"]:
        doc.add_heading(data["title"], level=1)
        table = doc.add_table(rows=0, cols=len(data["columns"]))
        if monthly:
            table.autofit = False
            for col, mm in zip(table.columns, (21, 40, 14, 61, 58, 27, 18, 28)):
                col.width = Mm(mm)
        for index, row in enumerate((data["columns"], *data["rows"])):
            tr = table.add_row()
            props = tr._tr.get_or_add_trPr()
            props.append(OxmlElement("w:cantSplit"))
            if not index:
                props.append(OxmlElement("w:tblHeader"))
            if monthly and index:
                item = report["_findings"][index - 1]
                compact = [evidence(item.get(k), item.get(k + "_evidence"), sources) for k in ("workbook", "pdf")]
                row = row[:3] + compact + row[5:]
            for j, (cell, value) in enumerate(zip(tr.cells, row)):
                if monthly and not index and j == 5:
                    value = "差额\n账单减总表"
                color, fill = ("FFFFFF", INK) if not index else (INK, PAPER if index % 2 else "FFFFFF")
                if monthly and index and value and j in (2, 5, 7):
                    color, fill = HIGHLIGHTS.get(row[2], (color, fill))
                shading = OxmlElement("w:shd")
                shading.set(qn("w:fill"), fill)
                cell._tc.get_or_add_tcPr().append(shading)
                p = cell.paragraphs[0]
                p.paragraph_format.space_before = p.paragraph_format.space_after = Pt(3)
                run = p.add_run(value)
                run.font.color.rgb = RGBColor.from_string(color)
                run.font.size = Pt(9)
                run.bold = not index or (monthly and j == 2)
    if sources:
        doc.add_heading("来源", level=1)
        for path, ref in sources.items():
            doc.add_paragraph(f"{ref}    {path}" if monthly else path)
    doc.save(target)


def sheet_table(sheet, columns, rows, *, monthly=False):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.page import PageMargins

    header = Font(name=FONT, size=10, bold=True, color="FFFFFF")
    body = Font(name=FONT, size=10, color=INK)
    fill = PatternFill("solid", fgColor=INK)
    band = PatternFill("solid", fgColor=PAPER)
    emphasis = {label: (Font(name=FONT, size=10, bold=True, color=ink), PatternFill("solid", fgColor=tint))
                for label, (ink, tint) in HIGHLIGHTS.items()}
    alignment = Alignment(vertical="center", wrap_text=True)
    widths = [14, 26, 10, 41, 41, 21, 13, 23] if monthly else [
        min(82, max(14, 4 + max(width(line) for value in values for line in value.split("\n"))))
        for values in zip(columns, *rows)]
    for i, size in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(i)].width = size
    for row_number, row in enumerate((columns, *rows), 1):
        lines = 1
        for col_number, value in enumerate(row, 1):
            if len(value) > 32_767:
                raise ValueError(f"{sheet.title} 第 {row_number} 行第 {col_number} 列超过 Excel 单元格长度")
            cell = sheet.cell(row_number, col_number, value)
            cell.data_type = "s"
            cell.alignment = alignment
            available = widths[col_number - 1] - 3
            lines = max(lines, sum(max(1, ceil(width(line) / available)) for line in value.split("\n")))
            if row_number == 1:
                cell.font, cell.fill = header, fill
                continue
            cell.font = body
            if row_number % 2 == 0:
                cell.fill = band
            if monthly and value and row[2] in emphasis and col_number in (3, 6, 8):
                cell.font, cell.fill = emphasis[row[2]]
            # Only these two fields come from checked decimal arithmetic. Leave
            # high-precision values and all user-provided free text as strings.
            if monthly and col_number in (6, 7) and value:
                number = Decimal(value)
                if number.is_finite() and len(number.as_tuple().digits) <= 15 and -307 <= number.adjusted() <= 307:
                    cell.value = number
                    digits = -number.as_tuple().exponent
                    if digits <= 12:
                        cell.number_format = "#,##0" + ("." + "0" * digits if digits else "")
        sheet.row_dimensions[row_number].height = min(409, 6 + lines * 16)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.sheet_view.showGridLines = False
    sheet.page_setup.orientation = "landscape" if len(columns) > 5 else "portrait"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    sheet.page_margins = PageMargins(left=.3, right=.3, top=.5, bottom=.5, header=.2, footer=.2)
    sheet.print_title_rows = "1:1"
    sheet.oddFooter.right.text = "&A     /     &P"


def excel(report, target):
    from openpyxl import Workbook

    book = Workbook()
    book.properties.title = report["title"]
    overview = book.active
    overview.title = "概览"
    items = [["标题", report["title"]]]
    for name, values in (("摘要", report["summary"]), ("复核事项", report["notes"]), ("来源", report["sources"])):
        items.extend([name, value] for value in values)
    for number, table in enumerate(report["tables"], 1):
        name = f"明细 {number}"
        items.append([name, table["title"]])
        sheet_table(book.create_sheet(name), table["columns"], table["rows"], monthly="_findings" in report)
    sheet_table(overview, ["类别", "内容"], items)
    book.save(target)




RENDERERS = {"docx": word, "xlsx": excel, "pptx": slides}


def write_reports(report, output, formats, *, reconciliation=None):
    extensions = dict.fromkeys(formats)
    if reconciliation is not None:
        extensions["json"] = None
    targets = [output.with_name(f"{output.name}.{ext}") for ext in extensions]
    if any(target.exists() for target in targets):
        raise FileExistsError("至少一份目标文件已存在，请换输出文件名")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        staged = [Path(temp) / target.name for target in targets]
        for path in staged:
            if path.suffix == ".json":
                path.write_text(json.dumps(reconciliation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            else:
                RENDERERS[path.suffix[1:]](report, path)
        ownership = [path.stat() for path in staged]
        try:
            for path, target in zip(staged, targets):
                # A staged file is on the same volume. Windows rename and a
                # POSIX hard link each publish it atomically without replacing.
                if os.name == "nt":
                    path.rename(target)
                else:
                    os.link(path, target)
        except (OSError, KeyboardInterrupt):
            for target, staged_stat in zip(targets, ownership):
                try:
                    if os.path.samestat(target.lstat(), staged_stat):
                        target.unlink()
                except FileNotFoundError:
                    pass
            raise
    return targets


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="用同一份结构化结果生成 Word、Excel 和 PowerPoint。")
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", required=True, type=Path, help="输出名称，不带扩展名")
    parser.add_argument("--formats", nargs="+", choices=RENDERERS, default=list(RENDERERS))
    parser.add_argument("--reconcile", action="store_true", help="读入包含对账状态、差额和来源位置的明细 JSON")
    args = parser.parse_args()
    try:
        for target in write_reports(load_report(args.input, args.reconcile), args.output, args.formats):
            print(target)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"生成失败：{exc}\n")


if __name__ == "__main__":
    main()
