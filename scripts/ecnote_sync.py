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
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

if __package__:
    from .project_paths import deployment_project, user_store
else:
    from project_paths import deployment_project, user_store

BASE = "https://ecnote.alioc17.cn"
READER = "https://r.jina.ai/"
DOC_URL = BASE + "/doc/"
FRAMEWORK = Path(__file__).resolve().parents[1]
FIELDS = ("id", "title", "province", "category", "date", "status", "publisher",
          "doc_no", "clauses", "channel", "chars")
LISTED_METADATA = ("title", "province", "category", "date", "status", "publisher")
STATE_NAME = ".sync-state.json"
PENDING_NAME = ".sync-pending.json"
LOCK_NAME = ".sync.lock"
TRANSACTION_NAME = ".sync-change"
DEFAULT_MAX_AGE_HOURS = 24.0
PAGE_SIZE = 50
DEEP_PAGE_LIMIT = 21
DOC_ID = re.compile(r"[A-Za-z0-9_-]+")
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
CLAUSE_BADGE = re.compile(r"(?:条文[：:]?\s*)?\d+\s*条")


class SyncError(RuntimeError):
    """A check or update could not finish."""


class BudgetReached(SyncError):
    """A requested pause so a later invocation can resume the sync."""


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

    @staticmethod
    def _remaining(deadline: float) -> float:
        if not deadline:
            return float("inf")
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise BudgetReached("达到 ECNote 同步时间预算")
        return seconds

    def _wait(self, delay: float, deadline: float) -> None:
        if delay >= self._remaining(deadline):
            raise BudgetReached("达到 ECNote 同步时间预算")
        if delay > 0:
            time.sleep(delay)

    def _pace(self, transport: str, deadline: float) -> None:
        gap = self.interval if self.interval is not None else (3.1 if transport == "reader" else 0.9)
        self._wait(self._next_at - time.monotonic(), deadline)
        self._next_at = time.monotonic() + gap

    def get(self, path: str, *, deadline: float = 0.0,
            valid: Callable[[str], bool] | None = None) -> str:
        """Fetch a site path such as /list?page=1 and return the HTML text."""
        url = path if path.startswith("http") else BASE + path
        errors: list[str] = []
        for transport in self._order():
            attempt, waits = 0, 0
            while attempt < self.retries:
                self._pace(transport, deadline)
                timeout = min(self.timeout, self._remaining(deadline))
                self.requests += 1
                target = url if transport == "direct" else READER + url
                try:
                    text = self.opener(target, timeout, self.user_agent)
                except urllib.error.HTTPError as error:
                    errors.append("%s HTTP %s" % (transport, error.code))
                    if error.code in (403, 429, 503):
                        break
                    attempt += 1
                    if attempt < self.retries:
                        self._wait(self.backoff * attempt, deadline)
                    continue
                except (urllib.error.URLError, TimeoutError, OSError) as error:
                    errors.append("%s %s" % (transport, error.__class__.__name__))
                    attempt += 1
                    if attempt < self.retries:
                        self._wait(self.backoff * attempt, deadline)
                    continue
                if _rate_limited(text):
                    # A reader's minute quota is not a failure: wait it out instead of
                    # spending the retry budget and skipping the document.
                    waits += 1
                    errors.append("%s 限流" % transport)
                    if waits > 8:
                        break
                    self._wait(_retry_after(text), deadline)
                    continue
                if valid is not None and not valid(text):
                    errors.append(f"{transport} 页面缺少所需内容")
                    break
                self.used = transport
                return text
            if self.transport != "auto":
                break
        self._remaining(deadline)
        raise SyncError("无法读取 ECNote：" + ("；".join(errors[-3:]) or "未知原因"))

    def _order(self) -> tuple[str, ...]:
        if self.transport == "auto":
            return (self.used, "reader" if self.used == "direct" else "direct")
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
        link = re.search(r'href="/doc/([A-Za-z0-9_-]+)"[^>]*>([\s\S]*?)</a>', block)
        if not link:
            continue
        meta = re.search(r'<div class="meta">([\s\S]*?)</div>', block)
        spans = re.findall(r"<span[^>]*>([\s\S]*?)</span>", meta.group(1)) if meta else []
        values = [value for value in (clean_text(span) for span in spans) if value]
        published = next((value for value in values if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)), "")
        status = next((value for value in values[2:] if value in STATUSES), "")
        publisher = next((value for value in values[2:]
                          if value not in (published, status) and not CLAUSE_BADGE.fullmatch(value)), "")
        rows.append({
            "id": link.group(1),
            "title": clean_text(link.group(2)),
            "province": values[0] if values else "",
            "category": values[1] if len(values) > 1 else "",
            "date": published,
            "status": status,
            "publisher": publisher,
        })
    return Listing(int(total.group(1)) if total else None,
                   int(pages.group(1)) if pages else None, rows)


def fetch_listing(fetcher: Fetcher, path: str, deadline: float = 0.0) -> Listing:
    def valid(text: str) -> bool:
        nonlocal listing
        listing = parse_listing(text)
        if listing.total == 0 and not listing.rows:
            listing.pages = 0
            return True
        return listing.total is not None and listing.pages is not None and bool(listing.rows)

    listing = Listing(None, None)
    fetcher.get(path, deadline=deadline, valid=valid)
    return listing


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
        elif name in ("title", "publisher", "doc_no") or value == "":
            header.append('%s: %s' % (name, json.dumps(str(value), ensure_ascii=False)))
        else:
            header.append("%s: %s" % (name, value))
    header.append("url: %s%s" % (DOC_URL, fields["id"]))
    header.append("---")
    meta = " · ".join(str(fields[key]) for key in
                      ("province", "category", "date", "status", "publisher") if fields.get(key))
    attribution = f"> {meta}".rstrip()
    return "\n".join(header) + f"\n\n# {fields['title']}\n\n{attribution}\n\n{body}\n"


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
    def __init__(self, path: Path, seed: Path | None = None):
        self.path = path
        self.seed = seed

    @property
    def root(self) -> Path:
        return self.path if self.seed is None or (self.path / "index.json").is_file() else self.seed

    @property
    def docs(self) -> Path:
        return self.root / "docs"

    def revision(self) -> str:
        indexes = dict.fromkeys(root / "index.json" for root in (self.root, self.seed) if root is not None)
        return "|".join(f"{index}:{index.stat().st_mtime_ns}" for index in indexes)

    def seed_additions(self, rows: dict[str, dict]) -> list[dict]:
        if self.seed is None or self.root != self.path:
            return []
        bundled = Archive(self.seed)
        return [row for row in bundled.load() if row["id"] not in rows]

    def materialize(self) -> None:
        if self.root != self.path:
            self.path.mkdir(parents=True, exist_ok=True)
            shutil.copytree(self.docs, self.path / "docs", dirs_exist_ok=True)
            for name in ("index.csv", "index.json"):
                self._atomic(self.path / name, (self.root / name).read_text(encoding="utf-8"))

    def require(self) -> None:
        if not (self.root / "index.json").is_file():
            raise SyncError("未找到 ECNote 快照索引：%s" % (self.root / "index.json"))

    def load(self) -> list[dict]:
        rows = json.loads((self.root / "index.json").read_text(encoding="utf-8"))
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

    def rewrite_header(self, fields: dict, target: Path) -> None:
        path = self.docs / ("%s.md" % fields["id"])
        old, body = read_header(path.read_text(encoding="utf-8"))
        heading = f"# {old['title']}\n\n>"
        body = body.lstrip("\n")
        rest = body.removeprefix(heading)
        if rest != body and "\n\n" in rest:
            _, _, body = rest.partition("\n\n")
        self._atomic(target / path.name, render_document(fields, body.strip()))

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
        return [row for row in rows if isinstance(row, dict) and DOC_ID.fullmatch(str(row.get("id", "")))]

    def write_pending(self, rows: list[dict]) -> None:
        if not rows:
            (self.path / PENDING_NAME).unlink(missing_ok=True)
            return
        self._atomic(self.path / PENDING_NAME, json.dumps(rows, ensure_ascii=False, indent=1) + "\n")

    def missing(self, rows: dict[str, dict]) -> list[str]:
        present = {entry.stem for entry in self.docs.glob("*.md")}
        return [doc_id for doc_id in rows if doc_id not in present]

    def write_state(self, state: dict) -> None:
        self._atomic(self.path / STATE_NAME, json.dumps(state, ensure_ascii=False, indent=1) + "\n")

    def publish(self, rows: dict[str, dict], fetched: list[tuple[dict, str]], changed: dict[str, dict],
                seeded: set[str]) -> None:
        self.materialize()
        stage = Archive(self.path / TRANSACTION_NAME)
        stage.docs.mkdir(parents=True, exist_ok=True)
        for doc_id in seeded:
            name = f"{doc_id}.md"
            self._atomic(stage.path / "docs" / name, (self.seed / "docs" / name).read_text(encoding="utf-8"))
        for fields, body in fetched:
            self._atomic(stage.path / "docs" / f"{fields['id']}.md", render_document(fields, body))
        for doc_id, fields in changed.items():
            if doc_id in seeded:
                seed = Archive(self.seed)
                seed.rewrite_header(fields, stage.path / "docs")
            elif not (stage.path / "docs" / f"{doc_id}.md").is_file():
                self.rewrite_header(fields, stage.path / "docs")
        stage.write(list(rows.values()))
        self._atomic(stage.path / ".ready", "ready\n")
        self.recover()

    def recover(self) -> None:
        stage = self.path / TRANSACTION_NAME
        if (stage / ".ready").is_file():
            changes = [(path, self.docs / path.name) for path in (stage / "docs").glob("*.md")]
            changes.extend((stage / name, self.path / name) for name in ("index.csv", "index.json"))
            for source, target in changes:
                if source.is_file():
                    source.replace(target)
            (stage / ".ready").unlink()
        if stage.is_dir():
            shutil.rmtree(stage)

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


def select_archive(archive_arg: Path | None, project_arg: Path | None,
                   framework: Path = FRAMEWORK) -> Archive:
    if archive_arg is not None:
        return Archive(archive_arg.expanduser().resolve())
    seed = framework / "knowledge" / "ecnote"
    project = deployment_project(framework, project_arg)
    if project is None:
        return Archive(seed)
    return Archive(user_store(project, ".bailu/ecnote", "ECNote 快照"), seed)


class SyncLock:
    """Keep two agents from rewriting the snapshot at the same time."""

    def __init__(self, archive: Archive):
        self.path = archive.path / LOCK_NAME

    def __enter__(self) -> "SyncLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+b")
        try:
            if sys.platform == "win32":
                import msvcrt

                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.handle.close()
            raise SyncError(f"另一个 ECNote 同步正在进行，或无法取得快照锁：{error}") from None
        return self

    def __exit__(self, *_: object) -> None:
        self.handle.close()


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
    return (datetime.now(timezone.utc) - moment).total_seconds() / 3600 if moment.tzinfo is not None else None


def metadata_changes(current: dict, incoming: dict) -> dict:
    return {name: incoming[name] for name in LISTED_METADATA if incoming.get(name) and incoming[name] != current.get(name)}


def save_report(archive: Archive, report: Report, **details) -> None:
    archive.write_state({
        "schema": 2, "checked_at": report.checked_at, "status": report.status,
        "remote_total": report.remote, "local_total": report.local, "transport": report.transport,
        "index_revision": archive.revision(), "remaining": report.remaining, **details,
    })


def check(archive: Archive, fetcher: Fetcher, *, max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
          force: bool = False) -> Report:
    archive.require()
    rows = {row["id"]: row for row in archive.load()}
    report = Report("check", local=len(rows), checked_at=_now())
    if (archive.path / TRANSACTION_NAME / ".ready").is_file():
        report.status = "partial"
        report.error = "上次快照写入被中断，请继续运行 --update 完成写入"
        return report
    missing = set(archive.missing(rows))
    queued = {row["id"] for row in archive.pending()}
    state = archive.state()
    age = _age_hours(state.get("checked_at", ""))
    if (not force and age is not None and 0 <= age < max_age_hours
            and state.get("index_revision") == archive.revision()
            and (not (missing or queued) or state.get("status") == "partial")):
        report.cached = True
        report.status = state["status"]
        report.remote = state.get("remote_total")
        report.transport = state.get("transport", "direct")
        report.checked_at = state.get("checked_at", report.checked_at)
        report.remaining = max(state.get("remaining", 0), len(missing | queued))
        return report
    listing = fetch_listing(fetcher, "/list?size=50&page=1")
    report.transport = fetcher.used
    report.requests = fetcher.requests
    report.remote = listing.total
    report.added = [row["id"] for row in listing.rows if row["id"] not in rows]
    report.updated = [row["id"] for row in listing.rows
                      if row["id"] in rows and metadata_changes(rows[row["id"]], row)]
    report.remaining = max(len(missing | queued | set(report.added)), listing.total - report.local, 0)
    seeded = {row["id"] for row in archive.seed_additions(rows)}
    report.remaining = max(report.remaining, len(missing | queued | seeded))
    if missing or queued or seeded:
        report.status = "partial"
    elif report.added or report.updated or report.remaining:
        report.status = "stale"
    elif listing.total < len(rows):
        report.status = "local_extra"
    else:
        report.status = "fresh"
    save_report(archive, report, sweep=state.get("sweep", []), updated_at=state.get("updated_at", ""))
    return report



# The listing stops paging around a thousand rows, so a window that big has to be split.
WINDOW_CAP = 900


def _sweep_years(fetcher: Fetcher, seen: set[str], known: set[str],
                 deadline: float = 0.0, resume: list | None = None) -> tuple[list[dict], list]:
    """Walk date windows, saving the exact window/page when a run pauses."""
    windows = deque(resume or [(f"{year}-01-01", f"{year}-12-31", 1)
                               for year in range(date.today().year + 1, 2001, -1)])
    found, retry = [], []
    while windows:
        window = windows.popleft()
        first, last, page = window
        query = f"/list?from={first}&to={last}&size={PAGE_SIZE}&page={page}"
        try:
            listing = fetch_listing(fetcher, query, deadline)
        except BudgetReached:
            windows.appendleft(window)
            break
        except SyncError:
            retry.append(window)
            continue
        if page == 1 and listing.total > WINDOW_CAP and first != last:
            start, end = date.fromisoformat(first), date.fromisoformat(last)
            middle = start + timedelta(days=(end - start).days // 2)
            windows.appendleft((first, middle.isoformat(), 1))
            windows.appendleft(((middle + timedelta(days=1)).isoformat(), last, 1))
            continue
        for row in listing.rows:
            if row["id"] not in seen and row["id"] not in known:
                seen.add(row["id"])
                found.append(row)
        if page < min(listing.pages, DEEP_PAGE_LIMIT):
            windows.appendleft((first, last, page + 1))
    return found, [*windows, *retry]


def update(archive: Archive, fetcher: Fetcher, *, limit: int = 0, refresh_meta: int = PAGE_SIZE,
           repair: bool = True, dry_run: bool = False, max_seconds: float = 0) -> Report:
    archive.require()
    if not dry_run:
        archive.recover()
    # Network requests in every phase share the same budget.
    deadline = time.monotonic() + max_seconds if max_seconds and max_seconds > 0 else 0.0
    rows = {row["id"]: row for row in archive.load()}
    seeded = archive.seed_additions(rows)
    rows.update((row["id"], row) for row in seeded)
    report = Report("update", local=len(rows), checked_at=_now())
    listing = fetch_listing(fetcher, "/list?size=50&page=1", deadline)
    report.remote = listing.total
    known = set(rows)
    collected = {row["id"]: row for row in listing.rows}
    seeded_ids = {row["id"] for row in seeded}
    missing = [doc_id for doc_id in archive.missing(rows) if doc_id not in seeded_ids]
    queued = {row["id"]: row for row in archive.pending() if row["id"] not in rows or row["id"] in missing}
    # Newest first: stop once a page holds nothing new and the totals already agree.
    pages = min(listing.pages, DEEP_PAGE_LIMIT)
    if limit:
        pages = min(pages, max(limit // PAGE_SIZE + 2, (refresh_meta + PAGE_SIZE - 1) // PAGE_SIZE))
    incomplete = False
    for page in range(2, pages + 1):
        if len(collected) >= refresh_meta and len(known | queued.keys() | collected.keys()) >= listing.total:
            break
        try:
            page_rows = fetch_listing(fetcher, f"/list?size={PAGE_SIZE}&page={page}", deadline).rows
        except SyncError:
            incomplete = True
            break
        for row in page_rows:
            collected.setdefault(row["id"], row)

    todo = [collected.get(doc_id, rows[doc_id]) for doc_id in missing]
    todo.extend(row for row in collected.values() if row["id"] not in known)
    # Keep a backlog file: a limited run fetches a slice, and the next run resumes
    # from it instead of walking the year windows again.
    for row in todo:
        queued[row["id"]] = row
    sweep = archive.state().get("sweep", [])
    if repair and len(known | queued.keys()) < listing.total and (not limit or len(queued) < limit):
        sweep_deadline = (time.monotonic() + deadline) / 2 if deadline and queued else deadline
        found, sweep = _sweep_years(fetcher, set(queued) | set(collected), known, sweep_deadline, sweep)
        queued.update((row["id"], row) for row in found)
    todo = list(queued.values())
    if limit:
        todo = todo[:limit]

    fetched: list[tuple[dict, str]] = []
    for row in todo:
        # A session cannot wait for hundreds of documents: stop at the budget and let
        # the next run continue where this one stopped.
        doc_id = row["id"]
        document = None

        def valid(html):
            nonlocal document
            document = parse_document(html, doc_id)
            return document is not None

        try:
            fetcher.get(f"/doc/{doc_id}", deadline=deadline, valid=valid)
        except BudgetReached:
            break
        except SyncError:
            report.skipped.append(doc_id)
            continue
        fields = dict(document.fields)
        # Current listing metadata describes the entry. Older backlog/index fields
        # may predate the current document and are only fallbacks.
        if doc_id in collected:
            fields.update(metadata_changes(fields, collected[doc_id]))
        else:
            fields.update({name: row[name] for name in LISTED_METADATA if not fields.get(name) and row.get(name)})
        fields["channel"] = fetcher.used
        fields["chars"] = len(document.body)
        fetched.append((fields, document.body))

    report.added = [row["id"] for row in seeded] + [fields["id"] for fields, _ in fetched]
    for fields, body in fetched:
        rows[fields["id"]] = fields
        queued.pop(fields["id"])
    for doc_id in report.skipped:
        queued[doc_id] = queued.pop(doc_id)

    # The listing is newer than the snapshot for documents it still shows.
    changed: dict[str, dict] = {}
    for row in list(collected.values())[:refresh_meta]:
        local = rows.get(row["id"])
        if not local or row["id"] in queued:
            continue
        patch = metadata_changes(local, row)
        if patch:
            local.update(patch)
            changed[row["id"]] = local
    report.updated = sorted(changed)

    report.local = len(rows)
    report.transport = fetcher.used
    report.requests = fetcher.requests
    report.remaining = max(len(queued), listing.total - report.local, 0)
    if report.remaining or incomplete:
        report.status = "partial"
    elif listing.total < report.local:
        report.status = "local_extra"
    else:
        report.status = "fresh"
    if not dry_run:
        if seeded or fetched or changed:
            archive.publish(rows, fetched, changed, seeded_ids)
        archive.write_pending(list(queued.values()))
        save_report(archive, report, sweep=sweep if report.remaining else [], updated_at=report.checked_at)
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
    location = parser.add_mutually_exclusive_group()
    location.add_argument("--archive", type=Path, help="直接指定快照目录")
    location.add_argument("--project", type=Path, help="已部署项目，更新写入 .bailu/ecnote")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--max-age-hours", type=float, default=DEFAULT_MAX_AGE_HOURS,
                        help="结论在该小时数内复用，0 表示每次都联网")
    parser.add_argument("--force", action="store_true", help="忽略缓存结论，强制联网检查")
    parser.add_argument("--limit", type=int, default=0, help="本次最多写入的文档数")
    parser.add_argument("--max-seconds", type=float, default=0,
                        help="本次最多占用的秒数，到时停止并留下剩余篇数")
    parser.add_argument("--refresh-meta", type=int, default=PAGE_SIZE,
                        help="按站点列表刷新最近 N 篇的标题、日期与状态")
    parser.add_argument("--no-repair", action="store_true", help="跳过按年度补齐缺失文档")
    parser.add_argument("--transport", choices=("auto", "direct", "reader"), default="auto")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--dry-run", action="store_true", help="只报告将要发生的变更")
    parser.add_argument("--fail-on-stale", action="store_true",
                        help="检查结果为 stale 或 partial 时以退出码 2 结束")
    parser.add_argument("--user-agent", default=DEFAULT_UA)
    args = parser.parse_args(argv)

    if min(args.limit, args.refresh_meta, args.max_seconds, args.max_age_hours) < 0 or args.timeout <= 0:
        parser.error("篇数与时间预算须为非负数，网络超时须大于零")
    fetcher = Fetcher(transport=args.transport, timeout=args.timeout, user_agent=args.user_agent)
    try:
        archive = select_archive(args.archive, args.project)
        with SyncLock(archive):
            if args.update:
                report = update(archive, fetcher, limit=args.limit, refresh_meta=args.refresh_meta,
                                repair=not args.no_repair, dry_run=args.dry_run,
                                max_seconds=args.max_seconds)
            else:
                report = check(archive, fetcher, max_age_hours=args.max_age_hours, force=args.force)
    except (SyncError, OSError, ValueError) as error:
        report = Report("update" if args.update else "check", status="unknown",
                        error=str(error), checked_at=_now())
        print(render_report(report, args.format))
        return 1
    print(render_report(report, args.format))
    if args.fail_on_stale and report.status in ("stale", "partial"):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
