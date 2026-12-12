"""Working-day estimates from State Council schedules, not trading sessions."""

from datetime import date, timedelta

from .book import delivery

SCHEDULES = {
    2025: ("https://www.gov.cn/zhengce/zhengceku/202411/content_6986383.htm",
           ((101, 101), (128, 204), (404, 406), (501, 505), (531, 602), (1001, 1008)),
           (126, 208, 427, 928, 1011)),
    2026: ("https://www.gov.cn/zhengce/zhengceku/202511/content_7047091.htm",
           ((101, 103), (215, 223), (404, 406), (501, 505), (619, 621), (925, 927), (1001, 1007)),
           (104, 214, 228, 509, 920, 1010)),
    2027: ("https://www.gov.cn/zhengce/content/202611/content_7085101.htm",
           ((101, 103), (205, 213), (403, 405), (501, 505), (609, 609), (915, 915), (1001, 1007)),
           (131, 214, 508, 926, 1009)),
}


def overrides(book):
    local = {}
    if "工作日" in book.names:
        for row in book.rows("工作日"):
            day = delivery(row["日期"])
            if day in local:
                raise ValueError(f"{row.loc} 重复指定工作日 {day}。")
            local[day] = (row.choice("工作日", ("是", "否")) == "是", row["来源"])
    return local


def after(start, days, mode, local):
    day = start if mode == "含当日" else start + timedelta(days=1)
    trace = []
    remaining = days
    while remaining > 0:
        if day in local:
            work, reason = local[day]
        elif day.year in SCHEDULES:
            _, holidays, makeup = SCHEDULES[day.year]
            code = day.month * 100 + day.day
            if code in makeup:
                work, reason = True, "调休上班"
            elif any(a <= code <= b for a, b in holidays):
                work, reason = False, "放假"
            else:
                work = day.weekday() < 5
                reason = "工作日" if work else "周末"
        else:
            return None, trace
        if work:
            remaining -= 1
        trace.append((day, "是" if work else "否", days - remaining, reason))
        if remaining:
            day += timedelta(days=1)
    return day, trace


def deadlines(book, cfg, report, kind, *, local_term=None):
    mode = cfg.choice("计时口径", ("含当日", "次日起算"))
    trigger = delivery(cfg["触发日"])
    status_date = delivery(cfg["检查日"])
    direct = cfg.get("通知截止日")
    if direct is not None:
        direct = delivery(direct)
        report.summary["通知依据"] = cfg["通知依据"]
    if kind == "履约补缴":
        days, basis = 3, "发改能源规〔2026〕1741号第三十三条"
    elif trigger < date(2025, 10, 1):
        raise ValueError("发改能源规〔2025〕976号自 2025-10-01 施行，请先确认适用版本。")
    elif kind == "核对版":
        days, basis = 1, "发改能源规〔2025〕976号第三十八条"
    else:
        days, basis = 15, "发改能源规〔2025〕976号第五十一条"
    calendar = overrides(book)
    estimate, log = after(trigger, days, mode, calendar)
    report.summary.update({"事项": kind, "触发日": trigger, "计时口径": mode, "工作日数": days,
                           "按工作日推算": estimate or "缺日历，待核", "通知截止日": direct,
                           "检查日": status_date, "时限依据": basis})
    header = ("日期", "是否工作日", "累计工作日", "依据")
    report.table("工作日推算", header, log)
    dates = [direct, estimate]
    if local_term:
        local_days, source = local_term
        local_date, local_log = after(trigger, local_days, mode, calendar)
        dates.append(local_date)
        report.summary.update({"地方文件工作日数": local_days, "地方文件推算": local_date or "缺日历，待核", "地方时限依据": source})
        report.table("地方工作日推算", header, local_log)
        log.extend(local_log)
        if local_days != days:
            report.alert("复核", "参数", "文件时限不同",
                         f"国家文件 {days} 个工作日，地方文件 {local_days} 个工作日。请立即向交易机构核实，本表只作提前提醒。")
    if any(d is None for d in dates[1:]):
        report.alert("待核", "工作日", "日历不完整", "超出内置安排，按当地通知核实，或逐日补充工作日表。")
    if direct and direct != estimate and estimate:
        report.alert("复核", "参数", "时限不一致", "通知与工作日推算不同，立即核实适用通知、时间及办理渠道。")
    candidate = min((d for d in dates if d), default=None)
    report.summary["优先提醒日"] = candidate
    if candidate and status_date >= candidate:
        report.alert("提示", "参数", "核对办理状态", "检查日已到或超过提示日期，请核实是否已办理及回执。")
    report.notes.extend(["日历用于提醒。核对版按收到日、正式依据和账单按发布日、补缴按收到通知日填，另核通知的具体截止时刻。",
                         *dict.fromkeys(SCHEDULES[r[0].year][0] for r in log if r[0].year in SCHEDULES)])
    return direct or estimate
