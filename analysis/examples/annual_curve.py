"""Generate a deterministic 96-interval workload, independent of real market data."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


def curve():
    times = pd.date_range("2025-01-01", periods=365 * 96, freq="15min")
    rng = np.random.default_rng(42)
    load = rng.uniform(180, 510, len(times))
    ahead = rng.normal(275, 130, len(times))
    return pd.DataFrame({
        "交割日期": times.normalize(),
        "时段": np.arange(len(times)) % 96 + 1,
        "日前价格(元/MWh)": ahead,
        "实时价格(元/MWh)": ahead + rng.normal(0, 60, len(times)),
        "实际负荷(MW)": load.round(4),
    })


def main():
    parser = argparse.ArgumentParser(description="生成模拟全年曲线，含负电价，仅供练习和性能复测。")
    parser.add_argument("output", type=Path, help="新建 .csv 或 .xlsx 文件")
    path = parser.parse_args().output
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".xlsx"):
        parser.error("请输入 .csv 或 .xlsx 路径")
    data = curve()
    if suffix == ".csv":
        data.to_csv(path, mode="x", encoding="utf-8-sig", index=False)
    else:
        with path.open("xb") as stream:
            data.to_excel(stream, index=False, engine="openpyxl")
    print(f"{path} · {len(data):,} 行模拟数据")


if __name__ == "__main__":
    main()
