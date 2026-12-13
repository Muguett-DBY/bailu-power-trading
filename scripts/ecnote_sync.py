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
import gzip
import hashlib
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
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from functools import cache
from http.client import HTTPException
from pathlib import Path

if __package__:
    from .policy_text import PORTAL_URL, fold
    from .project_paths import ECNOTE_OVERLAY, deployment_project, user_store
else:
    from policy_text import PORTAL_URL, fold
    from project_paths import ECNOTE_OVERLAY, deployment_project, user_store

BASE = "https://ecnote.alioc17.cn"
READER = "https://r.jina.ai/"
DOC_URL = BASE + "/doc/"
FRAMEWORK = Path(__file__).resolve().parents[1]
FIELDS = ("id", "title", "province", "category", "date", "status", "publisher",
          "doc_no", "clauses", "channel", "chars")
LISTED_METADATA = ("title", "province", "category", "date", "status", "publisher")
STATE_NAME = ".sync-state.json"
PAUSE_NAME = ".sync-pause.json"
PENDING_NAME = ".sync-pending.json"
PAGE_CACHE = ".sync-pages"
LOCK_NAME = ".sync.lock"
TRANSACTION_NAME = ".sync-change"
DEFAULT_MAX_AGE_HOURS = 24.0
CHECK_SECONDS = 15.0
PAGE_SIZE = 50
DEEP_PAGE_LIMIT = 21
DOC_ID = re.compile(r"[A-Za-z0-9_-]+")
DEFAULT_UA = "Bailu-Power-Trading/1.0 (+https://github.com/Muguett-DBY/bailu-power-trading)"
PROVINCE_BY_PREFIX = {
    "AH": "安徽", "BJ": "北京", "CQ": "重庆", "FJ": "福建", "GS": "甘肃", "GD": "广东",
    "GX": "广西", "GZ": "贵州", "HA": "河南", "HB": "湖北", "HE": "河北", "HLJ": "黑龙江",
    "HN": "湖南", "HQ": "海南", "JS": "江苏", "JX": "江西", "JL": "吉林", "LN": "辽宁",
    "NX": "宁夏", "QH": "青海", "SC": "四川", "SD": "山东", "SH": "上海", "SN": "陕西",
    "SX": "山西", "TJ": "天津", "XJ": "新疆", "XZ": "西藏", "YN": "云南", "ZJ": "浙江",
    "CN": "国家", "JIBEI": "冀北", "MD": "蒙东", "HI": "海南", "NMG": "内蒙古",
}
PROVINCE_ALIASES = {"首都": "北京"}
CATEGORIES = ("省级政策", "国家政策", "现货", "中长期", "辅助服务", "绿电绿证", "偏差考核", "结算", "结算与考核",
              "市场准入", "年度交易公告", "信息披露", "其他")
UNCATEGORISED = "未分类"
STATUSES = ("现行有效", "已废止", "已失效", "征求意见", "被替代", "未核验")
CLAUSE_BADGE = re.compile(r"(?:条文[：:]?\s*)?(\d+)\s*条")
NOTICE_NUMBER = re.compile(r"[（(]?[^《》\s]{1,36}[〔【\[(（]\d{4}[〕】\])）]\s*\d+\s*号[)）]?")


class SyncError(RuntimeError):
    """A check or update could not finish."""


class BudgetReached(SyncError):
    """A requested pause so a later invocation can resume the sync."""


class RateLimited(SyncError):
    """Defer the rest of the queue until the service accepts more requests."""


@dataclass
class Listing:
    total: int | None
    pages: int | None
    rows: list[dict] = field(default_factory=list)


@dataclass
class Document:
    fields: dict
    body: str
    page_size: int = 0

# --------------------------------------------------------------------------- fetch

class Fetcher:
    """Read ECNote pages politely: direct first, a public text reader as fallback."""

    def __init__(self, transport: str = "auto", timeout: float = 30.0, interval: float | None = None,
                 user_agent: str = DEFAULT_UA, opener: Callable[[str, float, str], str] | None = None,
                 retries: int = 3, backoff: float = 1.2, pause_file: Path | None = None):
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
        self.limited = ""
        self.pause_file = pause_file

    def _stop(self, reason, retry_after=""):
        """Honour the server's wait across CLI invocations, including forced checks."""
        now = datetime.now(timezone.utc)
        resume = now + timedelta(hours=1)
        if retry_after.isdecimal():
            resume = max(resume, now + timedelta(seconds=int(retry_after)))
            reason += f"，服务端要求至少等待 {retry_after} 秒"
        elif retry_after:
            try:
                when = parsedate_to_datetime(retry_after)
            except (ValueError, OverflowError):
                when = None
            if when:
                resume = max(resume, when if when.tzinfo else when.replace(tzinfo=timezone.utc))
        raise RateLimited(self.defer(reason, resume))

    def defer(self, reason: str, resume: datetime) -> str:
        """Share a source cooldown with subsequent refresh and review processes."""
        self.limited = reason + f"，最早在 {resume.isoformat(timespec='seconds')} 后复核"
        if self.pause_file:
            Archive._atomic(self.pause_file, json.dumps({"resume_at": resume.isoformat()}) + "\n")
        return self.limited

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

    def _pace(self, deadline: float) -> None:
        # Keep a small catalogue check responsive. Pace sustained direct reads
        # like the maintainer review, even when a queue spans many documents.
        default = 15.0 if self.used == "direct" and self.requests >= 5 else 3.1
        gap = self.interval if self.interval is not None else default
        self._wait(self._next_at - time.monotonic(), deadline)
        self._next_at = time.monotonic() + gap

    def get(self, path: str, *, deadline: float = 0.0,
            valid: Callable[[str], bool] | None = None) -> str:
        """Fetch a site path such as /list?page=1 and return the HTML text."""
        if self.limited:
            raise RateLimited(self.limited)
        if not self.requests and self.pause_file and self.pause_file.is_file():
            resume = datetime.fromisoformat(json.loads(self.pause_file.read_text(encoding="utf-8"))["resume_at"])
            if resume > datetime.now(timezone.utc):
                self.limited = f"ECNote 正在等待服务端恢复，{resume.isoformat(timespec='seconds')} 后再检查"
                raise RateLimited(self.limited)
        url = path if path.startswith("http") else BASE + path
        errors: list[str] = []
        for transport in self._order():
            quick_probe = self.transport == "auto" and transport == "direct" and not errors
            attempts = 1 if quick_probe else self.retries
            attempt, waits = 0, 0
            while attempt < attempts:
                self._pace(deadline)
                remaining = self._remaining(deadline)
                timeout = min(self.timeout, remaining / 2 if quick_probe else remaining)
                self.requests += 1
                target = url if transport == "direct" else READER + url
                try:
                    text = self.opener(target, timeout, self.user_agent)
                except urllib.error.HTTPError as error:
                    error.close()
                    errors.append("%s HTTP %s" % (transport, error.code))
                    retry_after = (error.headers or {}).get("Retry-After", "")
                    if error.code in (401, 403, 429, 451) or (error.code == 503 and retry_after):
                        self._stop(f"ECNote {transport} HTTP {error.code}，本轮停止请求", retry_after)
                    if error.code in (400, 404, 410, 422, 503):
                        break
                    attempt += 1
                    if attempt < attempts:
                        self._wait(self.backoff * attempt, deadline)
                    continue
                except (OSError, EOFError, HTTPException) as error:
                    cause = error.reason if isinstance(error, urllib.error.URLError) else error
                    # Distinguish network, timeout and TLS failures without logging URLs or credentials.
                    kind = type(cause).__name__ if isinstance(cause, BaseException) else type(error).__name__
                    errors.append(f"{transport} {kind}")
                    attempt += 1
                    if attempt < attempts:
                        self._wait(self.backoff * attempt, deadline)
                    continue
                if _rate_limited(text):
                    # A reader's minute quota is not a failure: wait it out instead of
                    # spending the retry budget and skipping the document.
                    waits += 1
                    errors.append("%s 限流" % transport)
                    if transport == "direct" or waits > 8:
                        self._stop(f"ECNote {transport} 限流，本轮停止请求")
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
        "Accept-Encoding": "gzip",
        "X-Respond-With": "html",
    })
    with urllib.request.urlopen(request, timeout=timeout) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        data = response.read()
        if response.headers.get("Content-Encoding", "").lower() == "gzip":
            data = gzip.decompress(data)
        return data.decode(charset, "replace")


def _rate_limited(text: str) -> bool:
    return "RateLimitTriggeredError" in text[:600]


def _retry_after(text: str) -> float:
    match = re.search(r'"retryAfter":\s*(\d+)', text)
    return float(match.group(1) if match else 3) + 0.5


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


LOCAL_WORD_LINK = re.compile(
    r' *HYPERLINK +"https?://(?:10\.|127\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)[0-9.]+(?:[/:?#][^"\r\n]*)?" *',
    re.I,
)


def clean_text(fragment: str) -> str:
    text = _strip_tags(fragment)
    # Some Word exports expose field instructions next to the visible legal title.
    if "hyperlink" in text.lower():
        text = LOCAL_WORD_LINK.sub(" ", text)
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


@cache
def issuer_pages():
    """An issuing authority can differ from the site that republished its notice."""
    with (FRAMEWORK / "knowledge/ecnote/issuer-pages.csv").open(encoding="utf-8", newline="") as source:
        return {row["收录编号"]: row for row in csv.DictReader(source)}


def apply_issuer_page(row):
    ref = issuer_pages().get(row["id"])
    if not ref or row.get("date") != ref["发布日期"]:
        return
    title = row["title"]
    known = ref["原题"]
    if fold(title) != fold(known) and not (
            abbreviated(title, known) and fold(title.rstrip(".…")) in fold(known)):
        return
    row.update(title=known, publisher=ref["发布页标注机关"])
    if "doc_no" in row:
        row["doc_no"] = ref["发文字号"]


def check_attribution(fields, body=""):
    """A bulletin can quote a different notice in both a badge and the first paragraph."""
    if NOTICE_NUMBER.fullmatch(fields.get("publisher", "")):
        fields["publisher"] = ""
    number = fields.get("doc_no", "")
    if not number or number == "无" or number in fields["title"]:
        return
    # Only reject a quoted basis, never the order's own standalone number.
    ref = "".join(body[:1600].split()).partition("".join(number.split()))
    if ref[1] and ref[0].endswith(("》（", "》(")) and any(
            term in ref[0][-200:] for term in ("按照", "根据", "为落实", "为贯彻", "依据")):
        fields["doc_no"] = ""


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
        badge = next((m for value in values[2:] if (m := CLAUSE_BADGE.fullmatch(value))), None)
        publisher = next((value for value in values[2:]
                          if value not in (published, status) and not CLAUSE_BADGE.fullmatch(value)
                          and not NOTICE_NUMBER.fullmatch(value)
                          and "低质文本" not in value and not value.startswith("聚合兜底")), "")
        rows.append({
            "id": link.group(1),
            "title": clean_text(link.group(2)),
            "province": PROVINCE_ALIASES.get(values[0], values[0]) if values else "",
            "category": values[1] if len(values) > 1 else "",
            "date": published,
            "status": status,
            "publisher": publisher,
            **({"listed_clauses": int(badge[1])} if badge else {}),
        })
        apply_issuer_page(rows[-1])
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


def parse_document(html: str, doc_id: str, body: str | None = None) -> Document | None:
    title = re.search(r"<h1>([\s\S]*?)</h1>", html)
    if not title:
        return None
    kv = re.search(r'<div class="kvline"[^>]*>([\s\S]*?)</div>', html)
    kv_values = [value for value in (clean_text(item) for item in
                 re.findall(r"<span[^>]*>([\s\S]*?)</span>", kv.group(1))) if value] if kv else []
    metadata = {clean_text(key): value for key, value in
                re.findall(r'<div class="meta-row"><dt>([\s\S]*?)</dt><dd>([\s\S]*?)</dd></div>', html)}
    if body is None:
        body = document_body(html)
    if not body:
        return None
    provinces = [PROVINCE_ALIASES.get(value, value) for value in kv_values
                 if value in PROVINCE_ALIASES or value in PROVINCE_BY_PREFIX.values()]
    categories = [value for value in kv_values if value in CATEGORIES or value == UNCATEGORISED]
    published = next((value for value in kv_values if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)), "")
    status = next((value for value in kv_values if value in STATUSES), "")
    clause_count = len(re.findall(r'class="unit-card"|class="unit"', html))
    prefix = doc_id.split("-")[0]
    fields = {
        "id": doc_id,
        "title": clean_text(title.group(1)),
        "province": provinces[0] if provinces else PROVINCE_BY_PREFIX.get(prefix, "未标注"),
        "category": categories[0] if categories else UNCATEGORISED,
        "date": published,
        "status": status,
        "publisher": clean_text(metadata.get("发文机关", "")),
        "doc_no": clean_text(metadata.get("文号", "")),
        "clauses": clause_count,
    }
    # A local implementation notice can quote another authority's number in its title.
    if fields["doc_no"].startswith("关于") and fields["doc_no"] in fields["title"]:
        fields["doc_no"] = ""
    check_attribution(fields, body)
    apply_issuer_page(fields)
    if any("低质文本" in value for value in kv_values):
        fields["quality"] = "低质文本"
    elif "OCR 文本，可能有误" in html:
        fields["quality"] = "扫描转录"
    link = metadata.get("来源 URL", "")
    href = re.search(r'<a\s[^>]*?\bhref="([^"]+)"', link)
    hint = html_module.unescape(href[1]) if href else clean_text(link)
    if PORTAL_URL.fullmatch(hint):
        fields["source_hint"] = hint
    return Document(fields, body)


PAGER = re.compile(r'<div class="pager"[^>]*>')
UNIT = re.compile(r'<article class="unit-card" id="(U\d+)"([^>]*)>([\s\S]*?)</article>')


def document_page(html: str, doc_id: str, page: int) -> tuple[Document, int, int] | None:
    """Accept a complete page in order. A repeated page must never masquerade as the next one."""
    tag = PAGER.search(html)
    declared = re.search(r"<span>条文[：:]\s*(\d+)\s*条", html)
    if tag:
        info = dict(re.findall(r'data-(total|page|pages|size)="(\d+)"', tag[0]))
        if len(info) != 4 or page != int(info["page"]):
            return None
        total, pages, size = int(info["total"]), int(info["pages"]), int(info["size"])
    elif page != 1:
        return None
    elif 'data-unit="' in html:
        total = size = html.count('class="unit-card"')
        if not declared and total in (20, 50):
            return None  # A full page without either count may have lost its pager.
        pages = 1
    else:
        doc = parse_document(html, doc_id)
        if doc is None or (declared and int(declared[1]) != doc.fields["clauses"]):
            return None
        # A full legacy page has no document-bound anchors. It cannot replace
        # a checked copy even if a badge says this many units exist.
        if doc.fields["clauses"] >= 20:
            return None
        if not doc.fields["clauses"]:
            doc.body = f"## [第 1 页]({DOC_URL}{doc_id}?page=1)\n\n" + doc.body
            doc.fields["pages"] = 1
        return doc, 1, doc.fields["clauses"]
    if (not 1 <= page <= pages or size <= 0
            or (declared and int(declared[1]) != total)
            or pages != (total + size - 1) // size):
        return None
    first = (page - 1) * size
    cards = UNIT.findall(html)
    if len(cards) != min(total - first, size):
        return None
    # The public pager offers 20 or 50 units. Record the actual view so the
    # cited page opens on the same units even when the site ignored our choice.
    view = "&size=50" if size == 50 or not tag and total > 20 else ""
    parts = [f"## [第 {page} 页]({DOC_URL}{doc_id}?page={page}{view})"]
    for offset, (anchor, attrs, card) in enumerate(cards, first + 1):
        if anchor != f"U{offset:04}" or f'data-unit="{doc_id}#{anchor}"' not in attrs:
            return None
        text = clean_text(_balanced_div(card, '<div class="u-text">'))
        if not text:
            return None
        heading = " · ".join(clean_text(value) for value in
                             re.findall(r'<span class="u-(?:no|chapter)">([\s\S]*?)</span>', card))
        parts.extend((f"### [#{anchor}] {heading}".rstrip(), text))
    doc = parse_document(html, doc_id, "\n\n".join(parts))
    if doc is None:
        return None
    doc.fields.update(clauses=total, pages=pages)
    doc.page_size = size if tag else 0
    return doc, pages, total


def fetch_document(fetcher: Fetcher, doc_id: str, deadline: float = 0.0, cache: Path | None = None,
                   *, large_page: bool = False) -> Document:
    """Join every public page before publishing. Only interrupted downloads leave checkpoints."""
    if not DOC_ID.fullmatch(doc_id):
        raise SyncError("文档编号无效")

    progress = cache / f"{doc_id}.json" if cache else None
    state = {}
    if progress and progress.is_file():
        try:
            saved_state = json.loads(progress.read_text(encoding="utf-8"))
        except ValueError:
            saved_state = {}
        if isinstance(saved_state, dict) and saved_state.get("parts"):
            state = saved_state
            large_page = state.get("page_size") == 50

    def fetch(number):
        parsed = None

        def validate(source):
            nonlocal parsed
            parsed = document_page(source, doc_id, number)
            return parsed is not None

        suffix = "" if number == 1 else f"?page={number}"
        if large_page:
            suffix += "&size=50" if suffix else "?size=50"
        fetcher.get(f"/doc/{doc_id}{suffix}", deadline=deadline, valid=validate)
        return parsed

    doc, pages, total = fetch(1)
    if pages == 1:
        if state:
            Archive.clear_marker(progress, "{}")
        return doc
    large_page = doc.page_size == 50

    def checkpoint_key(saved):
        # Bind cached pages to their document and first page, including the section boundaries.
        payload = [doc_id, total, pages, doc.fields["title"], doc.body, saved]
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()

    parts = [doc.body]
    if (saved := state.get("parts")) and state.get("key") == checkpoint_key(saved):
        parts.extend(saved)
    try:
        for page in range(len(parts) + 1, pages + 1):
            section, count, units = fetch(page)
            if ((pages, total, doc.page_size) != (count, units, section.page_size)
                    or doc.fields["title"] != section.fields["title"]):
                raise SyncError(f"{doc_id} 第 {page} 页与首页不一致")
            parts.append(section.body)
    except SyncError:
        if progress and len(parts) > 1:
            saved = parts[1:]
            data = {"key": checkpoint_key(saved), "parts": saved, "page_size": doc.page_size}
            Archive._atomic(progress, json.dumps(data, ensure_ascii=False))
        raise
    if progress and progress.exists():
        Archive.clear_marker(progress, "{}")
    doc.body = "\n\n".join(parts)
    return doc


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
    for key in ("pages", "quality"):
        if fields.get(key):
            header.append(f"{key}: {fields[key]}")
    # This belongs to the source page, not its searchable body or the hot index.
    if PORTAL_URL.fullmatch(fields.get("source_hint", "")):
        header.append("source_hint: " + fields["source_hint"])
    header.append("url: %s%s" % (DOC_URL, fields["id"]))
    header.append("---")
    meta = " · ".join(str(fields[key]) for key in
                      ("province", "category", "date", "status", "publisher") if fields.get(key))
    attribution = f"> {meta}".rstrip()
    if missing_pagination(fields):
        attribution += " · 旧快照分页尚未核齐，仅供定位。引用请查原件。"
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
        # Existing full copies stay self-contained. New projects only persist the local delta.
        self.overlay = seed is not None and (not (path / "index.json").is_file() or (path / ECNOTE_OVERLAY).is_file())

    @property
    def root(self) -> Path:
        return self.path if self.seed is None or (self.path / "index.json").is_file() else self.seed

    @property
    def docs(self) -> Path:
        return self.root / "docs"

    def revision(self) -> str:
        indexes = dict.fromkeys(root / "index.json" for root in (self.root, self.seed) if root is not None)
        return "|".join(f"{index}:{index.stat().st_mtime_ns}" for index in indexes)

    def inventory(self) -> tuple[dict[str, dict], list[dict]]:
        """Return the live index and release copies needed to repair it, reading each index once."""
        rows = {r["id"]: r for r in self.local_rows()}
        repairs = []
        if self.seed is not None:
            for bundled in Archive(self.seed).local_rows():
                key = bundled["id"]
                if key not in rows and self.overlay:
                    rows[key] = bundled
                elif key not in rows or (bundled.get("pages") and not rows[key].get("pages")):
                    repairs.append(bundled)
        return rows, repairs

    def require(self) -> None:
        if self.seed is None and (self.path / ECNOTE_OVERLAY).is_file():
            raise SyncError("这是项目的增量目录，请用 --project 指定工作区根目录")
        if not (self.root / "index.json").is_file():
            raise SyncError("未找到 ECNote 快照索引：%s" % (self.root / "index.json"))

    def local_rows(self) -> list[dict]:
        if self.root != self.path:
            return []
        return json.loads((self.path / "index.json").read_text(encoding="utf-8"))

    def load(self) -> list[dict]:
        if not self.overlay:
            return self.local_rows()
        rows, repairs = self.inventory()
        rows.update((r["id"], r) for r in repairs)
        return list(rows.values())

    def write(self, rows: list[dict]) -> None:
        ordered = sorted((self._normalised(row) for row in rows),
                         key=lambda row: (str(row.get("date") or ""), row["id"]), reverse=True)
        self._atomic(self.path / "index.json", json.dumps(ordered, ensure_ascii=False, indent=1) + "\n")
        buffer = io.StringIO()
        optional = [key for key in ("pages", "quality") if any(row.get(key) for row in ordered)]
        keys = (*FIELDS, "url", *optional)
        writer = csv.DictWriter(buffer, fieldnames=keys, lineterminator="\n",
                                quoting=csv.QUOTE_ALL)
        writer.writeheader()
        for row in ordered:
            writer.writerow({**row, "url": DOC_URL + row["id"]})
        self._atomic(self.path / "index.csv", buffer.getvalue())

    @staticmethod
    def _normalised(row: dict) -> dict:
        """Keep every index field present so the CSV, the JSON and the headers agree."""
        filled = {name: row.get(name, "") for name in FIELDS}
        filled["id"] = row["id"]
        if row.get("pages"):
            filled["pages"] = int(row["pages"])
        if row.get("quality"):
            filled["quality"] = row["quality"]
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
        updated = {"source_hint": old.get("source_hint", ""), **fields}
        self._atomic(target / path.name, render_document(updated, body.strip()))

    def state(self) -> dict:
        path = self.path / STATE_NAME
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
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
        pending = self.path / PENDING_NAME
        if rows:
            self._atomic(pending, json.dumps(rows, ensure_ascii=False, indent=1) + "\n")
        elif pending.is_file():
            self.clear_marker(pending, "[]")

    @staticmethod
    def clear_marker(path: Path, empty: str) -> None:
        try:
            path.unlink()
        except (OSError, RuntimeError):
            # Recycle-only workspaces may allow writing state but not removing a file.
            Archive._atomic(path, empty + "\n")

    def missing(self, rows: dict[str, dict]) -> list[str]:
        if self.overlay:
            local = {row["id"]: row for row in self.local_rows()}
            base = {key: row for key, row in rows.items() if key not in local}
            return Archive(self.path).missing(local) + Archive(self.seed).missing(base)
        if not self.docs.is_dir():
            return list(rows)
        with os.scandir(self.docs) as entries:
            present = {e.name[:-3] for e in entries if e.name.endswith(".md") and e.is_file(follow_symlinks=False)}
        return [doc_id for doc_id in rows if doc_id not in present]

    def write_state(self, state: dict) -> None:
        self._atomic(self.path / STATE_NAME, json.dumps(state, ensure_ascii=False, indent=1) + "\n")

    def publish(self, rows: dict[str, dict], fetched: list[tuple[dict, str]], changed: dict[str, dict],
                seeded: set[str]) -> None:
        local = {row["id"] for row in self.local_rows()} if self.overlay else set()
        if self.overlay and self.root != self.path:
            self._atomic(self.path / ECNOTE_OVERLAY, "1\n")
        stage = Archive(self.path / TRANSACTION_NAME)
        stage.docs.mkdir(parents=True, exist_ok=True)
        for doc_id in seeded:
            name = f"{doc_id}.md"
            self._atomic(stage.path / "docs" / name, (self.seed / "docs" / name).read_text(encoding="utf-8"))
        for fields, body in fetched:
            self._atomic(stage.path / "docs" / f"{fields['id']}.md", render_document(fields, body))
        for doc_id, fields in changed.items():
            if doc_id not in seeded and (stage.docs / f"{doc_id}.md").is_file():
                continue
            original = Archive(self.seed) if doc_id in seeded or (self.overlay and doc_id not in local) else self
            original.rewrite_header(fields, stage.docs)
        if self.overlay:
            local.update(changed)
            local.update(fields["id"] for fields, _ in fetched)
            stage.write([rows[key] for key in local])
        else:
            stage.write(list(rows.values()))
        self._atomic(stage.path / ".ready", "ready\n")
        self.recover()

    def recover(self) -> None:
        stage = self.path / TRANSACTION_NAME
        if (stage / ".ready").is_file():
            docs = self.path / "docs"
            docs.mkdir(parents=True, exist_ok=True)
            changes = [(path, docs / path.name) for path in (stage / "docs").glob("*.md")]
            changes.extend((stage / name, self.path / name) for name in ("index.csv", "index.json"))
            for source, target in changes:
                if source.is_file():
                    source.replace(target)
            (stage / ".ready").replace(stage / ".applied")
        if stage.is_dir():
            try:
                shutil.rmtree(stage)
            except (OSError, RuntimeError) as exc:
                # Committed documents have all moved out. Never reuse a partial pre-commit batch.
                if any((stage / "docs").glob("*.md")):
                    raise SyncError(f"未提交的快照暂存区无法清理：{stage}，{exc}") from exc
                print(f"快照暂存目录保留在 {stage}，清理失败：{exc}", file=sys.stderr)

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
    repaired: list[str] = field(default_factory=list)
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
            "remote_total": self.remote, "added": self.added, "updated": self.updated, "repaired": self.repaired,
            "skipped": self.skipped, "transport": self.transport, "requests": self.requests,
            "cached": self.cached, "checked_at": self.checked_at, "error": self.error,
            "remaining": self.remaining,
        }


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _age_hours(checked_at: str) -> float | None:
    if not isinstance(checked_at, str) or not checked_at:
        return None
    try:
        moment = datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (datetime.now(timezone.utc) - moment).total_seconds() / 3600 if moment.tzinfo is not None else None


def abbreviated(label: str, title: str) -> bool:
    """A listing may omit the issuing authorities from an otherwise complete heading."""
    if not title:
        return False
    return (label.endswith(("...", "…"))
            or (label.startswith("关于") and fold(title).endswith(fold(label)))
            or (bool(NOTICE_NUMBER.fullmatch(label)) and fold(label) in fold(title)))


def metadata_changes(current: dict, incoming: dict) -> dict:
    return {name: incoming[name] for name in LISTED_METADATA
            if incoming.get(name) and incoming[name] != current.get(name)
            and not (name == "title" and abbreviated(incoming[name], current.get(name, "")))}


def changed_body(current: dict, incoming: dict) -> bool:
    return "listed_clauses" in incoming and incoming["listed_clauses"] != current.get("clauses")


def missing_pagination(record: dict) -> bool:
    """Only retry a legacy first page when its ID still appears in the public listing."""
    count = int(record.get("clauses") or 0)
    return not record.get("pages") and (count > 20 or count == 20 and record.get("channel") in ("direct", "reader"))


def save_report(archive: Archive, report: Report, **details) -> None:
    archive.write_state({
        "schema": 2, "checked_at": report.checked_at, "status": report.status,
        "remote_total": report.remote, "local_total": report.local, "transport": report.transport,
        "index_revision": archive.revision(), "remaining": report.remaining, **details,
    })


def check(archive: Archive, fetcher: Fetcher, *, max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
          force: bool = False, max_seconds: float = CHECK_SECONDS) -> Report:
    archive.require()
    rows, repairs = archive.inventory()
    seeded = {row["id"] for row in repairs}
    report = Report("check", local=len(rows), checked_at=_now())
    if (archive.path / TRANSACTION_NAME / ".ready").is_file():
        report.status = "partial"
        report.error = "上次快照写入被中断，请继续运行 --update 完成写入"
        return report
    missing = set(archive.missing(rows))
    queued = {row["id"] for row in archive.pending()}
    state = archive.state()
    age = _age_hours(state.get("checked_at", ""))
    if (not force and age is not None and 0 <= age < max_age_hours and state.get("status")
            and state.get("index_revision") == archive.revision()
            and (not (missing or queued or seeded) or state.get("status") == "partial")):
        report.cached = True
        report.status = state["status"]
        report.remote = state.get("remote_total")
        report.transport = state.get("transport", "direct")
        report.checked_at = state.get("checked_at", report.checked_at)
        report.remaining = max(state.get("remaining", 0), len(missing | queued | seeded))
        return report
    deadline = time.monotonic() + max_seconds if max_seconds else 0.0
    listing = fetch_listing(fetcher, "/list?size=50&page=1", deadline)
    report.transport = fetcher.used
    report.requests = fetcher.requests
    report.remote = listing.total
    report.added = [row["id"] for row in listing.rows if row["id"] not in rows]
    report.updated = [row["id"] for row in listing.rows
                      if row["id"] in rows and (metadata_changes(rows[row["id"]], row)
                                                or changed_body(rows[row["id"]], row))]
    report.remaining = max(len(missing | queued | seeded | set(report.added)), listing.total - report.local, 0)
    if missing or queued or seeded:
        report.status = "partial"
    elif report.added or report.updated or report.remaining:
        report.status = "stale"
    elif listing.total < len(rows):
        report.status = "local_extra"
    else:
        report.status = "fresh"
    save_report(archive, report, sweep=state.get("sweep", []), history=state.get("history", []),
                updated_at=state.get("updated_at", ""))
    return report



# The listing stops paging around a thousand rows, so a window that big has to be split.
WINDOW_CAP = 900


def _sweep_years(fetcher: Fetcher, seen: set[str], known: set[str],
                 deadline: float = 0.0, resume: list | None = None,
                 *, max_pages: int = 0) -> tuple[list[dict], list]:
    """Walk date windows, saving the exact window/page when a run pauses."""
    windows = deque(resume or [(f"{year}-01-01", f"{year}-12-31", 1)
                               for year in range(date.today().year + 1, 2001, -1)])
    found, retry = [], []
    scanned = 0
    while windows and (not max_pages or scanned < max_pages):
        scanned += 1
        window = windows.popleft()
        first, last, page = window
        query = f"/list?from={first}&to={last}&size={PAGE_SIZE}&page={page}"
        try:
            listing = fetch_listing(fetcher, query, deadline)
        except (BudgetReached, RateLimited):
            windows.appendleft(window)
            break
        except SyncError:
            # A rotating check revisits skipped windows on the next pass.
            # A confirmed deficit needs an explicit retry list.
            if not max_pages:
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
           repair: bool = True, dry_run: bool = False, max_seconds: float = 0, history_pages: int = 0) -> Report:
    archive.require()
    if not dry_run:
        archive.recover()
    # Network requests in every phase share the same budget.
    deadline = time.monotonic() + max_seconds if max_seconds and max_seconds > 0 else 0.0
    rows, seeded = archive.inventory()
    repaired = {row["id"] for row in seeded if row["id"] in rows}
    rows.update((row["id"], row) for row in seeded)
    report = Report("update", local=len(rows), checked_at=_now())
    listing = fetch_listing(fetcher, "/list?size=50&page=1", deadline)
    report.remote = listing.total
    known = set(rows)
    collected = {row["id"]: row for row in listing.rows}
    seeded_ids = {row["id"] for row in seeded}
    missing = dict.fromkeys(doc_id for doc_id in archive.missing(rows) if doc_id not in seeded_ids)
    queued = {row["id"]: row for row in archive.pending() if row["id"] not in rows or row["id"] in missing
              or changed_body(rows[row["id"]], row) or missing_pagination(rows[row["id"]])}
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

    state = archive.state()
    history = state.get("history", [])
    metadata_rows = list(collected.values())[:refresh_meta]
    # One removal can hide an older addition in an unchanged total. When the
    # current queue fits, rotate through a few historical pages on scheduled runs.
    if (history_pages and repair and not incomplete and len(known) >= listing.total
            and not missing and (not limit or len(queued) < limit)):
        older, history = _sweep_years(fetcher, set(collected), set(), deadline, history, max_pages=history_pages)
        metadata_rows.extend(older)
        collected.update((row["id"], row) for row in older)

    todo = [collected.get(doc_id, rows[doc_id]) for doc_id in missing]
    todo.extend(row for row in collected.values() if row["id"] not in known)
    for key, item in collected.items():
        review = (history_pages and repair) or key in queued
        if key in known and (changed_body(rows[key], item) or review and missing_pagination(rows[key])):
            todo.append(item)
        elif key in queued and key not in missing and "listed_clauses" in item and key in known:
            del queued[key]
    # Keep a backlog file: a limited run fetches a slice, and the next run resumes
    # from it instead of walking the year windows again.
    for row in todo:
        queued[row["id"]] = row
    sweep = state.get("sweep", [])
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
        try:
            large = row.get("listed_clauses", rows.get(doc_id, {}).get("clauses", 0)) >= 20
            document = fetch_document(fetcher, doc_id, deadline, None if dry_run else archive.path / PAGE_CACHE,
                                      large_page=large)
        except BudgetReached:
            break
        except RateLimited as exc:
            report.error = str(exc)
            break
        except SyncError:
            report.skipped.append(doc_id)
            continue
        fields = dict(document.fields)
        shorter = (doc_id in known and missing_pagination(rows[doc_id]) and "listed_clauses" not in row
                   and fields["clauses"] < rows[doc_id]["clauses"])
        if changed_body(fields, row) or shorter:
            # The index and body can be updated at different times. Keep the
            # last complete copy and retry even after the item leaves page 1.
            report.skipped.append(doc_id)
            continue
        # Current listing metadata describes the entry. Older backlog/index fields
        # may predate the current document and are only fallbacks.
        if doc_id in collected:
            fields.update(metadata_changes(fields, collected[doc_id]))
        else:
            fields.update({name: row[name] for name in LISTED_METADATA if not fields.get(name) and row.get(name)})
        # A replacement can itself use an abbreviated heading or a placeholder
        # number even when the previous copy was checked against the issuer.
        old = rows.get(doc_id)
        if old:
            if (abbreviated(fields["title"], old["title"]) and not old["title"].endswith(("...", "…"))
                    and fold(fields["title"].rstrip(".…")) in fold(old["title"])):
                fields["title"] = old["title"]
            if fields["title"] == old["title"]:
                for name in ("doc_no", "publisher"):
                    if fields.get(name) in ("", "无") and old.get(name):
                        fields[name] = old[name]
            if old.get("quality") == "扫描转录":
                fields.setdefault("quality", old["quality"])
        check_attribution(fields, document.body)
        apply_issuer_page(fields)
        fields["channel"] = fetcher.used
        fields["chars"] = len(document.body)
        fetched.append((fields, document.body))

    replaced = {fields["id"] for fields, _ in fetched if fields["id"] in known and fields["id"] not in missing}
    report.added = [row["id"] for row in seeded if row["id"] not in repaired] + [
        fields["id"] for fields, _ in fetched if fields["id"] not in replaced]
    for fields, body in fetched:
        rows[fields["id"]] = fields
        queued.pop(fields["id"])
    for doc_id in report.skipped:
        queued[doc_id] = queued.pop(doc_id)

    # The listing is newer than the snapshot for documents it still shows.
    changed: dict[str, dict] = {}
    for row in metadata_rows:
        local = rows.get(row["id"])
        if not local or row["id"] in queued:
            continue
        patch = metadata_changes(local, row)
        if patch:
            local.update(patch)
            changed[row["id"]] = local
    report.updated = sorted(replaced | changed.keys())
    report.repaired = sorted(repaired)

    report.local = len(rows)
    report.transport = fetcher.used
    report.requests = fetcher.requests
    report.error = fetcher.limited or report.error
    report.remaining = max(len(queued), listing.total - report.local, 0)
    if report.remaining or incomplete or report.error:
        report.status = "partial"
    elif listing.total < report.local:
        report.status = "local_extra"
    else:
        report.status = "fresh"
    if not dry_run:
        if seeded or fetched or changed:
            archive.publish(rows, fetched, changed, seeded_ids)
        archive.write_pending(list(queued.values()))
        save_report(archive, report, sweep=sweep if report.remaining else [], history=history,
                    updated_at=report.checked_at)
    return report


def render_report(report: Report, fmt: str, summary: bool = False) -> str:
    if fmt == "json":
        payload = report.as_json()
        if summary:
            for name in ("added", "updated", "repaired", "skipped"):
                payload[name + "_count"] = len(payload.pop(name))
        return json.dumps(payload, ensure_ascii=False)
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
        lines.append("- 正文或目录更新 %d 篇：%s" % (len(report.updated), "、".join(report.updated[:8])))
    if report.repaired:
        lines.append("- 从框架补齐分页正文 %d 篇：%s" % (len(report.repaired), "、".join(report.repaired[:8])))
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
    parser.add_argument("--max-seconds", type=float,
                        help="本轮联网预算，检查默认 15 秒，更新默认不限，0 表示不设总预算")
    parser.add_argument("--refresh-meta", type=int, default=PAGE_SIZE,
                        help="按站点列表刷新最近 N 篇的标题、日期与状态")
    parser.add_argument("--no-repair", action="store_true", help="跳过按年度补齐缺失文档")
    parser.add_argument("--history-pages", type=int, default=0,
                        help="未发现总量缺口时轮查历史目录的页数，默认不增加联网请求")
    parser.add_argument("--transport", choices=("auto", "direct", "reader"), default="auto")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--dry-run", action="store_true", help="只报告将要发生的变更")
    parser.add_argument("--summary", action="store_true", help="JSON 中仅返回变更计数，不展开文档 ID")
    parser.add_argument("--fail-on-stale", action="store_true",
                        help="检查结果为 stale 或 partial 时以退出码 2 结束")
    parser.add_argument("--user-agent", default=DEFAULT_UA)
    args = parser.parse_args(argv)

    if min(args.limit, args.refresh_meta, args.history_pages, args.max_seconds or 0, args.max_age_hours) < 0 or args.timeout <= 0:
        parser.error("篇数与时间预算须为非负数，网络超时须大于零")
    try:
        archive = select_archive(args.archive, args.project)
        fetcher = Fetcher(transport=args.transport, timeout=args.timeout, user_agent=args.user_agent,
                          pause_file=archive.path / PAUSE_NAME)
        with SyncLock(archive):
            if args.update:
                report = update(archive, fetcher, limit=args.limit, refresh_meta=args.refresh_meta,
                                repair=not args.no_repair, dry_run=args.dry_run,
                                max_seconds=args.max_seconds or 0, history_pages=args.history_pages)
            else:
                report = check(archive, fetcher, max_age_hours=args.max_age_hours, force=args.force,
                               max_seconds=CHECK_SECONDS if args.max_seconds is None else args.max_seconds)
    except (SyncError, OSError, ValueError) as error:
        report = Report("update" if args.update else "check", status="unknown",
                        error=str(error), checked_at=_now())
        print(render_report(report, args.format, args.summary))
        return 1
    print(render_report(report, args.format, args.summary))
    if args.fail_on_stale and report.status in ("stale", "partial"):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
