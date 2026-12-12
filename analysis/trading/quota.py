"""Monthly net-volume headroom by trading channel, before a new order is placed."""

from datetime import date

from . import SD, SD_SOURCE
from .book import HUNDRED, ZERO, Report, plain, stamp


def baseline(book, cutoff, report):
    data = {}
    for row in book.rows("用电基数"):
        month = date.fromisoformat(plain(row["统计月"]) + "-01")
        key = 12 * month.year + month.month
        if key in data:
            raise ValueError(f"{row.loc} 重复统计月，请先确认月度计量版本。")
        if stamp(row["可用时间"]) > cutoff or month >= cutoff.date().replace(day=1):
            raise ValueError(f"{row.loc} 统计月未结束或用电量在核验时点后才可见。")
        data[key] = row["统计月"], row.num("用电量(MWh)", minimum=0), row["可用时间"], row["依据"], row.loc
    if len(data) != 12 or max(data) - min(data) != 11:
        raise ValueError("用电基数需要机构确认的连续 12 个月。新用户和缺月不能用零补齐。")
    if max(data) != cutoff.year * 12 + cutoff.month - 1:
        report.alert("待核", "用电基数", "基期有间隔", "请确认与交易机构前 12 个月口径一致。")
    report.table("用电基数", ("统计月", "用电量(MWh)", "可用时间", "依据", "原行"), (data[k] for k in sorted(data)))
    total = sum(v[1] for v in data.values())
    if total == 0:
        raise ValueError("前 12 个月合计为零，请先核对交易机构基数。")
    return total


def terms(book, cfg, month, report):
    if cfg.choice("限额方案", (SD, "自定净量比例")) == SD:
        if month.year != 2027 or cfg["市场"] != "山东":
            raise ValueError("山东2027仅用于山东 2027 年用电侧对应品种。")
        report.notes.append("山东 2027 年交易通知第二部分第（一）项。双边剔除绿电，挂牌另剔除电网企业代理购电。" + SD_SOURCE)
        return {"双边协商": (20, True, False), "挂牌": (10, True, True)}
    found = {}
    for rule in book.rows("限额参数"):
        channel = plain(rule["交易方式"])
        if channel in found:
            raise ValueError(f"{rule.loc} 交易方式重复。")
        found[channel] = (rule.num("限额乘数(%)", minimum=0),
                          rule.choice("剔除绿电", ("是", "否")) == "是",
                          rule.choice("剔除电网代理", ("是", "否")) == "是")
    if not found:
        raise ValueError("请在限额参数列出交易方式、限额乘数和剔除项。")
    return found


def evaluate(book):
    cfg = book.settings()
    month = date.fromisoformat(plain(cfg["交割月"]) + "-01")
    cutoff = stamp(cfg["核验时点"])
    coef = cfg.num("允许下限系数(%)", minimum=0, maximum=100)
    report = Report("用电侧月度净合约上限测算")
    report.summary.update({k: cfg[k] for k in ("主体", "市场", "交割月", "核验时点", "限额方案", "口径来源", "系数依据")})
    rules = terms(book, cfg, month, report)
    total = baseline(book, cutoff, report)
    report.summary.update({"前12个月用电(MWh)": total, "月均用电(MWh)": total / 12, "允许下限系数(%)": coef})
    current, seen, trail = {}, set(), []
    for row in book.rows("合约"):
        if plain(row["交割月"]) != plain(cfg["交割月"]) or plain(row["主体"]) != plain(cfg["主体"]):
            raise ValueError(f"{row.loc} 交割月或主体不匹配。请先按月分配。")
        order = plain(row["单号"])
        channel = row.choice("交易方式", tuple(rules))
        when = stamp(row["可用时间"])
        status = row.choice("状态", ("已成交", "已撤销", "待成交", "拟申报"))
        amount = row.num("月电量(MWh)", minimum=0)
        if row.choice("方向", ("买入", "卖出")) == "卖出":
            amount = -amount
        if (order, when) in seen:
            raise ValueError(f"{row.loc} 单号与可用时间重复，确认合约更正或拆分情况。")
        seen.add((order, when))
        trail.append((order, channel, when, status, amount, row))
        if when <= cutoff and (order not in current or current[order][0] < when):
            current[order] = (when, row)
    values = {k: [ZERO, ZERO, ZERO, ZERO] for k in rules}
    receipts = []
    for order, channel, when, status, amount, row in trail:
        _, no_green, no_grid = rules[channel]
        if when > cutoff:
            reason = "时点后"
        elif current[order][1] is not row:
            reason = "旧版"
        elif status == "已撤销":
            reason = "已撤销"
        elif no_green and row.choice("绿电", ("是", "否")) == "是":
            reason = "剔除绿电"
        elif no_grid and row.choice("电网代理", ("是", "否")) == "是":
            reason = "剔除电网代理"
        else:
            reason = status
            bucket = 0 if status == "已成交" else 1 if status == "待成交" else 2
            values[channel][bucket] += amount
            if status != "已成交" and amount > 0:
                values[channel][3] += amount
        receipts.append((channel, order, when, status, amount, reason, row["依据"], row.loc))
    if cfg.get("确认账本完整") != "是":
        report.alert("待核", "合约", "未确认账本完整", "检查已成交和在途委托是否齐全。表内余量仅为所列记录的试算。")
    output = []
    for channel, (scale, no_green, no_grid) in rules.items():
        net, waiting, draft, increases = values[channel]
        numerator = total * coef * scale / HUNDRED / HUNDRED
        free = (numerator - net * 12) / 12
        headroom = (numerator - (net + increases) * 12) / 12
        if free < 0:
            report.alert("复核", channel, "已成交量越界", "核实交易品种、剔除项及最新版回执。")
        elif headroom < 0:
            report.alert("提示", channel, "买单全成可能越界", "不要用未成交的卖单抵消买单。核对在途量和拟申报量。")
        report.summary[channel + "成交后余量(MWh)"] = free
        report.summary[channel + "只增不减余量(MWh)"] = headroom
        output.append((channel, scale, "是" if no_green else "否", "是" if no_grid else "否", numerator / 12,
                       net, free, waiting, draft, increases, headroom))
    report.table("分品种", ("交易方式", "限额乘数(%)", "剔除绿电", "剔除电网代理", "上限(MWh)", "成交净量(MWh)",
                         "成交后余量(MWh)", "在途净量(MWh)", "拟申报净量(MWh)", "所有未成交买量(MWh)", "只增不减余量(MWh)"), output)
    report.table("合约处理", ("交易方式", "单号", "可用时间", "状态", "月净量(MWh)", "处理", "依据", "原行"), receipts)
    report.notes.extend(["上限 = 交易日前 12 个月月均用电量 × 允许下限系数 × 限额乘数。按用电侧买入为正，负余量表示超出。",
                         "每个单号取截至该时点最新完整状态。仅比较给定的月度净量上限，须另核关门、信用、转让、可交易量与平台回执。"])
    return report
