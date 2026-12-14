"""Jiangxi: keep annual coverage, the daily benchmark and plant deviations on their own time axes."""

from calendar import monthrange
from datetime import date
from decimal import ROUND_HALF_UP

from .book import HUNDRED, ZERO, D, Report, delivery, end_label, period, plain, stamp
from .rolling import percent

ANNUAL = "赣能运行字〔2026〕75号 https://drc.jiangxi.gov.cn/jxsfzhggwyh/col/col14590/content/content_2128750474357116928.html"
RULE4 = "华中监能市场规〔2025〕118号 https://hzj.nea.gov.cn/xxgk/zcfg/202601/P020260106377978984439.pdf#page="
RULE5 = "华中监能市场规〔2026〕120号 https://hzj.nea.gov.cn/xxgk/zcfg/202612/P020261210703012281155.pdf#page="
COAL = "燃煤机组"


def cents(value):
    return value.quantize(D("0.01"), rounding=ROUND_HALF_UP)


def signing(book):
    cfg = book.settings()
    cfg.choice("市场", ("江西",))
    cfg.choice("交割年度", ("2027",))
    cutoff = stamp(cfg["核验时点"])
    report = Report("江西年度签约、全年覆盖和集中竞价")
    report.summary.update({"市场": "江西", "交割年度": 2027, "核验时点": cutoff, "认定口径": cfg["认定口径"]})
    detail, names = [], set()
    for row in book.rows("签约快照"):
        name = plain(row["主体"])
        if name in names:
            raise ValueError(f"{row.loc} 主体重复，每个考核单元只填核验时点的一份净额。")
        names.add(name)
        coal = row.choice("类型", ("市场化用户", "电网代理购电", COAL)) == COAL
        if stamp(row["可用时间"]) > cutoff:
            raise ValueError(f"{row.loc} 晚于核验时点，请换用当时已经确认的快照。")
        previous = row.num("上年基数(MWh)", minimum=0)
        expected = row.num("全年预计(MWh)", minimum=0)
        annual = row.num("年度合同(MWh)", minimum=0)
        auction = row.num("年度集竞(MWh)", minimum=0, maximum=annual)
        later = row.num("后续净签(MWh)", minimum=-annual)
        first = row.num("年度分配机制(MWh)", minimum=0)
        extra = row.num("月度新增机制(MWh)", minimum=0)
        if coal and (first or extra):
            raise ValueError(f"{row.loc} 燃煤机组签约量不能加用户侧分配的机制电量。")
        base = (row.num("集竞认定分母(MWh)", minimum=auction)
                if row.get("集竞认定分母(MWh)") is not None else None)
        yearly, total = annual + first, annual + first + later + extra
        outcomes = []
        for check, numerator, denominator, rate in (
            ("年度", yearly, previous, 60), ("全年", total, expected, 80), ("年度集竞", auction, base, 10),
        ):
            if not denominator:
                need = gap = None
                report.alert("待核", row.loc, check + "缺分母", f"{name} 请核对认定基数及新主体安排。")
            else:
                need = denominator * rate / HUNDRED
                gap = max(ZERO, need - numerator)
                if gap:
                    report.alert("提示", row.loc, check + "差额", f"{name} 按当前分母仍差 {plain(gap)} MWh。")
            outcomes.extend((numerator, denominator, percent(numerator, denominator), need, gap))
        if len(detail) < 5:
            report.highlights[name] = dict(zip(("年度缺口(MWh)", "全年缺口(MWh)", "集竞缺口(MWh)"), outcomes[4::5]))
        detail.append((name, row["类型"], *outcomes, first, extra, annual, later, row["可用时间"], row["来源"], row.loc))
    if not detail:
        raise ValueError("签约快照缺明细。")
    report.summary["考核单元数"] = len(detail)
    headings = tuple(f"{label}{field}" for label in ("年度", "全年", "集竞")
                     for field in ("计入(MWh)", "分母(MWh)", "比例(%)", "目标(MWh)", "缺口(MWh)"))
    report.table("三项核验", ("主体", "类型", *headings, "年度机制(MWh)", "后续增配(MWh)", "年度实签(MWh)",
                         "后续净签(MWh)", "可用时间", "来源", "原行"), detail)
    report.notes.extend([
        "年度按上年用电量或实际上网电量的60%，全年按预计用电量或上网电量的80%。用电侧只加已分配且未计入合同列的机制电量。",
        "集竞按机构认定的年度中长期合同电量的10%。缺口按当前分母计算，新增成交改变分母时须重算。显示比例保留两位，缺口用原数。",
        "第二部分（一）、（四）。" + ANNUAL,
    ])
    return report


def month(book, topic):
    cfg = book.settings()
    cfg.choice("市场", ("江西",))
    first = date.fromisoformat(plain(cfg["账期"]) + "-01")
    if not 2026 <= first.year <= 2028:
        raise ValueError("仅覆盖江西2026年修订版及2027至2028年5.0版。")
    report = Report(topic)
    report.summary.update({k: cfg[k] for k in ("市场", "主体", "账期", "口径来源")})
    report.summary["结算细则"] = "5.0版" if first.year >= 2027 else "试行4.0修订版"
    return cfg, first, report


def days(book, sheet, first, count, report):
    groups = {}
    for row in book.rows(sheet):
        day = delivery(row["交易日"])
        if day.replace(day=1) != first:
            raise ValueError(f"{row.loc} 交易日不在参数账期。")
        slot = period(row["时段"], count, row.loc)
        slots = groups.setdefault(day, {})
        if slot in slots:
            raise ValueError(f"{row.loc} 与 {slots[slot].loc} 为同一时段。")
        slots[slot] = row
    if not groups:
        raise ValueError(f"{sheet} 缺明细。")
    report.summary["已提供天数"] = len(groups)
    report.summary["账期天数"] = monthrange(first.year, first.month)[1]
    if len(groups) < report.summary["账期天数"]:
        report.alert("提示", sheet, "仅核所列日期", "未覆盖全月，结果不能当作月度结算金额。")
    for day in sorted(groups):
        if len(groups[day]) != count:
            absent = next(i for i in range(1, count+1) if i not in groups[day])
            raise ValueError(f"{sheet} {day} 应有 {count} 点，首个缺点为 {end_label(absent, count)}。")
        yield day, [groups[day][i] for i in range(1, count+1)]


def renewable(book):
    cfg, first, report = month(book, "江西风电、光伏出力偏差回收")
    new = first.year >= 2027
    source = cfg.choice("电源类型", ("风电", "光伏"))
    price = cfg.num("同类型月均价(元/MWh)") if cfg.get("同类型月均价(元/MWh)") is not None else None
    if price is None:
        report.alert("待核", "参数", "缺同类型月均价", "仅核考核电量，取得对应均价后再算费用。")
    up = cfg.num("正偏差率(%)", minimum=0) / HUNDRED
    down = cfg.num("负偏差率(%)", minimum=0) / HUNDRED
    factor = cfg.num("电费系数K", minimum=0)
    if (up, down, factor) != (D("0.02"), D("0.06"), D("0.7") if new else D(1)):
        if not new and factor != 1:
            raise ValueError("4.0修订版没有5.0版的电费系数，旧版 K 填 1。")
        report.notes.append("采用调整参数，依据 " + plain(cfg["调整文件"]))
    report.summary.update({"电源类型": source, "正偏差率(%)": up*100, "负偏差率(%)": down*100,
                           "电费系数K": factor, "同类型月均价(元/MWh)": price})
    detail, daily = [], []
    plus = minus = ZERO
    for day, rows in days(book, "出力", first, 96, report):
        positive = negative = ZERO
        for slot, row in enumerate(rows, 1):
            actual = row.num("电源实发(MW)", minimum=0)
            cleared = row.num("电源出清(MW)", minimum=0)
            if new:
                actual += row.num("配储实发(MW)")
                cleared += row.num("配储出清(MW)")
            exemption = row.choice("认定", ("计入", "电网原因", "计划性试验", "其他已核免考") if new else ("计入",))
            limit_up, limit_down = max(D(2), cleared * up), max(D(2), cleared * down)
            diff = actual - cleared
            p = m = ZERO
            if exemption == "计入":
                p = max(ZERO, diff - limit_up) * 2 / 4
                m = max(ZERO, -diff - limit_down) / 4
            positive += p
            negative += m
            detail.append((day, end_label(slot, 96), actual, cleared, diff, limit_up, limit_down, exemption, p, m,
                           row["来源"], row.loc))
        plus += positive
        minus += negative
        daily.append((day, positive, negative, positive+negative))
    report.table("出力核对", ("交易日", "时刻", "考核口径实际(MW)", "考核口径出清(MW)", "实际减出清(MW)", "正容差(MW)",
                          "负容差(MW)", "认定", "正考核(MWh)", "负考核(MWh)", "来源", "原行"), detail)
    report.table("日汇总", ("交易日", "正考核(MWh)", "负考核(MWh)", "合计(MWh)"), daily)
    fee = cents((plus + minus) * factor * price) if price is not None else None
    report.summary.update({"正考核(MWh)": plus, "负考核(MWh)": minus, "所列日电费试算(元)": fee})
    report.notes.append("每15分钟整点按超出容差的功率乘15/60，正偏差另乘2。逐点不舍入，合计电费四舍五入到分。")
    if new:
        report.notes.append("含场内配储，充电为负。用全省直接参与交易的同类型月度电能量均价，剔除调试和未直接参与交易部分。第90、91条。" + RULE5 + "213")
    else:
        report.notes.append("不计配储。用全省同类型月度电能量均价。第75、76条。" + RULE4 + "185")
    return report


def adjustment(row, coal, new):
    """Difference in the contract leg only. Day-ahead and real-time legs cancel."""
    tag = row.choice("调度标签", ("正常", "停备", "检修调整") if coal else ("正常",))
    q = row.num("省内结算量(MWh)", minimum=0)
    contract = row.num("省内合同(MWh)", minimum=0)
    mechanism = row.num("机制电量(MWh)", minimum=0)
    if coal and mechanism:
        raise ValueError(f"{row.loc} 煤电标准值不叠加用户机制电量。")
    counted = mechanism if new else ZERO
    coverage = contract + counted
    ref = row.num("参考点价(元/MWh)")
    own = row.num("自身合约均价(元/MWh)") if contract else None
    original = contract * (own - ref) if contract else ZERO
    adjusted, price, standard, reason = contract, None, original, "区间内"
    if not q and coverage and tag != "停备":
        adjusted = standard = None
        reason = "分母为零，需核机构口径"
    elif not contract and tag == "检修调整":
        # This period settles separately. Neither fee enters daily recovery.
        adjusted = None
        reason = "免回收，另核标准值结算"
    elif not contract and counted > D("1.1") * q:
        # Art. 93(3) takes priority over the usual 120% upper bound.
        adjusted = D("1.1") * q - counted
        price = row.num("同侧合约均价(元/MWh)")
        standard = adjusted * (price - ref)
        reason = "零合同，按110%减机制"
    elif coverage < D("0.8") * q:
        adjusted = D("0.8") * q - counted
        price = row.num("同侧合约均价(元/MWh)")
        standard = original + (adjusted - contract) * (price - ref)
        reason = "补至80%"
    elif coverage > D("1.2") * q:
        if tag == "停备":
            reason = "停备，取消上限"
        else:
            adjusted = D("1.2") * q - counted
            price = own
            standard = adjusted * (price - ref)
            reason = "减至120%"
    elif not q:
        reason = "量均为零"
    delta = None if standard is None else (original - standard if coal else standard - original)
    return (q, contract, mechanism, counted, percent(coverage, q), tag, adjusted, ref, own, price, original, standard, reason, delta)


def standard(book):
    cfg, first, report = month(book, "江西中长期分时标准值与日偏差回收")
    new = first.year >= 2027
    coal = cfg.choice("类型", ("批发用户", "售电公司", "代理工商业", COAL)) == COAL
    cfg.choice("参考点口径", ("同一时段单一参考点",))
    report.summary["类型"] = cfg["类型"]
    detail, daily = [], []
    total, unresolved = ZERO, 0
    for day, rows in days(book, "省内合约", first, 48, report):
        pending, net = False, ZERO
        for slot, row in enumerate(rows, 1):
            result = adjustment(row, coal, new)
            delta = result[-1]
            if delta is None:
                pending = True
                report.alert("待核", row.loc, "分母为零", "省内结算量为零而分子不为零，当日暂不出回收额。")
            else:
                net += delta
            detail.append((day, end_label(slot, 48), *result, row["来源"], row.loc))
        if pending:
            unresolved += 1
            daily.append((day, None, None, "存在待核时段"))
        else:
            recovered = max(ZERO, net)
            daily.append((day, net, recovered, "按日取正"))
            total += recovered
    report.table("分时标准值", ("交易日", "时段末", "省内结算量(MWh)", "省内合同(MWh)", "机制电量(MWh)", "计入机制(MWh)",
                           "覆盖率(%)", "标签", "调整后合同(MWh)", "参考点价(元/MWh)", "自身均价(元/MWh)", "调整用价(元/MWh)",
                           "原差价电费(元)", "回收对标差价电费(元)", "处理", "回收方向差额(元)", "来源", "原行"), detail)
    report.table("日回收", ("交易日", "回收方向净差(元)", "回收额(元)", "处理"), daily)
    report.summary.update({"待核天数": unresolved, "已核日回收合计(元)": cents(total) if unresolved < len(daily) else None})
    report.notes.append("对同一时段，日前和实时两项相消。用户算标准减原值，燃煤算原值减标准，48段相抵后逐日取正。合计四舍五入到分，不含月度分享。")
    if coal:
        report.notes.append("仅用已认定标签。检修调整且零合同的时段不计入回收，标准值结算费用另核。5.0版停备时段按暂定系数1，另查不得增持。")
    else:
        report.notes.append("5.0版用户分子加机制电量，4.0修订版不加。补足用同侧当段市场均价，削减用自身均价。零合同且机制超过110%时保留负调整量。")
    report.notes.append("第87至89、92至93条。" + RULE5 + "210" if new else "第72至74、77至78条。" + RULE4 + "183")
    return report


FIXED_USERS = ("电气化铁路牵引", "城市轨道交通", "自来水生产", "享受免税政策的残疾人开办的福利工厂", "监狱生产企业", "自愿选择不执行峰谷电价的污水处理企业")


def retail(book):
    cfg, first, report = month(book, "江西联动价格与基准浮动套餐")
    if first.year != 2027:
        raise ValueError("此模板核对2027年售电公司与零售用户的普通电能量套餐。")
    group = cfg.choice("用户类别", ("普通工商业", *FIXED_USERS))
    base = cfg.num("不分时批发均价(元/MWh)")
    metered = cfg.num("月抄表量(MWh)", minimum=0)
    curve = {}
    for row in book.rows("分时价量"):
        slot = period(row["时段"], 48, row.loc)
        if slot in curve:
            raise ValueError(f"{row.loc} 月度同一时段只能有一行。")
        curve[slot] = row.num("用电量(MWh)", minimum=0), row
    if len(curve) != 48 or not metered:
        raise ValueError("请提供48段月累计量价和正数月抄表量。")
    volume = sum(q for q, _ in curve.values())
    if not volume:
        raise ValueError("分时合计为零而月抄表量为正，请先核对缺数或计量倍率。")
    offset = metered-volume
    balancing = ZERO
    if offset:
        corrected = cfg.get("月差处理") in ("已确认调平", "逾期未提供修正")
        report.summary.update({"月差率(%)": percent(offset, metered), "月差处理": cfg.get("月差处理", "待核")})
        if offset >= 2 and offset*100 >= 5*metered and cfg.get("月差处理") != "逾期未提供修正":
            report.alert("待核", "参数", "达到分时修正门槛", "偏差率达到5%且偏差量达到2 MWh，请先取得电网分日分时修正量或核实是否逾期。")
            corrected = False
        elif not corrected:
            report.alert("待核", "参数", "月差处理未定", "先核实是否已修正到分时或按调平结算，暂不出应收。")
        balancing = offset*cfg.num("月度实时加权均价(元/MWh)") if corrected else None
        report.notes.append("第104条。偏差率按月抄表量作分母，保留月量减分时累计的符号。日分时已修正时请用修正后曲线重算。" + RULE5 + "224")
    report.summary.update({"用户类别": group, "月抄表量(MWh)": metered, "分时合计(MWh)": volume,
                           "月量减分时(MWh)": offset, "调平电费(元)": balancing, "不分时批发均价(元/MWh)": base})
    detail, totals, names = [], [], set()
    for offer in book.rows("套餐"):
        name = plain(offer["方案"])
        if name in names:
            raise ValueError(f"{offer.loc} 方案名重复。")
        names.add(name)
        linked = offer.choice("类型", ("联动价格", "基准浮动")) == "联动价格"
        if not linked and group not in FIXED_USERS:
            raise ValueError(f"{offer.loc} 该用户不在基准浮动的选购范围。")
        flat = offer.get("浮动费用(元)") is not None
        if flat == (offer.get("浮动价(元/MWh)") is not None):
            raise ValueError(f"{offer.loc} 浮动价与浮动费用二选一，约定为零请填0。")
        adder = offer.num("浮动费用(元)")/metered if flat else offer.num("浮动价(元/MWh)")
        a = b = rt = ZERO
        middle = "不分时"
        mode, cap = "无", None
        if linked:
            a = offer.num("α(%)", minimum=50)
            b = offer.num("β(%)", minimum=30)
            rt = HUNDRED - a - b
            if rt < 0 or adder < 0:
                raise ValueError(f"{offer.loc} 联动比例之和不能超过100%，浮动价不能为负。")
            middle = offer.choice("中长期基准", ("全部批发", "年度批发"))
            mode = offer.choice("封顶执行", ("整月均价", "逐段", "已核无封顶", "待核"))
            if mode == "已核无封顶" and offer.get("封顶上浮(%)") is not None:
                raise ValueError(f"{offer.loc} 无封顶约定与填报上浮比例冲突。")
            if mode != "已核无封顶" and (mode != "待核" or offer.get("封顶上浮(%)") is not None):
                band = offer.num("封顶上浮(%)")
                if band > 30:
                    report.alert("待核", offer.loc, "上浮超过30%", "超出原则范围，请核对合同及适用文件。")
                cap = base * (1 + band/HUNDRED)
        elif offer.get("封顶执行") not in (None, "无") or offer.get("封顶上浮(%)") is not None:
            raise ValueError(f"{offer.loc} 基准浮动不套用联动价格封顶。")
        raw_sum = capped_sum = ZERO
        for slot in range(1, 49):
            q, row = curve[slot]
            mid, spot, combined = base, None, None
            if linked:
                mid = row.num(middle + "(元/MWh)")
                spot = row.num("月度分时实时价(元/MWh)") if rt else None
                combined = row.num("售电公司综合均价(元/MWh)")
                raw = (mid*a + (spot or ZERO)*rt + combined*b)/HUNDRED + adder
            else:
                raw = base + adder
            capped = min(raw, cap) if cap is not None else raw
            raw_sum += raw*q
            capped_sum += capped*q
            detail.append((name, end_label(slot, 48), q, mid, spot, combined, adder, raw, cap,
                           capped if mode == "逐段" else None, raw*q, row.loc, row["来源"]))
        monthly = min(raw_sum, cap*volume) if cap is not None else raw_sum
        extra = offer.num("已核考核费(元)")
        energy = capped_sum if mode == "逐段" else monthly
        if mode == "待核":
            note = "分别列整月和逐段试算。" if cap is not None else "缺上浮比例，先列限价前电费。"
            report.alert("待核", offer.loc, "封顶执行口径", note + "请确认平台执行口径后再出应收。")
            energy = None
        total = cents(energy + balancing + extra) if energy is not None and balancing is not None else None
        if len(totals) < 5:
            report.highlights[name] = {"限价前(元)": cents(raw_sum), "封顶执行": mode, "电能量应收含考核(元)": total}
        totals.append((name, offer["类型"], middle, a, rt, b, adder, mode, cap, raw_sum,
                       monthly if cap is not None else None, capped_sum if cap is not None else None,
                       energy, balancing, extra, total, offer.loc, offer["依据"]))
    if not totals:
        raise ValueError("请提供套餐明细。")
    report.table("套餐对比", ("方案", "类型", "中长期基准", "α(%)", "实时(%)", "β(%)", "浮动价(元/MWh)", "封顶执行",
                        "上限(元/MWh)", "限价前(元)", "整月封顶试算(元)", "逐段封顶试算(元)", "套餐电费(元)", "调平电费(元)",
                        "已核考核费(元)", "电能量应收含考核(元)", "原行", "依据"), totals)
    report.table("逐段核对", ("方案", "时段末", "用电量(MWh)", "中长期基准(元/MWh)", "分时实时(元/MWh)", "综合价(元/MWh)",
                           "浮动(元/MWh)", "原价(元/MWh)", "封顶价(元/MWh)", "逐段执行价(元/MWh)", "限价前(元)", "原行", "来源"), detail)
    report.notes.extend([
        "零售细则附件1、3。综合价为全体直接参与交易售电公司分时综合均价，剔除市场运营费用。浮动费用除月抄表量。" + RULE5 + "276",
        "套餐价格与封顶条款见附件3。" + RULE5 + "280",
        "整月和逐段均以分时量为基础，按已核平台口径选用。结算细则第75条，另计调平与合同考核，应收合计到分，不含绿电环境价值、输配等。" + RULE5 + "205",
        "年度安排第二部分（五）。" + ANNUAL,
    ])
    return report
