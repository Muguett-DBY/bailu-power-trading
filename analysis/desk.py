"""Run a local trading workpaper. A bare directory holds UTF-8 CSV files by sheet name."""

import argparse
import csv
import json
from decimal import DecimalException, localcontext
from pathlib import Path
from zipfile import BadZipFile

from trading import (
    beijing,
    billing,
    credit,
    examples,
    green,
    guangxi,
    hourly_green,
    interregional,
    invoice,
    jiangxi,
    meter,
    position,
    preflight,
    profile,
    province_examples,
    quota,
    response,
    rolling,
    shandong,
    supply,
    tariffs,
    tianjin,
)
from trading.book import Book, plain
from trading.workbook import excel

TASKS = {
    "jx-sign": ("江西2027年年度、全年与集中竞价签约比例", jiangxi.signing),
    "jx-standard": ("江西燃煤和用户分时标准值与按日偏差回收", jiangxi.standard),
    "jx-renew": ("江西风电、光伏出力偏差和厂内配储", jiangxi.renewable),
    "jx-retail": ("江西2027年零售联动价、封顶及月度调平", jiangxi.retail),
    "bj-fund": ("北京用户侧偏差核价及差额资金分摊", beijing.evaluate),
    "check": ("查缺省曲线、申报、分段报价或储能计划，无需预测价格", preflight.check),
    "plan": ("申报前复核", position.evaluate),
    "roll": ("多日覆盖、已成交及在途委托上下界", rolling.evaluate),
    "supply": ("省内或国家规划跨区电量的保供签约复核", supply.evaluate),
    "quota": ("双边、挂牌等交易方式的月度净量上限", quota.evaluate),
    "profile": ("分解合同月电量、核对下发曲线与分时差额", profile.evaluate),
    "path": ("省间现货购电电力、报价逐段折至卖方节点", interregional.transfer),
    "interpolate": ("华中省间中长期 24 时电力扩展及下发曲线核对", interregional.interpolate),
    "close": ("交割日复盘", lambda book: position.evaluate(book, close=True)),
    "tj-retail": ("天津 2027 售电公司月度电能量损益", tianjin.evaluate),
    "gx-retail": ("广西 2027 分时套餐限价和传导费", guangxi.retail),
    "gx-sign": ("广西 2027 用电侧和煤电中长期签约考核", guangxi.signing),
    "sd-retail": ("山东零售套餐逐时比价、月度封顶与解约金", shandong.evaluate),
    "sd-mechanism": ("山东新能源月度机制差价电费", green.shandong),
    "green": ("绿电环境价值三取小或天津套餐四取小", green.green),
    "tj-hourly": ("天津小时级绿电逐日分劈、环境价值与发用双向补偿", hourly_green.evaluate),
    "response": ("虚拟电厂分户计量、响应方向和机构认定差额", response.evaluate),
    "meter": ("按关口与方向核对抄表、分时和结算电量", meter.evaluate),
    "bill": ("解释两期应付电费的用量、时段结构、价格与其他费用变化", invoice.evaluate),
    "tariff": ("从两期官方电网价表复算输配电量费和容需量费", tariffs.evaluate),
    "monthly": ("核对日清累计、按月科目与月结", billing.monthly),
    "credit": ("售电公司履约凭证覆盖期、结构和补缴提醒", credit.evaluate),
    "revisions": ("追退补、已入账调整及问询草稿", billing.revisions),
}
SAMPLES = {"shift": examples.shift, "exports": examples.exports, "battery": examples.battery, "tj-retail": province_examples.tianjin,
           "bj-fund": province_examples.beijing,
           "jx-sign": province_examples.jiangxi_sign,
           "jx-standard": province_examples.jiangxi_standard,
           "jx-renew": province_examples.jiangxi_renewable,
           "jx-retail": province_examples.jiangxi_retail,
           "sd-mechanism": province_examples.shandong, "green": province_examples.green,
           "gx-retail": province_examples.guangxi_retail, "gx-sign": province_examples.guangxi_sign,
           "gx-credit": province_examples.guangxi_credit,
           "sd-retail": province_examples.shandong_retail, "tj-hourly": province_examples.hourly_green,
           "profile": examples.profile, "weighted-month": examples.weighted_month,
           "monthly": examples.monthly, "revisions": examples.revisions, "credit": examples.credit,
           "response": examples.response, "meter": examples.meter, "roll": examples.rolling,
           "supply": examples.supply, "sd-credit": province_examples.shandong_credit,
           "sd-quota": province_examples.shandong_quota, "path": province_examples.path,
           "interpolate": province_examples.interpolation, "bill": examples.bill}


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
        if name == "meter":
            task.add_argument("--unit", choices=("MWh", "kWh"), default="MWh", help="关口复核输出电量单位，输入仍按表头换算")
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
            report = meter.evaluate(book, unit=args.unit) if args.command == "meter" else TASKS[args.command][1](book)
            result = report.result(book.hashes)
            if args.out:
                save(args.out, report.export(book.hashes))
                result["底稿"] = str(args.out)
            print(json.dumps(result, ensure_ascii=False, default=plain))
    except (OSError, csv.Error, DecimalException, ValueError, BadZipFile) as error:
        parser.exit(1, f"未生成有效结果。{error}\n")


if __name__ == "__main__":
    main()
