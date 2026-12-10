#!/usr/bin/env python3
"""Check and refresh the ECNote policy snapshot kept in knowledge/ecnote.

ECNote publishes documents continuously. Agents run --check before relying on the
snapshot and --update when the check reports new or changed documents. The
command only reads public pages, keeps every existing file, and writes the index
and the new bodies as one consistent set.
"""

from __future__ import annotations

import argparse
import csv
import html as html_module
import io
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

BASE = "https://ecnote.alioc17.cn"
READER = "https://r.jina.ai/"
DOC_URL = BASE + "/doc/"
FIELDS = ("id", "title", "province", "category", "date", "status", "publisher",
          "doc_no", "clauses", "channel", "chars")
STATE_NAME = ".sync-state.json"
PENDING_NAME = ".sync-pending.json"
LOCK_NAME = ".sync.lock"
LOCK_STALE_SECONDS = 1800
DEFAULT_MAX_AGE_HOURS = 24.0
PAGE_SIZE = 50
DEEP_PAGE_LIMIT = 21
DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
PROVINCE_BY_PREFIX = {
    "AH": "安徽", "BJ": "北京", "CQ": "重庆", "FJ": "福建", "GS": "甘肃", "GD": "广东",
    "GX": "广西", "GZ": "贵州", "HA": "河南", "HB": "河北", "HE": "河北", "HLJ": "黑龙江",
    "HN": "湖南", "HQ": "海南", "JS": "江苏", "JX": "江西", "JL": "吉林", "LN": "辽宁",
    "NX": "宁夏", "QH": "青海", "SC": "四川", "SD": "山东", "SH": "上海", "SN": "陕西",
    "SX": "山西", "TJ": "天津", "XJ": "新疆", "XZ": "西藏", "YN": "云南", "ZJ": "浙江",
    "CN": "国家", "JIBEI": "冀北", "MD": "蒙东", "WX": "微信",
}
CATEGORIES = ("省级政策", "现货", "中长期", "辅助服务", "绿电绿证", "偏差考核", "结算", "市场准入", "其他")
UNCATEGORISED = "未分类"
STATUSES = ("现行有效", "已废止", "已失效", "征求意见")


class SyncError(RuntimeError):
    """A check or update could not finish; the snapshot is left untouched."""


@dataclass
class Listing:
    total: int | None
    pages: int | None
    rows: list[dict] = field(default_factory=list)


@dataclass
class Document:
    fields: dict
    body: str

# --------------------------------------------------------------------------- fetch

class Fetcher:
    """Read ECNote pages politely: direct first, a public text reader as fallback."""

    def __init__(self, transport: str = "auto", timeout: float = 30.0, interval: float | None = None,
                 user_agent: str = DEFAULT_UA, opener: Callable[[str, float, str], str] | None = None,
                 retries: int = 3, backoff: float = 1.2):
        if transport not in ("auto", "direct", "reader"):
            raise ValueError("transport 只能是 auto、direct 或 reader")
        self.transport = transport
        self.timeout = timeout
        self.interval = interval
        self.user_agent = user_agent
        self.opener = opener or _open_url
        self.retries = max(1, retries)
        self.backoff = backoff
        self.used = "direct"
        self.requests = 0
        self._next_at = 0.0

    def _pace(self) -> None:
        gap = self.interval if self.interval is not None else (3.1 if self.used == "reader" else 0.9)
        now = time.monotonic()
        if now < self._next_at:
            time.sleep(self._next_at - now)
        self._next_at = time.monotonic() + gap

    def get(self, path: str) -> str:
        """Fetch a site path such as /list?page=1 and return the HTML text."""
        url = path if path.startswith("http") else BASE + path
        errors: list[str] = []
        for transport in self._order():
            attempt, waits = 0, 0
            while attempt < self.retries:
                self._pace()
                self.requests += 1
                target = url if transport == "direct" else READER + url
                try:
                    text = self.opener(target, self.timeout, self.user_agent)
                except urllib.error.HTTPError as error:
                    errors.append("%s HTTP %s" % (transport, error.code))
                    if error.code in (403, 429, 503):
                        break
                    attempt += 1
                    time.sleep(self.backoff * attempt)
                    continue
                except (urllib.error.URLError, TimeoutError, OSError) as error:
                    errors.append("%s %s" % (transport, error.__class__.__name__))
                    attempt += 1
                    time.sleep(self.backoff * attempt)
                    continue
                if _rate_limited(text):
                    # A reader's minute quota is not a failure: wait it out instead of
                    # spending the retry budget and skipping the document.
                    waits += 1
                    errors.append("%s 限流" % transport)
                    if waits > 8:
                        break
                    time.sleep(_retry_after(text))
                    continue
                self.used = transport
                return text
            if self.transport != "auto":
                break
        raise SyncError("无法读取 ECNote：" + ("；".join(errors[-3:]) or "未知原因"))

    def _order(self) -> tuple[str, ...]:
        if self.transport == "auto":
            return ("direct", "reader")
        return (self.transport,)


def _open_url(url: str, timeout: float, user_agent: str) -> str:
    request = urllib.request.Request(url, headers={
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "X-Respond-With": "html",
    })
    with urllib.request.urlopen(request, timeout=timeout) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, "replace")


def _rate_limited(text: str) -> bool:
    return "RateLimitTriggeredError" in text[:600]


def _retry_after(text: str) -> float:
    match = re.search(r'"retryAfter":(\d+)', text)
    return min(30.0, float(match.group(1) if match else 3) + 0.5)


# --------------------------------------------------------------------------- parse

def _strip_tags(fragment: str) -> str:
    fragment = re.sub(r"<script[\s\S]*?</script>", "", fragment, flags=re.I)
    fragment = re.sub(r"<style[\s\S]*?</style>", "", fragment, flags=re.I)
    fragment = re.sub(r"<br\s*/?>", "\n", fragment, flags=re.I)
    fragment = re.sub(r"</(p|div|li|tr|h[1-6]|section|article|dd|dt|td|th)>", "\n", fragment, flags=re.I)
    fragment = re.sub(r"<[^>]+>", "", fragment)
    fragment = html_module.unescape(fragment)
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in fragment.replace("\r", "").split("\n")]
    return "\n".join(lines)


def clean_text(fragment: str) -> str:
    text = _strip_tags(fragment)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _balanced_div(html: str, marker: str) -> str:
    start = html.find(marker)
    if start < 0:
        return ""
    open_end = html.find(">", start) + 1
    depth = 1
    for match in re.finditer(r"</?div\b[^>]*>", html[open_end:]):
        depth += -1 if match.group(0).startswith("</") else 1
        if depth == 0:
            return html[open_end:open_end + match.start()]
    return html[open_end:]


def parse_listing(html: str) -> Listing:
    total = re.search(r'data-total="(\d+)"', html)
    pages = re.search(r'data-pages="(\d+)"', html)
    rows = []
    for block in html.split('<div class="result"')[1:]:
        link = re.search(r'href="/doc/([A-Za-z0-9._-]+)"[^>]*>([\s\S]*?)</a>', block)
        if not link:
            continue
        meta = re.search(r'<div class="meta">([\s\S]*?)</div>', block)
        spans = re.findall(r"<span[^>]*>([\s\S]*?)</span>", meta.group(1)) if meta else []
        values = [value for value in (clean_text(span) for span in spans) if value]
        published = next((value for value in values if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)), "")
        status = next((value for value in values if value in STATUSES), "")
        rest = [value for value in values if value not in (published, status)]
        publisher = next((value for value in reversed(rest) if value not in rest[:2]), "")
        rows.append({
            "id": link.group(1),
            "title": clean_text(link.group(2)),
            "province": rest[0] if rest else "",
            "category": rest[1] if len(rest) > 1 else "",
            "date": published,
            "status": status,
            "publisher": publisher,
        })
    return Listing(int(total.group(1)) if total else None,
                   int(pages.group(1)) if pages else None, rows)


def _blocks(html: str, marker: str) -> list[str]:
    """Every balanced div that starts with the marker, in page order."""
    found, start = [], 0
    while True:
        index = html.find(marker, start)
        if index < 0:
            return found
        found.append(_balanced_div(html[index:], marker))
        start = index + len(marker)


def document_body(html: str) -> str:
    """Join the clause cards of the current page layout, older pages included."""
    parts = [clean_text(part) for part in _blocks(html, '<div class="u-text">')]
    parts = [part for part in parts if part]
    if parts:
        return "\n\n".join(parts)
    legacy = [clean_text(part) for part in _blocks(html, '<div class="body-text">')]
    return "\n\n".join(part for part in legacy if part)


def parse_document(html: str, doc_id: str) -> Document | None:
    title = re.search(r"<h1>([\s\S]*?)</h1>", html)
    if not title:
        return None
    kv = re.search(r'<div class="kvline"[^>]*>([\s\S]*?)</div>', html)
    kv_values = [value for value in (clean_text(item) for item in
                 re.findall(r"<span[^>]*>([\s\S]*?)</span>", kv.group(1))) if value] if kv else []
    plain = {clean_text(key): clean_text(value) for key, value in
             re.findall(r'<div class="meta-row"><dt>([\s\S]*?)</dt><dd>([\s\S]*?)</dd></div>', html)}
    body = document_body(html)
    if not body:
        return None
    provinces = [value for value in kv_values if re.fullmatch(r"[\u4e00-\u9fa5]{2,6}", value)
                 and value not in CATEGORIES]
    categories = [value for value in kv_values if value in CATEGORIES or value == UNCATEGORISED]
    published = next((value for value in kv_values if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)), "")
    status = next((value for value in kv_values if value in STATUSES), "")
    clause_count = len(re.findall(r'class="unit-card"|class="unit"', html))
    if not clause_count:
        match = re.search(r"条文[：:]\s*(\d+)\s*条", body)
        clause_count = int(match.group(1)) if match else 0
    prefix = doc_id.split("-")[0]
    fields = {
        "id": doc_id,
        "title": clean_text(title.group(1)),
        "province": provinces[0] if provinces else PROVINCE_BY_PREFIX.get(prefix, "未标注"),
        "category": categories[0] if categories else UNCATEGORISED,
        "date": published,
        "status": status,
        "publisher": plain.get("发文机关", ""),
        "doc_no": plain.get("文号", ""),
        "clauses": clause_count,
    }
    return Document(fields, body)


def render_document(fields: dict, body: str) -> str:
    header = ["---"]
    for name in FIELDS[:-1]:
        value = fields.get(name, "")
        if name == "clauses":
            header.append("clauses: %d" % int(value or 0))
        elif name in ("title", "publisher", "doc_no"):
            header.append('%s: %s' % (name, json.dumps(str(value), ensure_ascii=False)))
        else:
            header.append("%s: %s" % (name, value))
    header.append("url: %s%s" % (DOC_URL, fields["id"]))
    header.append("---")
    meta = " · ".join(str(fields[key]) for key in
                      ("province", "category", "date", "status", "publisher") if fields.get(key))
    return "\n".join(header) + "\n\n# %s\n\n> %s\n\n%s\n" % (fields["title"], meta, body)


def read_header(text: str) -> tuple[dict, str]:
    first, _, rest = text.partition("\n")
    header, separator, body = rest.partition("\n---\n")
    if first != "---" or not separator:
        raise SyncError("正文缺少元数据头部")
    values = {}
    for line in header.splitlines():
        name, delimiter, value = line.partition(": ")
        if not delimiter:
            continue
        values[name] = json.loads(value) if value.startswith('"') else value
    return values, body

# --------------------------------------------------------------------------- archive

class Archive:
    def __init__(self, path: Path):
        self.path = path
        self.docs = path / "docs"

    def require(self) -> None:
        if not (self.path / "index.json").is_file():
            raise SyncError("未找到 ECNote 快照索引：%s" % (self.path / "index.json"))

    def load(self) -> list[dict]:
        rows = json.loads((self.path / "index.json").read_text(encoding="utf-8"))
        return [dict(row) for row in rows]

    def write(self, rows: list[dict]) -> None:
        ordered = sorted((self._normalised(row) for row in rows),
                         key=lambda row: (str(row.get("date") or ""), row["id"]), reverse=True)
        self._atomic(self.path / "index.json", json.dumps(ordered, ensure_ascii=False, indent=1) + "\n")
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=(*FIELDS, "url"), lineterminator="\n",
                                quoting=csv.QUOTE_ALL)
        writer.writeheader()
        for row in ordered:
            writer.writerow({**{name: row.get(name, "") for name in FIELDS}, "url": DOC_URL + row["id"]})
        self._atomic(self.path / "index.csv", buffer.getvalue())

    @staticmethod
    def _normalised(row: dict) -> dict:
        """Keep every index field present so the CSV, the JSON and the headers agree."""
        filled = {name: row.get(name, "") for name in FIELDS}
        filled["id"] = row["id"]
        for name in ("clauses", "chars"):
            try:
                filled[name] = int(filled.get(name) or 0)
            except (TypeError, ValueError):
                filled[name] = 0
        return filled

    def write_document(self, fields: dict, body: str) -> None:
        self.docs.mkdir(parents=True, exist_ok=True)
        self._atomic(self.docs / ("%s.md" % fields["id"]), render_document(fields, body))

    def rewrite_header(self, fields: dict) -> bool:
        path = self.docs / ("%s.md" % fields["id"])
        if not path.is_file():
            return False
        _, body = read_header(path.read_text(encoding="utf-8"))
        self._atomic(path, render_document(fields, body.strip()))
        return True

    def state(self) -> dict:
        path = self.path / STATE_NAME
        if not path.is_file():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return {}

    def pending(self) -> list[dict]:
        """Documents the last run queued but did not fetch, so a limited run resumes."""
        path = self.path / PENDING_NAME
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [row for row in rows if isinstance(row, dict) and row.get("id")]

    def write_pending(self, rows: list[dict]) -> None:
        if not rows:
            (self.path / PENDING_NAME).unlink(missing_ok=True)
            return
        self._atomic(self.path / PENDING_NAME, json.dumps(rows, ensure_ascii=False, indent=1) + "\n")

    def write_state(self, state: dict) -> None:
        self._atomic(self.path / STATE_NAME, json.dumps(state, ensure_ascii=False, indent=1) + "\n")

    @staticmethod
    def _atomic(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temp = tempfile.mkstemp(dir=str(path.parent), prefix=".ecnote-", suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
                stream.write(text)
            os.replace(temp, path)
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise


class SyncLock:
    """Keep two agents from rewriting the snapshot at the same time."""

    def __init__(self, archive: Archive):
        self.path = archive.path / LOCK_NAME

    def __enter__(self) -> "SyncLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(2):
            try:
                descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                break
            except FileExistsError:
                age = time.time() - self.path.stat().st_mtime
                if age < LOCK_STALE_SECONDS or attempt:
                    raise SyncError("另一个 ECNote 同步正在进行（%d 秒前开始）" % int(age)) from None
                self.path.unlink(missing_ok=True)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write("%d %s\n" % (os.getpid(), datetime.now(timezone.utc).isoformat()))
        return self

    def __exit__(self, *_: object) -> None:
        self.path.unlink(missing_ok=True)


# --------------------------------------------------------------------------- sync

@dataclass
class Report:
    action: str
    status: str = "unknown"
    local: int = 0
    remote: int | None = None
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    transport: str = "direct"
    requests: int = 0
    cached: bool = False
    checked_at: str = ""
    error: str = ""
    remaining: int = 0

    def as_json(self) -> dict:
        return {
            "action": self.action, "status": self.status, "local_total": self.local,
            "remote_total": self.remote, "added": self.added, "updated": self.updated,
            "skipped": self.skipped, "transport": self.transport, "requests": self.requests,
            "cached": self.cached, "checked_at": self.checked_at, "error": self.error,
            "remaining": self.remaining,
        }


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _age_hours(checked_at: str) -> float | None:
    if not checked_at:
        return None
    try:
        moment = datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (datetime.now(timezone.utc) - moment).total_seconds() / 3600


def check(archive: Archive, fetcher: Fetcher, *, max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
          force: bool = False) -> Report:
    archive.require()
    rows = archive.load()
    report = Report("check", local=len(rows), checked_at=_now())
    known = {row["id"] for row in rows}
    state = archive.state()
    age = _age_hours(state.get("checked_at", ""))
    if not force and max_age_hours > 0 and age is not None and age < max_age_hours:
        report.cached = True
        report.status = state.get("status", "fresh")
        report.remote = state.get("remote_total")
        report.transport = state.get("transport", "direct")
        report.checked_at = state.get("checked_at", report.checked_at)
        return report
    listing = parse_listing(fetcher.get("/list?size=50&page=1"))
    report.transport = fetcher.used
    report.requests = fetcher.requests
    report.remote = listing.total
    unknown = [row["id"] for row in listing.rows if row["id"] not in known]
    if unknown:
        report.status = "stale"
        report.added = unknown
    elif listing.total is not None and listing.total > len(rows):
        report.status = "stale"
    elif listing.total is not None and listing.total < len(rows):
        report.status = "local_extra"
    else:
        report.status = "fresh"
    archive.write_state({
        "schema": 1, "checked_at": report.checked_at, "status": report.status,
        "remote_total": report.remote, "local_total": report.local, "transport": report.transport,
    })
    return report



# The listing stops paging around a thousand rows, so a window that big has to be split.
WINDOW_CAP = 900


def _sweep_window(fetcher: Fetcher, start: date, end: date, seen: set[str], known: set[str],
                  deadline: float, found: list[dict], depth: int = 0) -> None:
    """Collect the documents of one date window, halving it when the listing caps out."""
    if deadline and time.monotonic() > deadline:
        return
    query = "/list?from=%s&to=%s" % (start.isoformat(), end.isoformat())
    try:
        first = parse_listing(fetcher.get(query + "&size=%d&page=1" % PAGE_SIZE))
    except SyncError:
        return
    total = first.total or 0
    if not total:
        return
    span = (end - start).days
    if total > WINDOW_CAP and span >= 1 and depth < 8:
        middle = start + timedelta(days=span // 2)
        _sweep_window(fetcher, start, middle, seen, known, deadline, found, depth + 1)
        _sweep_window(fetcher, middle + timedelta(days=1), end, seen, known, deadline, found, depth + 1)
        return
    candidates = list(first.rows)
    for page in range(2, min(first.pages or 1, DEEP_PAGE_LIMIT) + 1):
        if deadline and time.monotonic() > deadline:
            break
        try:
            candidates.extend(parse_listing(fetcher.get(query + "&size=%d&page=%d" % (PAGE_SIZE, page))).rows)
        except SyncError:
            break
    for row in candidates:
        if row["id"] in seen or row["id"] in known:
            continue
        seen.add(row["id"])
        found.append(row)


def _sweep_years(fetcher: Fetcher, seen: set[str], known: set[str],
                 deadline: float = 0.0) -> list[dict]:
    """Documents the page offset hides: walk the year windows, splitting large ones."""
    found: list[dict] = []
    for year in range(2002, date.today().year + 2):
        if deadline and time.monotonic() > deadline:
            break
        _sweep_window(fetcher, date(year, 1, 1), date(year, 12, 31), seen, known, deadline, found)
    return found


def update(archive: Archive, fetcher: Fetcher, *, limit: int = 0, refresh_meta: int = 0,
           repair: bool = True, dry_run: bool = False, max_seconds: float = 0) -> Report:
    archive.require()
    # The budget covers the whole run: the year sweep counts against it as well, so a
    # session is never held open by hundreds of listing pages.
    deadline = time.monotonic() + max_seconds if max_seconds and max_seconds > 0 else 0.0
    rows = {row["id"]: dict(row) for row in archive.load()}
    report = Report("update", local=len(rows), checked_at=_now())
    listing = parse_listing(fetcher.get("/list?size=50&page=1"))
    report.remote = listing.total
    known = set(rows)
    collected: list[dict] = list(listing.rows)
    seen = {row["id"] for row in collected}
    # Newest first: stop once a page holds nothing new and the totals already agree.
    pages = min(listing.pages or 1, DEEP_PAGE_LIMIT)
    if limit:
        pages = min(pages, limit // PAGE_SIZE + 2)
    for page in range(2, pages + 1):
        page_rows = parse_listing(fetcher.get("/list?size=50&page=%d" % page)).rows
        if not page_rows:
            break
        collected.extend(page_rows)
        seen.update(row["id"] for row in page_rows)
        short = listing.total is None or len(rows) + len([row for row in collected if row["id"] not in known]) < listing.total
        if not short:
            break

    todo = [row for row in collected if row["id"] not in known]
    # A row can be indexed while its body is missing, for example after an
    # interrupted fetch: those documents are fetched again before anything else.
    todo.extend(dict(rows[doc_id]) for doc_id in rows
                if not (archive.docs / ("%s.md" % doc_id)).is_file())
    # Keep a backlog file: a limited run fetches a slice, and the next run resumes
    # from it instead of walking the year windows again.
    queued = {row["id"]: row for row in archive.pending()}
    for row in todo:
        queued.setdefault(row["id"], row)
    total = listing.total or 0
    if repair and total and len(rows) + len(queued) < total:
        for row in _sweep_years(fetcher, seen, known, deadline):
            queued.setdefault(row["id"], row)
    backlog = list(queued.values())
    todo = backlog[:limit] if limit else backlog

    fetched: list[tuple[dict, str]] = []
    for row in todo:
        # A session cannot wait for hundreds of documents: stop at the budget and let
        # the next run continue where this one stopped.
        if deadline and time.monotonic() > deadline:
            report.remaining = len(todo) - len(fetched)
            break
        try:
            html = fetcher.get("/doc/%s" % row["id"])
        except SyncError:
            report.skipped.append(row["id"])
            continue
        document = parse_document(html, row["id"])
        if document is None:
            report.skipped.append(row["id"])
            continue
        fields = dict(document.fields)
        for name in ("title", "province", "category", "date", "status", "publisher"):
            if row.get(name):
                fields[name] = row[name]
        fields["channel"] = fetcher.used
        fields["chars"] = len(document.body)
        fetched.append((fields, document.body))

    report.added = [fields["id"] for fields, _ in fetched]
    for fields, body in fetched:
        rows[fields["id"]] = fields
        if not dry_run:
            archive.write_document(fields, body)

    # The listing is newer than the snapshot for documents it still shows.
    changed: dict[str, dict] = {}
    for row in collected[: refresh_meta or 0]:
        local = rows.get(row["id"])
        if not local:
            continue
        patch = {name: row[name] for name in ("title", "province", "category", "date", "status", "publisher")
                 if row.get(name) and row[name] != local.get(name)}
        if patch:
            local.update(patch)
            changed[row["id"]] = local
    report.updated = sorted(changed)

    # The state has to say whether the snapshot still trails the site, otherwise the
    # next cached check would call a half-filled snapshot fresh.
    settled = "fresh" if report.remote is None or report.remote <= len(rows) else "partial"
    if not dry_run:
        for fields in changed.values():
            archive.rewrite_header(fields)
        archive.write(list(rows.values()))
        fetched_ids = {fields["id"] for fields, _ in fetched}
        archive.write_pending([row for row in backlog if row["id"] not in fetched_ids])
        archive.write_state({
            "schema": 1, "checked_at": report.checked_at, "status": settled,
            "remote_total": report.remote, "local_total": len(rows),
            "transport": fetcher.used, "updated_at": report.checked_at,
        })
    report.local = len(rows)
    report.transport = fetcher.used
    report.requests = fetcher.requests
    if not report.remaining:
        report.remaining = max(0, (report.remote or 0) - report.local)
    report.status = settled
    return report


def render_report(report: Report, fmt: str) -> str:
    if fmt == "json":
        return json.dumps(report.as_json(), ensure_ascii=False)
    lines = ["# ECNote 快照%s" % ("检查" if report.action == "check" else "更新"), ""]
    lines.append("- 本地文档：%d" % report.local)
    lines.append("- 站点文档：%s" % (report.remote if report.remote is not None else "未知"))
    lines.append("- 状态：%s" % report.status)
    lines.append("- 通道：%s，请求 %d 次" % (report.transport, report.requests))
    if report.cached:
        lines.append("- 复用缓存结论（检查时间 %s）" % report.checked_at)
    if report.added:
        lines.append("- 新增 %d 篇：%s%s" % (len(report.added), "、".join(report.added[:8]),
                                            "…" if len(report.added) > 8 else ""))
    if report.updated:
        lines.append("- 元数据更新 %d 篇：%s" % (len(report.updated), "、".join(report.updated[:8])))
    if report.remaining:
        lines.append("- 剩余 %d 篇未取，下次运行继续" % report.remaining)
    if report.skipped:
        lines.append("- 跳过 %d 篇（读不到正文）：%s" % (len(report.skipped), "、".join(report.skipped[:8])))
    if report.error:
        lines.append("- 错误：%s" % report.error)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="只比对站点与本地快照")
    action.add_argument("--update", action="store_true", help="抓取新增或变更的文档并重写索引")
    parser.add_argument("--archive", help="快照目录，默认框架内的 knowledge/ecnote")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--max-age-hours", type=float, default=DEFAULT_MAX_AGE_HOURS,
                        help="结论在该小时数内复用，0 表示每次都联网")
    parser.add_argument("--force", action="store_true", help="忽略缓存结论，强制联网检查")
    parser.add_argument("--limit", type=int, default=0, help="本次最多写入的文档数")
    parser.add_argument("--max-seconds", type=float, default=0,
                        help="本次最多占用的秒数，到时停止并留下剩余篇数")
    parser.add_argument("--refresh-meta", type=int, default=0,
                        help="按站点列表刷新最近 N 篇的标题、日期与状态")
    parser.add_argument("--no-repair", action="store_true", help="跳过按年度补齐缺失文档")
    parser.add_argument("--transport", choices=("auto", "direct", "reader"), default="auto")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--dry-run", action="store_true", help="只报告将要发生的变更")
    parser.add_argument("--fail-on-stale", action="store_true",
                        help="检查结果为 stale 时以退出码 2 结束，便于定时任务报警")
    parser.add_argument("--user-agent", default=DEFAULT_UA)
    args = parser.parse_args(argv)

    archive = Archive(Path(args.archive).expanduser().resolve() if args.archive
                      else Path(__file__).resolve().parents[1] / "knowledge" / "ecnote")
    fetcher = Fetcher(transport=args.transport, timeout=args.timeout, user_agent=args.user_agent)
    try:
        with SyncLock(archive):
            if args.update:
                report = update(archive, fetcher, limit=args.limit, refresh_meta=args.refresh_meta,
                                repair=not args.no_repair, dry_run=args.dry_run,
                                max_seconds=args.max_seconds)
            else:
                report = check(archive, fetcher, max_age_hours=args.max_age_hours, force=args.force)
    except SyncError as error:
        report = Report("update" if args.update else "check", status="unknown",
                        error=str(error), checked_at=_now())
        print(render_report(report, args.format))
        return 1
    print(render_report(report, args.format))
    if args.fail_on_stale and report.status == "stale":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
