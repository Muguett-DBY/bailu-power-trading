"""Independent hand calculations at business boundaries. Never talks to an exchange."""

import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import desk
from trading import examples, province_examples
from trading.book import Book


class DeskTest(unittest.TestCase):
    def run_book(self, data, task, name="批次", **options):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / name
        desk.save(path, data)
        with Book(path) as book:
            return desk.TASKS[task][1](book, **options)

    def test_excel_percentages_and_exported_ranges_preserve_the_trade_book(self):
        from openpyxl import load_workbook

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "窗口.xlsx"
            desk.save(path, examples.rolling())
            wb = load_workbook(path)
            # Same meaning as 95, 102 and 100 entered as plain numbers.
            wb["参数"]["B12"] = 0.95
            wb["参数"]["B12"].number_format = "0.0%"
            wb["参数"]["B13"] = "102％"
            wb["回执"]["I2"] = 1
            wb["回执"]["I2"].number_format = "0%"
            wb["回执"]["I3"] = "100%"
            wb["回执"]["I4"].number_format = '0"%"'
            wb.save(path)
            with Book(path) as book:
                report = desk.TASKS["roll"][1](book)
                self.assertEqual(report.summary["固定价持仓(MWh)"], 720)
                self.assertEqual(report.summary["上限余量扣在途(MWh)"], D("-15.6"))
                self.assertEqual(report.summary["下限余量(MWh)"], 36)
                # Simulate a market exporter that under-reports the used range.
                book.workbook["回执"]._max_row = 2
                self.assertEqual(len(list(book.rows("回执"))), 75)

    def test_beijing_sign_selects_formula_and_zero_contract_changes_only_the_allocation_rate(self):
        data = province_examples.beijing()
        out = self.run_book(data, "bj-fund", "三户.xlsx")
        self.assertEqual([r[9] for r in out.sheets["偏差核价"][1:]], [D("428.4"), D("351.5"), 462])
        self.assertEqual([r[6] for r in out.sheets["差额分摊"][1:]], [810, 1280, 640])
        self.assertEqual(out.summary["全市F(MWh)"], 273)
        self.assertEqual(out.sheets["差额分摊"][3][8], 20)
        data["参数"][-2] = "全市用户侧费用(元)", 898700
        data["主体偏差"][-1] = ("丙", "批发用户", 0, 100, "", "", "模拟")
        out = self.run_book(data, "bj-fund")
        self.assertIsNone(out.sheets["偏差核价"][3][9])
        self.assertEqual([r[6] for r in out.sheets["差额分摊"][1:]], [-100, -800, -400])
        self.assertEqual(out.summary["M减逐户分摊尾差(元)"], 0)

    def test_beijing_one_firm_must_not_take_the_whole_fund(self):
        data = province_examples.beijing()
        data["主体偏差"] = data["主体偏差"][:2]
        data["参数"][5] = ("分摊范围", "部分主体")
        out = self.run_book(data, "bj-fund")
        self.assertIsNone(out.sheets["差额分摊"][1][6])
        data["参数"].append(("公示F(MWh)", 273))
        data["参数"][2] = "账期", "2026-06"
        data["参数"][6] = "京津唐月度竞价出清价(元/MWh)", 420
        out = self.run_book(data, "bj-fund")
        self.assertEqual(out.sheets["偏差核价"][1][9], 462)
        self.assertEqual(out.sheets["差额分摊"][1][6], 810)
        self.assertFalse(out.alerts)

    def test_jiangxi_sign_uses_three_denominators_and_only_new_mechanism(self):
        data = province_examples.jiangxi_sign()
        user, coal = self.run_book(data, "jx-sign").sheets["三项核验"][1:]
        self.assertEqual((user[2], user[6], user[7], user[11], user[16]), (7100, 100, 8500, 0, 50))
        self.assertEqual((coal[6], coal[11], coal[16]), (0, 100, 0))
        data["签约快照"][2] = (*data["签约快照"][2][:-2], 50, "模拟")
        with self.assertRaisesRegex(ValueError, "燃煤"):
            self.run_book(data, "jx-sign")

    def test_jiangxi_renewables_distinguish_battery_exemption_and_revision(self):
        data = province_examples.jiangxi_renewable()
        out = self.run_book(data, "jx-renew", "风电.xlsx")
        self.assertEqual([out.summary[k] for k in ("正考核(MWh)", "负考核(MWh)", "所列日电费试算(元)")], [1, 1, 420])
        data["参数"][3] = ("账期", "2026-12")
        data["参数"][-1] = ("电费系数K", 1)
        for i, row in enumerate(data["出力"][1:], 1):
            data["出力"][i] = ("2026-12-12", *row[1:6], "计入", row[-1])
        self.assertEqual(self.run_book(data, "jx-renew").summary["所列日电费试算(元)"], 2100)
        data["出力"].pop(96)
        with self.assertRaisesRegex(ValueError, "24:00"):
            self.run_book(data, "jx-renew")

    def test_jiangxi_standard_nets_before_daily_floor_and_preserves_negative_adjustment(self):
        data = province_examples.jiangxi_standard()
        rows = data["省内合约"]
        rows.extend([("2027-01-13", *r[1:]) if r[1] != 1 else ("2027-01-13", 1, 100, 90, *r[4:]) for r in rows[1:]])
        out = self.run_book(data, "jx-standard")
        self.assertEqual([r[1:3] for r in out.sheets["日回收"][1:]], [(500, 500), (-1500, 0)])
        self.assertEqual([r[8] for r in out.sheets["分时标准值"][1:5]], [70, 110, -5, 0])
        self.assertEqual(out.summary["已核日回收合计(元)"], 500)
        data["参数"][5] = ("类型", "燃煤机组")
        for i, row in enumerate(rows[1:], 1):
            tag = {1: "正常", 2: "停备", 3: "检修调整"}.get(row[1], "正常")
            rows[i] = (*row[:4], 0, *row[5:8], tag, row[-1])
        out = self.run_book(data, "jx-standard")
        self.assertEqual(out.sheets["分时标准值"][2][8], 130)
        self.assertEqual(out.sheets["分时标准值"][3][15], 0)
        self.assertEqual(out.summary["已核日回收合计(元)"], 0)

    def test_jiangxi_retail_does_not_infer_cap_or_drop_meter_balancing(self):
        data = province_examples.jiangxi_retail()
        a, b = self.run_book(data, "jx-retail", "零售.xlsx").sheets["套餐对比"][1:]
        self.assertEqual(a[9:16], (203520, 203520, 188160, 203520, 660, 20, 204200))
        self.assertEqual(b[6], 4)
        self.assertIsNone(b[15])
        data["套餐"][1] = ("乙", "基准浮动", "", "", "", 0, "", "无", "", 0, "模拟")
        with self.assertRaisesRegex(ValueError, "选购范围"):
            self.run_book(data, "jx-retail")
        data["参数"][5] = ("用户类别", "城市轨道交通")
        self.assertEqual(self.run_book(data, "jx-retail").sheets["套餐对比"][1][15], 192660)
        data["参数"][7] = ("月抄表量(MWh)", 520)
        cases = self.run_book(data, "jx-retail")
        self.assertIsNone(cases.sheets["套餐对比"][1][15])
        self.assertIn("分时修正", cases.alerts[0][2])
        data["参数"][-1] = ("月差处理", "逾期未提供修正")
        self.assertEqual(self.run_book(data, "jx-retail").sheets["套餐对比"][1][15], 205200)

    def test_contract_curve_preserves_monthly_slots_and_locates_a_zero_net_swap(self):
        data = examples.profile()
        out = self.run_book(data, "profile")
        self.assertEqual(out.summary["月净差(MWh)"], 0)
        self.assertEqual(out.summary["逐点绝对差(MWh)"], 4)
        self.assertEqual((out.sheets["差异分布"][16][12], out.sheets["差异分布"][16][19]), ("多", "少"))
        self.assertEqual([r[1:] for r in out.sheets["差异点"][1:]], [
            ("12:00", 40, 42, 2, "下发曲线!373"), ("19:00", 40, 38, -2, "下发曲线!380")])
        data["下发曲线"].pop()
        with self.assertRaisesRegex(ValueError, "24:00"):
            self.run_book(data, "profile")
        del data["下发曲线"]
        data["局部修正"] = [("交割日", "时段", "系数", "依据"), ("2026-11-01", 1, 0, "检修")]
        out = self.run_book(data, "profile")
        self.assertTrue(all(r[1] == 1200 for r in out.sheets["逐时段"][1:]))
        self.assertEqual(out.sheets["分解明细"][1][2], 0)
        self.assertEqual(out.sheets["分解明细"][2][2], 40)

    def test_month_total_keeps_day_targets_and_zero_weight_slots(self):
        data = examples.weighted_month()
        out = self.run_book(data, "profile", "月度.xlsx")
        rows = out.sheets["分解明细"][1:]
        self.assertEqual(len(rows), 28 * 48)
        self.assertEqual(sum(r[2] for r in rows), D("12000.01"))
        self.assertEqual(out.sheets["逐日"][3][1], 0)
        self.assertEqual(rows[3*48+12][2], 0)
        self.assertEqual(out.sheets["逐日"][4][1], out.sheets["逐日"][5][1])
        self.assertTrue(all(r[2] % D(".01") == 0 for r in rows))
        data["日历"].pop()
        with self.assertRaisesRegex(ValueError, "2026-02-28"):
            self.run_book(data, "profile")

    def test_guangxi_settles_per_slot_and_adds_pass_through_outside_the_cap(self):
        data = province_examples.guangxi_retail()
        out = self.run_book(data, "gx-retail")
        self.assertEqual(out.highlights["方案应付(元)"], {"甲": 98040, "乙": 97320, "丙": 97520, "丁": 97720})
        self.assertEqual(out.sheets["方案对比"][2][3:6], (45, 15, 40))
        self.assertEqual(out.sheets["逐段核对"][24 + 12][11], 392)
        data["套餐"] = data["套餐"][:2]
        data["分时价量"][1] = (1, 10, -400, "", "", "模拟负价")
        with self.assertRaisesRegex(ValueError, "已核上下限"):
            self.run_book(data, "gx-retail")
        data["分时约定"] = [("方案", "时段", "浮动价(元/MWh)", "已核下限(元/MWh)", "已核上限(元/MWh)", "依据"),
                            ("甲", 1, -12, -408, -392, "模拟约定")]
        self.assertEqual(self.run_book(data, "gx-retail").sheets["逐段核对"][1][11], -408)

    def test_guangxi_shortfalls_are_not_added_and_price_gap_picks_one_side(self):
        data = province_examples.guangxi_sign()
        out = self.run_book(data, "gx-sign")
        self.assertEqual(out.sheets["用电侧"][1][9:13], (30, 50, D("1.1"), 2200))
        self.assertEqual(out.sheets["用电侧"][2][9:13], (0, 50, D("1.05"), 2100))
        self.assertEqual(out.summary["煤电月度回收(元)"], 0)
        self.assertEqual(out.summary["其中本月分摊(元)"], 40000)
        data["参数"][6] = ("发电侧日前均价(元/MWh)", 450)
        out = self.run_book(data, "gx-sign")
        self.assertEqual(out.summary["煤电月度回收(元)"], 12600)
        self.assertEqual(out.summary["用电侧月度回收(元)"], 0)
        del data["用电签约"], data["煤电签约"]
        data["参数"] = [r for r in data["参数"] if "加权均价" not in r[0] and "日前" not in r[0]]
        self.assertEqual(self.run_book(data, "gx-sign").summary["煤电全年考核(元)"], 480000)

    def test_guangxi_extra_uses_confirmed_annual_shortage_and_separates_credit_types(self):
        data = province_examples.guangxi_credit()
        data["凭证"].append(("C", "现金保证金", "2027-01-01", "2027-12-31", 100000, "已确认"))
        out = self.run_book(data, "credit")
        self.assertEqual(out.summary["最大缺口(元)"], 100000)
        self.assertEqual(out.summary["试算要求(元)"], 3100000)
        self.assertEqual({a[2] for a in out.alerts}, {"地方保险比例", "广西凭证形式", "保障额度缺口"})
        data["参数"][-1] = ("核定年度签约缺额(MWh)", 0)
        data["凭证"][1:] = [("G", "履约保函", "2027-01-01", "2027-12-31", 2100000, "已确认"),
                          ("I", "履约保险", "2027-01-01", "2027-12-31", 900000, "已确认")]
        self.assertEqual(self.run_book(data, "credit").alerts, [])

    def test_shandong_hourly_replay_caps_after_penalty_but_before_green(self):
        data = province_examples.shandong_retail()
        out = self.run_book(data, "sd-retail")
        self.assertEqual(out.alerts, [])
        self.assertEqual(out.summary["月用电量(MWh)"], 780)
        self.assertEqual(out.summary["触发封顶数"], 1)
        self.assertEqual(out.summary["本曲线套餐费用最低"], "丙")
        _, fixed, daily, monthly, reference = out.sheets["月度比价"]
        # Peak demand is three times higher in the second half. The same hour
        # has a 600 RMB/MWh arithmetic mean but a 745 load-weighted mean.
        self.assertEqual(fixed[2:11], (295200, 2700, 297900, 296000, 1900, 296000, 300, 296300, 45))
        self.assertEqual((daily[2], monthly[2], reference[2]), (288960, 283380, 289740))
        self.assertEqual(out.sheets["解约金"][1][7:9], (24000, 20000))
        row = data["方案"][1]
        data["方案"][1] = (*row[:16], "否", "", *row[18:])
        conflict = self.run_book(data, "sd-retail")
        self.assertEqual(conflict.alerts[0][2], "年度封顶选择冲突")
        self.assertNotIn("本曲线套餐费用最低", conflict.summary)
        data["小时用电"].pop()
        with self.assertRaisesRegex(ValueError, "缺 1 个时段"):
            self.run_book(data, "sd-retail")

    def test_shandong_termination_before_first_settlement_and_unresolved_zero_charge(self):
        data = province_examples.shandong_retail()
        data = {k: data[k] for k in ("参数", "解约试算")}
        data["解约试算"][1:] = [("一", 12, 0, 0, 2, "是", 5000, 20000, "原件!A1"),
                           ("二", 12, 2, 0, 2, "否", 5000, 20000, "原件!A2")]
        out = self.run_book(data, "sd-retail")
        self.assertEqual(out.sheets["解约金"][1][8], 12500)
        self.assertIsNone(out.sheets["解约金"][2][8])
        self.assertEqual(out.alerts[0][1], "解约试算!3")

    def test_user_bill_separates_mix_from_volume_and_verifies_both_tariff_periods(self):
        data = examples.bill()
        report = self.run_book(data, "bill", "两期.xlsx")
        self.assertEqual(report.alerts, [])
        result = report.summary
        self.assertEqual([result[k] for k in ("费用变动(元)", "电量影响(元)", "分时结构影响(元)", "分时单价影响(元)",
                                             "同名其他费用影响(元)", "分解核对差(元)")], [6650, -4000, 11000, 1300, -1650, 0])
        self.assertEqual([r[6] for r in report.sheets["输配复算"][1:]], [20650, 20160, 18450, 20790])
        self.assertTrue(all(r[-1].endswith("#page=1") for r in report.sheets["输配复算"][1:]))
        # The signed bill difference is no evidence that each period tied.
        data["其他费用"].pop()
        data["账单"][2] = ("2026-08", "户01", "分时新规", 90000, 93160, "本期")
        report = self.run_book(data, "bill")
        self.assertIsNone(report.summary["分时结构影响(元)"])
        self.assertEqual(report.summary["不可比分时影响(元)"], 8300)
        self.assertEqual(report.summary["未列差额绝对值合计(元)"], 1080)
        self.assertEqual(report.summary["分解核对差(元)"], 0)
        self.assertEqual({r[2] for r in report.alerts}, {"不可比分时", "单边费用", "未列差额"})

    def test_billing_splits_do_not_assume_missing_rows_or_tariffs_are_zero(self):
        data = examples.bill()
        data["账单"].append(("2026-08", "户02", "单一时段", 0, 87, "单边"))
        data["其他费用"].append(("2026-08", "户02", "基本电费", 87, "新户"))
        data["电能量"][3] = ("2026-08", "户01", "峰", 40000, "0.82", 32799, "示例")
        result = self.run_book(data, "bill").summary
        self.assertEqual([result[k] for k in ("费用变动(元)", "单边账单影响(元)", "分时复算差影响(元)",
                                             "未列差额影响(元)", "分解核对差(元)")], [6737, 87, -1, 1, 0])
        rows = data["输配明细"]
        rows[1:] = [("2025-03", "户甲", "1", "基本电费", "上海电网", "", "两部制", "", "10kV", "需量",
                     1000, "kW·月", "0.9", 36000, "示例", "行1")]
        result = self.run_book(data, "tariff").summary
        self.assertEqual(result["输配待定位行"], 1)
        self.assertIsNone(result["已匹配行账单减复算(元)"])

    def test_spot_price_scales_each_fee_and_holdback_in_physical_order(self):
        data = province_examples.path()
        data["通道"][1:] = reversed(data["通道"][1:])
        result = self.run_book(data, "path", "模拟省间.xlsx")
        self.assertEqual(result.summary["受端(MWh)"], 25)
        self.assertEqual(result.summary["折至送端(MW)"], D("103.071532"))
        # Recover the upstream price independently by working back from the buyer.
        expected = ((500 - 10) * D(".99") - 20) * D(".98")
        self.assertEqual(result.summary["折至送端价(元/MWh)"], expected)
        self.assertEqual(result.summary["卖方节点价差(元/MWh)"], D("-4.202"))
        self.assertEqual(result.alerts[0][1], "买方报价!2")
        inputs = data["通道"][1]
        data["通道"][1] = (*inputs[:5], "是", *inputs[6:])
        with self.assertRaisesRegex(ValueError, "已含网损"):
            self.run_book(data, "path")
        data["通道"][1] = (*inputs[:3], "甲", *inputs[4:])
        with self.assertRaisesRegex(ValueError, "首尾相接"):
            self.run_book(data, "path")

    def test_huazhong_interpolation_respects_time_labels_and_needs_boundary(self):
        data = province_examples.interpolation()
        report = self.run_book(data, "interpolate")
        self.assertEqual(report.summary["已比对点数"], 96)
        self.assertEqual([r[4] for r in report.sheets["插值复核"][28:33]], [0, 20, 40, 60, 80])
        self.assertEqual([r[1] for r in report.alerts], ["下发曲线!32"])
        data["参数"][3] = ("时标", "起点")
        with self.assertRaisesRegex(ValueError, "时标"):
            self.run_book(data, "interpolate")
        del data["下发曲线"]
        report = self.run_book(data, "interpolate")
        self.assertEqual([r[4] for r in report.sheets["插值复核"][29:34]], [0, 20, 40, 60, 80])
        data["整点"].pop()
        with self.assertRaisesRegex(ValueError, "缺 12-09 00:00"):
            self.run_book(data, "interpolate")

    def test_quota_uses_rolling_base_and_channel_exclusions_before_pending_orders(self):
        data = province_examples.shandong_quota()
        report = self.run_book(data, "quota")
        self.assertEqual(report.summary["双边协商成交后余量(MWh)"], 200)
        self.assertEqual(report.summary["双边协商只增不减余量(MWh)"], -30)
        self.assertEqual(report.summary["挂牌只增不减余量(MWh)"], 0)
        self.assertEqual(len(report.alerts), 1)
        data["参数"][2] = ("限额方案", "自定净量比例")
        data["限额参数"] = [("交易方式", "限额乘数(%)", "剔除绿电", "剔除电网代理"),
                           ("双边协商", 20, "否", "否"), ("挂牌", 15, "是", "否")]
        report = self.run_book(data, "quota")
        self.assertEqual(report.summary["双边协商成交后余量(MWh)"], -60)
        self.assertEqual(report.summary["挂牌只增不减余量(MWh)"], 300)
        data["用电基数"].pop()
        with self.assertRaisesRegex(ValueError, "连续 12 个月"):
            self.run_book(data, "quota")

    def test_shandong_collateral_notes_two_windows_and_checks_the_tail(self):
        data = province_examples.shandong_credit()
        report = self.run_book(data, "credit")
        self.assertEqual(report.summary["试算要求(元)"], 2400000)
        self.assertEqual(report.summary["保障应覆盖至"], date(2028, 12, 31))
        self.assertEqual(report.summary["首次不足日"], date(2028, 12, 1))
        self.assertEqual(report.summary["按工作日推算"], date(2027, 2, 2))
        self.assertEqual(report.summary["地方文件推算"], date(2027, 2, 15))
        self.assertEqual(report.summary["优先提醒日"], date(2027, 2, 2))
        self.assertTrue({"文件时限不同", "新增保函比例", "地方保险比例", "凭证期限"} <= {r[2] for r in report.alerts})
        data["参数"].extend([("通知截止日", "2027-02-01"), ("通知依据", "模拟通知")])
        data["凭证"][2] = ("保险B", "履约保险", 960000, "2027-01-01", "2028-12-31", "已确认", "存量")
        data["凭证"][1] = ("保函A", "履约保函", 1440000, "2027-01-01", "2028-12-31", "已确认", "存量")
        report = self.run_book(data, "credit")
        self.assertEqual(report.summary["优先提醒日"], date(2027, 2, 1))
        self.assertNotIn("地方保险比例", [r[2] for r in report.alerts])
        self.assertEqual(report.summary["最大缺口(元)"], 0)

    def test_supply_recognized_quantity_not_forecast_coverage(self):
        data = examples.supply()
        state = self.run_book(data, "supply", "保供.xlsx")
        self.assertEqual(state.summary["按确认记录缺口(MWh)"], 4000)
        self.assertEqual(state.summary["认定量占基数(%)"], 66)
        self.assertEqual([r[-3] for r in state.sheets["签约认定"][1:]],
                         ["被新记录替代", "计入", "待认定，不冲减原确认量", "计入", "时点后"])
        data["参数"].pop()
        self.assertIsNone(self.run_book(data, "supply").summary["目标量(MWh)"])
        rows = data["认定清单"]
        rows.append(rows[1])
        with self.assertRaisesRegex(ValueError, "两条确认记录"):
            self.run_book(data, "supply")
        rows.pop()
        scope = "国家能源战略和规划跨省跨区"
        data["参数"] = [(k, v if k != "范围" else scope) for k, v in data["参数"] if k != "省内要求(%)"]
        data["参数"].append(("纳入规划的跨省跨区电量(kWh)", 60000000))
        rows[1:] = [(*r[:3], scope, *r[4:]) for r in reversed(rows[1:])]
        state = self.run_book(data, "supply")
        self.assertEqual(state.summary["要求(%)"], 100)
        self.assertEqual(state.summary["认定量(MWh)"], 56000)
        self.assertIn("合同期限", [r[2] for r in state.alerts])

    def test_rollup_is_flat_while_evening_exposure_is_not(self):
        data = examples.shift()
        forecast = self.run_book(data, "plan")
        self.assertEqual(forecast.summary["售电价差损益(元)"], 7200)
        self.assertEqual(forecast.summary["固定价多签(MWh)"], 40)
        self.assertEqual(forecast.summary["净合约覆盖率(%)"], 100)
        self.assertEqual(forecast.sheets["压力情景"][1][6], 12 * 500)
        actual = self.run_book(data, "close", "复盘.xlsx")
        self.assertEqual(actual.summary["售电价差损益(元)"], -4800)
        self.assertEqual(actual.summary["费用变动(元)"], 12000)
        self.assertEqual(actual.summary["预计价差损益(元)"], 7200)
        self.assertEqual(actual.summary["价差损益变化(元)"], -12000)
        self.assertEqual(actual.summary["情景中批零倒挂数"], 2)
        self.assertEqual(actual.summary["固定价少签(MWh)"], 40)
        self.assertEqual(actual.summary["决策回执未计入单数"], 1)
        self.assertEqual(actual.sheets["敞口区间"][1:],
                         [("多签", "11:00", "13:00", 40, -4000), ("少签", "18:00", "20:00", 40, 28000)])
        self.assertEqual(actual.alerts[0][2], "批零倒挂")
        intervals = actual.sheets["区间复盘"][1:]
        self.assertEqual([(r[0], r[1], r[-1]) for r in intervals if r[-1]],
                         [("11:00", "13:00", -4000), ("18:00", "20:00", -8000)])
        self.assertEqual(sum(r[-1] for r in intervals), actual.summary["价差损益变化(元)"])
        self.assertEqual(actual.highlights["复盘回执样本(单号/状态/首行)"]["未计入"][0][:2], ["待成交-002", "委托"])

    def test_flat_ownership_still_has_intraday_cost_and_income_changes(self):
        data = examples.shift()
        # 00:00–00:15 volume is completely hedged at the reference. A 2 MWh change in
        # day-ahead clearing and a retail price change still affect the final margin.
        row = data["实绩"][1]
        data["实绩"][1] = (*row[:4], 8, 380, 530, 380, 396)
        actual = self.run_book(data, "close")
        first = actual.sheets["区间复盘"][1]
        self.assertEqual(first[2:4], ("持平", 0))
        self.assertEqual(first[7:], (300, 300, -40, -340))
        self.assertEqual(actual.highlights["出清量影响绝对值最大点"]["区间"], "00:00–00:15")
        self.assertEqual(sum(r[7] for r in actual.sheets["区间复盘"][1:]), actual.summary["费用变动(元)"])

    def test_exported_matrix_and_detail_align_with_explicit_midnight_and_cutoffs(self):
        data = examples.exports()
        expected = self.run_book(examples.shift(), "close")
        report = self.run_book(data, "close", "横表.xlsx")
        self.assertEqual(report.summary, expected.summary)
        self.assertEqual(report.sheets["预测定位"][73][2], "用户负荷!R3C76")
        self.assertEqual(report.sheets["实绩定位"][-1][2], "出清和计量!R97C4")
        self.assertEqual(self.run_book(data, "close").summary, expected.summary)
        sheet = data["用户负荷"]
        old = sheet[0]
        sheet[0] = (*old[:-1], old[-2])
        with self.assertRaisesRegex(ValueError, "重复时段"):
            self.run_book(data, "plan")
        sheet[0] = old
        line = data["申报及价格情景"][1]
        data["申报及价格情景"].append((line[0], "2026-09-15 09:29", *line[2:]))
        with self.assertRaisesRegex(ValueError, "缺 95 点"):
            self.run_book(data, "plan")
        data["申报及价格情景"].pop()
        data["出清和计量"][-1] = (*data["出清和计量"][-1][:2], "00:15", *data["出清和计量"][-1][3:])
        with self.assertRaisesRegex(ValueError, "缺 1 点"):
            self.run_book(data, "close")

    def test_preflight_distinguishes_kw_kwh_expired_customers_and_omissions(self):
        data = examples.shift()
        rows = data["预测"]
        rows[0] = (*rows[0][:3], "预测量(kW)", "申报量(kWh)", *rows[0][5:])
        for n, row in enumerate(rows[1:], 1):
            rows[n] = (*row[:3], row[3]*4000, row[4]*1000, *row[5:])
        self.assertFalse(self.run_book(data, "check").alerts)
        rows[1] = (*rows[1][:4], 10_000_000, *rows[1][5:])
        customers = data["代理"]
        customers[1] = (*customers[1][:3], "2026-01-31", "是")
        customers.append(("新户", *customers[2][1:4], "否"))
        report = self.run_book(data, "check")
        alerts = {a[2] for a in report.alerts}
        self.assertTrue({"申报量纲", "缺省户号", "申报功率", "相邻变动"} <= alerts)
        self.assertEqual(len(report.sheets["代理变化"]), 3)
        rows.pop(92)
        with self.assertRaisesRegex(ValueError, "缺 1 点，序号 92"):
            self.run_book(data, "check")

    def test_zero_net_volume_preserves_spread_and_revisions_do_not_leak(self):
        data = examples.shift()
        day = data["预测"][1][0]
        receipts = data["回执"]
        receipts.extend([
            ("平仓", day, "2026-09-15 09:00", "成交", "卖出", 24, 1, 40, 400, 100),
            ("平仓", day, "2026-09-15 09:45", "撤销", "", "", "", "", "", ""),
        ])
        plan = self.run_book(data, "plan")
        self.assertEqual(plan.sheets["持仓"][1][5], 0)
        self.assertEqual(plan.sheets["电能量"][1][2], -200)
        actual = self.run_book(data, "close")
        self.assertEqual(actual.summary["后续成交与修订(元)"], 800)
        self.assertEqual(actual.summary["费用变动(元)"], 12800)
        data["预测"].append((day, "2026-09-15 09:31", 1, 99, 99, 99, 99, 0, 0, 0, 0))
        self.assertEqual(self.run_book(data, "plan").summary, plan.summary)

    def test_bid_segments_and_storage_efficiency(self):
        data = examples.battery()
        result = self.run_book(data, "check")
        self.assertFalse(result.alerts)
        self.assertEqual(result.summary["能量约束起始下界(MWh)"], 30)
        data["储能"][12] = (*data["储能"][12][:3], 98, 1)
        data["报价"][2] = (*data["报价"][2][:4], 32, D("280.01"))
        faults = {r[2] for r in self.run_book(data, "check").alerts}
        self.assertTrue({"分段功率", "报价倒序", "限价或步长", "同时充放", "充放电功率", "SOC越界", "期末SOC"} <= faults)

    def test_tianjin_retail_contract_cap_and_wholesale_signs(self):
        data = province_examples.tianjin()
        result = self.run_book(data, "tj-retail")
        income = 400 * 358 * D("1.01") + 650 * 361
        cost = 350000 + 54 * D("367.2") - 4 * 343
        self.assertEqual(result.summary["电能量交易损益(元)"], income - cost)
        self.assertEqual(result.sheets["零售"][1][5:9], (20, 358, D("7.16"), D("2004.80")))
        data["零售"][1] = (*data["零售"][1][:5], 25, *data["零售"][1][6:])
        zero = self.run_book(data, "tj-retail").sheets["零售"][1]
        self.assertEqual(zero[11], 680 * D("3.58"))
        self.assertIsNone(zero[9])
        self.assertEqual(result.sheets["最大供电量"][1][5], 744 - 700 - 25)
        data["零售"][1] = (*data["零售"][1][:-1], 50)
        self.assertIn("最大供电量", {a[2] for a in self.run_book(data, "tj-retail").alerts})
        data["零售"][1] = (*data["零售"][1][:7], 0, 0, *data["零售"][1][9:])
        with self.assertRaisesRegex(ValueError, "至少一项大于零"):
            self.run_book(data, "tj-retail")

    def test_hourly_green_splits_either_side_before_settling_each_contract(self):
        data = province_examples.hourly_green()
        out = self.run_book(data, "tj-hourly", "成交.xlsx")
        self.assertEqual([out.summary[key] for key in ("合同电量(MWh)", "环境核量(MWh)", "环境价值(元)",
                                                      "发电赔用户(元)", "用户赔发电(元)")], [48, 42, 259, 12, 7])
        first = out.sheets["逐时核对"][1]
        self.assertEqual(first[6:12], (6, 3, 3, 3, 3, 3))
        self.assertEqual(first[15:17], (6, 6))
        self.assertEqual(out.highlights["已核单笔最大缺口"]["计量行"], ["逐时计量!2", "逐时计量!4"])
        data["逐时计量"].pop()
        partial = self.run_book(data, "tj-hourly")
        self.assertNotIn("环境核量(MWh)", partial.summary)
        self.assertEqual(partial.sheets["计量缺口"][1][1:], ("19:00", "用电", "B", 4))
        data["逐时计量"].append(data["逐时计量"][1])
        with self.assertRaisesRegex(ValueError, "计量重复"):
            self.run_book(data, "tj-hourly")

    def test_hourly_green_prorates_across_months_before_rounding(self):
        data = province_examples.hourly_green()
        data["小时合同"][1:] = [("H1", "甲", "风场", "A", "2026-11-30", "2026-12-02", "否", 9, 2, "回执1")]
        data["分时成交"][1:] = [("H1", i, int(i == 24)) for i in range(1, 25)]
        data["逐时计量"] = [("交割日", "时段", "侧", "编号", "电量(kWh)"),
                        *((f"2026-12-0{day}", "24:00", side, who, 400)
                          for day in (1, 2) for side, who in (("发电", "甲"), ("用电", "A")))]
        out = self.run_book(data, "tj-hourly")
        self.assertEqual(out.summary["环境价值(元)"], 6)
        self.assertEqual(out.summary["环境核量(MWh)"], D("0.666666666667"))
        self.assertEqual(out.alerts[0][2], "取整尾差")
        data["分时成交"].pop()
        with self.assertRaisesRegex(ValueError, "24:00"):
            self.run_book(data, "tj-hourly")
        data["小时合同"][1] = (*data["小时合同"][1][:6], "是", 9, 2, "回执1")
        with self.assertRaisesRegex(ValueError, "第五条"):
            self.run_book(data, "tj-hourly")

    def test_mechanism_deductions_and_green_double_allocation(self):
        data = province_examples.shandong()
        result = self.run_book(data, "sd-mechanism")
        self.assertEqual(result.sheets["差价结算"][1][8], 7000)
        self.assertEqual(result.sheets["差价结算"][2][7:10], (280, 200, 0))
        self.assertEqual(result.summary["差价电费(元)"], 384300 - 4000)
        data = province_examples.green()
        self.assertEqual(self.run_book(data, "green").summary["环境价值核量(MWh)"], 240)
        data["参数"][3] = ("结算口径", "全国三取小")
        self.assertEqual(self.run_book(data, "green").summary["环境价值核量(MWh)"], 270)
        data["绿电"][2] = (*data["绿电"][2][:4], 141, *data["绿电"][2][5:])
        with self.assertRaisesRegex(ValueError, "累积分配超过"):
            self.run_book(data, "green")

    def test_roll_blends_metered_and_forecast_days_without_later_fills(self):
        data = examples.rolling()
        snapshot = self.run_book(data, "roll")
        self.assertEqual(snapshot.summary["净量覆盖率(%)"], 100)
        self.assertEqual(snapshot.summary["固定价少签(MWh)"], 48)
        self.assertEqual(snapshot.summary["固定价多签(MWh)"], 48)
        self.assertEqual(snapshot.summary["潜在净量下界(MWh)"], 708)
        self.assertEqual(snapshot.summary["上限余量扣在途(MWh)"], D("-15.6"))
        self.assertEqual(snapshot.alerts[0][2], "在途触及上限")
        param = data["参数"].index(("决策时点", "2026-09-02 09:30"))
        data["参数"][param] = ("决策时点", "2026-09-02 09:31")
        after = self.run_book(data, "roll", "滚动.xlsx")
        self.assertEqual(after.summary["在途增仓(MWh)"], 0)
        self.assertEqual(after.summary["净合约(MWh)"], 750)
        self.assertEqual(after.alerts[0][2], "当前覆盖上限")
        data["实绩"].pop()
        with self.assertRaisesRegex(ValueError, "缺 1 点"):
            self.run_book(data, "roll")

    def test_response_keeps_reverse_points_and_meter_directions_separate(self):
        data = examples.response()
        result = self.run_book(data, "response")
        self.assertEqual(result.summary["上网(MWh)"], D("0.4"))
        self.assertEqual(result.summary["下网(MWh)"], 4)
        self.assertEqual(result.summary["有向调节量(MWh)"], 1)
        self.assertEqual(result.summary["认定减复算(MWh)"], D("0.25"))
        self.assertEqual(result.summary["内部响应比(%)"], 50)
        data["资源"].append(("另一个运营商", "乙", *data["资源"][1][2:]))
        data["分户计量"].pop()
        result = self.run_book(data, "response", "复核.xlsx")
        self.assertNotIn("有向调节量(MWh)", result.summary)
        self.assertEqual(result.sheets["计量缺口"][1][:3], (76, "B", "B01"))
        self.assertTrue({"重复聚合", "反向响应", "缺计量"} <= {a[2] for a in result.alerts})

    def test_register_change_and_rollover_do_not_mask_opposite_billing_errors(self):
        data = examples.meter()
        report = self.run_book(data, "meter")
        self.assertEqual(report.sheets["电量复核"][1][2:5], (12, 12, 0))
        self.assertEqual(report.sheets["电量复核"][2][2], D("0.24"))
        self.assertEqual(report.summary["可比组结算差绝对值合计(MWh)"], D("0.04"))
        self.assertEqual(report.sheets["倍率更正"][1][8:11], (D("4.8"), 6, D("1.2")))
        kwh = self.run_book(data, "meter", unit="kWh")
        self.assertEqual(kwh.sheets["倍率更正"][1][6:11], (80, 100, 4800, 6000, 1200))
        self.assertEqual(kwh.highlights["电量复核前四行"][1][6:9], (12120, 12100, -20))
        self.assertEqual(kwh.summary["可比组结算差绝对值合计(kWh)"], 40)
        self.assertTrue(all("MWh" not in str(line) for line in kwh.alerts))
        data["抄表"][3] = (*data["抄表"][3][:-2], 60, "核定单!A1")
        xls = self.run_book(data, "meter", "翻转.xlsx")
        self.assertEqual(xls.sheets["倍率更正"][2][10], D("-1.2"))
        self.assertEqual(xls.summary["倍率更正分段差绝对值合计(MWh)"], D("2.4"))
        data["分时"].pop()
        data["抄表"].pop(1)
        result = self.run_book(data, "meter", "计量.xlsx")
        self.assertEqual(result.summary["分时缺点数"], 1)
        self.assertIsNone(result.sheets["电量复核"][1][8])
        self.assertIsNone(result.sheets["电量复核"][2][3])
        self.assertEqual(result.sheets["缺点"][1][-1], "24:00")

    def test_net_balances_do_not_hide_mismatched_items(self):
        monthly = self.run_book(examples.monthly(), "monthly")
        self.assertEqual(monthly.summary["月结减复算净额(元)"], 0)
        self.assertEqual(monthly.summary["逐组差额绝对值合计(元)"], 200)
        data = examples.monthly()
        data["日清范围"].append(("示例01", "关口02", "电能量", "2026-09-28", "2026-09-30"))
        data["日清"].append(("示例01", "关口02", "电能量", "E", 0, "日清!F32", "2026-09-28"))
        covered = self.run_book(data, "monthly")
        self.assertEqual(covered.summary["日清有记录天数"], 30)
        self.assertEqual(covered.summary["逐组缺日数"], 2)
        data = examples.revisions()
        result = self.run_book(data, "revisions")
        self.assertEqual(result.summary["按工作日推算"], date(2026, 10, 10))
        self.assertEqual(result.sheets["逐笔差异"][1][13:17], (700, 420, 0, 1120))
        self.assertEqual(result.summary["扣除已调后净额(元)"], 600)
        self.assertEqual(result.summary["待核逐笔绝对额(元)"], 840)
        del data["已入账"]
        self.assertIsNone(self.run_book(data, "revisions").summary["扣除已调后净额(元)"])

    def test_expiring_collateral_is_not_replaced_by_a_pending_guarantee(self):
        data = examples.credit()
        status = self.run_book(data, "credit")
        self.assertEqual(status.summary["最大缺口(元)"], 1000000)
        self.assertEqual(status.summary["首次不足日"], date(2027, 1, 29))
        self.assertEqual(status.summary["按工作日推算"], date(2027, 2, 2))
        data["凭证"][-1] = (*data["凭证"][-1][:-1], "已确认")
        self.assertFalse(self.run_book(data, "credit").alerts)
