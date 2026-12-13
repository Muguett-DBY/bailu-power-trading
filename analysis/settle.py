"""User-side energy-only settlements, 发改能源规〔2023〕1217号 第九十二条.

Each record is a single delivery interval. All quantities from a contract
portfolio must first be reduced to equivalent, volume-weighted input prices.
"""

import argparse
import csv
from decimal import Decimal, DecimalException, Inexact, localcontext
import json
from pathlib import Path
import sys
from unicodedata import normalize

RULE = "https://zfxxgk.ndrc.gov.cn/web/iteminfo.jsp?id=20272"
SCOPE = "按发改能源规〔2023〕1217号第九十二条复算，试行版原定有效期至 2026-10-15，须核对当地账期适用规则。"
HEADER = ("时段", "合约电量(MWh)", "合约价(元/MWh)", "参考点价(元/MWh)",
          "日前出清量(MWh)", "日前价(元/MWh)", "实际用电量(MWh)", "实时价(元/MWh)")
ITEMS = ("合约项", "日前项", "实时项", "电能量费", "全部按实时价", "对照减电能量费")
ZERO = Decimal(0)


def settle(values, method, realtime_only):
    """Split the reference price adjustment between contract and spot legs."""
    contract, price, reference, *ahead, actual, real = values
    if min(contract, actual) < 0 or (ahead and ahead[0] < 0):
        raise ValueError("用电量、出清量和合约量不能为负")
    return portfolio(contract, contract * (price - reference), ahead, actual, real, method, realtime_only)


def portfolio(contract, difference, ahead, actual, real, method, realtime_only):
    """Use a signed sum of deal spreads, including round trips with zero net MWh."""
    covered = contract if method == 2 else ZERO
    if realtime_only:
        day_cost = ZERO
        spot = real
        residual = actual - covered
    else:
        cleared, spot = ahead
        day_cost = (cleared - covered) * spot
        residual = actual - cleared
    contract_cost = difference + covered * spot
    real_cost = residual * real
    total = contract_cost + day_cost + real_cost
    comparison = actual * real
    return contract_cost, day_cost, real_cost, total, comparison, comparison - total


def column_map(header, required):
    # Bind by explicit units, never by the magnitude of a price.
    aliases = {}
    for i, name in enumerate(header):
        key = "".join(normalize("NFKC", name).split()).lower()
        key = key.replace("兆瓦时", "mwh").replace("千瓦时", "kwh")
        if key in aliases:
            raise ValueError(f"重复的列名 {name}")
        aliases[key] = i
    positions = []
    for name in required:
        key = name.lower()
        matches = [(aliases[key], 0)] if key in aliases else []
        small = key.replace("mwh", "kwh")
        if small != key and small in aliases:
            matches.append((aliases[small], 3 if "元/" in key else -3))
        if len(matches) != 1:
            raise ValueError(f"找不到唯一的 {name} 列，检查表头和单位")
        positions.append(matches[0])
    return positions


def input_rows(lines, header):
    reader = csv.reader(lines, strict=True)
    names = next(reader, [])
    positions = column_map(names, header)
    for row in reader:
        if not row:
            continue
        if len(row) != len(names):
            raise ValueError(f"第 {reader.line_num} 行列数与表头不符")
        key = row[positions[0][0]].strip()
        numbers = []
        for name, (i, power) in zip(header[1:], positions[1:]):
            try:
                value = Decimal(row[i].strip())
                if not value.is_finite():
                    raise ValueError
                numbers.append(value.scaleb(power) if power else value)
            except (DecimalException, ValueError):
                raise ValueError(f"第 {reader.line_num} 行 {name} 需要有效的十进制数") from None
        yield reader.line_num, key, numbers


def calculate(rows, method, realtime_only=False, details=False):
    totals = [ZERO] * len(ITEMS)
    seen, ledger = set(), []
    with localcontext() as ctx:
        ctx.prec, ctx.Emin, ctx.Emax = 64, -100, 100
        ctx.traps[Inexact] = True
        for line, period, values in rows:
            if not period or period in seen:
                raise ValueError(f"第 {line} 行时段为空或重复 {period}，跨日时请带日期")
            seen.add(period)
            try:
                fees = settle(values, method, realtime_only)
                totals = [before + term for before, term in zip(totals, fees)]
            except (ValueError, DecimalException) as error:
                raise ValueError(f"第 {line} 行 {period} 计算失败，检查数量和数值精度。{error}") from error
            if details:
                ledger.append([str(line), period, *(format(fee, "f") for fee in fees)])
    if not seen:
        raise ValueError("没有结算时段")
    return {"periods": len(seen), "method": method, "market": "仅实时" if realtime_only else "含日前",
            "fees_cny": {name: format(total, "f") for name, total in zip(ITEMS, totals)
                         if not (realtime_only and name == "日前项")}}, ledger


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="逐时段复算用户侧电能量费，按输入精度汇总，不预设地方舍入和考核规则。")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--csv", type=Path, help="带单位表头的 UTF-8 CSV，参见 analysis/examples/settlement.csv")
    source.add_argument("--row", action="append", help="逗号分隔，可重复。依次填 " + "、".join(HEADER))
    parser.add_argument("--method", type=int, required=True, choices=(1, 2))
    parser.add_argument("--real-time-only", action="store_true", help="仅运行实时市场，输入省略日前量、日前价")
    parser.add_argument("--out", type=Path, help="新 JSON 底稿，可交给 office/report.py")
    args = parser.parse_args()
    header = HEADER[:4] + HEADER[6:] if args.real_time_only else HEADER

    def run(lines):
        return calculate(input_rows(lines, header), args.method, args.real_time_only, bool(args.out))

    try:
        if args.csv:
            with args.csv.open(encoding="utf-8-sig", newline="") as stream:
                summary, rows = run(stream)
        else:
            summary, rows = run([",".join(header), *args.row])
        summary["basis"] = SCOPE
        if args.out:
            labels = ["源行" if args.csv else "输入序号", "时段", *summary["fees_cny"]]
            if args.real_time_only:
                for row in rows:
                    del row[3]
            if not args.csv:
                for i, row in enumerate(rows, 1):
                    row[0] = str(i)
            report = {
                "title": f"用户侧电能量费复算（{summary['market']}，方式{args.method}）",
                "summary": [f"共 {summary['periods']} 个时段"] + [f"{k} {v} 元" for k, v in summary["fees_cny"].items()],
                "tables": [{"title": "时段明细（元）", "columns": labels, "rows": rows}],
                "notes": [SCOPE, "按输入精度加总。仅含电能量费，未计考核及其他费用。"],
                "sources": [str(args.csv) if args.csv else "命令输入（MWh、元/MWh）", "发改能源规〔2023〕1217号 第九十二条 " + RULE],
            }
            if args.row:
                report["sources"].extend(args.row)
            with args.out.open("x", encoding="utf-8") as stream:
                json.dump(report, stream, ensure_ascii=False)
            summary["output"] = str(args.out)
        print(json.dumps(summary, ensure_ascii=False))
    except (OSError, ValueError, csv.Error) as error:
        parser.exit(1, f"复算失败：{error}\n")


if __name__ == "__main__":
    main()
