"""Load-side demand response: trace an aggregation book from the call to settlement evidence."""

from collections import defaultdict
from datetime import date

from .book import D, Report, delivery, end_label, period, plain
from .curves import steps

GUIDE = "https://www.ndrc.gov.cn/xwdt/tzgg/202612/P020261201567486773944.pdf#page=4"


def resources(book, cfg, day, report):
    """Only one effective resource per meter in the unit under review."""
    registered = {}
    meters = {}
    relations = defaultdict(set)
    nodes = set()
    register = []
    for row in book.rows("资源"):
        start, end = delivery(row["生效日"]), delivery(row["终止日"])
        if start > end:
            raise ValueError(f"{row.loc} 资源合同的生效日迟于终止日。")
        if not start <= day <= end:
            continue
        asset, meter = plain(row["资源"]), plain(row["计量点"])
        operator, unit = plain(row["运营商"]), plain(row["聚合单元"])
        relations[asset].add((operator, unit, row.loc))
        if operator != plain(cfg["运营商"]) or unit != plain(cfg["聚合单元"]):
            continue
        if asset in registered or meter in meters:
            raise ValueError(f"{row.loc} 资源 {asset} 或计量点 {meter} 对应多个有效记录，不能重复累计。")
        registered[asset], meters[meter] = meter, asset
        node = plain(row["节点"])
        nodes.add(node)
        register.append((asset, meter, node, start, end, row["合同号"], row.loc))
    if not registered:
        raise ValueError(f"{day} 没有找到指定运营商、聚合单元的有效调节服务关系。")
    for asset in registered:
        linked = relations[asset]
        if len(linked) > 1:
            refs = "、".join(f"{op}/{unit} {loc}" for op, unit, loc in sorted(linked))
            report.alert("复核", "资源", "重复聚合", f"资源 {asset} 有多条同时生效的调节服务关系。{refs}。核对平台有效归属。")
    if cfg.choice("参与现货", ("是", "否")) == "是" and len(nodes) > 1:
        report.alert("复核", "资源", "跨节点", "同一现货聚合单元涉及多个出清节点，请核对当地适用条件。")
    report.table("有效清单", ("资源", "计量点", "节点", "生效日", "终止日", "合同号", "原行"), register)
    report.summary["在册资源数"] = len(registered)
    return registered


def evaluate(book):
    cfg = book.settings()
    day, count = delivery(cfg["执行日"]), steps(cfg)
    report = Report("负荷侧聚合响应核对")
    fields = ("市场", "运营商", "聚合单元", "执行日", "调用单号", "方向", "基线依据", "口径来源")
    report.summary.update({k: cfg[k] for k in fields})
    if day < date(2026, 12, 1):
        report.notes.append("执行日早于发改办能源〔2026〕814号公开日。仅供内部对数，适用版本另查。")
    capacity = cfg.num("核定调节能力(MW)", minimum=0)
    duration = cfg.num("连续响应能力(分钟)", minimum=0)
    if capacity < 1 or duration < 60:
        report.alert("复核", "参数", "能力登记", "核实指引第（四）项原则条件及本地例外。核定能力与本次调用量分开检查。")
    sign = 1 if cfg.choice("方向", ("削峰", "填谷")) == "削峰" else -1
    active = resources(book, cfg, day, report)
    calls, points = {}, defaultdict(dict)
    for row in book.rows("调用"):
        pos = period(row["时段"], count, row.loc)
        if pos in calls:
            raise ValueError(f"{row.loc} 调用时段重复。一张底稿只核一笔调用，先核对修订回执。")
        calls[pos] = row
    if not calls:
        raise ValueError("没有提供调用时段。")
    source = []
    for row in book.rows("分户计量"):
        pos = period(row["时段"], count, row.loc)
        asset, meter = plain(row["资源"]), plain(row["计量点"])
        if delivery(row["执行日"]) != day or pos not in calls:
            continue
        if active.get(asset) != meter:
            raise ValueError(f"{row.loc} 资源 {asset}、计量点 {meter} 与有效清单不匹配。")
        if asset in points[pos]:
            raise ValueError(f"{row.loc} 同一资源在同一调用时段重复计量。")
        base = row.energy("核定下网基线", count)
        load, feed = row.energy("下网", count), row.energy("上网", count)
        response = sign * (base - load)
        points[pos][asset] = base, load, feed
        source.append((pos, asset, meter, base, load, feed, response, row.loc, row["计量来源"]))
    report.table("分户核对", ("序号", "资源", "计量点", "基线(MWh)", "下网(MWh)", "上网(MWh)",
                           "有向调节量(MWh)", "原行", "计量来源"), source)

    values, missing, pending = [], [], []
    start = None
    previous = 0
    for pos, row in sorted(calls.items()):
        if start is None or pos != previous + 1:
            start = pos
        previous = pos
        if (pos - start + 1) * 1440 > count * duration >= (pos - start) * 1440:
            report.alert("复核", row.loc, "连续时长", "连续调用时段超过所填连续响应能力。")
        target = row.num("指令(MW)", minimum=0)
        if target > capacity:
            report.alert("复核", row.loc, "指令超过能力", f"{plain(target)} MW 超出核定的 {plain(capacity)} MW。")
        if not row.get("回执号"):
            report.alert("待核", row.loc, "指令回执", "缺少指令回执，核对调用状态和最终版本。")
        official = proof = None
        if row.get("机构认定(MWh)") is None:
            pending.append(pos)
        else:
            official = row.num("机构认定(MWh)")
            proof = row["认定来源"]
        expected = target * 24 / count
        base = load = feed = actual = gap = diff = None
        if len(points[pos]) != len(active):
            missing.extend((pos, name, active[name], row.loc) for name in active if name not in points[pos])
        else:
            base, load, feed = (sum(group) for group in zip(*points[pos].values()))
            actual = sign * (base - load)
            gap = actual - expected
            if actual < 0:
                report.alert("复核", row.loc, "反向响应", f"调节方向与指令相反，量为 {plain(actual)} MWh。")
            elif gap < 0:
                report.alert("提示", row.loc, "低于指令", f"下网侧实测差额 {plain(gap)} MWh，另核当地容差和考核办法。")
            if official is not None:
                diff = official - actual
                if diff:
                    report.alert("复核", row.loc, "认定差额", f"机构认定减内部复算为 {plain(diff)} MWh。核实补数、封顶和基线版本。")
        values.append((pos, end_label(pos, count), expected, base, load, feed, actual, gap, official, diff,
                       row.get("回执号"), proof, row.loc))
    columns = ("序号", "时段止", "指令(MWh)", "基线(MWh)", "下网(MWh)", "上网(MWh)", "有向调节量(MWh)",
               "相对指令(MWh)", "机构认定(MWh)", "认定减复算(MWh)", "回执号", "认定来源", "原行")
    report.table("调用核对", columns, values)
    if missing:
        report.table("计量缺口", ("序号", "资源", "计量点", "调用行"), missing)
        report.alert("待核", "计量缺口", "缺计量", f"缺 {len(missing)} 个分户点，暂不出整单实测合计。")
    if pending:
        report.alert("待核", "调用", "认定未齐", f"有 {len(pending)} 个时段未提供认定值，不能用复算量替代。")
    report.summary.update({"调用时段": len(values), "未认定时段": len(pending), "分户缺点数": len(missing)})
    for i in range(2, 10):
        if all(v[i] is not None for v in values):
            report.summary[columns[i]] = sum(v[i] for v in values)
    scheduled = report.summary[columns[2]]
    if scheduled and not missing:
        report.summary["内部响应比(%)"] = (report.summary[columns[6]] * 100 / scheduled).quantize(D("0.01"))
    report.notes.extend([
        "每张表核一个聚合单元的一次负荷侧调用。削峰按核定下网基线减实测下网，填谷反向，负数不归零。上网另列，不与下网互抵。",
        "内部比值仅按指令电量加权。基线与调节效果须由负荷管理中心确定，另核交易机构结算依据、地方考核、补偿和实际收付。",
        GUIDE,
    ])
    return report
