"""Tianjin's hourly pilot. Split both meters at the same clock hour before comparing each contract."""
from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from fractions import Fraction

from .book import ZERO, D, Report, delivery, end_label, period, plain

RULE = "https://gyxxh.tj.gov.cn/ZWGK4147/ZCWJ6355/wjwj/202609/t20260921_7378889.html"


@dataclass(slots=True)
class Contract:
    parties: tuple
    plant: str
    first: date
    final: date
    days: int
    price: D
    rate: D
    source: str
    receipt: str


def contracts(book, month):
    last = month.replace(day=monthrange(month.year, month.month)[1])
    deals, curves = {}, defaultdict(dict)
    for row in book.rows("小时合同"):
        code = plain(row["合同号"])
        start, stop = delivery(row["开始日"]), delivery(row["结束日"])
        if code in deals:
            raise ValueError(f"{row.loc} 重复合同号 {code}，请按有约束成交结果逐笔填写。")
        if not date(2026, 9, 21) <= start <= stop <= date(2027, 12, 31):
            raise ValueError(f"{row.loc} 请核对合同起止日和试行方案有效期。")
        if stop < month or start > last:
            raise ValueError(f"{row.loc} 合同 {code} 与账期没有重合。")
        if row.choice("项目纳入机制", ("是", "否")) == "是":
            raise ValueError(f"{row.loc} 按试行方案第五条，全部或部分电量纳入机制的项目暂不参与。")
        parties = ("发电", plain(row["发电企业"])), ("用电", plain(row["电力用户"]))
        deals[code] = Contract(parties, plain(row["项目"]), max(month, start), min(last, stop),
                               (stop - start).days + 1, row.num("环境价值单价(元/MWh)", minimum=0),
                               row.num("补偿标准(元/MWh)", minimum=0), row.loc, plain(row["成交回执"]))
    for row in book.rows("分时成交"):
        code = plain(row["合同号"])
        slot = period(row["时段"], 24, row.loc)
        if code not in deals or slot in curves[code]:
            raise ValueError(f"{row.loc} 合同号不存在或该合同的时段重复。")
        curves[code][slot] = row.num("周期电量(MWh)", minimum=0), row.loc
    if not deals:
        raise ValueError("未提供天津地区小时级绿电成交合同。")
    by_hour = defaultdict(list)
    for code, deal in deals.items():
        dates = [deal.first + timedelta(days=i) for i in range((deal.final - deal.first).days + 1)]
        for slot in range(1, 25):
            if slot not in curves[code]:
                raise ValueError(f"合同 {code} 缺少 {end_label(slot, 24)} 的分时成交，未成交填 0。")
            total, loc = curves[code][slot]
            if total:
                # Use the full delivery period, including its days outside this bill.
                qty = Fraction(total) / deal.days
                for day in dates:
                    by_hour[day, slot].append((code, qty, loc))
    if not by_hour:
        raise ValueError("账期内没有正的分时成交量。")
    return deals, by_hour


def decimal(value):
    return D(value.numerator) / value.denominator


def evaluate(book):
    cfg = book.settings()
    cfg.choice("市场", ("天津",))
    month = date.fromisoformat(plain(cfg["账期"]) + "-01")
    report = Report("天津小时级绿电分劈与双向补偿")
    report.summary.update({key: cfg[key] for key in ("市场", "账期", "口径来源")})
    deals, by_hour = contracts(book, month)
    meters = {}
    for row in book.rows("逐时计量"):
        hour = delivery(row["交割日"]), period(row["时段"], 24, row.loc)
        if hour not in by_hour:
            continue
        key = hour, (row.choice("侧", ("发电", "用电")), plain(row["编号"]))
        if key in meters:
            raise ValueError(f"{row.loc} 与 {meters[key][1]} 计量重复，请先按主体、方向逐时汇总。")
        meters[key] = Fraction(row.energy("电量", 24)), row.loc

    details, gaps, splits = [], [], []
    totals = {code: [ZERO] * 7 for code in deals}
    fractional = peak_gap = 0
    for hour, group in sorted(by_hour.items()):
        day, slot = hour
        label = end_label(slot, 24)
        signed = defaultdict(int)
        for code, qty, _ in group:
            for party in deals[code].parties:
                signed[party] += qty
        ratios = {}
        for party, volume in signed.items():
            meter = meters.get((hour, party))
            if meter is None:
                gaps.append((day, label, *party, decimal(volume)))
                continue
            actual, ref = meter
            ratios[party] = actual / volume
            splits.append((day, label, *party, decimal(volume), decimal(actual), ref))
        for code, qty, loc in group:
            deal = deals[code]
            seller, buyer = deal.parties
            if seller not in ratios or buyer not in ratios:
                continue
            supply, demand = qty * ratios[seller], qty * ratios[buyer]
            matched = min(qty, supply, demand)
            fractional += matched.denominator != 1
            if qty - matched > peak_gap:
                peak_gap = qty - matched
                report.highlights["已核单笔最大缺口"] = {
                    "交割日": plain(day), "时段止": label, "合同号": code, "未匹配(MWh)": decimal(peak_gap),
                    "成交回执": deal.receipt, "计量行": [meters[hour, seller][1], meters[hour, buyer][1]],
                }
            # Article 17 creates two separately payable differences, even if they are equal.
            short_s, short_b = decimal(max(0, qty - supply)), decimal(max(0, qty - demand))
            settled = decimal(matched)
            cash = settled * deal.price, short_s * deal.rate, short_b * deal.rate
            volume = decimal(qty)
            for i, value in enumerate((volume, settled, short_s, short_b, *cash)):
                totals[code][i] += value
            details.append((day, label, code, deal.plant, seller[1], buyer[1], volume, decimal(supply),
                            decimal(demand), settled, short_s, short_b, deal.price, deal.rate, *cash, deal.source,
                            loc, meters[hour, seller][1], meters[hour, buyer][1], deal.receipt))

    charges = ("环境价值(元)", "发电赔用户(元)", "用户赔发电(元)")
    amounts = ("环境核量(MWh)", "上网不足(MWh)", "用电不足(MWh)")
    report.table("逐时核对", ("交割日", "时段止", "合同号", "项目", "发电企业", "电力用户", "合同(MWh)",
                          "上网分劈(MWh)", "用电分劈(MWh)", *amounts, "环境单价(元/MWh)", "补偿标准(元/MWh)",
                          *charges, "合同行", "成交行", "上网行", "用电行", "成交回执"), details)
    report.table("分劈依据", ("交割日", "时段止", "侧", "编号", "合同合计(MWh)", "实绩(MWh)", "计量行"), splits)
    if gaps:
        report.table("计量缺口", ("交割日", "时段止", "侧", "编号", "关联合同合计(MWh)"), gaps)
        report.alert("待核", "计量缺口", "缺计量", f"缺 {len(gaps)} 个主体时点。仅列齐备明细，暂停整月汇总。")
    else:
        fields = ("合同电量(MWh)", *amounts, *charges)
        # Decimal divisions need a display boundary, never round each split to whole MWh.
        places = D("0.000000000001")
        report.table("分合同", ("合同号", *fields),
                     ((code, *(v.quantize(places) for v in values)) for code, values in totals.items()))
        sums = [sum(column) for column in zip(*totals.values())]
        report.summary.update({key: value.quantize(places) for key, value in zip(fields, sums)})
        report.summary["未匹配(MWh)"] = (sums[0] - sums[1]).quantize(places)
    if fractional:
        report.alert("待核", "逐时核对", "取整尾差", f"{fractional} 笔小时核量含小数，按取整前量试算。另核交易中心尾差口径。")
    report.notes.extend([
        "天津地区有约束成交电量逐日均分。同小时上网量按发电企业的合同占比分，用电量按用户的合同占比分。只列有成交的时段。",
        "分合同与月度汇总各自累计后保留到小数点后 12 位，不按明细的显示值倒算。",
        "电能量另按月结算。本表为环境价值取整前复算，发用双方补偿分列，不相抵。另核交易资格、平台尾差与绿证划转。",
        "《天津小时级绿色电力交易工作方案（试行）》第五、九、十二至十七、十九条 " + RULE,
    ])
    return report
