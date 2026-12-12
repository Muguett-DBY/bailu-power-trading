"""Create the fictional 12-month workbook and 36-page PDF case used in the short film."""

import argparse
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas


def bill(folder, month, energy, amount):
    canvas = Canvas(str(folder / f"结算单_{month:02d}.pdf"), pagesize=(612, 792), invariant=True)
    canvas.setTitle(f"模拟账单 · 2025 年 {month} 月")
    lines = ("购电侧月度结算单", f"结算电量：{energy:,} kWh", f"应付金额：{amount:,.2f} 元")
    for page, line in enumerate(lines, 1):
        canvas.setFillColorRGB(.03, .25, .25)
        canvas.rect(0, 682, 612, 110, stroke=0, fill=1)
        canvas.setFillColorRGB(1, .97, .89)
        canvas.setFont("STSong-Light", 17)
        canvas.drawString(50, 728, "白露   /   电力交易月度结算单")
        canvas.drawRightString(562, 728, "模拟数据")
        canvas.setFillColorRGB(.03, .25, .25)
        canvas.drawString(50, 621, f"结算月份：2025 年 {month} 月")
        canvas.setFont("STSong-Light", 28)
        canvas.drawString(50, 505, line)
        canvas.setFont("STSong-Light", 14)
        canvas.drawString(50, 62, "仅供流程演示。所有数字均为虚构。")
        canvas.drawRightString(562, 62, f"第 {page} 页")
        canvas.showPage()
    canvas.save()


def main():
    parser = argparse.ArgumentParser(description="在新目录生成 2025 年模拟结算单和汇总表。")
    parser.add_argument("target", type=Path)
    dest = parser.parse_args().target
    if dest.exists():
        parser.error("请指定尚不存在的目录，以免覆盖原件")
    docs = dest / "结算单"
    docs.mkdir(parents=True)
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    book = Workbook()
    sheet = book.active
    sheet.title = "月度汇总"
    sheet.append(["月份", "购电量", "结算金额"])
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0B4745")
        sheet.column_dimensions[cell.column_letter].width = 23
    for month in range(1, 13):
        kwh = 2046000 if month == 9 else 1808000 + month * 18533
        amount = 746320 if month == 9 else 658820 + month * 1428
        sheet.append([date(2025, month, 1), kwh / 1000, amount - (1280 if month == 9 else 0)])
        for cell, fmt in zip(sheet[month + 1], ("yyyy-mm", '#,##0.000" MWh"', '#,##0.00" 元"')):
            cell.number_format = fmt
        bill(docs, month, kwh, amount)
    sheet.freeze_panes = "A2"
    book.save(dest / "总表.xlsx")
    print(dest)


if __name__ == "__main__":
    main()
