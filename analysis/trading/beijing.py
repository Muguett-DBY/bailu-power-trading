"""Beijing monthly deviation rate, unit price and citywide allocation, annual plan only."""

from datetime import date
from decimal import ROUND_HALF_UP

from .book import HUNDRED, ZERO, D, Report, plain

# The annual notices changed both the reference price and the multipliers.
PLANS = {
    2026: ("京津唐月度竞价出清价(元/MWh)", (0, 10, 15, 20),
           "https://www.beijing.gov.cn/zhengce/zhengcefagui/202512/t20251209_4330410.html"),
    2027: ("京津唐燃煤月度偏差结算价(元/MWh)", (0, 2, 5, 10),
           "https://csglw.beijing.gov.cn/zwxx/2024zcwj/202611/t20261118_4951205.html"),
}
CENT = D("0.01")


def fund_amount(cfg):
    lhs, rhs, stated = "全市用户侧费用(元)", "全市电网侧费用(元)", "公示M(元)"
    if cfg.get(lhs) is None and cfg.get(rhs) is None:
        return cfg.num(stated) if cfg.get(stated) is not None else None
    amount = cfg.num(lhs) - cfg.num(rhs)
    if cfg.get(stated) is not None and cfg.num(stated) != amount:
        raise ValueError("公示M与用户侧费用减电网侧费用不一致，请核对追补所属月份和正负号。")
    return amount


def evaluate(book):
    cfg = book.settings()
    cfg.choice("市场", ("北京",))
    cfg.choice("采用规则", ("年度交易方案",))
    year = date.fromisoformat(plain(cfg["账期"]) + "-01").year
    if year not in PLANS:
        raise ValueError("北京偏差底稿限 2026、2027 年，现货结算试运行另核。")
    price_field, steps, url = PLANS[year]
    ref = cfg.num(price_field)
    scope = cfg.choice("分摊范围", ("全市明细", "部分主体"))
    complete = scope == "全市明细"
    amount = fund_amount(cfg)
    report = Report("北京批发用户和售电公司月度偏差核价、差额资金分摊")
    report.summary.update({key: cfg[key] for key in ("市场", "账期", "分摊范围", "口径来源")})
    report.summary[price_field] = ref
    report.notes += [
        f"京管发〔{year-1}〕4号，{year} 年市场化交易方案五（一）（二）。按年度方案原始系数试算，另行调整或现货试运行月份不套用。{url}",
        "偏差量=实用−合同。合同含年度分月、月度、转让和绿电等。按当月 K 所在档列系数和偏差电价，不推定零合同的电价。",
        "M=全市用户侧费用−电网侧费用，追退补计入追补月。M>0 时 Fi=Qi×(1−Xi)²，M<0 时 Fi=Qi×Xi²。Mi=M×Fi/全市F，保留方案正负号。",
        "Qi 为偏差电量绝对值。零合同或 |K|≥1 时仅分摊用的 Xi 换成其他 |K|<1 的最大值。分摊按分展示，不自动调整尾差。",
    ]
    prices, inputs, names = [], [], set()
    for row in book.rows("主体偏差"):
        key = plain(row["主体"])
        if key in names:
            raise ValueError(f"{row.loc} {key} 重复，请按月度结算主体合并后再算。")
        names.add(key)
        kind = row.choice("类型", ("批发用户", "售电公司"))
        contract = row.num("合同电量(MWh)", minimum=0)
        usage = row.num("实用电量(MWh)", minimum=0)
        diff = usage - contract
        rate = x = u = price = avg = None
        if contract:
            rate = diff * HUNDRED / contract
            x = abs(rate) / HUNDRED
            if diff:
                avg = row.num("中长期均价(元/MWh)")
                tier = sum(abs(rate) > edge for edge in (5, 15, 40))
                change = D(steps[tier]) / HUNDRED
                u = 1 + change if diff > 0 else 1 - change
                price = (max(ref, avg) if diff > 0 else min(ref, avg)) * u
        elif diff:
            report.alert("待核", row.loc, "零合同偏差价", f"{key} 合同量为零，不能用分摊替代率计算偏差电价。")
        prices.append((key, kind, contract, usage, diff, rate, avg, ref, u, price, row.loc, row["依据"]))
        inputs.append((key, abs(diff), x, row))
    if not inputs:
        raise ValueError("主体偏差表没有结算主体。")
    report.table("偏差核价", ("主体", "类型", "合同电量(MWh)", "实用电量(MWh)", "偏差量(MWh)", "K(%)",
                             "中长期均价(元/MWh)", price_field, "所用系数", "偏差价(元/MWh)", "原行", "依据"), prices)
    report.summary.update({"结算主体数": len(inputs), "全市差额M(元)": amount})
    if amount is None:
        report.alert("待补", "参数", "差额资金", "缺全市 M 或两侧费用，不能按偏差方向推断 M 的正负。")
        return report
    allocate(report, cfg, inputs, complete, amount)
    return report


def allocate(report, cfg, inputs, complete, amount):
    local_max = max((x for _, _, x, _ in inputs if x is not None and x < 1), default=None)
    substitute = local_max if complete else None
    if not complete and cfg.get("公示替代率(%)") is not None:
        substitute = cfg.num("公示替代率(%)", minimum=0) / HUNDRED
        if substitute >= 1 or local_max is not None and substitute < local_max:
            raise ValueError("公示替代率须小于100%，且不低于已知主体中小于100%的最大绝对偏差率。")
    bases = []
    known = ZERO
    for key, q, x, row in inputs:
        adjusted = x is None or x >= 1
        xi = substitute if adjusted else x
        reason = "替代" if adjusted else "原值"
        if not amount or not q:
            f = ZERO
            reason = "M为零" if not amount else "无偏差量"
        elif xi is None:
            report.alert("待核", row.loc, "分摊替代率", f"{key} 需核全市其他绝对偏差率小于100%的最大值。")
            f = None
        else:
            f = q * ((1-xi) if amount > 0 else xi) ** 2
            known += f
        bases.append((key, q, xi, reason, f, row))
    total = None
    if complete:
        if all(a[4] is not None for a in bases):
            total = known
    elif cfg.get("公示F(MWh)") is not None:
        total = cfg.num("公示F(MWh)", minimum=0)
        if amount and known > total:
            raise ValueError("已知主体分摊基数合计超过公示F，请核对单位、月份和替代率。")
    if amount and not total:
        report.alert("待核", "参数", "全市分摊基数", "全市F为零或不全，不能按本方小计分摊。请补全市核定值或完整明细。")
    allocated, resolved, detail = ZERO, 0, []
    for key, q, xi, reason, f, row in bases:
        share = f / total if amount and total and f is not None else None
        value = ZERO if not amount else None
        if share is not None:
            value = (amount * f / total).quantize(CENT, rounding=ROUND_HALF_UP)
        if value is not None:
            allocated += value
            resolved += 1
        issued = delta = None
        if row.get("结算单Mi(元)") is not None:
            issued = row.num("结算单Mi(元)")
            if value is not None and (delta := value-issued):
                report.alert("核差", row.loc, "分摊差额", f"{key} 试算减结算单为 {plain(delta)} 元，核对符号和尾差。")
        detail.append((key, q, xi, reason, f, share, value, issued, delta, row.loc))
    report.table("差额分摊", ("主体", "Qi(MWh)", "Xi(小数)", "取值", "Fi(MWh)", "占全市F(小数)", "Mi(元)",
                              "结算单Mi(元)", "试算减结算单(元)", "原行"), detail)
    report.summary.update({"全市F(MWh)": total, "可算主体数": resolved,
                           "可算主体Mi合计(元)": allocated if resolved else None})
    if complete and resolved == len(inputs):
        report.summary["M减逐户分摊尾差(元)"] = amount - allocated
