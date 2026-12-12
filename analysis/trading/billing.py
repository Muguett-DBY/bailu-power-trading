"""Monthly vs daily clearing and evidence for questions on revised settlement files."""

from calendar import monthrange
from collections import defaultdict
from datetime import date

from .book import ZERO, Report, delivery, plain
from .calendar_cn import deadlines

SOURCE = "https://zfxxgk.ndrc.gov.cn/web/iteminfo.jsp?id=20533"
KEY = ("结算单元", "计量点", "费用项")
DETAIL = (*KEY, "交割日", "时段", "明细号")


def key(row, month, detailed=False):
    top = tuple(plain(row[k]) for k in KEY)
    if not detailed:
        return top
    period = plain(row["交割日"])
    if period != "全月":
        day = delivery(row["交割日"])
        if day.strftime("%Y-%m") != month:
            raise ValueError(f"{row.loc} 的交割日不在结算账期内。")
        period = day.isoformat()
    return (*top, period, plain(row["时段"]), plain(row["明细号"]))


def revision(book, tab, month):
    records = {}
    for r in book.rows(tab):
        index = key(r, month, True)
        if index in records:
            raise ValueError(f"{r.loc} 与 {records[index][-1]} 明细键重复，请用稳定的明细号区分。")
        quantity = price = None
        if r.get("电量(MWh)") is not None or r.get("单价(元/MWh)") is not None:
            quantity, price = r.num("电量(MWh)"), r.num("单价(元/MWh)")
        records[index] = quantity, price, r.num("金额(元)"), plain(r["源位置"]), r.loc
    if not records:
        raise ValueError(f"{tab} 没有明细，请检查导出范围。")
    return records


def posted(book, cfg, month):
    values, ids, sources = defaultdict(int), set(), defaultdict(list)
    if "已入账" in book.names:
        for row in book.rows("已入账"):
            if plain(row["对应版本"]) != plain(cfg["新版编号"]):
                raise ValueError(f"{row.loc} 版本不符，已入账表只列本次新旧版本之间的调整。")
            ref = plain(row["调整行号"])
            if ref in ids:
                raise ValueError(f"{row.loc} 调整行号 {ref} 重复。")
            ids.add(ref)
            index = key(row, month, True)
            values[index] += row.num("已调金额(元)")
            sources[index].append(f"{row.loc} {ref}")
    return values, sources


def base(cfg, topic):
    result = Report(topic)
    result.summary.update({k: cfg[k] for k in ("主体", "市场", "账期", "口径来源")})
    result.summary["视角"] = cfg.choice("视角", ("应付", "应收"))
    month = plain(cfg["账期"])
    date.fromisoformat(month + "-01")
    return result, month


def revisions(book):
    cfg = book.settings()
    report, month = base(cfg, "结算修订与追退补复核")
    old, new = plain(cfg["原版编号"]), plain(cfg["新版编号"])
    if old == new:
        raise ValueError("原版和新版需要分别标明版本。")
    report.summary["版本"] = f"{old} → {new}"
    kind = cfg.choice("事项", ("核对版", "正式结算依据", "电费账单"))
    due = deadlines(book, cfg, report, kind)
    target = "电网企业" if kind == "电费账单" else "电力交易机构"
    left, right = (revision(book, name, month) for name in ("原版", "新版"))
    offsets, refs = posted(book, cfg, month)
    known = "已入账" in book.names
    changes = []
    empty = (None, None, ZERO, "", "")
    tags = {"新增": 0, "撤回": 0, "修订": 0, "孤立入账": 0, "未变已调": 0}
    total = cleared = unresolved = ZERO
    for index in sorted(left.keys() | right.keys() | offsets.keys()):
        q1, p1, a, link1, row1 = left.get(index, empty)
        q2, p2, b, link2, row2 = right.get(index, empty)
        paid = offsets.get(index, ZERO)
        if index not in left and index not in right:
            tag = "孤立入账"
        elif index not in left:
            tag = "新增"
        elif index not in right:
            tag = "撤回"
        elif (q1, p1, a) == (q2, p2, b):
            if not paid:
                continue
            tag = "未变已调"
        else:
            tag = "修订"
        tags[tag] += 1
        change = b - a
        volume = (q2 - q1) * p1 if q1 is not None and q2 is not None else ZERO
        price = q2 * (p2 - p1) if q1 is not None and q2 is not None else ZERO
        remainder = change - volume - price
        total += change
        cleared += paid
        pending = change - paid
        unresolved += abs(pending)
        if (paid and not change) or (paid and (paid * change < 0 or abs(paid) > abs(change))):
            report.alert("复核", "、".join(refs[index]), "调整方向或金额", "调整金额与对应的版本差额不符。")
        if remainder and q1 is not None and q2 is not None:
            report.alert("复核", row2, "量价未解释", f"版本差额中仍有 {plain(remainder)} 元，核对分摊及舍入。")
        changes.append((*index, tag, q1, p1, a, q2, p2, b, volume, price, remainder, change,
                        paid if known else None, pending if known else None,
                        f"{row1} {link1}".strip(), f"{row2} {link2}".strip(), "、".join(refs[index])))
    changes.sort(key=lambda r: abs(r[18] if known else r[16]), reverse=True)
    report.table("逐笔差异", (*DETAIL, "变更", "原量(MWh)", "原价(元/MWh)", "原金额(元)", "新量(MWh)",
                          "新价(元/MWh)", "新金额(元)", "量变(元)", "价变(元)", "其他变动(元)", "新版减原版(元)",
                          "已调(元)", "待核净额(元)", "原版来源", "新版来源", "调整来源"), changes)
    report.summary.update({"办理对象": target, **tags, "原版合计(元)": sum(row[2] for row in left.values()),
                           "新版合计(元)": sum(row[2] for row in right.values()), "版本净变动(元)": total,
                           "已入账净额(元)": cleared if known else None, "扣除已调后净额(元)": total - cleared if known else None,
                           "待核逐笔绝对额(元)": unresolved if known else None})
    if not known:
        report.alert("待核", "已入账", "缺少入账记录", "仅列版本差，不推定任何差额尚未入账。")
    elif unresolved:
        report.alert("复核", "逐笔差异", "调整尚未逐笔匹配", f"待核绝对额合计 {plain(unresolved)} 元。")
    if changes:
        question = "核对意见" if kind == "核对版" else "结算问询"
        report.table(question + "草稿", ("项目", "内容"), [
            ("状态", "待人工核实、补齐接收单位和业务编号后发送。未提交。"),
            ("送交", target), ("主题", f"{cfg['主体']} {month} {kind}{question}"),
            ("版本", report.summary["版本"]), ("明细", f"共 {len(changes)} 笔，见逐笔差异表中的费用项与双侧原行。"),
            ("说明", f"本次核对发现，{cfg['视角']}口径下新版减原版共 {plain(total)} 元。"),
            ("请求", "请核对附件所列计量、单价及费用计算依据，说明变动原因、已入账调整和后续结算期次。"),
            ("内部提醒", f"核对日期 {due or '待核'}，发送前另查平台截止时间，删去本行。")])
    report.notes.extend(["同一账期内按结算单元、计量点、费用项、交割日、时段和明细号匹配。按同一应收或应付视角，正号为增加。",
                         "先按原价计算量变，再按新量计算价变。其他变动包括新增、撤回、无量价的费用及未解释差异。",
                         "版本差不等于应追缴金额。发改能源规〔2025〕976号第三十八、四十八至五十一条。", SOURCE])
    return report


def check_days(book, month, seen, report):
    """Coverage is contractual. A new customer need not have records before the switch date."""
    if "日清范围" not in book.names:
        report.notes.append("未提供日清范围。只检查整张表缺日，不能证明每个计量点的每一科目都齐全。")
        first = date.fromisoformat(month + "-01")
        days = {n for values in seen.values() for n in values}
        missing = sorted(set(range(1, monthrange(first.year, first.month)[1] + 1)) - days)
        if missing:
            report.alert("待核", "日清", "整表缺日", "全表未见 " + "、".join(map(str, missing)) + " 日，请核实是否无交易。")
        return
    expected = defaultdict(set)
    refs = defaultdict(list)
    for r in book.rows("日清范围"):
        k = key(r, month)
        start, end = delivery(r["起日"]), delivery(r["止日"])
        if end < start or start.strftime("%Y-%m") != month or end.strftime("%Y-%m") != month:
            raise ValueError(f"{r.loc} 日清范围起止日应为账期内连续的日期。")
        window = set(range(start.day, end.day+1))
        if window & expected[k]:
            raise ValueError(f"{r.loc} 日清范围重叠，请核对计量点和费用项。")
        expected[k].update(window)
        refs[k].append(r.loc)
    if not expected:
        raise ValueError("日清范围表为空，填写各组起止日或移除该表。")
    output = []
    for k in sorted(expected.keys() | seen.keys()):
        actual = seen.get(k, set())
        plan = expected.get(k, set())
        days = sorted(plan - actual)
        outside = sorted(actual - plan)
        label = "、".join(refs[k])
        fields = ["、".join(str(d) for d in subset) for subset in (days, outside)]
        for issue, numbers in zip(("应有未见", "范围外日清"), fields):
            if numbers:
                report.alert("复核", label or "日清", issue, f"{' / '.join(k)}，{month} 的 {numbers} 日。查生效日、缺表或停用日期。")
        output.append((*k, len(plan), len(actual), len(days), len(outside), *fields, label))
    report.summary.update({"逐组缺日数": sum(r[5] for r in output), "范围外组日数": sum(r[6] for r in output)})
    report.table("日清覆盖", (*KEY, "应有天数", "已收天数", "缺日数", "范围外天数", "缺日", "范围外日期", "范围行"), output)


def monthly(book):
    cfg = book.settings()
    report, month = base(cfg, "日清与月结核对")
    sums, refs = defaultdict(lambda: [ZERO, ZERO, ZERO]), defaultdict(lambda: [[], [], []])
    dates = defaultdict(set)
    seen = set()
    audit = []
    for col, name in enumerate(("日清", "按月科目", "月结")):
        if name == "按月科目" and name not in book.names:
            report.notes.append("未提供按自然月计收的科目，单边项目需另核。")
            continue
        n = 0
        for r in book.rows(name):
            k = key(r, month)
            when = "全月"
            if name == "日清":
                when = delivery(r["交割日"])
                if when.strftime("%Y-%m") != month:
                    raise ValueError(f"{r.loc} 交割日不属于 {month}。")
                dates[k].add(when.day)
            index = name, k, when, plain(r["明细号"])
            if index in seen:
                raise ValueError(f"{r.loc} 明细号重复，请核实是否重复导出。")
            seen.add(index)
            amount = r.num("金额(元)")
            sums[k][col] += amount
            refs[k][col].append(r.loc)
            audit.append((*k, name, when, index[-1], amount, r.loc, r["源位置"]))
            n += 1
        if n == 0 and name != "按月科目":
            raise ValueError(f"{name} 没有明细。")
    check_days(book, month, dates, report)
    days = set().union(*dates.values())
    rows = []
    for k, (daily, extra, invoice) in sums.items():
        raw, addition, source = refs[k]
        gap = invoice - daily - extra
        if not source or not raw and not addition or gap:
            detail = "缺月结" if not source else "缺日清或按月科目" if not raw and not addition else "金额不一致"
            report.alert("复核", (source or raw or addition)[0], detail, f"{' / '.join(k)} 差额 {plain(gap)} 元。")
        rows.append((*k, daily, extra, invoice, gap, len(raw), len(addition), len(source)))
    rows.sort(key=lambda r: abs(r[6]), reverse=True)
    report.table("科目复核", (*KEY, "日清合计(元)", "按月计收(元)", "月结(元)", "月结减复算(元)",
                           "日清行数", "按月科目行数", "月结行数"), rows)
    report.table("逐行证据", (*KEY, "来源表", "日期", "明细号", "金额(元)", "原行", "源位置"), audit)
    report.summary.update({"日清有记录天数": len(days), "汇总组数": len(rows), "不平组数": sum(r[6] != 0 for r in rows),
                           "月结减复算净额(元)": sum(r[6] for r in rows), "逐组差额绝对值合计(元)": sum(abs(r[6]) for r in rows)})
    report.notes.extend(["按发改能源规〔2025〕976号第九条的日清月结结构比对。按月项目单加，不能在日清中重复。只核到有无日记录，不代表当天每个时段都齐全。", SOURCE])
    return report
