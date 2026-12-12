"""Review a declared electricity supply obligation against confirmed annual allocations."""

from datetime import date, timedelta

from .book import HUNDRED, ZERO, Report, delivery, plain, stamp
from .rolling import percent

SOURCE = "https://www.ndrc.gov.cn/xxgk/zcfb/fzggwl/202610/P020261023648386171085.pdf"
LOCAL = "省内"
PLANNED = "国家能源战略和规划跨省跨区"


def evaluate(book):
    cfg = book.settings()
    local = cfg.choice("范围", (LOCAL, PLANNED)) == LOCAL
    subject, market = plain(cfg["主体"]), plain(cfg["市场"])
    role = cfg.choice("侧别", ("需求方", "供应方"))
    year, cutoff = int(plain(cfg["核验年度"])), stamp(cfg["核验时点"])
    if cutoff.date() < date(2026, 12, 1) or year < 2026:
        raise ValueError("50 号令自 2026-12-01 施行。历史业务请按当时适用文件另核。")
    report = Report("电力保供签约量复核")
    report.summary.update({"主体": subject, "市场": market, "侧别": role, "核验年度": year,
                           "核验时点": cutoff, "范围": cfg["范围"], "范围依据": cfg["范围依据"]})
    if local:
        label = "上年用电量" if role == "需求方" else "上年发电量"
        if plain(cfg["基数年度"]) != str(year - 1):
            raise ValueError(f"省内需核对 {year - 1} 年认定的发（用）电量基数。")
        rate = cfg.num("省内要求(%)", minimum=0) if cfg.get("省内要求(%)") is not None else None
        if rate is None or not cfg.get("比例依据"):
            report.alert("待核", "参数", "缺签约比例或依据", "请提供当地适用文件和要求。仅列已认定量及其与上年基数之比。")
            rate = None
        report.summary.update({"基数年度": year - 1, "比例依据": cfg.get("比例依据")})
        report.notes.append("按第 23 条核对省内签约。代理变更、增量用户及各品种认定量以适用方案和机构确认为准。")
    else:
        label = "纳入规划的跨省跨区电量"
        rate = HUNDRED
        report.notes.append("按第 20 条仅核对已明确涉及国家能源战略和规划的跨省跨区电量。合同期限按原件确认。")
    base = cfg.num(label + "(MWh)", minimum=0)
    report.summary.update({label + "(MWh)": base, "基数来源": cfg["基数来源"]})
    if not base:
        report.alert("待核", "参数", "无正数基数", "请核对机构认定基数及新主体安排。暂停计算比例和缺口。")

    versions, winners, confirmed = [], {}, set()
    for row in book.rows("认定清单"):
        if (plain(row["主体"]), plain(row["市场"]), plain(row["核验年度"]), row["范围"]) != (
                subject, market, str(year), cfg["范围"]):
            raise ValueError(f"{row.loc} 主体、市场、核验年度或范围不一致，请分开核对。")
        batch, when = plain(row["电量批次"]), stamp(row["可用时间"])
        status = row.choice("状态", ("已认定", "待认定", "已撤销", "转出"))
        versions.append((batch, when, status, row))
        if when > cutoff or status == "待认定":
            continue
        if (batch, when) in confirmed:
            raise ValueError(f"{row.loc} 电量批次 {batch} 同时存在两条确认记录。核对是否重复或为分解明细。")
        confirmed.add((batch, when))
        if batch not in winners or when > winners[batch][0]:
            winners[batch] = when, row
    if not winners:
        report.alert("待核", "认定清单", "缺确认记录", "请核对清单完整性，不能将无确认记录理解为实际零签约。")
    included, detail = ZERO, []
    for batch, when, status, row in versions:
        quantity = row.num("本年分配量(MWh)", minimum=0)
        amount = ZERO
        if when > cutoff:
            reason = "时点后"
        elif status == "待认定":
            reason = "待认定，不冲减原确认量"
            if batch not in winners or when >= winners[batch][0]:
                report.alert("待核", row.loc, "待认定", f"{batch} 的最新申请未确认，仍按已确认记录计算。")
        elif winners[batch][1] is not row:
            reason = "被新记录替代"
        elif status != "已认定":
            reason = status
        else:
            first, last = delivery(row["合同起日"]), delivery(row["合同止日"])
            if last < first or not first.year <= year <= last.year:
                raise ValueError(f"{row.loc} 合同日期倒置或与核验年度无交集。")
            if not local and ((last - first) < timedelta(days=364) or
                              row.choice("合同满一年", ("是", "否", "待核")) != "是"):
                reason = "未确认一年及以上"
                report.alert("待核", row.loc, "合同期限", f"{batch} 未计入，核对一年及以上合同原件。")
            else:
                amount = quantity
                reason = "计入"
                included += amount
        detail.append((batch, row["合同号"], when, status, row.get("合同起日"), row.get("合同止日"),
                       row.get("合同满一年"), quantity, amount, reason, row["依据"], row.loc))
    report.table("签约认定", ("电量批次", "合同号", "可用时间", "状态", "合同起日", "合同止日", "合同满一年", "本年分配量(MWh)",
                          "计入(MWh)", "处理", "依据", "原行"), detail)
    target = base * rate / HUNDRED if base and rate is not None else None
    gap = max(ZERO, target - included) if target is not None and winners else None
    report.summary.update({"认定量(MWh)": included, "认定量占基数(%)": percent(included, base) if winners else None,
                           "要求(%)": rate, "目标量(MWh)": target, "按确认记录缺口(MWh)": gap})
    if gap:
        report.alert("提示", "签约认定", "确认量不足", f"截至核验时点，已确认记录距目标还差 {plain(gap)} MWh。")
    report.notes.extend([("只核对提供的本年认定量。同一电量批次取时点内最新确认状态，不累计历史版、分月拆分或待认定申请。"
                         "合约曲线、转让手续、完成期限及履约考核另核。"),
                         "国家发展改革委 2026 年第 50 号令，第 17 至 26 条、44 条。" + SOURCE])
    return report
