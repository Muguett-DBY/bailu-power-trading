"""Review confirmed collateral in effect throughout a period. No transaction privileges."""

from collections import defaultdict
from datetime import date, timedelta
from itertools import pairwise
from types import SimpleNamespace

from guarantee import calculate, edition

from .book import ZERO, D, Report, delivery, plain
from .calendar_cn import deadlines


def evaluate(book):
    cfg = book.settings()
    day = delivery(cfg["起日"])
    end = delivery(cfg["止日"])
    if end < day or edition(day) != "1741" or edition(end) != "1741":
        raise ValueError("此凭证复核仅支持 1741 号适用期，历史情景请使用 guarantee.py。")
    both = cfg.choice("适用往复交易", ("是", "否")) == "是"
    amounts = calculate(SimpleNamespace(
        date=day, rule=None, unit="MWh", posted=None,
        annual=cfg.num("预计年售电量(MWh)", minimum=0), factor=cfg.num("调整系数"),
        round_trip=cfg.num("往复交易量(MWh)", minimum=0) if both else None,
        max_factor=cfg.num("当地最大系数") if both else None,
        wholesale_12=None, recent_max=None, rate_12=None, rate_2=None))
    needed = D(amounts["required_cny"])
    report = Report("售电履约凭证覆盖期和缺口试算")
    report.summary.update({k: cfg[k] for k in ("主体", "市场", "起日", "止日", "口径来源")})
    report.summary.update({k + "(元)": D(v) for k, v in amounts["items_cny"].items()})
    report.summary["试算要求(元)"] = needed
    categories = ("现金保证金", "履约保函", "履约保险")
    next_day = end + timedelta(days=1)
    changes, receipts, seen = defaultdict(list), [], set()
    changes[day] = []
    changes[next_day] = []
    for row in book.rows("凭证"):
        code = plain(row["凭证号"])
        if code in seen:
            raise ValueError(f"{row.loc} 凭证号重复，展期或替换请使用独立记录并核对生效区间。")
        seen.add(code)
        kind = row.choice("形式", categories)
        paid = row.num("确认额度(元)", minimum=0)
        start, stop = delivery(row["生效日"]), delivery(row["截止日"])
        if stop < start:
            raise ValueError(f"{row.loc} 凭证区间倒置。")
        status = row.choice("状态", ("已确认", "待审", "已退", "失效"))
        applies = status == "已确认" and start <= end and stop >= day
        if applies:
            changes[max(day, start)].append((kind, paid))
            changes[min(next_day, stop + timedelta(days=1))].append((kind, -paid))
        receipts.append((code, kind, start, stop, paid, status, "计入有效期" if applies else "未计入", row.loc))
    report.table("凭证明细", ("凭证号", "形式", "生效日", "截止日", "确认额度(元)", "状态", "处理", "原行"), receipts)
    dates = sorted(changes)
    balances = dict.fromkeys(categories, ZERO)
    periods = []
    for start, until in pairwise(dates):
        for kind, delta in changes[start]:
            balances[kind] += delta
        cash, guarantee, insurance = (balances[k] for k in categories)
        available = cash + guarantee + insurance
        gap = max(ZERO, needed - available)
        if gap:
            report.alert("预警", "覆盖区间", "保障额度缺口", f"{start} 起差 {plain(gap)} 元。")
        if insurance and cash + guarantee <= insurance:
            report.alert("复核", "覆盖区间", "凭证结构", f"{start} 起，现金和保函之和未超过保险额度。")
        periods.append((start, until - timedelta(days=1), cash, guarantee, insurance, available, needed, gap))
    report.table("覆盖区间", ("起日", "止日", "现金(元)", "保函(元)", "保险(元)", "合计(元)", "试算要求(元)", "缺口(元)"), periods)
    report.summary["最大缺口(元)"] = max(r[-1] for r in periods)
    report.summary["首次不足日"] = next((r[0] for r in periods if r[-1]), None)
    if cfg.get("触发日"):
        if delivery(cfg["触发日"]) < date(2027, 1, 1):
            raise ValueError("补缴事项早于该办法施行日，请核对适用通知。")
        deadlines(book, cfg, report, "履约补缴")
    report.notes.extend([amounts["basis"], amounts["note"],
                         "仅统计有效期内已确认凭证，凭证日期含首尾。按现金与保函合计核对保险，另查当地保函占比及实际可用余额。",
                         "凭证条款、已占用额度、信用调整、交易暂停和恢复以机构确认为准。仅在已收到通知时推算补缴日期。", amounts["source"]])
    return report
