"""Baseline forecasts of a price or a load series, with what they get wrong.

    uv run analysis/forecasts.py <表格> [--column 日前|实时|负荷] [--horizon 96] [--train 14]
                                 [--interval 90] [--out 预测.csv]

Three baselines and nothing stronger: the last value seen (persistence), the
mean of the same time of day over the days before (daily mean), and the value
a week before (weekly). Each is checked by a rolling-origin back-test: for
every day of the table, the next `horizon` intervals are forecast from what
lay before that day alone and compared with what came. The errors are given
in yuan/MWh (or MW for a load): mean absolute error, root mean square error,
bias, and the mean absolute percentage error where it means anything. The
interval of a forecast is drawn from the errors made before each day, and its
coverage — how many of the values fell inside — is reported beside it, so
that a too-narrow interval shows. A forecast is a reference for planning,
not a promise: give it together with its errors.
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from tables import PRICE_UNITS, add_column_options, column_options, price_notice, read_table, regular_step

TARGETS = {
    "日前": ("ahead",), "实时": ("realtime",), "价差": ("ahead", "realtime"),
    "负荷": ("load",), "风电": ("wind",), "光伏": ("solar",), "新能源": ("renewable",),
    "可用供应": ("supply",), "净负荷": ("load", "renewable"),
}


def read_series(path: str, column: str, *, price_unit="自动", periods_per_day=None, source_columns=None, last_observed=None):
    """Read the target on a regular time grid. Unobserved intervals remain missing."""
    names = TARGETS[column]
    table = read_table(path, column, price_unit=price_unit, periods_per_day=periods_per_day, require_date=True,
                       source_columns=source_columns, last_observed=last_observed, targets=names)
    if any(name not in table for name in names):
        raise ValueError(f"表里没有「{column}」所需的全部原始列。")
    if table.attrs["energy_columns"].intersection(names):
        raise ValueError(f"「{column}」需要时段功率。请先按时段长度把电量换算为 MW。")
    series = table[names[0]]
    if len(names) == 2:
        series = series - table[names[1]]
    series = series.replace([np.inf, -np.inf], np.nan)
    if series.count() < 2:
        raise ValueError(f"「{column}」的有效历史记录不足。")
    step = regular_step(table.index, table.attrs["periods_per_day"])
    grid = pd.date_range(series.first_valid_index(), table.index[-1], freq=step)
    return series.reindex(grid), step


def per_day(step) -> int:
    return int(round(24 * 60 / (step.total_seconds() / 60)))


def forecast(values: np.ndarray, at: int, horizon: int, model: str, day: int, train: int, gap=0) -> np.ndarray:
    """Reuse only observations whose index is before the origin."""
    offsets = np.arange(gap, gap + horizon)
    if model == "persistence":
        last = values[at - 1]
        if not np.isfinite(last):
            observed = np.flatnonzero(np.isfinite(values[:at]))
            last = values[observed[-1]] if len(observed) else np.nan
        return np.full(horizon, last)
    if model == "weekly":
        week = 7 * day
        return values[at - week + offsets % week]
    dates = at + np.arange(day) - np.arange(1, train + 1)[:, None] * day
    samples = values[dates]
    count = np.isfinite(samples).sum(axis=0)
    averages = np.divide(np.nansum(samples, axis=0), count, out=np.full(day, np.nan), where=count > 0)
    return averages[offsets % day]


def backtest(values: np.ndarray, horizon: int, day: int, train: int, models, gap=0) -> tuple[dict, np.ndarray]:
    """Compare all baselines on the same complete windows."""
    predictions = {model: [] for model in models}
    actual, origins = [], []
    # Match the issuing time of day, including when the sheet ends mid-day.
    first = max(train, 7) * day + len(values) % day
    for at in range(first, len(values) - gap - horizon + 1, day):
        observed = values[at + gap:at + gap + horizon]
        if not np.isfinite(observed).all():
            continue
        predicted = {model: forecast(values, at, horizon, model, day, train, gap) for model in models}
        if not all(np.isfinite(row).all() for row in predicted.values()):
            continue
        actual.append(observed)
        origins.append(at)
        for model, row in predicted.items():
            predictions[model].append(row)
    if not origins:
        raise ValueError("没有完整的可比回测窗口。请补充历史数据、核对缺测或缩短预测跨度。")
    observed = np.asarray(actual)
    return {model: (np.asarray(rows), observed) for model, rows in predictions.items()}, np.asarray(origins)


def metrics(errors: np.ndarray, actual: np.ndarray) -> dict:
    absolute = np.abs(errors)
    out = {
        "mae": absolute.mean(),
        "rmse": float(np.sqrt((errors ** 2).mean())),
        "bias": errors.mean(),
    }
    out["mape"] = float((absolute / actual).mean()) if (actual > 1e-9).all() else None
    return out


def prior_bands(errors, available, interval):
    """The expanding quantile at the end of each usable historical prefix."""
    history = pd.Series(errors[:available[-1]].ravel())
    prefixes = history.expanding().quantile(interval / 100).to_numpy()
    return prefixes[available * errors.shape[1] - 1]


def covered(errors: np.ndarray, origins: np.ndarray, interval: float, gap=0):
    """Calibrate using only earlier windows that were fully observed."""
    horizon = errors.shape[1]
    ready = origins.searchsorted(origins - horizon - gap, side="right")
    usable = ready > 0
    if not usable.any():
        return None
    bands = prior_bands(errors, ready[usable], interval)
    return float((errors[usable] <= bands[:, None]).mean())


def replay(results, origins, interval, gap=0):
    """Choose and calibrate a baseline at each origin using only completed windows."""
    horizon = next(iter(results.values()))[0].shape[1]
    ready = origins.searchsorted(origins - horizon - gap, side="right")
    usable = np.flatnonzero(ready > 0)
    if not usable.size:
        return None
    # All models share evaluation windows, so cumulative error sums have the same denominator.
    past = ready[usable] - 1
    losses = np.asarray([np.cumsum(np.abs(pred - actual).sum(axis=1))[past]
                         for pred, actual in results.values()])
    winners = losses.argmin(axis=0)
    residuals = np.empty((len(usable), horizon))
    bands = np.empty(len(usable))
    for i, (predicted, actual) in enumerate(results.values()):
        mask = winners == i
        if not mask.any():
            continue
        tested = usable[mask]
        residuals[mask] = predicted[tested] - actual[tested]
        history = np.abs(predicted[:ready[tested[-1]]] - actual[:ready[tested[-1]]])
        bands[mask] = prior_bands(history, ready[tested], interval)
    return usable, winners, residuals, bands


def replay_table(index, origins, models, online, gap, unit):
    """One line per historical decision, with the worst delivery slot for review."""
    usable, winners, residuals, bands = online
    stop = origins[usable]
    start = stop + gap
    horizon = residuals.shape[1]
    magnitude = np.abs(residuals)
    worst = magnitude.argmax(axis=1)
    return pd.DataFrame({
        "观测截至": index[stop - 1], "目标开始": index[start], "目标结束": index[start + horizon - 1],
        "当时已完成窗口数": origins.searchsorted(stop - horizon - gap, side="right"),
        "所选基线": np.asarray(list(models.values()))[winners], "单位": unit,
        "平均绝对误差": magnitude.mean(axis=1), "平均偏差": residuals.mean(axis=1),
        "区间半宽": bands, "区间覆盖率(%)": 100 * (magnitude <= bands[:, None]).mean(axis=1),
        "最大绝对误差时标": index[start + worst], "该时标预测减实测": residuals[np.arange(len(worst)), worst],
    })


def local_time(text):
    try:
        return pd.Timestamp(datetime.strptime(text.replace("T", " "), "%Y-%m-%d %H:%M"))
    except ValueError as error:
        raise argparse.ArgumentTypeError("请用北京时间 YYYY-MM-DD HH:MM，24:00 写次日 00:00。") from error


def main() -> None:
    parser = argparse.ArgumentParser(description="基线预测与滚动回测。")
    parser.add_argument("table", help="市场历史表（CSV、Excel）")
    parser.add_argument("--column", default="日前", choices=list(TARGETS), help="预测目标")
    parser.add_argument("--horizon", type=int, default=96, help="每个预测窗口的时段数（默认 96）")
    parser.add_argument("--train", type=int, default=14, help="同时段均值使用的天数（默认 14）")
    parser.add_argument("--interval", type=float, default=90, help="预测区间的名义覆盖率（默认 90）")
    parser.add_argument("--periods-per-day", type=int, help="每日电量时段数，例如 96 表示 15 分钟")
    parser.add_argument("--price-unit", choices=PRICE_UNITS, default=PRICE_UNITS[0])
    parser.add_argument("--last-observed", type=local_time, help="最后纳入历史的交割时标（含），例如 2026-11-15 09:00")
    parser.add_argument("--start", type=local_time, help="首个目标时标，晚于观测截止时可跨过关门至交割之间的时段")
    add_column_options(parser)
    parser.add_argument("--out", type=Path, help="将预测写入新的 CSV 文件")
    parser.add_argument("--replay-out", type=Path, help="另存滚动选模、误差和最大误差交割时标 CSV")
    options = parser.parse_args()
    paths = [path.resolve() for path in (options.out, options.replay_out) if path]
    if len(set(paths)) != len(paths) or any(path.exists() for path in paths):
        parser.error("输出文件已存在或路径重复，请分别指定新文件。")
    if any(not path.parent.is_dir() for path in paths):
        parser.error("请将输出文件写入已存在的目录。")
    if options.horizon < 1 or options.train < 1 or not 0 < options.interval < 100:
        parser.error("跨度与训练天数须为正数，区间百分比须在 0 到 100 之间。")
    if options.periods_per_day is not None and (options.periods_per_day < 1 or 1440 % options.periods_per_day):
        parser.error("--periods-per-day 须为 1440 的正因数。")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    models = {"persistence": "持续上一值", "daily": f"同时段均值（{options.train} 天）", "weekly": "上周同期"}
    try:
        series, step = read_series(options.table, options.column, price_unit=options.price_unit,
                                   periods_per_day=options.periods_per_day, source_columns=column_options(options),
                                   last_observed=options.last_observed)
        day = per_day(step)
        first = series.index[-1] + step
        start = options.start or first
        if start < first or (start - first) % step:
            raise ValueError("目标起点应晚于最后的历史时标，并与时段间隔对齐。")
        gap = (start - first) // step
        values = series.to_numpy(dtype=float)
        results, origins = backtest(values, options.horizon, day, options.train, models, gap)
    except ValueError as error:
        parser.error(str(error))
    unit = "元/兆瓦时" if options.column in ("日前", "实时", "价差") else "兆瓦"
    if unit == "元/兆瓦时":
        price_notice(series)
    print(f"**{options.column}基线回测** {Path(options.table).name}，{series.count()} 个已知时段，"
          f"{series.index[0]} 至 {series.index[-1]}，每 {int(step.total_seconds() // 60)} 分钟一点。"
          f"共 {len(origins)} 个可比窗口，每个窗口 {options.horizon} 个时段。误差单位为{unit}。\n")
    if gap:
        print(f"每次回测均隔开 {gap} 个时段，从 {start:%H:%M} 开始核对目标，间隔内的观测不参与预测。\n")
    if pd.isna(series.iloc[-1]):
        print(f"表尾目标有缺测，最后可用观测为 {series.last_valid_index()}。请核实发布与可用时间。\n")
    print("| 基线 | 平均绝对误差 | 均方根误差 | 平均偏差 | 平均绝对百分比误差 |")
    print("|:--|--:|--:|--:|--:|")
    scores = {}
    for model, (predicted, observed) in results.items():
        score = metrics(predicted - observed, observed)
        scores[model] = score["mae"]
        mape = f"{score['mape'] * 100:.1f}%" if score["mape"] is not None else "—"
        print(f"| {models[model]} | {score['mae']:.2f} | {score['rmse']:.2f} | {score['bias']:+.2f} | {mape} |")
    best = min(scores, key=scores.get)
    foreseen, actual = results[best]
    errors = np.abs(foreseen - actual)
    online = replay(results, origins, options.interval, gap)
    half = None
    if online is None:
        print("\n已完成的早期窗口不足以验证区间覆盖率。")
        if options.replay_out:
            parser.error("没有可复核的选模窗口，请扩大历史范围或去掉 --replay-out。")
    else:
        usable, winners, residuals, bands = online
        actual_error = np.abs(residuals)
        coverage = (actual_error <= bands[:, None]).mean()
        half = float(np.quantile(errors, options.interval / 100))
        print(f"\n逐日回放 {len(usable)} 个窗口，只用各时点前已完整观测的窗口选基线、估计区间。"
              f"滚动选模平均绝对误差 {actual_error.mean():.2f} {unit}，实际覆盖率 {coverage:.1%}"
              f"（名义 {options.interval:g}%），当前区间半宽 {half:.2f} {unit}。")
        counts = np.bincount(winners, minlength=len(models))
        print("各基线入选次数为 " + "，".join(f"{name} {n}" for name, n in zip(models.values(), counts)) + "。")
    ahead = forecast(values, len(values), options.horizon, best, day, options.train, gap)
    if not np.isfinite(ahead).all():
        parser.error("误差最低的基线缺少最新输入，已保留回测结果。请先核实历史缺测。")
    times = pd.date_range(start, periods=len(ahead), freq=step)
    print(f"\n**接下来 {len(ahead)} 个时段** 采用「{models[best]}」，{times[0]} 至 {times[-1]}。"
          f"最小 {ahead.min():.2f}，最大 {ahead.max():.2f}，平均 {ahead.mean():.2f} {unit}。")
    if options.replay_out:
        details = replay_table(series.index, origins, models, online, gap, unit)
        details.to_csv(options.replay_out, index=False, mode="x", encoding="utf-8-sig")
        print(f"回放明细已写入 {options.replay_out}。")
    if options.out:
        result = pd.DataFrame({"time": times, "forecast": ahead,
                               "lower": ahead - half if half is not None else None,
                               "upper": ahead + half if half is not None else None,
                               "baseline": models[best], "unit": unit})
        result.to_csv(options.out, index=False, mode="x", encoding="utf-8-sig")
        print(f"预测已写入 {options.out}。")
    print("\n预测采用历史基线。市场规则、供需和天气变化需要另行复核。")


if __name__ == "__main__":
    main()
