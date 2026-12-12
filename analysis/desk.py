"""Run a local trading workpaper. A bare directory holds UTF-8 CSV files by sheet name."""

import argparse
import csv
import json
import sys
from decimal import Decimal, DecimalException, localcontext
from pathlib import Path
from zipfile import BadZipFile

from trading import (
    billing,
    credit,
    examples,
    green,
    meter,
    position,
    preflight,
    province_examples,
    response,
    tianjin,
)
from trading.book import Book, plain

TASKS = {
    "check": ("查缺省曲线、申报、分段报价或储能计划，无需预测价格", preflight.check),
    "plan": ("申报前复核", position.evaluate),
    "close": ("交割日复盘", lambda book: position.evaluate(book, close=True)),
    "tj-retail": ("天津 2027 售电公司月度电能量损益", tianjin.evaluate),
    "sd-mechanism": ("山东新能源月度机制差价电费", green.shandong),
    "green": ("绿电环境价值三取小或天津套餐四取小", green.green),
    "response": ("虚拟电厂分户计量、响应方向和机构认定差额", response.evaluate),
    "meter": ("按关口与方向核对抄表、分时和结算电量", meter.evaluate),
    "monthly": ("核对日清累计、按月科目与月结", billing.monthly),
    "credit": ("售电公司履约凭证覆盖期、结构和补缴提醒", credit.evaluate),
    "revisions": ("追退补、已入账调整及问询草稿", billing.revisions),
}
SAMPLES = {"shift": examples.shift, "exports": examples.exports, "battery": examples.battery, "tj-retail": province_examples.tianjin,
           "sd-mechanism": province_examples.shandong, "green": province_examples.green,
           "monthly": examples.monthly, "revisions": examples.revisions, "credit": examples.credit,
           "response": examples.response, "meter": examples.meter}


def excel(path, tables):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from openpyxl import Workbook
    from openpyxl.styles import PatternFill

    from office.report import sheet_table

    result = Workbook()
    result.remove(result.active)
    result.properties.title = path.stem
    for name, table in tables.items():
        sheet = result.create_sheet(name)
        text = [tuple(plain(v) for v in record) for record in table[1:]]
        sheet_table(sheet, table[0], text)
        for row, record in enumerate(table[1:], 2):
            for col, value in enumerate(record, 1):
                cell = sheet.cell(row, col)
                if isinstance(value, (Decimal, int)) and len(Decimal(value).as_tuple().digits) <= 15:
                    cell.value = value
                    digits = max(0, -Decimal(value).as_tuple().exponent)
                    cell.number_format = '#,##0' + ('.' + '0' * digits if digits else '')
                if name == "待复核" and col == 1:
                    cell.fill = PatternFill("solid", fgColor="FFE0C5")
        if name == "待复核":
            sheet.sheet_properties.tabColor = "E47135"
        if len(table[0]) > 6:
            sheet.freeze_panes = "C2"
    with path.open("xb") as stream:
        result.save(stream)


def save(path, tables):
    if path.exists():
        raise FileExistsError(f"{path} 已存在，请换一个输出名。")
    if path.suffix.lower() == ".xlsx":
        excel(path, tables)
    elif path.suffix.lower() == ".json":
        with path.open("x", encoding="utf-8") as stream:
            json.dump(tables, stream, default=plain, ensure_ascii=False, indent=2)
    elif not path.suffix:
        path.mkdir()
        for title, table in tables.items():
            with (path / f"{title}.csv").open("x", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                for row in table:
                    writer.writerow("'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else plain(v)
                                    for v in row)
    else:
        raise ValueError("输出用新 .xlsx、.json 文件或不带后缀的 CSV 目录。")


def main(argv=None):
    parser = argparse.ArgumentParser(description="白露交易工作底稿，所有计算在本地运行，不提交申报。")
    commands = parser.add_subparsers(dest="command", required=True)
    sample = commands.add_parser("example", help="生成本地模拟输入表。示例金额不代表实际市场。")
    sample.add_argument("case", choices=SAMPLES)
    sample.add_argument("output", type=Path)
    for name, (title, _) in TASKS.items():
        task = commands.add_parser(name, help=title)
        task.add_argument("input", type=Path, help="工作簿 .xlsx 或含同名 CSV 的文件夹")
        task.add_argument("--out", type=Path, help="明细另存为新 .xlsx、.json 或无后缀 CSV 目录")
    args = parser.parse_args(argv)
    try:
        if args.command == "example":
            if args.output.suffix and args.output.suffix.lower() != ".xlsx":
                raise ValueError("样例输入仅支持 .xlsx 或不带后缀的新目录。")
            save(args.output, SAMPLES[args.case]())
            print(f"已生成模拟数据 {args.output}")
            return
        with Book(args.input) as book, localcontext() as ctx:
            ctx.prec = 48
            report = TASKS[args.command][1](book)
            result = report.result(book.hashes)
            if args.out:
                save(args.out, report.export(book.hashes))
                result["底稿"] = str(args.out)
            print(json.dumps(result, ensure_ascii=False, default=plain))
    except (OSError, csv.Error, DecimalException, ValueError, BadZipFile) as error:
        parser.exit(1, f"未生成有效结果。{error}\n")


if __name__ == "__main__":
    main()
