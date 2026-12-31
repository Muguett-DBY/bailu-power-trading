"""The analysis layer, on small tables made for the purpose.

    uv run --project analysis python -m unittest discover -s analysis -p "test_*.py"
"""

import contextlib
from decimal import Decimal
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest  # noqa: E402
import forecasts  # noqa: E402
import guarantee  # noqa: E402
import settle  # noqa: E402
from tables import read_table  # noqa: E402

SHAPE = np.array([100, 90, 80, 80, 90, 120, 200, 300, 350, 330, 300, 280,
                  260, 250, 260, 290, 320, 400, 500, 550, 500, 420, 300, 150], dtype=float)


def table(days: int = 12, ahead=None, realtime=None) -> pd.DataFrame:
    """A table of `days` days at an hour each, with a price pattern that repeats every day."""
    times = pd.date_range("2026-11-01", periods=days * 24, freq="h")
    return pd.DataFrame({
        "ahead": np.tile(SHAPE, days) if ahead is None else ahead,
        "realtime": np.tile(SHAPE + 20, days) if realtime is None else realtime,
    }, index=pd.DatetimeIndex(times, name="time"))


class GuaranteeTest(unittest.TestCase):
    @staticmethod
    def run_case(command):
        return guarantee.calculate(guarantee.parse_args(command.split()))

    def test_region_and_two_way(self):
        first = "--date 2027-01-01 --unit 万千瓦时 --annual 15000 --factor 2 --posted 2000000"
        regular = self.run_case(first)
        self.assertEqual(Decimal(regular["required_cny"]), 3000000)
        self.assertEqual(Decimal(regular["shortfall_cny"]), 1000000)
        two_way = self.run_case(first + " --round-trip 4000 --max-factor 10")
        self.assertEqual(Decimal(two_way["required_cny"]), 4000000)
        low = self.run_case("--rule 1741 --unit GWh --annual 2.5 --factor 2.5")
        self.assertEqual(Decimal(low["required_cny"]), 2000000)
        self.assertNotIn("shortfall_cny", low)

    def test_history_and_scope(self):
        old = self.run_case("--date 2026-10-31 --unit MWh --wholesale-12 3600 --recent-max 600 --posted 35000")
        self.assertEqual(Decimal(old["required_cny"]), 30000)
        self.assertEqual(Decimal(old["excess_cny"]), 5000)
        for command in ("--date 2026-11-30", "--date 2032-01-01", "--rule 1741 --factor 0",
                        "--rule 1741 --annual 100 --factor 2 --round-trip 0",
                        "--rule 1741 --annual 100 --factor 2 --recent-max 3",
                        "--rule 1595 --wholesale-12 1 --recent-max 2 --rate-12 0.001"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                self.run_case("--unit kWh " + command)


class SettlementTest(unittest.TestCase):
    def test_both_methods_reconcile_negative_prices_and_explicit_units(self):
        path = Path(__file__).with_name("examples") / "settlement.csv"
        for method, contract, day in [(1, "-2200", "67575"), (2, "65200", "175")]:
            with path.open(encoding="utf-8") as source:
                total, detail = settle.calculate(settle.input_rows(source, settle.HEADER), method, details=True)
            self.assertEqual(list(total["fees_cny"].values()), [contract, day, "1320", "66695", "43920", "-22775"])
            self.assertEqual([row[5] for row in detail], [str(36000 + 1950 + 1260), str(29200 - 1775 + 60)])
        header = settle.HEADER[:4] + settle.HEADER[6:]
        raw = [",".join(header).replace("MWh", "千瓦时"), "A,100000,.35,.38,108000,.42"]
        for method in (1, 2):
            total, _ = settle.calculate(settle.input_rows(raw, header), method, realtime_only=True)
            self.assertEqual(float(total["fees_cny"]["电能量费"]), 42360)
            self.assertNotIn("日前项", total["fees_cny"])
        with self.assertRaisesRegex(ValueError, "重复"):
            settle.calculate(settle.input_rows([*raw, raw[1]], header), 2, realtime_only=True)


class TableTest(unittest.TestCase):
    def test_compact_dates_integer_periods_and_standalone_timestamp(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "export.csv"
            path.write_text("交易日;时段;日前电价(元/MWh);负荷(kW)\n20261201;1;3;3000\n20261201;96;-1;2000\n", encoding="gb18030")
            result = read_table(path, periods_per_day=96, require_date=True)
            self.assertEqual(result.index[-1], pd.Timestamp("2026-12-01 23:45"))
            self.assertEqual(result["ahead"].tolist(), [3, -1])
            self.assertEqual(result["load"].tolist(), [3, 2])
            path.write_text("日期,时段,价格\n2026-11-30,1.5,300\n2026-12-01,3,400\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "时段"):
                read_table(path, periods_per_day=96)
            path.write_text("日期,时段,价格\n2026-11-30,24:00:01,300\n2026-12-01,03:00:00,400\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "时段"):
                read_table(path)

    def test_a_platform_export_is_read_by_its_column_names(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "价格表.csv"
            path.write_text("日期,时段,日前价格,实时价格\n2026-12-01,1,0.35,0.40\n2026-12-01,2,0.36,0.41\n"
                            "2026-12-02,1,0.37,0.42\n2026-12-02,96,0.50,0.55\n", encoding="utf-8")
            out = read_table(path)
            # The last number a day reaches says how long a period is: 96 make a quarter of an hour.
            self.assertEqual(out["ahead"].tolist(), [350, 360, 370, 500])
            self.assertEqual(out.index[1].strftime("%H:%M"), "00:15")
            self.assertEqual(out.index[3].strftime("%Y-%m-%d %H:%M"), "2026-12-02 23:45")

    def test_a_clock_label_and_yuan_per_mwh(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prices.csv"
            path.write_text("date,time,day-ahead price\n2026-12-01,00:00,380\n2026-12-01,00:15,385\n2026-12-01,00:30,390\n", encoding="utf-8")
            out = read_table(path, price="日前")
            self.assertEqual(out["ahead"].tolist(), [380, 385, 390])
            self.assertEqual(out.index[2].minute, 30)

    def test_a_table_with_one_price_column_says_which(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rt.csv"
            path.write_text("时间,实时价格\n00:00,300\n00:15,310\n00:30,320\n", encoding="utf-8")
            self.assertIn("realtime", read_table(path, "日前").columns)
            path.write_text("时间,价格\n00:00,300\n00:15,310\n00:30,320\n", encoding="utf-8")
            self.assertIn("realtime", read_table(path, "实时").columns)
            self.assertIn("ahead", read_table(path, "日前").columns)

    def test_clock_ranges_supply_the_grid_even_when_half_the_readings_are_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sparse.csv"
            header = "date,time,real_time(CNY/MWh)\n"
            path.write_text(header + "2026-12-01,23:15-23:30,4\n2026-12-01,23:45-00:00,3\n", encoding="utf-8")
            data = read_table(path)
            self.assertEqual(data.attrs["periods_per_day"], 96)
            self.assertFalse(data.attrs["period_end"])
            self.assertEqual(data["realtime"].tolist(), [4, 3])
            with self.assertRaisesRegex(ValueError, "交割区间"):
                read_table(path, periods_per_day=48)
            path.write_text(header + "2026-12-01,23:45-24:77,3\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "交割区间"):
                read_table(path)

    def test_price_unit_and_reference_power_series_are_distinguished(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "market.xlsx"
            pd.DataFrame({
                "时间": ["2026-12-01 23:00", "2026-12-01 24:00"],
                "日前价格(元/兆瓦时)": [3, 4], "实时价格(元/千瓦时)": [0.1, 0.2],
                "负荷(MW)": [50, 60], "日前风电预测(MW)": [14, 25],
                "风电实际(kW)": [13000, 14000], "新能源(MW)": [20, 30], "可用供应(MW)": [70, 75],
            }).to_excel(path, index=False)
            out = read_table(path)
            self.assertEqual(out["ahead"].tolist(), [3, 4])
            self.assertEqual(out["realtime"].tolist(), [100, 200])
            self.assertEqual(out["wind"].tolist(), [13, 14])
            self.assertEqual(out.index[-1], pd.Timestamp("2026-12-02"))
            spread, _ = forecasts.read_series(path, "价差")
            self.assertEqual(spread.tolist(), [-97, -196])
            net, _ = forecasts.read_series(path, "净负荷")
            self.assertEqual(net.tolist(), [30, 30])

    def test_excel_can_select_the_data_sheet_after_a_cover_page(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "多表行情.xlsx"
            data = pd.DataFrame({"交易日": pd.to_datetime(["2026-06-01"] * 2), "时段": [1, 2],
                                 " 日前价格(元/MWh) ": [-2.5, 1.5], "实时价格(元/MWh)": [100, 200]})
            with pd.ExcelWriter(path, engine="openpyxl") as book:
                pd.DataFrame({"说明": ["封面"]}).to_excel(book, sheet_name="摘要", index=False)
                data.to_excel(book, sheet_name="结算点", index=False)
            rows = read_table(path, source_columns={"sheet": "结算点"}, periods_per_day=96)
            self.assertEqual(rows.index[-1], pd.Timestamp("2026-06-01 00:15"))
            self.assertEqual(rows["ahead"].tolist(), [-2.5, 1.5])

    def test_unknown_interval_and_duplicate_timestamps_fail(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "price.csv"
            path.write_text("日期,时段,价格\n2026-11-27,1,100\n2026-11-27,2,101\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "--periods-per-day"):
                read_table(path)
            self.assertEqual(read_table(path, periods_per_day=96).index[1].minute, 15)
            path.write_text("日期,时段,价格\n2026-11-27,1,100\n2026-11-27,1,101\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "重复时段"):
                read_table(path, periods_per_day=96)

    def test_delivery_and_observed_prices_win_over_publication_and_forecasts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "export.csv"
            path.write_text(
                "交易日,发布时间,交割时段,日前出清量（MWh）,日前预测价格（元/MWh）,日前实际价格（元/MWh）,实时电价（元/kWh）\n"
                "2026-12-01,09:00,15:00,6,10,200,0.2\n2026-12-01,09:00,16:00,7,11,220,0.22\n", encoding="utf-8")
            result = read_table(path, price_unit="元/兆瓦时")
            self.assertEqual(result.index.hour.tolist(), [15, 16])
            self.assertEqual(result["ahead"].tolist(), [200, 220])
            self.assertEqual(result["realtime"].tolist(), [200, 220])

    def test_ambiguous_price_requires_an_explicit_column(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "export.csv"
            path.write_text("时间,日前节点A价格,日前节点B价格\n00:00,200,210\n01:00,230,240\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "日前价格列有多个候选"):
                read_table(path)
            self.assertEqual(read_table(path, source_columns={"ahead": "日前节点B价格"})["ahead"].tolist(), [210, 240])
            path.write_text("时间,日前实时价差(元/MWh),日前价格,实时价格\n00:00,20,220,200\n01:00,23,233,210\n", encoding="utf-8")
            self.assertEqual(read_table(path)["ahead"].tolist(), [220, 233])
            for name in ("ahead", "realtime"):
                with self.assertRaisesRegex(ValueError, "价差"):
                    read_table(path, source_columns={name: "日前实时价差(元/MWh)"})
            path.write_text("时间,价格\n00:00,210\n01:00,230\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "同一列"):
                read_table(path, source_columns={"ahead": "价格", "realtime": "价格"})
            path.write_text('时间,日前单价(元/MWh)\n00:00,"1,230"\n01:00,"−1，203.5"\n', encoding="utf-8")
            self.assertEqual(read_table(path)["ahead"].tolist(), [1230, -1203.5])
            path.write_text('时间,日前单价(元/MWh)\n00:00,"12,30"\n01:00,230\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "千分位"):
                read_table(path)
            path.write_text("时间,日前价格\n00:00,1,230\n01:00,2,310\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "列数"):
                read_table(path, periods_per_day=24)

    def test_historical_timestamps_need_an_explicit_date(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "export.csv"
            path.write_text("timestamp,price\n00:00,200\n01:00,240\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "历史序列需要日期"):
                read_table(path, require_date=True)
            path.write_text("timestamp,price\n00:00,200\n2026-12-01 01:00,240\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "无法解析的日期或时段"):
                read_table(path, require_date=True)

    def test_load_uses_observations_instead_of_estimates(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "export.csv"
            path.write_text("time,price,estimated load (MW),load (MW)\n00:00,200,100,0\n01:00,240,0,100\n",
                            encoding="utf-8")
            self.assertEqual(read_table(path)["load"].tolist(), [0, 100])
            path.write_text("time,price,load (MW),actual load (MW)\n00:00,200,100,0\n01:00,240,0,100\n",
                            encoding="utf-8")
            self.assertEqual(read_table(path)["load"].tolist(), [0, 100])

    def test_net_load_uses_distinct_observations_and_only_the_requested_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "净负荷.csv"
            path.write_text("时间,净负荷,甲负荷,乙负荷,新能源,日前价格甲,日前价格乙\n"
                            "2026-01-01 00:00,80,100,130,20,201,205\n"
                            "2026-01-01 01:00,90,110,120,20,202,207\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "负荷列有多个候选"):
                forecasts.read_series(path, "净负荷")
            series, _ = forecasts.read_series(path, "净负荷", source_columns={"load": "甲负荷"})
            self.assertEqual(series.tolist(), [80, 90])
            with self.assertRaisesRegex(ValueError, "同一列"):
                forecasts.read_series(path, "净负荷", source_columns={"load": "新能源"})
            with self.assertRaisesRegex(ValueError, "净负荷"):
                forecasts.read_series(path, "净负荷", source_columns={"load": "净负荷"})
            path.write_text("时间,P1,P2,L0,E0\n2026-01-01 00:00,210,200,100,20\n"
                            "2026-01-01 01:00,230,200,110,20\n", encoding="utf-8")
            mapping = {"load": "L0", "renewable": "E0", "ahead": "P1", "realtime": "P2"}
            for name, expected in (("净负荷", [80, 90]), ("价差", [10, 30])):
                self.assertEqual(forecasts.read_series(path, name, source_columns=mapping)[0].tolist(), expected)
            path.write_text("时间,net_load (MW),net-load,load,新能源,光伏[kW],风电(kW·h),日前价格(元/kW·h)\n"
                            "2026-01-01 00:00,80,80,100,20,1000,2000,10\n"
                            "2026-01-01 01:00,90,90,110,20,2000,3000,20\n", encoding="utf-8")
            data = read_table(path)
            self.assertEqual(data["load"].tolist(), [100, 110])
            self.assertEqual(data["solar"].tolist(), [1, 2])
            self.assertEqual(data["ahead"].tolist(), [10000, 20000])
            self.assertEqual(data.attrs["energy_columns"], {"wind"})


class ForecastTest(unittest.TestCase):
    def test_the_baselines_forecast_from_the_past_alone(self):
        values = np.arange(8 * 24, dtype=float)
        np.testing.assert_array_equal(forecasts.forecast(values, 24, 24, "daily", 24, 1), np.arange(24, dtype=float))
        np.testing.assert_array_equal(forecasts.forecast(values, 7 * 24, 24, "weekly", 24, 1), np.arange(24, dtype=float))
        np.testing.assert_array_equal(forecasts.forecast(values, 24, 24, "persistence", 24, 1), np.full(24, 23.0))

    def test_the_back_test_counts_what_each_baseline_got_wrong(self):
        values = table(12)["ahead"].to_numpy()
        results, origins = forecasts.backtest(values, 24, 24, 1, ["persistence", "daily", "weekly"])
        foreseen, actual = results["weekly"]
        # The table repeats every day, so the week before is exactly right.
        self.assertEqual(np.abs(foreseen - actual).max(), 0)
        self.assertEqual(foreseen.shape, (5, 24))
        score = forecasts.metrics(foreseen - actual, actual)
        self.assertEqual((score["mae"], score["mape"], score["bias"]), (0, 0, 0))
        self.assertEqual(forecasts.covered(np.abs(foreseen - actual), origins, 90), 1.0)
        # Persistence is wrong wherever the price moves.
        foreseen, actual = results["persistence"]
        self.assertGreater(np.abs(foreseen - actual).mean(), 50)
        with self.assertRaises(ValueError):
            forecasts.backtest(values[:5 * 24], 24, 24, 14, ["daily"])

    def test_multi_day_forecasts_never_read_observations_after_the_origin(self):
        values = np.arange(16 * 24, dtype=float)
        at = 8 * 24
        changed = values.copy()
        changed[at:] += 10000
        for model in ("daily", "weekly", "persistence"):
            np.testing.assert_array_equal(forecasts.forecast(values, at, 8 * 24, model, 24, 3),
                                          forecasts.forecast(changed, at, 8 * 24, model, 24, 3))

    def test_prediction_intervals_skip_unobserved_parts_of_earlier_windows(self):
        errors = np.asarray([[1, 1, 1, 1], [100, 100, 100, 100], [10, 10, 10, 10]])
        self.assertIsNone(forecasts.covered(errors[:2], np.array([8, 10]), 90))
        self.assertEqual(forecasts.covered(errors, np.array([8, 10, 12]), 90), 0.0)

    def test_prediction_interval_matches_quantiles_on_irregular_overlapping_windows(self):
        random = np.random.default_rng(912)
        origins = np.cumsum(random.integers(2, 12, size=240))
        errors = random.integers(0, 40, size=(len(origins), 24))
        for nominal in (25, 50, 80, 90, 95):
            with self.subTest(nominal=nominal):
                within = []
                for error, origin in zip(errors, origins):
                    earlier = errors[origins + 24 <= origin]
                    if len(earlier):
                        within.append(error <= np.quantile(earlier, nominal / 100))
                self.assertEqual(forecasts.covered(errors, origins, nominal), np.mean(within))

    def test_partial_day_export_starts_after_the_last_interval(self):
        with tempfile.TemporaryDirectory() as folder:
            path, output = Path(folder) / "price.csv", Path(folder) / "forecast.csv"
            source = table(12).iloc[:11 * 24 + 6]
            source.rename(columns={"ahead": "日前价格", "realtime": "实时价格"}).to_csv(path, index_label="时间")
            with patch.object(sys, "argv", ["forecasts.py", str(path), "--train", "2", "--horizon", "4",
                                            "--out", str(output)]), contextlib.redirect_stdout(io.StringIO()):
                forecasts.main()
            result = pd.read_csv(output, parse_dates=["time"])
            self.assertEqual(result["time"].iloc[0], source.index[-1] + pd.Timedelta(hours=1))
            self.assertEqual(result["forecast"].tolist(), SHAPE[6:10].tolist())

    def test_a_percentage_error_is_not_given_where_a_price_crosses_zero(self):
        score = forecasts.metrics(np.array([1.0, -1.0]), np.array([0.0, 5.0]))
        self.assertIsNone(score["mape"])
        self.assertEqual(score["bias"], 0)

    def test_trailing_empty_rows_keep_forecasts_after_the_source_grid(self):
        with tempfile.TemporaryDirectory() as folder:
            path, output = Path(folder) / "prices.csv", Path(folder) / "forecast.csv"
            source = table(12)[["ahead"]].rename(columns={"ahead": "日前价格"})
            source.iloc[-2:] = np.nan
            source.to_csv(path, index_label="时间")
            out = io.StringIO()
            with patch.object(sys, "argv", ["forecasts.py", str(path), "--train", "2", "--horizon", "4",
                                            "--out", str(output)]), contextlib.redirect_stdout(out):
                forecasts.main()
            result = pd.read_csv(output, parse_dates=["time"])
            self.assertEqual(result["time"].iloc[0], source.index[-1] + pd.Timedelta(hours=1))
            self.assertIn("表尾目标有缺测", out.getvalue())
            self.assertIn("逐日回放 4 个窗口", out.getvalue())
            self.assertIn("实际覆盖率 100.0%", out.getvalue())

    def test_gate_separates_history_from_tomorrow_and_ignores_future_price_values(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            path, output, replay = base / "价格.csv", base / "预测.csv", base / "回放.csv"
            data = table(32)[["ahead"]].rename(columns={"ahead": "日前价格"})
            data.loc["2026-11-12 10:00":] = 0.4  # includes today's later slots and the entire target day
            data.to_csv(path, index_label="时间")
            args = ["forecasts.py", str(path), "--train", "2", "--horizon", "24",
                    "--last-observed", "2026-11-12 09:00", "--start", "2026-11-13 00:00",
                    "--out", str(output), "--replay-out", str(replay)]
            with patch.object(sys, "argv", args), contextlib.redirect_stdout(io.StringIO()):
                forecasts.main()
            expected = pd.read_csv(output)
            self.assertTrue(expected["time"].iloc[0].startswith("2026-11-13"))
            np.testing.assert_allclose(expected["forecast"], SHAPE)
            history = pd.read_csv(replay, parse_dates=["观测截至", "目标开始", "目标结束"])
            self.assertTrue((history["观测截至"].dt.hour == 9).all())
            self.assertTrue((history["目标开始"] - history["观测截至"] == pd.Timedelta(hours=15)).all())
            self.assertLessEqual(history["目标结束"].max(), pd.Timestamp("2026-11-12 09:00"))
            # On Nov 10 at 09:00 the Nov 9 delivery is known, Nov 10 is still open.
            self.assertEqual(history["观测截至"].tolist(), [pd.Timestamp("2026-11-10 09:00")])
            self.assertEqual(history["当时已完成窗口数"].tolist(), [1])

    def test_rolling_selection_matches_manual_finished_windows_across_a_holiday_gap(self):
        rand = np.random.default_rng(37)
        origins = np.array([10, 12, 14, 16, 19, 22, 31, 33])
        actual = rand.normal(size=(len(origins), 4))
        results = {m: (rand.normal(size=actual.shape), actual) for m in ("a", "b", "c")}
        ix, winners, residuals, width = forecasts.replay(results, origins, 90, gap=3)
        self.assertEqual(ix.tolist(), [4, 5, 6, 7])
        for j, origin in enumerate(ix):
            history = origins + 4 + 3 <= origins[origin]
            loss = [np.abs(pred[history] - actual[history]).mean() for pred, _ in results.values()]
            selected = list(results.values())[int(np.argmin(loss))][0]
            self.assertEqual(winners[j], np.argmin(loss))
            np.testing.assert_allclose(residuals[j], selected[origin] - actual[origin])
            self.assertAlmostEqual(width[j], np.quantile(np.abs(selected[history] - actual[history]), 0.9))


class BacktestTest(unittest.TestCase):
    def test_batched_dispatch_preserves_day_boundaries_at_ties_and_negative_prices(self):
        prices = np.array([[10, 10, 10, 10], [-100, 0, 100, 0], [100, 0, -100, 0]] * 51, dtype=float)
        daily = backtest.storage_days(prices, 1, 100, 200, 100)
        self.assertEqual(len(daily), len(prices))
        self.assertEqual([row["value"] for row in daily], [0, 20000, 20000] * 51)
        self.assertEqual([row["charged"] for row in daily], [0, 100, 100] * 51)
        self.assertEqual([row["cycles"] for row in daily], [0, .5, .5] * 51)

    def test_the_spread_and_the_sweep(self):
        ahead, realtime = np.array([300.0, 300.0]), np.array([400.0, 200.0])
        gap = backtest.spread(ahead, realtime)
        self.assertEqual((gap["mean"], gap["ahead_above"]), (0.0, 0.5))
        load = np.array([10.0, 10.0])
        plain = backtest.sweep(ahead, realtime, load, [0.0, 1.0], 0.0, 0.0, 0.1).set_index("ratio")
        # All real-time: 10 × 400 + 10 × 200; all day-ahead: 2 × 10 × 300; each is the mean of the two intervals.
        self.assertEqual(plain.loc[0.0, "cost"], 3000.0)
        self.assertEqual(plain.loc[1.0, "cost"], 3000.0)
        dearer = backtest.sweep(ahead, np.array([400.0, 400.0]), load, [0.0, 1.0], 0.0, 0.0, 0.1).set_index("ratio")
        self.assertEqual((dearer.loc[0.0, "cost"], dearer.loc[1.0, "cost"]), (4000.0, 3000.0))
        assessed = backtest.sweep(ahead, realtime, np.array([100.0, 100.0]), [0.8], 0.1, 400.0, 0.1).set_index("ratio")
        # A fifth short of the load: a tenth beyond the band, at 400 × 10%.
        self.assertEqual(assessed.loc[0.8, "assessment"], 400.0)

    def test_the_best_share_follows_the_prices(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "t.csv"
            for day_ahead, real, best, cost in ((100.0, 400.0, "1.00", "100000.00"), (500.0, 400.0, "0.00", "400000.00")):
                frame = table(3, ahead=np.full(72, day_ahead), realtime=np.full(72, real))
                frame.rename(columns={"ahead": "日前价格", "realtime": "实时价格"}).to_csv(path, index_label="时间")
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    sys.argv = ["backtest.py", str(path), "--load", "1000"]
                    backtest.main()
                self.assertIn(f"表里最省的比例是 {best}，日均 {cost} 元", out.getvalue())
                self.assertIn("| 0.50 |", out.getvalue())

    def test_the_battery_bound_is_the_best_a_day_can_hold(self):
        prices = np.array([100.0] * 8 + [1000.0] * 8 + [100.0] * 8)
        bound = backtest.storage_bound(prices, 1.0, 100.0, 400.0, 100.0)
        # 400 MWh bought at 100 and sold at 1000, the power allowing that in four hours either way.
        self.assertAlmostEqual(bound["value"], 360000.0, places=0)
        self.assertAlmostEqual(bound["cycles"], 1.0, places=2)
        lossy = backtest.storage_bound(prices, 1.0, 100.0, 400.0, 50.0)
        self.assertTrue(0 < lossy["value"] < 360000.0)
        self.assertAlmostEqual(lossy["discharged"], lossy["charged"] * .25)
        self.assertAlmostEqual(lossy["cycles"], lossy["charged"] * .5 / 400)
        weak = backtest.storage_bound(prices, 1.0, 10.0, 400.0, 100.0)
        # Ten megawatts move but 80 MWh in the eight cheap hours, and as much out in the dear ones.
        self.assertAlmostEqual(weak["value"], 80 * (1000 - 100), places=0)
        capped = backtest.storage_bound(prices, 1.0, 4.0, 400.0, 90.0)
        self.assertEqual(capped["value"], 0.0)

    def test_signed_full_capacity_move_and_neutral_price_ties(self):
        hourly = np.array([0., 100.] * 48)
        exact = backtest.storage_bound(hourly, .25, 10, 98, 98, 40)
        self.assertAlmostEqual(exact["charged"], 120.)
        self.assertAlmostEqual(exact["value"], 11524.80)
        self.assertEqual(backtest.storage_bound(hourly, .25, 9.9999, 98, 98, 40)["value"], 0)
        full_cycle = np.array([100., 0.] + [100.] * 22)
        bound = backtest.storage_bound(full_cycle, 1, 100, 100, 100, 128)
        self.assertEqual((bound["charged"], bound["discharged"], bound["value"]), (100, 100, 10000))
        for price in (100., -100.):
            flat = backtest.storage_bound(np.full(24, price), 1, 100, 100, 100, 120)
            self.assertEqual((flat["value"], flat["cycles"]), (0, 0))

    def test_a_partial_end_labeled_day_does_not_receive_a_full_daily_volume(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "price.csv"
            hours = list(range(1, 25))
            rows = ["日期,时段,日前价格,实时价格"]
            rows += [f"2026-11-01,{hour:02}:00,100,400" for hour in hours]
            rows += [f"2026-11-02,{hour:02}:00,500,200" for hour in hours[:8]]
            path.write_text("\n".join(rows) + "\n", encoding="utf-8")
            out = io.StringIO()
            with patch.object(sys, "argv", ["backtest.py", str(path), "--load", "1000"]), contextlib.redirect_stdout(out):
                backtest.main()
            self.assertIn("排除 1 个价格不完整的交割日", out.getvalue())
            self.assertIn("表里最省的比例是 1.00，日均 100000.00 元", out.getvalue())

    def test_end_of_interval_midnight_excludes_missing_days_and_flags_a_coarse_grid(self):
        with tempfile.TemporaryDirectory() as folder:
            prices = Path(folder) / "period-end.csv"
            frame = table(3).drop(table(3).index[24:48])
            frame.index += pd.Timedelta(hours=1)
            frame.rename(columns={"ahead": "日前价格(元/MWh)", "realtime": "实时价格(元/MWh)"}).to_csv(prices, index_label="时间")
            args = ["backtest.py", str(prices), "--load", "100", "--time-label", "end", "--summary",
                    "--power", "4", "--capacity", "400", "--efficiency", "90"]
            for extra, message in (([], "无法表示充放循环"), (["--soc-levels", "120"], "120 档 SOC")):
                out = io.StringIO()
                with patch.object(sys, "argv", args + extra), contextlib.redirect_stdout(out):
                    backtest.main()
                self.assertIn("使用 2 个完整交割日", out.getvalue())
                self.assertIn("排除 1 个价格不完整的交割日", out.getvalue())
                self.assertIn(message, out.getvalue())
            roundtrip = io.StringIO()
            with patch.object(sys, "argv", args[:-2] + ["--roundtrip-efficiency", "81", "--soc-levels", "120"]), contextlib.redirect_stdout(roundtrip):
                backtest.main()
            self.assertEqual(roundtrip.getvalue(), out.getvalue())
            self.assertIn("往返效率 81%", roundtrip.getvalue())

    def test_weighted_daily_prices_match_interval_costs(self):
        with tempfile.TemporaryDirectory() as folder:
            price, output = Path(folder) / "price.csv", Path(folder) / "sweep.csv"
            frame = table(3).iloc[:60].copy()
            frame["ahead"] -= 175
            frame["load"] = np.arange(60) % 7
            headings = {"ahead": "日前价格(元/兆瓦时)", "realtime": "实时价格(元/兆瓦时)", "load": "负荷(MW)"}
            frame.rename(columns=headings).to_csv(price, index_label="时间")
            arguments = ["backtest.py", str(price), "--load", "1000", "--band", "0.1", "--assess-price", "400",
                         "--assess-rate", "0.1", "--ratio-max", "1.3", "--out", str(output)]
            with patch.object(sys, "argv", arguments), contextlib.redirect_stdout(io.StringIO()):
                backtest.main()
            result = pd.read_csv(output, index_col="ratio")
            expected = []
            for part in (frame.iloc[:24], frame.iloc[24:48]):
                loads = (part["load"] / part["load"].sum() * 1000).to_numpy()
                costs = backtest.sweep(part["ahead"].to_numpy(), part["realtime"].to_numpy(), loads,
                                       result.index, 0.1, 400, 0.1)
                expected.append(costs.set_index("ratio").to_numpy() * 24)
            np.testing.assert_allclose(result.to_numpy(), np.mean(expected, axis=0), rtol=1e-10, atol=1e-8)
            frame.loc[frame.index[3], "load"] = np.nan
            frame.rename(columns=headings).to_csv(price, index_label="时间")
            with (patch.object(sys, "argv", arguments), contextlib.redirect_stdout(io.StringIO()),
                  contextlib.redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit)):
                backtest.main()
            self.assertIn("负荷含缺测", stderr.getvalue())


class ExportTest(unittest.TestCase):
    def test_forecasts_and_backtests_preserve_existing_output(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "price.csv"
            table().rename(columns={"ahead": "日前价格", "realtime": "实时价格"}).to_csv(source, index_label="时间")
            contents = source.read_bytes()
            for tool, args in ((forecasts, ["--horizon", "24", "--train", "2"]), (backtest, ["--load", "1000"])):
                with self.subTest(tool=tool.__name__):
                    source.write_bytes(contents)
                    stderr = io.StringIO()
                    with (patch.object(sys, "argv", [tool.__name__, str(source), *args, "--out", str(source)]),
                          contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr),
                          self.assertRaises(SystemExit) as result):
                        tool.main()
                    self.assertNotEqual(result.exception.code, 0)
                    self.assertIn("已存在", stderr.getvalue())
                    self.assertEqual(source.read_bytes(), contents)


if __name__ == "__main__":
    unittest.main()
