"""Read exports from Chinese electricity markets into aligned time series."""

import csv
import io
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import pandas as pd

DATE_WORDS = ("日期", "date", "交易日")
TIME_WORDS = ("时间", "时刻", "时段", "time", "period")
STAMP_WORDS = ("datetime", "日期时间", "时间戳", "timestamp")
AHEAD_WORDS = ("日前", "day-ahead", "dayahead", "day_ahead")
REAL_WORDS = ("实时", "real-time", "realtime", "real_time")
SPREAD_WORDS = ("价差", "差价", "spread")
NET_LOAD_WORDS = ("净负荷", "netload", "net_load", "net-load")
PRICE_WORDS = ("价格", "电价", "单价", "出清", "结算点", "price", "spot", "均价", *SPREAD_WORDS)
NON_DELIVERY_TIME = ("发布", "录入", "更新时间", "采集", "报送时间", "申报时间", "publish", "issue",
                     "create", "update", "ingest", "generated")
DELIVERY_TIME = ("交割", "交付", "运行", "结算", "delivery", "settlement")
FORECAST_WORDS = ("预测", "预估", "forecast", "predict", "estimated")
ACTUAL_WORDS = ("实际", "实测", "actual", "observed", "metered")
POWER_WORDS = {
    "load": ("负荷", "用电量", "load", "用电"),
    "wind": ("风电", "风力发电", "wind"),
    "solar": ("光伏", "太阳能发电", "solar", "pv"),
    "renewable": ("新能源", "可再生能源", "renewable"),
    "supply": ("可用供应", "可用容量", "可用出力", "available supply", "available capacity"),
}
PRICE_UNITS = ("自动", "元/千瓦时", "元/兆瓦时")
# Common 5-, 10-, 15-, 30-, and 60-minute market intervals.
STANDARD_PERIODS = (24, 48, 96, 144, 288)

CLOCK_PART = r"(\d{1,2}):(\d{2})(?::00(?:\.0+)?)?"
CLOCK = re.compile(rf"^\s*{CLOCK_PART}(?:\s*[-~至—]\s*{CLOCK_PART})?\s*$")
PERIOD = re.compile(r"^\s*(?:第)?(\d{1,4})(?:时段|点|期|号)?\s*$")
DAY = re.compile(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})")
STAMP_DATE = re.compile(r"(?<!\d)(?:\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{4}|\d{8})(?!\d)")


@lru_cache(maxsize=256)
def _header(column) -> str:
    name = unicodedata.normalize("NFKC", str(column)).lower().replace(" ", "")
    return re.sub(r"(?<=w)[·⋅.](?=h)", "", name)


def _role_column(columns, words, label, *, chosen=None, exclude=(), preferred=(), derived=()):
    if chosen is not None:
        if chosen not in columns:
            raise ValueError(f"找不到指定的{label}列：{chosen}")
        if any(term in _header(chosen) for term in derived):
            raise ValueError(f"「{chosen}」已是{derived[0]}，请指定计算前的{label}原始列。")
        return chosen
    exclude += derived
    matches = []
    for column in columns:
        name = _header(column)
        if any(word.replace(" ", "") in name for word in words) and not any(word in name for word in exclude):
            matches.append(column)
    favored = [column for column in matches if any(word in _header(column) for word in preferred)]
    matches = favored or matches
    if len(matches) > 1:
        raise ValueError(f"{label}列有多个候选（{'、'.join(matches)}），请按表头指定列或在副本中只保留需要的列。")
    return matches[0] if matches else None


def add_column_options(parser, *, power=POWER_WORDS):
    parser.add_argument("--sheet", help="行情工作表名称（默认第一张工作表）")
    parser.add_argument("--time-column", help="交割时段或带日期的交割时间戳列名")
    parser.add_argument("--date-column", help="单独的交割日期列名")
    parser.add_argument("--ahead-column", help="实际日前价格列名")
    parser.add_argument("--realtime-column", help="实际实时价格列名")
    for name in power:
        parser.add_argument(f"--{name}-column", help=f"{POWER_WORDS[name][0]}观测列名")


def column_options(options):
    columns = {name: getattr(options, f"{name}_column", None) for name in ("time", "date", "ahead", "realtime", *POWER_WORDS)}
    return {"sheet": options.sheet, **columns}


def _read(path: Path, sheet=None) -> pd.DataFrame:
    if path.suffix.lower() in (".xls", ".xlsx", ".xlsm", ".xlsb", ".ods"):
        from python_calamine import CalamineError

        try:
            frame = pd.read_excel(path, sheet_name=sheet or 0, engine="calamine")
        except CalamineError as error:
            raise ValueError(f"无法读取工作簿 {path.name}，检查文件格式和加密状态。{error}") from error
        frame.columns = [str(column).strip() for column in frame.columns]
        return frame
    if sheet:
        raise ValueError("--sheet 仅适用于工作簿。")
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("gb18030", errors="replace")
    header = next((line for line in io.StringIO(text) if line.strip()), "")
    try:
        delimiter = csv.Sniffer().sniff(header, delimiters=",\t;|").delimiter
    except csv.Error:
        # Retain support for nonstandard separators accepted by older exports.
        frame = pd.read_csv(io.StringIO(text), sep=None, engine="python")
    else:
        frame = pd.read_csv(io.StringIO(text), sep=delimiter)
    # Extra fields in the first record make pandas silently use the leading
    # column(s) as an index and shift every price, often for unquoted 1,230.
    if not isinstance(frame.index, pd.RangeIndex):
        raise ValueError("CSV 数据列数超过表头，请核实分隔符，含千分位逗号的字段应加双引号。")
    frame.columns = [str(column).strip() for column in frame.columns]
    return frame


def _numbers(series: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(series.dtype):
        return series
    text = series.astype(str).str.replace("，", ",", regex=False)
    text = text.str.replace("－", "-", regex=False).str.replace("−", "-", regex=False).str.strip()
    grouped = text.str.contains(",", regex=False, na=False)
    if grouped.any():
        fields = text[grouped]
        invalid = fields[~fields.str.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?")]
        if not invalid.empty:
            raise ValueError(f"{series.name} 中「{invalid.iloc[0]}」千分位分组有误，请核对小数点和分隔符。")
        text = text.str.replace(",", "", regex=False)
    return pd.to_numeric(text, errors="coerce")


def _times(frame: pd.DataFrame, stamp, date, time, periods_per_day, require_date) -> pd.Series:
    """The moment of each row: from a column of date and time, or of a date and of a clock or a period's number."""
    if stamp is not None:
        text = frame[stamp].astype(str)
        if require_date:
            has_date = text.str.contains(STAMP_DATE, na=False)
            if not has_date.any():
                raise ValueError("历史序列需要日期或包含日期的时间戳。")
            text = text.where(has_date)
        text = text.str.replace("年", "-").str.replace("月", "-").str.replace("日", "")
        midnight = text.str.contains(r"[ T]24:00(?::00)?$", na=False)
        text = text.str.replace(r"([ T])24:00(?::00)?$", r"\g<1>00:00", regex=True)
        return pd.to_datetime(text, errors="coerce", format="mixed") + pd.to_timedelta(midnight.astype(int), unit="D")
    if date is not None:
        raw = frame[date]
        if pd.api.types.is_datetime64_any_dtype(raw):
            days = raw.dt.normalize()
        elif pd.api.types.is_numeric_dtype(raw):
            dates = raw.where(raw % 1 == 0).astype("Int64").astype(str)
            days = pd.to_datetime(dates, format="%Y%m%d", errors="coerce")
        else:
            dates = raw.astype(str).str.strip().str.replace("年", "-").str.replace("月", "-").str.replace("日", "")
            days = pd.to_datetime(dates.where(dates.str.contains(STAMP_DATE, na=False)),
                                  errors="coerce", format="mixed").dt.normalize()
    else:
        days = pd.Series(pd.Timestamp("2000-01-01"), index=frame.index)
    if time is None:
        return days
    if pd.api.types.is_numeric_dtype(frame[time]):
        minutes, count = period_minutes(frame[time], periods_per_day)
    else:
        # Market clock labels repeat each day. Parse the distinct labels only.
        values = frame[time].astype(str)
        labels = pd.Series(values.unique())
        offsets, count = clock_minutes(labels, periods_per_day)
        minutes = values.map(pd.Series(offsets.to_numpy(), index=labels))
    times = days + pd.to_timedelta(minutes, unit="m")
    times.attrs["periods_per_day"] = count
    return times


def clock_minutes(labels, periods_per_day):
    clock = labels.str.extract(CLOCK)
    hour = pd.to_numeric(clock[0], errors="coerce")
    minute = pd.to_numeric(clock[1], errors="coerce")
    minutes = (hour * 60 + minute).where((hour < 24) & (minute < 60) | ((hour == 24) & (minute == 0)))
    ranges = clock[2].notna()
    if ranges.any():
        end_hour = pd.to_numeric(clock.loc[ranges, 2])
        end_minute = pd.to_numeric(clock.loc[ranges, 3])
        end = end_hour * 60 + end_minute
        widths = end.replace(0, 1440) - minutes[ranges]
        width = widths.iloc[0]
        if ((end_minute >= 60).any() or (end > 1440).any() or not (widths == width).all()
                or width <= 0 or 1440 % width or (periods_per_day and width * periods_per_day != 1440)):
            raise ValueError("时段起止时间或长度不一致，请核实交割区间。")
        periods_per_day = int(1440 // width)
    if minutes.isna().any():
        periods = pd.to_numeric(labels.str.extract(PERIOD)[0], errors="coerce")
        if periods.notna().any():
            offsets, periods_per_day = period_minutes(periods, periods_per_day)
            minutes = minutes.fillna(offsets)
    return minutes, periods_per_day


def period_minutes(periods, periods_per_day):
    count = periods_per_day or periods.max()
    if not periods_per_day and count not in STANDARD_PERIODS:
        raise ValueError("时段编号不足以确定间隔，请传入 --periods-per-day。")
    valid = periods.between(1, count) & (periods % 1 == 0)
    return (periods.where(valid) - 1) * (1440 // count), int(count)


def _price_values(series, column, unit) -> tuple[pd.Series, str | None]:
    values = _numbers(series).astype(float)
    header = _header(column)
    if "元/千瓦时" in header or "/kwh" in header or "元/度" in header:
        unit = "元/千瓦时"
    elif "元/兆瓦时" in header or "/mwh" in header:
        unit = "元/兆瓦时"
    inferred = unit == "自动"
    if inferred:
        unit = "元/千瓦时" if values.abs().median() < 5 else "元/兆瓦时"
    return (values * 1000 if unit == "元/千瓦时" else values), (unit if inferred else None)


def price_notice(data):
    inferred = data.attrs.get("price_assumptions", {})
    if inferred:
        detail = "、".join(f"{name}按{unit}" for name, unit in inferred.items())
        print(f"原表未标明价格单位，按数值推断 {detail}。请核实，或用 --price-unit 指定。\n")


def _observed_price_header(column) -> bool:
    header = _header(column)
    if any(word in header for word in (*FORECAST_WORDS, *NON_DELIVERY_TIME, *SPREAD_WORDS)):
        return False
    if any(word in header for word in ("价格", "电价", "单价", "均价", "price", "元/", "yuan/")):
        return True
    if ("/mwh" in header or "/kwh" in header) and any(word in header for word in (*AHEAD_WORDS, *REAL_WORDS)):
        return True
    if header in (*AHEAD_WORDS, *REAL_WORDS):
        return True
    return any(word in header for word in ("出清", "结算点", "spot")) and not any(
        word in header for word in ("电量", "成交量", "出清量", "功率", *TIME_WORDS, "quantity", "volume")
    )


def regular_step(index: pd.DatetimeIndex, periods_per_day=None) -> pd.Timedelta:
    if len(index) < 2:
        raise ValueError("至少需要两个有效时间点。")
    gaps = index.to_series().diff().dropna()
    day = pd.Timedelta(days=1)
    step = day / periods_per_day if periods_per_day else gaps.value_counts().idxmax()
    if (step < pd.Timedelta(minutes=1) or day % step or (gaps % step != pd.Timedelta(0)).any()
            or (index[0] - index[0].normalize()) % step):
        raise ValueError("时间戳不在同一个日内时段网格，请核实间隔或传入 --periods-per-day。")
    return step


def read_table(path, price: str = "日前", *, price_unit="自动", periods_per_day=None,
               require_date=False, source_columns=None, last_observed=None, targets=None) -> pd.DataFrame:
    """Align price and power series and retain dates and unit metadata."""
    if periods_per_day is not None and (periods_per_day < 1 or 1440 % periods_per_day):
        raise ValueError("每日时段数必须是 1440 的正因数。")
    source_columns = source_columns or {}
    frame = _read(Path(path), source_columns.get("sheet"))
    if frame.columns.has_duplicates:
        raise ValueError("去掉首尾空格后表头重名，请先区分各列。")
    columns = list(frame.columns)
    stamp = None
    if source_columns.get("time") is None and source_columns.get("date") is None:
        stamp = _role_column(columns, STAMP_WORDS, "交割时间戳", exclude=NON_DELIVERY_TIME, preferred=DELIVERY_TIME)
    date = None if stamp is not None else _role_column(
        columns, DATE_WORDS, "交割日期", chosen=source_columns.get("date"),
        exclude=(*NON_DELIVERY_TIME, *STAMP_WORDS), preferred=("交易日", *DELIVERY_TIME),
    )
    price_columns = [column for column in columns if _observed_price_header(column)]
    time_candidates = [column for column in columns if column not in price_columns]
    time = None if stamp is not None else _role_column(
        columns if source_columns.get("time") else time_candidates, TIME_WORDS, "交割时段", chosen=source_columns.get("time"),
        exclude=(*DATE_WORDS, *NON_DELIVERY_TIME, *PRICE_WORDS), preferred=DELIVERY_TIME,
    )
    if time is not None and not pd.api.types.is_numeric_dtype(frame[time]) and (
            frame[time].astype(str).str.contains(r"\d{4}[-/.年]\d{1,2}").mean() > 0.5):
        # A column called "time" may hold the date as well.
        stamp, date, time = time, None, None
    if require_date and stamp is None and date is None:
        raise ValueError("历史序列需要日期或包含日期的时间戳。")
    times = _times(frame, stamp, date, time, periods_per_day, require_date)
    if last_observed is not None:
        if not (times == last_observed).any():
            raise ValueError("观测截止时标必须是表中的一个交割时间，请核实起止时标。")
        keep = times.isna() | (times <= last_observed)
        times = times.loc[keep]
        frame = frame.loc[keep]

    def price_column(name, words, label):
        if targets is not None and name not in targets:
            return None
        chosen = source_columns.get(name)
        return _role_column(price_columns if chosen is None else columns, words, label, chosen=chosen,
                            preferred=ACTUAL_WORDS, derived=SPREAD_WORDS)

    ahead = price_column("ahead", AHEAD_WORDS, "日前价格")
    realtime = price_column("realtime", REAL_WORDS, "实时价格")
    if ahead is not None and ahead == realtime:
        raise ValueError(f"日前和实时价格不能使用同一列「{ahead}」，请分别指定两列实际价格。")
    if ahead is None and realtime is None and (targets is None or "ahead" in targets or "realtime" in targets):
        lone = _role_column(price_columns, PRICE_WORDS, "价格", exclude=(*REAL_WORDS, *AHEAD_WORDS), preferred=ACTUAL_WORDS)
        if lone is not None:
            if "实时" in price:
                realtime = lone
            else:
                ahead = lone
    data, assumptions, sources = {}, {}, {}
    for name, source in (("ahead", ahead), ("realtime", realtime)):
        if source is not None:
            sources[source] = "日前价格" if name == "ahead" else "实时价格"
            values, inferred = _price_values(frame[source], source, price_unit)
            data[name] = values.to_numpy()
            if inferred:
                assumptions[source] = inferred
    energy_columns = set()
    for name, words in POWER_WORDS.items():
        if targets is not None and name not in targets:
            continue
        exclude = (*PRICE_WORDS, *FORECAST_WORDS, *NON_DELIVERY_TIME)
        if name == "load":
            exclude += ("负荷率", "用电费")
        source = _role_column(columns, words, words[0], chosen=source_columns.get(name),
                              exclude=exclude, preferred=ACTUAL_WORDS, derived=NET_LOAD_WORDS if name == "load" else ())
        if source is not None:
            if source in sources:
                raise ValueError(f"{words[0]}和{sources[source]}不能使用同一列「{source}」，请分别指定观测列。")
            sources[source] = words[0]
            header = _header(source)
            values = _numbers(frame[source]).astype(float)
            if "千瓦时" in header or "兆瓦时" in header or "kwh" in header or "mwh" in header or "电量" in header:
                energy_columns.add(name)
            elif "千瓦" in header or re.search(r"kw(?![a-z])", header):
                values = values / 1000
            data[name] = values.to_numpy()
    index = pd.DatetimeIndex(times, name="time")
    out = pd.DataFrame(data, index=index)
    # A dated row with missing data still records the extent of the source grid.
    out = out.loc[~out.index.isna() | out.notna().any(axis=1)]
    if out.index.hasnans:
        raise ValueError("数据中含无法解析的日期或时段，请核实原表。")
    if out.index.has_duplicates:
        raise ValueError("数据中有重复时段，请按市场与交割点筛选并核对原表。")
    out.attrs["energy_columns"] = energy_columns
    out.attrs["periods_per_day"] = times.attrs.get("periods_per_day", periods_per_day)
    out.attrs["price_assumptions"] = assumptions
    timing_source = stamp if stamp is not None else time
    out.attrs["period_end"] = bool(timing_source is not None
                                   and not pd.api.types.is_numeric_dtype(frame[timing_source])
                                   and frame[timing_source].astype(str).str.contains(
                                       r"(?:^|[ T])24:00(?::00)?\s*$" if stamp else r"^\s*24:00(?::00)?\s*$",
                                       na=False).any())
    return out.sort_index()
