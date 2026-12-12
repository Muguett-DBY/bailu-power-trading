"""按业务地试算售电公司履约保障，使用 Python 3.10+ 标准库。"""

import argparse
import json
import sys
from datetime import date
from decimal import Decimal, InvalidOperation

UNITS = {"kWh": 1, "MWh": 1000, "GWh": 1000000, "万千瓦时": 10000, "亿千瓦时": 100000000}
CURRENT = "https://zfxxgk.ndrc.gov.cn/web/iteminfo.jsp?id=20683"
HISTORY = "https://www.ndrc.gov.cn/xxgk/zcfb/ghxwj/202111/t20211122_1304658.html"
CENT = Decimal("0.01")
FLOOR12, FLOOR2 = Decimal("0.008"), Decimal("0.05")


def amount(text):
    try:
        n = Decimal(text)
    except InvalidOperation:
        raise argparse.ArgumentTypeError("请输入数值") from None
    if not n.is_finite() or n < 0:
        raise argparse.ArgumentTypeError("请输入非负有限数值")
    return n


def edition(day):
    if date(2027, 1, 1) <= day < date(2032, 1, 1):
        return "1741"
    if date(2021, 12, 1) <= day < date(2026, 11, 1):
        return "1595"
    raise ValueError("业务日处于版本交界月、过渡期或已知期限外。先核实当地文件，指定 --rule 仅做情景试算。")


def calculate(args):
    rule = args.rule or edition(args.date)
    kwh = UNITS[args.unit]
    items = {}
    result = {"rule": rule, "as_of": args.date.isoformat() if args.date else "指定版本试算"}
    if rule == "1741":
        if any(x is not None for x in (args.wholesale_12, args.recent_max, args.rate_12, args.rate_2)):
            raise ValueError("1741 号不使用 1595 号历史批发电量或费率")
        if args.annual is None or args.factor is None or not 1 <= args.factor <= 10:
            raise ValueError("请给业务地预计年售电量 --annual 和适用调整系数 --factor（1 至 10）")
        items["预计年售电量项"] = args.annual * kwh * CENT * args.factor
        items["最低额度"] = Decimal("2000000")
        result.update(source=CURRENT, basis="1741号 第三十二、三十七、五十条，自2027年1月1日起施行",
                      note="仅计常规额度。月度及以下周期内同时允许买卖的集中式交易，另核往复交易量和当地系数最大值。")
        if args.round_trip is not None or args.max_factor is not None:
            if args.round_trip is None or args.max_factor is None or not args.factor <= args.max_factor <= 10:
                raise ValueError("请同时给 --round-trip 和 --max-factor，最大值须不低于本次系数且不大于 10")
            items["往复交易量项"] = args.round_trip * kwh * CENT * args.max_factor
            result["note"] = "已计往复交易。按业务地核实交易条件、系数及凭证结构。"
    else:
        if any(x is not None for x in (args.annual, args.factor, args.round_trip, args.max_factor)):
            raise ValueError("1595 号历史复算不使用 1741 号预计年售电量或系数")
        if args.wholesale_12 is None or args.recent_max is None:
            raise ValueError("请给过去12个月批发总电量 --wholesale-12 和当地口径的近两个月大值 --recent-max")
        r12 = FLOOR12 if args.rate_12 is None else args.rate_12
        r2 = FLOOR2 if args.rate_2 is None else args.rate_2
        if r12 < FLOOR12 or r2 < FLOOR2:
            raise ValueError("1595 号标准下限为 0.008、0.05 元/千瓦时")
        items["过去12个月"] = args.wholesale_12 * kwh * r12
        items["过去2个月"] = args.recent_max * kwh * r2
        result.update(source=HISTORY, basis="1595号 第二十四、二十五条，历史复算",
                      note=f"按 {r12}、{r2} 元/千瓦时计算。核对当地上调标准及大值口径。")
    required = max(items.values())
    result["items_cny"] = {k: format(v, "f") for k, v in items.items()}
    result["required_cny"] = format(required, "f")
    if args.posted is not None:
        delta = required - args.posted
        result.update(posted_cny=format(args.posted, "f"), shortfall_cny=format(max(Decimal(0), delta), "f"),
                      excess_cny=format(max(Decimal(0), -delta), "f"))
    return result


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--date", type=date.fromisoformat, help="业务日 YYYY-MM-DD")
    scope.add_argument("--rule", choices=("1595", "1741"), help="明确指定版本，仅供试算")
    parser.add_argument("--unit", required=True, choices=UNITS, help="所有电量统一使用此单位")
    parser.add_argument("--posted", type=amount, help="已提交金额（元），省略则不计算缺口")
    new = parser.add_argument_group("1741 号")
    new.add_argument("--annual", type=amount, help="预计年售电量")
    new.add_argument("--factor", type=amount, help="业务地调整系数")
    new.add_argument("--round-trip", type=amount, help="符合条件的往复交易量")
    new.add_argument("--max-factor", type=amount, help="适用调整系数最大值")
    old = parser.add_argument_group("1595 号历史复算")
    old.add_argument("--wholesale-12", type=amount, help="过去12个月批发市场交易总电量")
    old.add_argument("--recent-max", type=amount, help="过去2个月批发、零售市场交易电量的大值")
    old.add_argument("--rate-12", type=amount, help="过去12个月标准，元/千瓦时")
    old.add_argument("--rate-2", type=amount, help="过去2个月标准，元/千瓦时")
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        print(json.dumps(calculate(parse_args()), ensure_ascii=False))
    except ValueError as exc:
        sys.exit(f"履约保障试算失败：{exc}")
