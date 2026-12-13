"""Guangxi 2027. Settle each retail slot, then add pass-through fees. Separate wholesale obligations."""

from datetime import date

from . import GX_SOURCE
from .book import HUNDRED, ZERO, D, Report, end_label, period, plain
from .curves import steps

FIXED = {"组合一": 40, "组合二": 35, "组合三": 30}
WHOLESALE = "批发价联动"
LOAD = ("批发交易用户", "电网企业代理购电", "负荷类虚拟电厂")
BASIS = "桂能电力〔2026〕568号第三部分。按 2027 年交易安排试算，核对交易中心配套细则与当期参数。" + GX_SOURCE


def setup(book, label):
    cfg = book.settings()
    cfg.choice("市场", ("广西",))
    if date.fromisoformat(plain(cfg["账期"]) + "-01").year != 2027:
        raise ValueError("此底稿仅核对 2027 年广西交易账期。")
    report = Report(label)
    report.summary.update({k: cfg[k] for k in ("市场", "账期", "口径来源")})
    report.notes.append(BASIS)
    return cfg, report


def retail(book):
    cfg, report = setup(book, "广西分时套餐、封顶托底与传导费用")
    cfg.choice("合同口径", ("2027普通零售",))
    count = steps(cfg)
    curve = {}
    for row in book.rows("分时价量"):
        slot = period(row["时段"], count, row.loc)
        if slot in curve:
            raise ValueError(f"{row.loc} 时段重复，请先按当月同一时段汇总用电量。")
        curve[slot] = row.num("用电量(MWh)", minimum=0), row.num("批发分时均价(元/MWh)"), row
    if len(curve) != count:
        raise ValueError(f"分时价量应有 {count} 段，缺 {count-len(curve)} 段。")
    volume = sum(q for q, _, _ in curve.values())
    report.summary.update({"用户": cfg["用户"], "用电量(MWh)": volume})
    terms = {}
    if "分时约定" in book.names:
        for row in book.rows("分时约定"):
            pair = plain(row["方案"]), period(row["时段"], count, row.loc)
            if pair in terms:
                raise ValueError(f"{row.loc} 同一方案同一时段约定重复。")
            terms[pair] = row
    detail, totals, names = [], [], set()
    for offer in book.rows("套餐"):
        key = plain(offer["方案"])
        if key in names:
            raise ValueError(f"{offer.loc} 方案重复。")
        names.add(key)
        kind = offer.choice("类型", (WHOLESALE, *FIXED))
        band = offer.num("上下浮动(%)", minimum=1, maximum=3)
        if band % D("0.5"):
            raise ValueError(f"{offer.loc} 上下浮动应在 1 至 3 之间，按 0.5 个百分点一档。")
        wholesale = kind == WHOLESALE
        x = spot = fixed = ZERO
        if not wholesale:
            y = cfg.num("当月Y(%)", minimum=0, maximum=55)
            report.summary["当月Y(%)"] = y
            fixed = FIXED[kind]
            x, spot = 55 - y, 45 - fixed + y
        before = cap = floor = ZERO
        for slot in range(1, count+1):
            quantity, base, source = curve[slot]
            actual = terms.pop((key, slot), offer)
            adder = actual.num("浮动价(元/MWh)")
            mid = rt = price = None
            if wholesale:
                raw = base + adder
            else:
                mid = source.num("月度中长期分时均价(元/MWh)")
                rt = source.num("实时分时均价(元/MWh)")
                price = actual.num("固定价(元/MWh)")
                raw = (mid*x + rt*spot + price*fixed) / HUNDRED + adder
            if base < 0:
                if actual is offer:
                    raise ValueError(f"{source.loc} 批发均价为负，请在分时约定中给出方案 {key} 的已核上下限和依据。")
                low = actual.num("已核下限(元/MWh)")
                high = actual.num("已核上限(元/MWh)", minimum=low)
            else:
                width = base * band / HUNDRED
                low, high = base-width, base+width
            settled = min(high, max(low, raw))
            reduction, uplift = max(ZERO, raw-settled)*quantity, max(ZERO, settled-raw)*quantity
            cap += reduction
            floor += uplift
            before += raw*quantity
            detail.append((key, end_label(slot, count), quantity, base, mid, rt, price, adder, raw, low, high,
                           settled, reduction, uplift, quantity*settled, source.loc, source["源位置"],
                           actual.loc, actual["依据"]))
        imbalance, deviation = offer.num("传导不平衡资金(元)"), offer.num("传导偏差费(元)")
        energy = before - cap + floor
        payable = energy + imbalance + deviation
        totals.append((key, kind, band, x, spot, fixed, before, cap, floor, energy, imbalance, deviation,
                       payable, payable/volume if volume else None, offer.loc, offer["依据"]))
    if not totals or terms:
        raise ValueError("请提供零售套餐，分时约定中的方案名称应与套餐逐一对应。")
    report.table("方案对比", ("方案", "类型", "上下浮动(%)", "中长期X(%)", "现货权重(%)", "固定权重(%)",
                 "限价前(元)", "封顶减收(元)", "托底补收(元)", "电能量(元)", "不平衡资金(元)", "偏差费(元)",
                 "合计(元)", "含传导均价(元/MWh)", "套餐行", "依据"), totals)
    report.table("逐段核对", ("方案", "时段止", "用电量(MWh)", "批发基准(元/MWh)", "月度中长期(元/MWh)",
                 "实时(元/MWh)", "固定(元/MWh)", "浮动(元/MWh)", "原价(元/MWh)", "下限(元/MWh)", "上限(元/MWh)",
                 "结算价(元/MWh)", "封顶减收(元)", "托底补收(元)", "电能量(元)", "价量行", "源位置",
                 "约定行", "依据"), detail)
    report.highlights["方案应付(元)"] = {r[0]: r[12] for r in totals}
    report.summary["同口径价差(元)"] = max(r[12] for r in totals) - min(r[12] for r in totals)
    report.notes.extend([
        "每行用当月同一时段的电量和相应口径均价。批发价联动直接加浮动价，无组合权重。",
        "组合套餐按交易中心公布的当月 Y 计算权重。分时约定替换该时段的整组固定、浮动价，负基准价须给已核限价。",
        "按时段限价后加合同约定的两项传导金额，正收负退。未含输配、系统运行、基金及绿电环境价值。保底售电、未重签的多年旧合同另核。",
    ])
    return report


def units(book, sheet):
    seen = set()
    for row in book.rows(sheet):
        name = plain(row["主体"])
        if name in seen:
            raise ValueError(f"{row.loc} 主体 {name} 重复，请按同一交易单元汇总后再核算。")
        seen.add(name)
        yield name, row
    if not seen:
        raise ValueError(f"{sheet} 没有数据。请填入交易单元或移除不适用的表。")


def signing(book):
    cfg, report = setup(book, "广西中长期签约比例与回收")
    if not {"用电签约", "煤电签约", "煤电年度"} & book.names:
        raise ValueError("请提供用电签约、煤电签约或煤电年度表。")
    if {"用电签约", "煤电签约"} & book.names:
        diff = cfg.num("中长期加权均价(元/MWh)") - cfg.num("发电侧日前均价(元/MWh)")
        report.summary["中长期减日前(元/MWh)"] = diff
        report.notes.append("当月月度及以上中长期加权均价减发电侧日前加权均价。价差为正只向用电侧回收，为负只向煤电回收。")
    if "用电签约" in book.names:
        rows = []
        for name, row in units(book, "用电签约"):
            kind = row.choice("类型", LOAD)
            load = row.num("实用电量(MWh)", minimum=0)
            annual = row.num("年度分月(MWh)", minimum=0)
            monthly = row.num("月度及以上(MWh)", minimum=0)
            included = row.choice("已含机制和核电", ("是", "否"))
            extra = ZERO
            if included == "否":
                y = cfg.num("当月Y(%)", minimum=0, maximum=100)
                report.summary["当月Y(%)"] = y
                extra = load * y / HUNDRED
            annual_target, month_target = load * D(".75"), load * D(".9")
            a = max(ZERO, annual_target - annual - extra)
            m = max(ZERO, month_target - monthly - extra)
            factor = D("1.1") if a and m else D("1.05") if m else ZERO
            charge = m * max(ZERO, diff) * factor
            if a or m:
                report.alert("复核", row.loc, "用电侧签约", f"{name} 年度分月差 {plain(a)}、月度及以上差 {plain(m)} MWh。")
            rows.append((name, kind, load, annual, monthly, included, extra, annual_target, month_target,
                         a, m, factor, charge, row.loc, row["依据"]))
        report.table("用电侧", ("主体", "类型", "实用电量(MWh)", "年度分月(MWh)", "月度及以上(MWh)", "已含机制和核电",
                     "两项各补计(MWh)", "年度分月应签(MWh)", "月度及以上应签(MWh)", "年度分月缺额(MWh)",
                     "月度及以上缺额(MWh)", "倍数", "回收(元)", "原行", "依据"), rows)
        report.summary["用电侧月度回收(元)"] = sum(r[12] for r in rows)
        report.notes.append("用电侧按 75%、90% 分别看缺额，只对月度及以上缺额计回收。保底售电单元另列，不进本表。")
    if "煤电签约" in book.names:
        rows = []
        for name, row in units(book, "煤电签约"):
            actual = row.num("实际上网量(MWh)", minimum=0)
            prior = row.num("上年同期(MWh)", minimum=0)
            signed = row.num("月度及以上(MWh)", minimum=0)
            target = min(actual, prior) * D(".8")
            gap = max(ZERO, target - signed)
            charge = gap * max(ZERO, -diff) * D("1.05")
            if gap:
                report.alert("复核", row.loc, "煤电月度签约", f"{name} 月度及以上差 {plain(gap)} MWh。")
            rows.append((name, actual, prior, target, signed, gap, charge, row.loc, row["依据"]))
        report.table("煤电月度", ("主体", "实际上网量(MWh)", "上年同期(MWh)", "应签(MWh)", "已签(MWh)", "缺额(MWh)",
                     "回收(元)", "原行", "依据"), rows)
        report.summary["煤电月度回收(元)"] = sum(r[6] for r in rows)
    if "煤电年度" in book.names:
        price = cfg.num("全部煤电年度中长期均价(元/MWh)", minimum=0)
        report.summary["全部煤电年度中长期均价(元/MWh)"] = price
        rows = []
        for name, row in units(book, "煤电年度"):
            prior = row.num("上年上网量(MWh)", minimum=0)
            signed = row.num("年度签约(MWh)", minimum=0)
            target = prior * D(".6")
            gap = max(ZERO, target - signed)
            charge = gap * price * D(".12")
            if gap:
                report.alert("复核", row.loc, "煤电年度签约", f"{name} 年度差 {plain(gap)} MWh。")
            rows.append((name, prior, target, signed, gap, charge, charge/12, row.loc, row["依据"]))
        report.table("煤电年度", ("主体", "上年上网量(MWh)", "应签(MWh)", "已签(MWh)", "缺额(MWh)", "全年考核(元)",
                     "月均分摊(元)", "原行", "依据"), rows)
        total = sum(r[5] for r in rows)
        report.summary.update({"煤电全年考核(元)": total, "其中本月分摊(元)": total/12})
    report.notes.append("每张表按交易单元分别计算，年度考核按月均分，不把全年金额重复入账。未计算对侧分享、履约追加或特殊豁免。")
    return report
