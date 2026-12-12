"""Renewable mechanism payments and environmental value, kept separate from spot sales."""

from datetime import date

from .book import ZERO, D, Report, plain
from .tianjin import SOURCE as TIANJIN

SD = "https://fgw.zibo.gov.cn/art/2025/12/16/art_15304_2975786.html"
NATIONAL = "https://zfxxgk.ndrc.gov.cn/web/iteminfo.jsp?id=20581"


def shandong(book):
    cfg = book.settings()
    month = date.fromisoformat(plain(cfg["账期"]) + "-01")
    if month.year < 2026 or cfg["市场"] != "山东":
        raise ValueError("鲁发改价格〔2025〕871号自 2026 年 1 月起施行，只核山东。")
    report = Report("山东新能源月度机制差价电费")
    report.summary.update({key: cfg[key] for key in ("市场", "账期", "口径来源")})
    seen, data = set(), []
    for r in book.rows("项目"):
        name = plain(r["项目"])
        if name in seen:
            raise ValueError(f"{r.loc} 项目执行单元重复，请按独立计量单元填列。")
        seen.add(name)
        kind = r.choice("类别", ("风电", "光伏"))
        category = r.choice("项目类型", ("存量", "增量"))
        method = r.choice("上网模式", ("全额上网", "余电上网"))
        feed = r.num("上网(MWh)", minimum=0)
        sent = r.num("跨省跨区外送(MWh)", minimum=0, maximum=feed)
        ratio = r.num("执行比例(%)", minimum=0, maximum=100) / 100
        if r.choice("当月执行", ("是", "否")) == "否" and ratio:
            raise ValueError(f"{r.loc} 未处于执行期或资格暂停时，当月执行比例应为 0。")
        reference = r.num("公布参考价(元/MWh)")
        tariff = r.num("机制电价(元/MWh)", minimum=0)
        if category == "存量" and tariff != D("394.9") and ratio:
            raise ValueError(f"{r.loc} 存量项目机制电价与第十二条不符，请核对版本和单位。")
        supply = feed if method == "全额上网" else r.num("发电(MWh)", minimum=feed)
        own = supply - feed
        initial = max(ZERO, supply * ratio - own - sent)
        if category == "增量":
            cap = r.num("核定年度额度(MWh)", minimum=0)
            used = r.num("本年此前已结(MWh)", minimum=0, maximum=cap)
            settled = min(initial, cap - used)
            left = cap - used - settled
        else:
            settled, left = initial, None
        amount = (tariff - reference) * settled
        # Art. 24 excludes exports in addition to settled mechanism energy.
        available = feed - sent - settled
        if initial > settled:
            report.alert("提示", r.loc, "触及年度额度", f"{name} 受年度剩余额度约束，本月减少 {plain(initial - settled)} MWh。")
        actual = r.get("账单差价电费(元)")
        residual = None if actual is None else r.num("账单差价电费(元)") - amount
        if residual:
            report.alert("复核", r.loc, "差价电费不一致", f"{name} 账单减测算为 {plain(residual)} 元，核对参考价、退补及舍入。")
        data.append((name, kind, category, method, feed, own, sent, initial, settled, left, tariff, reference,
                     amount, residual, available, r.loc))
    if not data:
        raise ValueError("项目表为空。")
    report.table("差价结算", ("项目", "类别", "项目类型", "上网模式", "上网(MWh)", "自用扣除(MWh)",
                           "外送(MWh)", "限额前(MWh)", "机制电量(MWh)", "年内剩余(MWh)", "机制电价(元/MWh)",
                           "参考价(元/MWh)", "差价电费(元)", "账单减测算(元)", "绿电可用上界(MWh)", "原行"), data)
    report.summary.update({"机制电量(MWh)": sum(r[8] for r in data), "差价电费(元)": sum(r[12] for r in data),
                           "绿电可用上界(MWh)": sum(r[14] for r in data), "已对账项目数": sum(r[13] is not None for r in data)})
    report.notes.extend([
        "鲁发改价格〔2025〕871号第 5–10、12–24 条。仅按给定执行期、比例和核定年度额度复算，项目资格、过渡合约和变更另核。",
        "当月机制电量先扣自用与外送，下限为零。增量项目使用当年已折算额度，年度剩余额度不跨年。",
        "差价为机制电价减该月同类项目公布参考价，发电侧正收负付，不含补贴。绿电上界未扣合同与用户限制，非已核发绿证。",
        SD])
    return report


def green(book):
    """One row per explicitly apportioned relation, with controls on both sides."""
    cfg = book.settings()
    method = cfg.choice("结算口径", ("全国三取小", "山东绿电", "天津套餐"))
    month = date.fromisoformat(plain(cfg["账期"]) + "-01")
    if method == "天津套餐" and (cfg["市场"] != "天津" or month.year != 2027):
        raise ValueError("天津套餐四取小限 2027 年天津方案。")
    if method == "山东绿电" and (cfg["市场"] != "山东" or month.year < 2026):
        raise ValueError("山东绿电按鲁发改价格〔2025〕871号复算，核对市场和账期。")
    if method == "全国三取小" and month < date(2026, 3, 1):
        raise ValueError("发改能源规〔2025〕1656号自 2026 年 3 月施行。")
    report = Report("绿电环境价值核量")
    report.summary.update({k: cfg[k] for k in ("市场", "账期", "结算口径", "口径来源")})
    bounds, used, seen = {}, {}, set()
    for r in book.rows("分配上限"):
        side = r.choice("侧", ("发电", "用电"))
        key = side, plain(r["编号"])
        if key in bounds:
            raise ValueError(f"{r.loc} 重复分配上限 {key}。")
        total = r.num("电量(MWh)", minimum=0)
        if side == "发电":
            total -= r.num("已结机制(MWh)", minimum=0, maximum=total)
            if method == "山东绿电":
                total -= r.num("跨省跨区外送(MWh)", minimum=0, maximum=total)
        bounds[key] = total, r.loc
        used[key] = ZERO
    data = []
    for r in book.rows("绿电"):
        plant, user = plain(r["项目"]), plain(r["户号"])
        code = plain(r["合同号"])
        if (plant, user, code) in seen:
            raise ValueError(f"{r.loc} 重复的项目、户号和合同号。")
        seen.add((plant, user, code))
        limits = {"合同": r.num("绿电合同(MWh)", minimum=0)}
        for side, name in (("发电", plant), ("用电", user)):
            key = side, name
            if key not in bounds:
                raise ValueError(f"{r.loc} 请先填 {side}侧 {name} 的分配上限。")
            assigned = r.num(side + "对应量(MWh)", minimum=0)
            used[key] += assigned
            capacity, source = bounds[key]
            if used[key] > capacity:
                raise ValueError(f"{r.loc} {name} 累积分配超过 {source} 的可用电量，请核对是否重复使用全量。")
            limits[side] = assigned
        if method == "天津套餐":
            limits["预分配"] = r.num("预分配(MWh)", minimum=0)
        qty = min(limits.values())
        reason = "、".join(k for k, v in limits.items() if v == qty)
        unit = r.num("环境价值单价(元/MWh)", minimum=0)
        if method == "天津套餐" and qty != qty.to_integral_value():
            raise ValueError(f"{r.loc} 天津环境价值电量以 MWh 取整，请按交易中心已确认的尾差口径提供分劈数据。")
        data.append((code, plant, user, limits["合同"], limits["发电"], limits["用电"], limits.get("预分配"),
                     qty, reason, limits["合同"] - qty, unit, qty * unit, r.loc))
    if not data:
        raise ValueError("未提供绿电合同对应关系。")
    report.table("环境价值", ("合同号", "项目", "户号", "合同(MWh)", "发电对应(MWh)", "用电对应(MWh)", "预分配(MWh)",
                           "核量(MWh)", "限制项", "合同差量(MWh)", "环境单价(元/MWh)", "补偿前金额(元)", "原行"), data)
    report.table("分配复核", ("侧", "编号", "上限(MWh)", "已分配(MWh)", "剩余(MWh)", "原行"),
                 ((*k, total, used[k], total - used[k], loc) for k, (total, loc) in bounds.items()))
    report.summary.update({"环境价值核量(MWh)": sum(r[7] for r in data), "合同差量(MWh)": sum(r[9] for r in data),
                           "补偿前环境价值(元)": sum(r[11] for r in data)})
    report.notes.extend(["按当月已分劈的合同关系核量。发电上限已扣机制电量，山东口径另扣跨省跨区外送。天津套餐增加预分配限制。",
                         "仅计算补偿前环境价值，不计电能量、合同偏差补偿、收益调节。绿证核发与划转另查。",
                         {"全国三取小": NATIONAL, "山东绿电": SD, "天津套餐": TIANJIN}[method]])
    return report
