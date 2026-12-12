"""Tianjin 2027 retail and wholesale energy. 津工信电力〔2026〕19号, annexes 1 and 2."""

from calendar import monthrange
from datetime import date
from decimal import ROUND_HALF_UP

from .book import ZERO, D, Report, plain

SOURCE = "https://gyxxh.tj.gov.cn/ZWGK4147/ZCWJ6355/wjwj/202611/t20261113_7655646.html"
TYPES = ("区外绿电", "区内绿电", "常规")
CAP = D("1.01")
PRICE_LIMIT = D(376) * CAP


def price(value):
    return value.quantize(D(".001"), rounding=ROUND_HALF_UP)


def agreed(value, loc):
    if price(value) != value:
        raise ValueError(f"{loc} 价格以元/MWh 计，最多三位小数。")
    return value


def package(row, mean, used):
    kind = row.choice("套餐", ("价差分成", "包偏差"))
    fix = agreed(row.num("固定价(元/MWh)", minimum=0, maximum=PRICE_LIMIT), row.loc)
    if kind == "价差分成":
        share = row.num("分成(%)", minimum=50, maximum=100) / 100
        rate = row.num("考核系数(%)", minimum=0, maximum=2) / 100
        if share % D(".01") or rate % D(".001"):
            raise ValueError(f"{row.loc} 分成比例应为整数百分数，考核系数以百分数计最多一位小数。")
        threshold = ZERO
    else:
        if (row.get("分成(%)") is not None and row.num("分成(%)") != 50
                or row.get("考核系数(%)") is not None and row.num("考核系数(%)") != 0):
            raise ValueError(f"{row.loc} 包偏差按 50% 分成，考核系数为零。")
        share, rate, threshold = D(".5"), ZERO, D(2)
    deal = price(fix - max(fix - mean - threshold, ZERO) * share)
    amounts = [row.num(key, minimum=0) for key in ("常规合同(MWh)", "绿电合同(MWh)")]
    contract = sum(amounts)
    if not contract or any(amount % D(".001") for amount in amounts):
        raise ValueError(f"{row.loc} 常规、绿电合同以 MWh 计最多三位小数，至少一项大于零。")
    difference = abs(used - contract)
    exempt = min(difference, row.num("协议免责(MWh)", minimum=0))
    fee_price = price(deal * rate if used else deal * rate / 2)
    penalty = (difference - exempt) * fee_price
    gross = used * deal + penalty
    blended = price(gross / used) if used else None
    adjustment = gross - used * deal * CAP if used and blended > price(deal * CAP) else ZERO
    return (contract, difference, exempt, deal, fee_price, penalty, blended, adjustment, gross - adjustment)


def evaluate(book):
    cfg = book.settings()
    month = date.fromisoformat(plain(cfg["账期"]) + "-01")
    if month.year != 2027 or cfg["市场"] != "天津":
        raise ValueError("天津 2027 年度方案仅用于 2027 年天津账期。")
    report = Report("天津售电公司月度电能量复核")
    summary = report.summary
    summary.update({k: cfg[k] for k in ("主体", "市场", "账期", "口径来源")})
    base = agreed(cfg.num("基础价(元/MWh)", minimum=0), "参数")
    loss = cfg.num("综合线损率(%)", minimum=0, maximum=100) / 100
    contracts = {}
    for r in book.rows("批发"):
        k = r.choice("类别", TYPES)
        if k in contracts:
            raise ValueError(f"{r.loc} {k} 重复。同类先合并合同及转让，按净量、净额各报一行。")
        qty = r.num("净合同(MWh)", minimum=0)
        amount = r.num("合同电能量费(元)")
        if not qty and amount:
            raise ValueError(f"{r.loc} 净量为零而合同金额非零，请单独核实转让差额和加权均价口径。")
        contracts[k] = (qty, amount, r.loc)
    if set(contracts) != set(TYPES):
        raise ValueError("批发须列区外绿电、区内绿电、常规三类。确无合同时将该类数量及金额填 0。")
    signed = sum(q for q, _, _ in contracts.values())
    over = price(base * D("1.02"))
    mean = price(sum(v for _, v, _ in contracts.values()) / signed) if signed else over
    summary["批发中长期加权均价(元/MWh)"] = mean
    if not signed:
        report.notes.append("未形成批发中长期合同，套餐定价的均价取超用电价。")
    accounts, retail, areas, capacity = set(), [], [], []
    hours = monthrange(month.year, month.month)[1] * 24
    loads = dict.fromkeys(TYPES, ZERO)
    allocated = dict.fromkeys(TYPES[:2], ZERO)
    for r in book.rows("零售"):
        user = plain(r["户号"])
        if user in accounts:
            raise ValueError(f"{r.loc} 同一月份同一户重复。按独立套餐结算单元归并后再算。")
        accounts.add(user)
        gross = r.num("总用电(MWh)", minimum=0)
        first = r.num("优先已结(MWh)", minimum=0, maximum=gross)
        remaining = gross - first
        outside = r.num("区外预分配(MWh)", minimum=0)
        inside = r.num("区内预分配(MWh)", minimum=0)
        allocated["区外绿电"] += outside
        allocated["区内绿电"] += inside
        assigned = outside + inside
        eligible = min(assigned, r.num("绿电合同(MWh)", minimum=0)) * (1 - loss)
        green = min(remaining, eligible)
        external = green * outside / assigned if assigned else ZERO
        conventional = remaining - green
        loads["区外绿电"] += external
        loads["区内绿电"] += green - external
        loads["常规"] += conventional
        areas.append((user, gross, first, remaining, eligible, external, green - external, conventional, r.loc))
        row = package(r, mean, remaining)
        retail.append((user, r["套餐"], remaining, *row, r.loc))
        if r.get("合同容量(MW)") is not None or r.get("套餐外合同(MWh)") is not None:
            maximum = r.num("合同容量(MW)", minimum=0) * hours
            other = r.num("套餐外合同(MWh)", minimum=0)
            left = maximum - row[0] - other
            capacity.append((user, hours, maximum, row[0], other, left, r.loc))
            if left < 0:
                report.alert("复核", r.loc, "最大供电量", f"各品种合同总量超过容量折算上限 {plain(-left)} MWh。")
        if row[-2]:
            report.alert("提示", r.loc, "101%调节", f"电能量偏差损益调节费用 {plain(row[-2])} 元。")
        if not remaining and row[5]:
            report.alert("提示", r.loc, "零用电", "剩余电量为零，按约定考核系数的 50% 核算。")
    if not accounts:
        raise ValueError("零售表未提供当月购售电套餐。")
    if capacity:
        report.table("最大供电量", ("户号", "自然小时数", "容量折算上限(MWh)", "套餐合同(MWh)",
                               "套餐外合同(MWh)", "上限减已签(MWh)", "原行"), capacity)
    summary["已核最大供电量户数"] = len(capacity)
    if len(accounts) > len(capacity):
        report.notes.append(f"有 {len(accounts)-len(capacity)} 户未填容量和套餐外合同，未核最大供电量。")
    wholesale = []
    for k in TYPES:
        qty, amount, loc = contracts[k]
        delta = loads[k] - qty
        unit = price(amount / qty) if qty else None
        if k in allocated and allocated[k] > qty:
            report.alert("复核", loc, "超额预分配", f"{k} 的预分配电量超过批发净合同量，请核对分配和计量侧。")
        if delta > 0 and k != "常规":
            report.alert("待核", loc, "绿电超用", f"{k} 缺少适用的超用偏差价格，暂停汇总批发损益。")
            deviation = charge = invoice = None
        else:
            deviation = over if delta > 0 else price(min(base, unit) * D(".98")) if delta < 0 else None
            charge = delta * (deviation or ZERO)
            invoice = amount + charge
        wholesale.append((k, qty, unit, amount, loads[k], delta, deviation, charge, invoice, loc))

    report.table("零售", ("户号", "套餐", "套餐用电(MWh)", "合同(MWh)", "绝对偏差(MWh)", "实际免责(MWh)",
                        "合同价(元/MWh)", "考核价(元/MWh)", "考核费(元)", "综合价(元/MWh)", "调节费(元)",
                        "售电收入(元)", "原行"), retail)
    report.table("用电分劈", ("户号", "总用电(MWh)", "优先已结(MWh)", "剩余M(MWh)", "扣损上限L(MWh)",
                           "区外绿电(MWh)", "区内绿电(MWh)", "常规(MWh)", "原行"), areas)
    report.table("批发", ("类别", "合同(MWh)", "合同均价(元/MWh)", "合同费(元)", "对应用电(MWh)", "有向偏差(MWh)",
                        "偏差价(元/MWh)", "偏差费(元)", "电能量支出(元)", "原行"), wholesale)
    revenue = sum(r[-2] for r in retail)
    summary["套餐户数"] = len(accounts)
    summary["套餐用电(MWh)"] = sum(r[2] for r in retail)
    summary["零售电能量收入(元)"] = revenue
    if all(r[-2] is not None for r in wholesale):
        cost = sum(r[-2] for r in wholesale)
        summary["批发电能量支出(元)"] = cost
        summary["电能量交易损益(元)"] = revenue - cost
        if revenue < cost:
            report.alert("预警", "批发、零售", "批零倒挂", "本月售电公司电能量收入小于批发电能量支出。")
    report.notes.extend([
        "津工信电力〔2026〕19号附件 1 第 32–45 条及附件 2 第 7–17 条。按暂定 U1=1.02、U2=0.98、S=101% 试算，核对后续调整。",
        "先扣储能、三方绿电及小时级绿电已结电量。批发输入为含转让和应计网损、输电价格的合同电能量净额，不含环境价值。",
        "价格按元/MWh 四舍五入到三位，金额保留计算精度。正数偏差为超用。套餐收入不等于用户含峰谷浮动的电费总额。",
        "未计偏差损益账户再分配、环境价值、补偿、追退补或其他非电能量费用。", SOURCE
    ])
    return report
