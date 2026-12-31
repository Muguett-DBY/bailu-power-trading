"""What a table of day-ahead and real-time prices says about two plain questions:
how the two prices differ, and what a buyer would have paid by declaring
different shares of its load day-ahead. With a battery's numbers, the most a
price-taking battery could make on a discrete SOC grid with the full day's
prices known.

    uv run analysis/backtest.py <表格> --load 1000 [--band 0.1] [--assess-price 400] [--assess-rate 0.1]
                              [--ratio-max 1] [--power 100 --capacity 400 --efficiency 90] [--out 回测.csv]

`--load` is the energy bought in a day, in MWh; spread over the day by the
table's load column when it has one, flat otherwise. A share declared
day-ahead is bought at the day-ahead price; the rest, and any excess, at the
real-time price; the excess beyond the allowed band is charged the assessment
the user gives. It is arithmetic on what happened, not a strategy to follow:
the best share of the past is named so that the user sees what it was worth.
"""

import argparse
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from tables import PRICE_UNITS, add_column_options, column_options, price_notice, read_table, regular_step


def spread(ahead: np.ndarray, realtime: np.ndarray) -> dict:
    gap = ahead - realtime
    return {
        "mean": float(np.mean(gap)), "std": float(np.std(gap)),
        "low": float(np.quantile(gap, 0.05)), "median": float(np.median(gap)), "high": float(np.quantile(gap, 0.95)),
        "ahead_above": float(np.mean(gap > 0)),
    }


def sweep(ahead: np.ndarray, realtime: np.ndarray, load: np.ndarray, ratios, band: float, assess_price: float, assess_rate: float) -> pd.DataFrame:
    """For each share declared day-ahead, the mean cost of a day and what it is made of."""
    rows = []
    for ratio in ratios:
        declared = ratio * load
        deviation = load - declared
        beyond = np.maximum(np.abs(deviation) - band * load, 0)
        cost = declared * ahead + deviation * realtime + beyond * assess_price * assess_rate
        rows.append({
            "ratio": ratio, "cost": cost.sum() / len(load), "dayahead": (declared * ahead).sum() / len(load),
            "realtime": (deviation * realtime).sum() / len(load), "assessment": (beyond * assess_price * assess_rate).sum() / len(load),
            "deviation": deviation.sum() / len(load),
        })
    return pd.DataFrame(rows)


def transfer_steps(power, hours, capacity, efficiency, levels):
    """Maximum charge and discharge moves on the grid, accepting exact limits after conversion."""
    eta = efficiency / 100
    steps = power * hours / (capacity / levels)

    def whole(value):
        return levels if value >= levels else int(value + 4 * math.ulp(value))

    return whole(steps * eta), whole(steps / eta)


def storage_days(prices: np.ndarray, hours: float, power: float, capacity: float,
                 efficiency: float, levels: int = 40) -> list[dict]:
    """Solve independent delivery days together, starting and ending each half full."""
    unit = capacity / levels
    eta = efficiency / 100
    charge, discharge = transfer_steps(power, hours, capacity, efficiency, levels)
    moves = np.arange(-discharge, charge + 1)
    # First maximum wins: prefer standing still, then the smallest transfer.
    moves = moves[np.argsort(np.abs(moves), kind="stable")]
    grid = np.where(moves > 0, moves * unit / eta, moves * unit * eta)
    transitions = []
    for move, taken in zip(moves[1:], grid[1:]):
        origin = slice(None, -move) if move > 0 else slice(-move, None)
        target = slice(move, None) if move > 0 else slice(None, move)
        transitions.append((origin, target, move, taken))
    # A signed byte holds -128 but not +128.
    move_type = np.min_scalar_type(-max(charge + 1, discharge))
    start = levels // 2
    results = []
    # Bound the path history independently of the number of years in the export.
    for offset in range(0, len(prices), 128):
        block = prices[offset:offset + 128]
        days, intervals = block.shape
        values = np.full((days, levels + 1), -np.inf)
        values[:, start] = 0
        choices = np.zeros((intervals, days, levels + 1), dtype=move_type)
        # Economically identical paths can differ in their last floating-point
        # bits. Preserve the smaller transfer on this day, even at flat prices.
        tolerance = (np.abs(block).max(axis=1) * capacity * (8 * np.finfo(float).eps))[:, None]
        for tick, price in enumerate(block.T):
            best = values.copy()
            for origin, target, move, taken in transitions:
                candidate = values[:, origin] - price[:, None] * taken
                better = candidate > best[:, target] + tolerance
                np.copyto(best[:, target], candidate, where=better)
                choices[tick, :, target][better] = move
            values = best
        day = np.arange(days)
        level = np.full(days, start)
        transfers = np.empty((days, intervals))
        for tick in reversed(range(intervals)):
            move = choices[tick, day, level]
            transfers[:, tick] = np.where(move < 0, move * unit * eta, move * unit / eta)
            level -= move
        for value, flow in zip(values[:, start], transfers):
            if not np.isfinite(value):
                results.append({"value": None})
                continue
            discharged = float(-flow[flow < 0].sum())
            results.append({"value": float(value), "charged": float(flow[flow > 0].sum()),
                            "discharged": discharged, "cycles": discharged / (capacity * eta)})
    return results


def storage_bound(prices: np.ndarray, hours: float, power: float, capacity: float,
                  efficiency: float, levels: int = 40) -> dict:
    """The original single-day API shares the batch solver."""
    return storage_days(np.asarray(prices)[None, :], hours, power, capacity, efficiency, levels)[0]


def main() -> None:
    parser = argparse.ArgumentParser(description="日前与实时的价差、申报比例回测和储能历史情景。")
    parser.add_argument("table", help="电价表（CSV、Excel），要有日前和实时两列价格")
    parser.add_argument("--load", type=float, required=True, help="一天买的电量（兆瓦时）")
    parser.add_argument("--band", type=float, default=0.0, help="允许的偏差比例，超出部分才考核（默认 0）")
    parser.add_argument("--assess-price", type=float, default=0.0, help="考核电价（元/兆瓦时，默认 0 即不考核）")
    parser.add_argument("--assess-rate", type=float, default=0.1, help="考核比例（默认 0.1）")
    parser.add_argument("--ratio-max", type=float, default=1.0, help="日前申报比例最多扫到多少（默认 1.0，即最多报到用电量）")
    parser.add_argument("--summary", action="store_true", help="省略逐档申报表，完整结果仍可写入 --out")
    parser.add_argument("--power", type=float, help="储能功率（兆瓦）")
    parser.add_argument("--capacity", type=float, help="可用 SOC 区间的电池侧能量（兆瓦时）")
    loss = parser.add_mutually_exclusive_group()
    loss.add_argument("--efficiency", type=float, help="充、放电各自的单程效率，百分数（默认 100）")
    loss.add_argument("--roundtrip-efficiency", type=float, help="往返效率，百分数（按对称单程效率折算）")
    parser.add_argument("--soc-levels", type=int, default=40, help="储能 SOC 分档数，使用偶数以便从半满开始")
    parser.add_argument("--time-label", choices=("auto", "start", "end"), default="auto",
                        help="整点时间戳代表区间起点或终点，默认识别 24:00 为终点")
    parser.add_argument("--periods-per-day", type=int, help="每日时段数")
    parser.add_argument("--price-unit", choices=PRICE_UNITS, default=PRICE_UNITS[0])
    add_column_options(parser, power=("load",))
    parser.add_argument("--out", type=Path, help="把申报比例的表写成新的 CSV 文件")
    options = parser.parse_args()
    required = (options.load, options.band, options.assess_price, options.assess_rate, options.ratio_max)
    if not np.isfinite(required).all() or options.load <= 0 or min(required[1:]) < 0:
        parser.error("日用电量须为正数，其他结算参数须为有限非负数。")
    if options.periods_per_day is not None and (options.periods_per_day < 1 or 1440 % options.periods_per_day):
        parser.error("--periods-per-day 须为 1440 的正因数。")
    if any(x is not None for x in (options.power, options.capacity, options.efficiency, options.roundtrip_efficiency)):
        if options.roundtrip_efficiency is not None:
            if not 0 < options.roundtrip_efficiency <= 100:
                parser.error("往返效率须大于 0 且不超过 100。")
            options.efficiency = math.sqrt(options.roundtrip_efficiency * 100)
        elif options.efficiency is None:
            options.efficiency = 100.0
        if options.soc_levels < 2 or options.soc_levels % 2:
            parser.error("--soc-levels 需要正偶数。")
        if not (options.power and options.capacity and np.isfinite((options.power, options.capacity)).all()
                and options.power > 0 and options.capacity > 0 and 0 < options.efficiency <= 100):
            parser.error("储能情景需要正功率、正容量和 0 至 100 之间的单程效率。")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        table = read_table(options.table, price_unit=options.price_unit,
                           periods_per_day=options.periods_per_day, require_date=True,
                           source_columns=column_options(options), targets=("ahead", "realtime", "load"))
        step = regular_step(table.index, table.attrs["periods_per_day"])
    except ValueError as error:
        parser.error(str(error))
    if "ahead" not in table or "realtime" not in table:
        raise SystemExit("表里要同时有日前价格和实时价格两列。")
    price_notice(table)
    end_label = options.time_label == "end" or (options.time_label == "auto" and table.attrs["period_end"])
    delivery = table.index - step if end_label else table.index
    calendar = delivery.normalize()
    valid = np.isfinite(table[["ahead", "realtime"]].to_numpy()).all(axis=1)
    table = table.loc[valid]
    if table.empty:
        raise SystemExit("表里没有可用的日前和实时价格。")
    ahead, realtime = table["ahead"].to_numpy(float), table["realtime"].to_numpy(float)
    name = Path(options.table).name
    hours = step.total_seconds() / 3600
    gap = spread(ahead, realtime)
    included = calendar[valid]
    print(f"**价差与日前申报回测**：{name}，{len(table)} 个时段（交割日 {included[0]:%Y-%m-%d} 至 {included[-1]:%Y-%m-%d}），每 {step.total_seconds() / 60:g} 分钟一点。\n")
    print(f"**价差（日前 − 实时）**：平均 {gap['mean']:+.2f}，标准差 {gap['std']:.2f}；5%、50%、95% 分位是 {gap['low']:+.2f}、{gap['median']:+.2f}、{gap['high']:+.2f} 元/兆瓦时；"
          f"日前高于实时的时段占 {gap['ahead_above'] * 100:.1f}%。\n")
    # A daily volume is only assigned to complete delivery days.
    expected = int(pd.Timedelta(days=1) / step)
    # Sorted unique time slots on a validated grid form contiguous daily blocks.
    counts = included.value_counts(sort=False)
    complete = counts.index[counts == expected]
    if not len(complete):
        parser.error("没有价格齐全的交割日可用于日均申报或储能回测。")
    skipped = (calendar[-1] - calendar[0]).days + 1 - len(complete)
    print(f"日均情景使用 {len(complete)} 个完整交割日。")
    if skipped:
        print(f"申报和储能情景排除 {skipped} 个价格不完整的交割日。")
    ratios = np.unique(np.append(np.round(np.arange(0, options.ratio_max, 0.05), 2), options.ratio_max))
    keep = included.isin(complete)
    profiles = ahead[keep].reshape(-1, expected)
    actual = realtime[keep].reshape(-1, expected)
    if "load" in table:
        shape = table["load"].to_numpy(float)[keep].reshape(-1, expected)
        total = shape.sum(axis=1, keepdims=True)
        if not np.isfinite(total).all() or (shape < 0).any() or (total <= 0).any():
            parser.error("完整交割日的负荷含缺测、负值或零合计。请核对原表。")
        share = shape / total
        weighted_ahead = (profiles * share).sum(axis=1)
        weighted_realtime = (actual * share).sum(axis=1)
    else:
        weighted_ahead, weighted_realtime = profiles.mean(axis=1), actual.mean(axis=1)
    # Each ratio applies to every interval's share, so only the two load-weighted prices and the daily volume vary by day.
    per_day = sweep(weighted_ahead, weighted_realtime, np.full(len(complete), options.load), ratios,
                    options.band, options.assess_price, options.assess_rate).set_index("ratio")
    best = per_day["cost"].idxmin()
    terms = f"允许偏差 ±{options.band * 100:g}%，超出的电量按 {options.assess_price:g} 元/兆瓦时 × {options.assess_rate * 100:g}% 考核" if options.assess_price else "不计考核"
    print(f"**日前申报比例**：一天买 {options.load:g} 兆瓦时，{terms}；比例从 0 扫到 {options.ratio_max:g}。\n")
    def share_text(ratio):
        return f"{ratio:.2f}" if round(ratio, 2) == ratio else str(float(ratio))

    if not options.summary:
        print("| 日前申报比例 | 日均电费（元） | 其中日前 | 其中实时结算 | 其中考核 | 日均偏差电量（兆瓦时） |")
        print("|--:|--:|--:|--:|--:|--:|")
        for ratio, row in per_day.iterrows():
            print(f"| {share_text(ratio)} | {row['cost']:.2f} | {row['dayahead']:.2f} | {row['realtime']:.2f} | {row['assessment']:.2f} | {row['deviation']:+.2f} |")
    summary = f"全部按实时价买（比例 0）日均 {per_day.loc[0.0, 'cost']:.2f} 元"
    if 1.0 in per_day.index:
        summary += f"；申报等于用电量（比例 1）日均 {per_day.loc[1.0, 'cost']:.2f} 元"
    print(f"\n{summary}；表里最省的比例是 {share_text(best)}，日均 {per_day.loc[best, 'cost']:.2f} 元。")
    if options.out:
        try:
            per_day.to_csv(options.out, mode="x", encoding="utf-8-sig")
        except FileExistsError:
            parser.error(f"输出文件已存在，请使用新文件名：{options.out}")
        print(f"回测的表已写入 {options.out}。")
    if options.power and options.capacity:
        levels = options.soc_levels
        if not transfer_steps(options.power, hours, options.capacity, options.efficiency, levels)[0]:
            print("当前 SOC 一档超过每时段可充电量，网格无法表示充放循环。可提高 --soc-levels 后复算。")
            results = []
        else:
            results = storage_days(profiles, hours, options.power, options.capacity, options.efficiency, levels)
        results = [one for one in results if one["value"] is not None]
        if results:
            value = np.mean([one["value"] for one in results])
            cycles = np.mean([one["cycles"] for one in results])
            print(f"\n**储能历史情景**（{options.power:g} 兆瓦、电池侧可用容量 {options.capacity:g} 兆瓦时，"
                  f"充放电单程效率各 {options.efficiency:g}%，往返效率 {options.efficiency**2 / 100:g}%，"
                  f"以历史日前价和 {levels} 档 SOC 回算，每天从半满回到半满）。日均 {value:.2f} 元，"
                  f"按电池侧放电量折算约 {cycles:.2f} 个完整循环。")
    print("\n说明：这些是对过去的计算，不是建议；允许偏差和考核标准以所在省份现行规则为准；日前申报的上限、曲线约束等未计入。")


if __name__ == "__main__":
    main()
