"""Write a compact, filterable xlsx with true amounts and literal source labels."""
import sys
from decimal import Decimal
from math import ceil
from pathlib import Path

from .book import plain


def excel(path, tables):
    from xlsxwriter import Workbook

    root = str(Path(__file__).resolve().parents[2])
    if root not in sys.path:
        sys.path.insert(0, root)
    from office.report import FONT, INK, PAPER, width

    def cell_width(value):
        s = plain(value)
        if len(s) > 32767:
            raise ValueError(f"{name} 中有文本超过 Excel 的单元格长度，请改用 JSON。")
        return min(82, 4 + (len(s) if s.isascii() else width(s)))

    def style(row, col, digits):
        key = ("head" if row == 0 else "issue" if name == "待复核" and col == 0 else
               "label" if name == "交班摘要" and col == 0 else "band" if row % 2 else "plain")
        if (key, digits) not in formats:
            head = key == "head"
            cfg = {"font_name": FONT, "font_size": 10, "valign": "vcenter", "text_wrap": digits is None,
                   "bold": head or key in ("issue", "label"), "bg_color": colors[key],
                   "font_color": "FFFFFF" if head else "8B3F1E" if key == "issue" else INK}
            if digits is not None:
                cfg["num_format"] = "#,##0" + ("." + "0" * digits if digits else "")
            formats[key, digits] = wb.add_format(cfg)
        return formats[key, digits]

    formats = {}
    colors = {"head": INK, "label": "DFEEE8", "issue": "FFE0C5", "band": PAPER, "plain": "FFFFFF"}
    widths = {}
    for name, table in tables.items():
        if len(table) > 1048576:
            raise ValueError(f"{name} 超出 Excel 行数，请按月份拆分。")
        sizes = [14] * len(table[0])
        if name == "差异分布":
            widths[name] = [19] + [5] * 24
            continue
        for row in table:
            for i, value in enumerate(row):
                sizes[i] = max(sizes[i], cell_width(value))
        widths[name] = sizes
    with path.open("xb") as fp, Workbook(fp, {"constant_memory": True, "tmpdir": str(path.parent)}) as wb:
        wb.set_properties({"title": path.stem, "author": "白露电力交易系统"})
        for name, table in tables.items():
            sh = wb.add_worksheet(name)
            sizes = widths[name]
            sh.hide_gridlines(2)
            grid = name == "差异分布"
            if grid:
                sh.freeze_panes(1, 1)
                sh.fit_to_pages(1, 1)
                fills = {mark: wb.add_format({"font_name": FONT, "font_size": 10, "bold": True,
                                              "align": "center", "valign": "vcenter",
                                              "font_color": "FFFFFF", "bg_color": color})
                         for mark, color in (("多", "087067"), ("少", "AF4019"), ("双", "58439B"))}
            else:
                sh.freeze_panes(1, 2 if len(sizes) > 6 else 0)
                sh.autofilter(0, 0, len(table)-1, len(sizes)-1)
                sh.fit_to_pages(1, 0)
            if name == "待复核":
                sh.set_tab_color("E47135")
            if len(sizes) > 5:
                sh.set_landscape()
            sh.set_paper(9)
            sh.repeat_rows(0)
            sh.set_margins(.3, .3, .5, .5)
            sh.set_footer("&R&A     /     &P")
            for i, size in enumerate(sizes):
                sh.set_column(i, i, size)
            for n, row in enumerate(table):
                lines = 1
                for i, value in enumerate(row):
                    if isinstance(value, (Decimal, int)):
                        parts = Decimal(value).as_tuple()
                        if len(parts.digits) <= 15 and -15 <= parts.exponent <= 0:
                            sh.write_number(n, i, value, style(n, i, -parts.exponent))
                            continue
                    label = plain(value)
                    if grid and n and i and label:
                        sh.write_string(n, i, label, fills[label])
                        continue
                    if label:
                        sh.write_string(n, i, label, style(n, i, None))
                        if not grid and (2 * len(label) > sizes[i] - 3 or "\n" in label):
                            lines = max(lines, sum(max(1, ceil(width(segment)/(sizes[i]-3))) for segment in label.split("\n")))
                    else:
                        sh.write_blank(n, i, None, style(n, i, None))
                sh.set_row(n, min(409, 6 + 16 * lines))
            if name == "应付拆解" and 1 < len(table) <= 15:
                bill_chart(wb, sh, table[1:], FONT, INK)
            if name == "交班摘要" and "持仓" in tables and "电能量" in tables:
                curves(wb, tables["持仓"], FONT, INK)


def bill_chart(wb, sheet, changes, font, ink):
    """Keep the signed change and its explanation together on one printable sheet."""
    size = len(changes)
    chart = wb.add_chart({"type": "bar"})
    fmt = {"name": font, "size": 10, "color": ink}
    chart.set_title({"name": "应付电费变动    /    本期减基期（元）", "name_font": {**fmt, "size": 14}})
    chart.add_series({"categories": ["应付拆解", 1, 0, size, 0], "categories_data": [r[0] for r in changes],
                      "values": ["应付拆解", 1, 1, size, 1], "values_data": [float(r[1]) for r in changes],
                      "points": [{"fill": {"color": "167866" if r[1] < 0 else "D16B2F"}} for r in changes],
                      "data_labels": {"value": True, "num_format": "+#,##0.00;-#,##0.00;0", "font": fmt},
                      "gap": 55, "border": {"none": True}})
    chart.set_y_axis({"reverse": True, "num_font": fmt, "label_position": "low", "major_tick_mark": "none"})
    chart.set_x_axis({"num_font": fmt, "label_position": "low", "major_gridlines": {"visible": True,
                      "line": {"color": "DBE8E4"}}})
    chart.set_chartarea({"border": {"none": True}})
    chart.set_legend({"none": True})
    chart.set_size({"width": 708, "height": 108 + 35*size})
    sheet.set_tab_color("12836D")
    sheet.fit_to_pages(1, 1)
    sheet.insert_chart(size+2, 0, chart)


def curves(wb, positions, font, ink):
    """Two editable charts point to the same interval records that feed the summary."""
    sheet = wb.add_worksheet("分时图")
    sheet.set_paper(9)
    sheet.set_portrait()
    sheet.set_margins(.35, .35, .45, .45)
    sheet.fit_to_pages(1, 1)
    sheet.hide_gridlines(2)
    sheet.set_column("A:J", 10.5)
    sheet.set_default_row(17)
    sheet.print_area("A1:J36")
    sheet.set_tab_color("12836D")
    title = wb.add_format({"font_name": font, "font_size": 16, "font_color": ink, "bold": True, "valign": "vcenter"})
    note = wb.add_format({"font_name": font, "font_size": 10, "font_color": "3F5553", "valign": "vcenter"})
    sheet.set_row(0, 32)
    sheet.merge_range("A1:J1", "分时持仓    /    " + positions[0][2].split("(")[0] + "与固定价合约", title)
    sheet.merge_range("A2:J2", "横轴为时段的结束时刻。每点显示本时段电量，单位为兆瓦时。", note)
    sheet.merge_range("A18:J18", "固定价缺口    /    正值少签，负值多签", title)
    sheet.set_row(17, 32)
    sheet.merge_range("A19:J19", "缺口按交割电量减固定价净持仓。联动部分另见持仓明细，不能用缺口直接推算损益。", note)
    sheet.merge_range("A35:J35", "数据来源    持仓表。财务口径和未计费用见交班摘要。", note)
    labels = [row[1] for row in positions[1:]]
    size = len(labels)
    for kind, cell, specs in (("line", "A4", ((2, "08735F"), (6, "CC692E"))),
                               ("column", "A21", ((8, "D87732"),))):
        chart = wb.add_chart({"type": kind})
        for col, color in specs:
            options = {"name": positions[0][col].split("(")[0],
                       "categories": ["持仓", 1, 1, size, 1], "categories_data": labels,
                       "values": ["持仓", 1, col, size, col], "values_data": [float(r[col]) for r in positions[1:]]}
            if kind == "line":
                options["line"] = {"color": color, "width": 2.25}
                if col == 6:
                    options["line"]["dash_type"] = "dash"
            else:
                options.update({"fill": {"color": color}, "border": {"none": True}, "gap": 12,
                                "points": [{"fill": {"color": "167866"}} if r[col] < 0 else None for r in positions[1:]]})
            chart.add_series(options)
        small = {"name": font, "color": "445C59", "size": 9}
        chart.set_x_axis({"interval_unit": max(1, size//8), "label_position": "low", "num_font": small,
                          "major_tick_mark": "none", "line": {"color": "B5C5BE"}})
        chart.set_y_axis({"num_font": small,
                          "major_gridlines": {"visible": True, "line": {"color": "DBE8E4"}}})
        chart.set_legend({"position": "bottom", "font": small} if kind == "line" else {"none": True})
        chart.set_chartarea({"border": {"none": True}})
        chart.set_size({"width": 739, "height": 281})
        sheet.insert_chart(cell, chart)
