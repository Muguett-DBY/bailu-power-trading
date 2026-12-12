"""Reconcile a price and power across nodes, or verify a filed 24 → 96 MW curve."""

from collections import defaultdict
from datetime import datetime, time, timedelta

from .book import HUNDRED, ZERO, D, Report, delivery, end_label, period, plain, stamp

SPOT = "https://www.ndrc.gov.cn/xwdt/tzgg/202604/P020260424611784924429.pdf"
CENTRAL = "https://hzj.nea.gov.cn/xxgk/zcfg/202604/P020260409343373677010.pdf"


def routes(book, cutoff, report):
    """Compute both coefficients once per ordered chain, even for 96 × 5 quotes."""
    grouped = defaultdict(dict)
    for row in book.rows("通道"):
        name = plain(row["路径"])
        index = row.num("顺序", minimum=1)
        if index != int(index) or index in grouped[name]:
            raise ValueError(f"{row.loc} 同一路径的顺序应为不重复的正整数。")
        if stamp(row["可用时间"]) > cutoff:
            raise ValueError(f"{row.loc} 通道参数晚于核验时点。")
        grouped[name][index] = row
    factors, detail = {}, []
    for name, chain in grouped.items():
        nodes = []
        keep, weighted = D(1), ZERO
        for step, i in enumerate(sorted(chain), 1):
            row = chain[i]
            start, finish = plain(row["起点"]), plain(row["终点"])
            if not nodes:
                nodes.append(start)
            if step != i or start != nodes[-1] or finish in nodes:
                raise ValueError(f"{row.loc} 从卖方至买方逐段编号 1、2…，节点应首尾相接且不能重复。")
            nodes.append(finish)
            price = row.num("输电价(元/MWh)", minimum=0)
            loss = row.num("折算网损率(%)", minimum=0)
            included = row.choice("输电价已含网损", ("是", "否"))
            if loss >= HUNDRED:
                raise ValueError(f"{row.loc} 折算网损率应小于 100%。")
            if included == "是" and loss:
                raise ValueError(f"{row.loc} 电价内已含网损，不能另扣网损。先核平台折算参数。")
            keep *= 1 - loss / HUNDRED
            weighted += price * keep
            detail.append((name, step, start, finish, price, included, loss, keep, price * keep, weighted,
                           row["可用时间"], row["依据"], row.loc))
        factors[name] = (nodes[0], nodes[-1], keep, weighted)
    report.table("逐段折算", ("路径", "顺序", "起点", "终点", "输电价(元/MWh)", "已含网损", "折算网损率(%)",
                              "累计留存系数", "本段折价(元/MWh)", "累计折价(元/MWh)", "可用时间", "依据", "来源"), detail)
    return factors


def transfer(book):
    cfg = book.settings()
    cutoff = stamp(cfg["核验时点"])
    stage = cfg.choice("场次", ("日前", "日内"))
    report = Report("省间现货购电报价折至卖方节点")
    factors = routes(book, cutoff, report)
    groups = defaultdict(dict)
    for row in book.rows("买方报价"):
        name = plain(row["路径"])
        if name not in factors:
            raise ValueError(f"{row.loc} 未提供路径 {name} 的通道明细。")
        pos = period(row["时段"], 96, row.loc)
        order = row.num("段号", minimum=1)
        bids = groups[name, pos]
        if order != int(order) or order in bids:
            raise ValueError(f"{row.loc} 同路径同时段段号应为不重复的正整数。")
        if stamp(row["可用时间"]) > cutoff:
            raise ValueError(f"{row.loc} 报价晚于核验时点。")
        bids[order] = row
    if not groups:
        raise ValueError("买方报价至少填一个时段。")
    detail = []
    for (name, pos), bids in sorted(groups.items()):
        origin, target, keep, weighted = factors[name]
        previous = None
        for step, order in enumerate(sorted(bids), 1):
            row = bids[order]
            if step != order or step > 5:
                raise ValueError(f"{row.loc} 各时段从 1 连续编号，最多 5 段。")
            mw = row.num("分段购电(MW)", minimum=0)
            price = row.num("购电价(元/MWh)")
            if mw != mw.to_integral_value() or price != price.to_integral_value():
                report.alert("申报", row.loc, "最小单位", "购电申报按 1 MW、1 元/MWh 核对，底稿保留输入值。")
            if previous is not None and price > previous:
                report.alert("申报", row.loc, "买方价格上升", "同一时段购电价应随段号单调非递增。")
            previous = price
            sold = mw / keep
            converted = price * keep - weighted
            compare = spread = None
            if row.get("卖方对照价(元/MWh)") is not None:
                compare = row.num("卖方对照价(元/MWh)")
                spread = converted - compare
                if spread < 0:
                    report.alert("价差", row.loc, "折算后价差为负", f"按给定卖方报价差 {plain(spread)} 元/MWh。")
            detail.append((name, origin, target, end_label(pos, 96), step, mw, mw / 4, round(sold, 6), round(sold / 4, 6),
                           price, price * (1 - keep), weighted, converted, compare, spread,
                           row["可用时间"], row["报价依据"], row.loc))
    report.table("买卖节点", ("路径", "卖方节点", "买方节点", "时段末", "段号", "购电(MW)", "受端(MWh)",
                                "折至送端(MW)", "折至送端(MWh)", "购电价(元/MWh)", "网损折价(元/MWh)",
                                "加权输电价(元/MWh)", "折至送端价(元/MWh)", "卖方对照价(元/MWh)",
                                "卖方节点价差(元/MWh)", "可用时间", "报价依据", "来源"), detail)
    report.summary.update({"交易日": delivery(cfg["交易日"]), "场次": stage, "核验时点": cutoff,
                           "组织依据": cfg["组织依据"], "测算路径数": len({k[0] for k in groups}),
                           "路径时段数": len(groups), "分段报价数": len(detail)})
    if len(detail) == 1:
        report.summary.update({k: v for k, v in zip(report.sheets["买卖节点"][0][5:15], detail[0][5:15]) if v is not None})
    report.notes.extend([
        "每段按卖方向买方编号，留存系数逐段相乘，各段输电价乘至本段的累计留存系数后求和。",
        "折至送端电力 = 购电电力 ÷ 总留存系数。折至送端价 = 购电价 × 总留存系数 − 加权输电价。",
        "送端 MW、MWh 分别展示到小数点后六位。候选路径不能叠加。未模拟通道容量、爬坡、取整、安全校核及边际出清。",
        "发改办体改〔2026〕275号附件第3.2、3.3、4.2.3.1、4.3.1、5.3.1节 " + SPOT + "#page=23",
    ])
    return report


def interpolate(book):
    cfg = book.settings()
    day = delivery(cfg["交易日"])
    origin = datetime.combine(day, time())
    label = cfg.choice("时标", ("起点", "终点"))
    cutoff = stamp(cfg["核验时点"])
    report = Report("华中省间中长期整点电力扩展复核")
    points = {}
    for row in book.rows("整点"):
        moment = stamp(row["整点时刻"])
        if (moment in points or moment.minute or moment.second or moment.microsecond
                or not origin <= moment <= origin + timedelta(days=1)):
            raise ValueError(f"{row.loc} 仅填交易日零点至次日零点的不同整点。")
        if stamp(row["可用时间"]) > cutoff:
            raise ValueError(f"{row.loc} 整点曲线晚于核验时点。")
        points[moment] = (row.num("成交电力(MW)", minimum=0), row.loc)
    if len(points) != 25:
        missing = next(origin + timedelta(hours=i) for i in range(25) if origin + timedelta(hours=i) not in points)
        raise ValueError(f"缺 {missing:%m-%d %H:%M} 整点电力。用相邻日确认的边界补齐，不能默认补零或首尾相接。")
    issued = {}
    if "下发曲线" in book.names:
        for row in book.rows("下发曲线"):
            at = stamp(row["时刻"])
            if at in issued or stamp(row["可用时间"]) > cutoff:
                raise ValueError(f"{row.loc} 下发曲线时刻重复或版本晚于核验时点。")
            issued[at] = row.num("下发电力(MW)", minimum=0), row.loc
    tolerance = cfg.num("核对容差(MW)", minimum=0)
    detail, peak = [], ZERO
    for i in range(96):
        hour, q = divmod(i, 4)
        q += int(label == "终点")
        left = origin + timedelta(hours=hour)
        at = left + timedelta(minutes=15 * q)
        a, loc_a = points[left]
        b, loc_b = points[left + timedelta(hours=1)]
        mw = (a * (4 - q) + b * q) / 4
        actual, loc = issued.pop(at, (None, ""))
        diff = None
        if actual is not None:
            diff = actual - mw
            peak = max(peak, abs(diff))
            if abs(diff) > tolerance:
                report.alert("曲线", loc, "插值差异", f"{at:%m-%d %H:%M} 下发减复算 {plain(diff)} MW。")
        elif "下发曲线" in book.names:
            report.alert("曲线", "下发曲线", "缺点", f"未找到 {at:%m-%d %H:%M} 的下发电力。")
        detail.append((at, a, b, q, mw, actual, diff, loc_a, loc_b, loc))
    if issued:
        raise ValueError(f"{next(iter(issued.values()))[1]} 下发时间与交易日、时标或 15 分钟间隔不符。")
    report.table("插值复核", ("时刻", "左整点(MW)", "右整点(MW)", "距左端刻钟数", "复算电力(MW)", "下发电力(MW)",
                               "下发减复算(MW)", "左整点来源", "右整点来源", "下发来源"), detail)
    report.summary.update({"交易日": day, "主体": cfg["主体"], "口径来源": cfg["口径来源"], "核验时点": cutoff,
                           "时标": label, "复算点数": len(detail), "已比对点数": sum(x[5] is not None for x in detail)})
    if report.summary["已比对点数"]:
        report.summary["最大绝对差(MW)"] = peak
    report.notes.extend([
        "本表只接收同一经营主体、同一方向的整点成交电力。每刻钟按相邻整点的 1/4、2/4、3/4 线性插值。",
        "零点边界须取相邻日确认值。曲线为点电力，不能用小时电量简单平铺，也不据此推定电费。",
        "华中监能市场规〔2026〕26号附件附录三 " + CENTRAL + "#page=49",
    ])
    return report
