"""Shandong hourly retail replay and separately disclosed termination fee scenarios."""

from calendar import monthrange
from collections import defaultdict
from datetime import date

from .book import ZERO, D, Report, delivery, end_label, period, plain

RULE = "https://sdb.nea.gov.cn/dtyw/tzgg/202605/P020260508675725961073.pdf"
NOTICE = "https://nyj.shandong.gov.cn/art/2026/12/10/art_59960_10315175.html"
KINDS = ("固定分时", "现货联动", "混合", "参考联动")


def load_curve(book, month):
    values = {}
    means = [ZERO] * 24
    days = monthrange(month.year, month.month)[1]
    for row in book.rows("小时用电"):
        day = delivery(row["日期"])
        hour = period(row["时段"], 24, row.loc)
        if day.replace(day=1) != month or (day, hour) in values:
            raise ValueError(f"{row.loc} 小时重复或超出账期。每个工作簿只放一个结算单元。")
        price = row.num("用户侧实时结算价(元/MWh)")
        means[hour-1] += price
        values[day, hour] = row.num("电量(MWh)", minimum=0), price, row.loc, row["源位置"]
    if len(values) != days * 24:
        raise ValueError(f"小时用电缺 {days*24-len(values)} 个时段，缺失值不能按零复算。")
    return sorted(values.items()), [v/days for v in means]


def templates(book):
    by_name = defaultdict(dict)
    if "分时模板" in book.names:
        for row in book.rows("分时模板"):
            name = plain(row["模板"])
            h = period(row["时段"], 24, row.loc)
            if h in by_name[name]:
                raise ValueError(f"{row.loc} 同一模板时段重复。")
            by_name[name][h] = row.num("分时价(元/MWh)"), row.loc
    return by_name


def deviation(row, quantity, fixed):
    method = row.choice("偏差计费", ("无", "已核金额", "月总量固定单价"))
    if method == "已核金额":
        return row.num("已核考核费(元)"), None, "按已核结果"
    if method == "无":
        return ZERO, None, "合同无考核或免考核已确认"
    if not fixed:
        raise ValueError(f"{row.loc} 月度总量考核需要约定的固定分时电量。")
    declared = row.num("申报固定量(MWh)", minimum=0)
    diff = quantity*fixed - declared
    side = "多用" if diff > 0 else "少用"
    waived = declared * row.num(side + "免考核(%)", minimum=0) / 100
    beyond = max(ZERO, abs(diff) - waived)
    return beyond * row.num(side+"单价(元/MWh)", minimum=0), beyond, side if diff else "无偏差"


def compare(row, curve, means, schedules, output):
    name = plain(row["方案"])
    kind = row.choice("类型", KINDS)
    share = (row.num("固定分时比例(%)", minimum=1, maximum=99)/100 if kind == "混合"
             else D(int(kind == "固定分时")))
    template = {}
    if share or kind == "参考联动":
        template = schedules.get(plain(row["模板"]), {})
        if len(template) != 24:
            raise ValueError(f"{row.loc} 对应分时模板须含 24 个时段。")
    adder = ZERO if kind == "固定分时" else row.num("固定加价(元/MWh)")
    if kind == "参考联动":
        # The template holds just the official hourly reference, before the three published components.
        if adder > 0:
            raise ValueError(f"{row.loc} 参考价格联动类固定价格不大于零。")
        adder += sum(row.num(k+"(元/MWh)") for k in ("运行分摊", "辅助服务分摊", "封顶上浮"))
    mode = row.choice("现货基准", ("当日同小时", "当月同小时算术均价")) if kind in ("现货联动", "混合") else ""
    subtotal = ZERO
    for (day, hour), (q, spot, loc, original) in curve:
        fixed, src = template.get(hour, (None, None))
        base = means[hour-1] if mode == "当月同小时算术均价" else spot
        if kind == "参考联动":
            price = fixed + adder
        elif kind == "固定分时":
            price = fixed
        else:
            price = (fixed or ZERO)*share + (base+adder)*(1-share)
        subtotal += price*q
        output.append((name, day, end_label(hour, 24), q, base if mode else None, fixed, price, price*q,
                       row.loc, src, loc, original))
    return subtotal, share


def termination(book, report):
    lines = []
    seen = set()
    for row in book.rows("解约试算"):
        package = plain(row["合同"])
        if package in seen:
            raise ValueError(f"{row.loc} 同一合同请只填一个解约情景。")
        seen.add(package)
        low = row.num("下限(元)", minimum=0)
        high = row.num("上限(元)", minimum=low)
        total = row.num("合同月数", minimum=1, maximum=12)
        elapsed = row.num("已执行月数", minimum=0, maximum=total)
        if int(elapsed) != elapsed or int(total) != total:
            raise ValueError(f"{row.loc} 套餐期限及已执行月数须按整月填列。")
        paid = row.num("已执行套餐费用(元)")
        factor = row.num("系数(%)", minimum=0)
        raw = None
        if row.choice("首月结算前", ("是", "否")) == "是":
            if paid or elapsed:
                raise ValueError(f"{row.loc} 首月结算前与已给费用或月数冲突。")
            amount, reason = (low + high)/2, "首月未结算取两限均值"
        elif elapsed and paid > 0:
            raw = paid * factor * total / (100 * elapsed)
            amount = min(high, max(low, raw))
            reason = "下限" if raw <= low else "上限" if raw >= high else "按比例"
        else:
            amount, reason = None, "请核对已结算费用、已执行月数和适用条款"
            report.alert("待核", row.loc, "解约条件", reason)
        lines.append((package, paid, factor, total, elapsed, low, high, raw, amount, reason, row.loc, row["参数来源"]))
    if not lines:
        raise ValueError("解约试算表为空。")
    report.table("解约金", ("合同", "已执行套餐费用(元)", "系数(%)", "总月数", "已执行月数", "下限(元)", "上限(元)",
                 "限前(元)", "试算(元)", "依据", "原行", "参数来源"), lines)
    report.summary["解约试算份数"] = len(lines)
    report.notes.append("仅适用于约定解约金解约的合同。限值取解约确认时参数，集团户另行分摊，不计入当月比价。"+RULE+"#page=229")


def evaluate(book):
    cfg = book.settings()
    month = date.fromisoformat(plain(cfg["账期"])+"-01")
    if cfg["市场"] != "山东" or month < date(2026, 5, 1):
        raise ValueError("山东 2026 年 4 月修订版，按完整账月复算从 2026 年 5 月起。")
    report = Report("山东零售套餐同曲线复算")
    report.summary.update({key: cfg[key] for key in ("市场", "账期", "主体", "口径来源")})
    if "解约试算" in book.names:
        termination(book, report)
        if "方案" not in book.names:
            return report
    curve, means = load_curve(book, month)
    total = sum(data[0] for _, data in curve)
    schedules = templates(book)
    records, items, names = [], [], set()
    for row in book.rows("方案"):
        name = plain(row["方案"])
        if name in names:
            raise ValueError(f"{row.loc} 方案名重复。")
        names.add(name)
        subtotal, share = compare(row, curve, means, schedules, items)
        penalty, beyond, treatment = deviation(row, total, share)
        gross = subtotal+penalty
        capped = row.choice("执行封顶", ("是", "否")) == "是"
        cap = row.num("封顶机制结算电费(元)") if capped else None
        after = min(gross, cap) if capped else gross
        if month.year == 2027 and not capped and row.choice("年合同已选封顶", ("是", "否", "不适用")) == "是":
            report.alert("待核", row.loc, "年度封顶选择冲突", "年度零售合同已选封顶，年内不可调整为放弃。该行仅示敏感性。")
        green = row.num("绿电环境价值(元)")
        records.append((name, row["类型"], subtotal, penalty, gross, cap, gross-after, after, green,
                        after+green, beyond, treatment, row.loc, row["费用依据"]))
    if not records:
        raise ValueError("方案表为空。")
    report.table("月度比价", ("方案", "类型", "电能量(元)", "套餐偏差考核(元)", "封顶前(元)",
                 "已选封顶额(元)", "封顶减收(元)", "封顶后(元)", "绿电环境价值(元)", "套餐合计(元)",
                 "超带量(MWh)", "考核情形", "原行", "费用依据"), records)
    report.table("逐时试算", ("方案", "日期", "时段止", "用电(MWh)", "现货基准(元/MWh)", "分时模板值(元/MWh)",
                 "电能量单价(元/MWh)", "电能量(元)", "方案行", "模板行", "用电行", "源位置"), items)
    report.summary.update({"月用电量(MWh)": total, "方案数": len(records), "触发封顶数": sum(r[6]>0 for r in records)})
    if total and not report.alerts and len({r[8] for r in records}) == 1:
        low = min(r[9] for r in records)
        report.summary.update({"本曲线套餐费用最低": "、".join(r[0] for r in records if r[9] == low),
                               "对应金额(元)": low, "费用极差(元)": max(r[9] for r in records)-low})
    else:
        report.notes.append("有待核项、零用电或绿电环境价值不同，保留各方案费用，不排序。")
    if any(r[5] is None for r in records):
        report.notes.append("未选封顶，签章前核对第 12.2.14 条的 48 小时冷静期及平台提示。"+RULE+"#page=225")
    report.notes.extend(["按同一小时曲线比价。月度电能量与套餐偏差考核合并封顶，再加绿电环境价值，未计输配等其他费用。",
                         "固定、现货、混合和参考价格见第 12.2.4 至 12.2.8 条。封顶费用按当期发布值，不用最高小时电价代替。"+RULE+"#page=222",
                         "偏差条款以合同为准。免考核申请以已确认结果为准，未确认不作减免。"+RULE+"#page=226"])
    if month.year == 2027:
        report.notes.append("2027 年度合同的封顶选择另核年度通知和实际签章状态。"+NOTICE)
    return report
