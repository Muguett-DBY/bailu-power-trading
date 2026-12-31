import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ecnote_sync import (  # noqa: E402
    Archive, FIELDS, Fetcher, RateLimited, Report, SyncError, SyncLock, fetch_document,
    check, document_page, parse_document, parse_listing, read_header, render_document, render_report, select_archive, update,
)
from knowledge_coverage import WARNING_LABELS, check_archive  # noqa: E402


def listing_html(rows, total=None, pages=1):
    body = "".join(
        '<div class="result">'
        '<p class="doc-title"><a href="/doc/%s">%s</a></p>'
        '<div class="meta"><span>%s</span><span>%s</span><span>%s</span>'
        '<span class="pill ok">%s</span><span>%s</span></div>'
        "</div>" % (row["id"], row["title"], row.get("province", ""), row.get("category", ""),
                    row.get("date", ""), row.get("status", ""), row.get("publisher", ""))
        for row in rows)
    return ('<html><div class="pager" data-total="%d" data-pages="%d"></div>%s</html>'
            % (len(rows) if total is None else total, pages, body))


def document_html(row):
    return (
        "<html><main><h1>%s</h1>"
        '<div class="kvline"><span>%s</span><span>%s</span><span>%s</span>'
        '<span class="pill ok">%s</span></div>'
        '<div class="doc-meta"><span>发文机关：%s</span><span>文号：无</span></div>'
        '<div class="body-text">%s</div>'
        '<div class="meta-row"><dt>发文机关</dt><dd>%s</dd></div>'
        '<div class="meta-row"><dt>文号</dt><dd>无</dd></div>'
        "</main></html>" % (row["title"], row.get("province", ""), row.get("category", ""),
                            row.get("date", ""), row.get("status", ""), row.get("publisher", ""),
                            row["body"], row.get("publisher", "")))


def unit_page(key, total, page=1, size=50):
    cards = "".join(
        f'<article class="unit-card" id="U{i:04}" data-unit="{key}#U{i:04}">'
        f'<div class="u-text">正文第 {i} 段</div></article>'
        for i in range((page - 1) * size + 1, min(page * size, total) + 1))
    return (f'<h1>文件 {key}</h1>{cards}<div class="pager" data-total="{total}" '
            f'data-page="{page}" data-pages="{(total + size - 1) // size}" data-size="{size}"></div>')


class FakeSite:
    """Serve canned pages and remember what was asked for."""

    def __init__(self, pages, failures=()):
        self.pages = pages
        self.failures = set(failures)
        self.calls = []

    def __call__(self, url, timeout, user_agent):
        path = url.split("ecnote.alioc17.cn", 1)[-1]
        self.calls.append(path)
        if path in self.failures:
            raise OSError("连接被重置")
        if path not in self.pages:
            raise OSError("404 " + path)
        return self.pages[path]


def row(doc_id, **extra):
    base = {"id": doc_id, "title": "文件 " + doc_id, "province": "山东", "category": "现货",
            "date": "2026-12-01", "status": "现行有效", "publisher": "山东电力交易中心"}
    base.update(extra)
    return base


class ArchiveCase(unittest.TestCase):
    def setUp(self):
        self.stage = tempfile.TemporaryDirectory()
        self.addCleanup(self.stage.cleanup)
        self.archive = Archive(Path(self.stage.name))
        self.archive.docs.mkdir(parents=True)
        self.rows = [row("SD-SDPX-DISC-2026-001", date="2026-11-01"),
                     row("SD-SDPX-DISC-2026-002", date="2026-10-01")]
        for item in self.rows:
            self.archive.write_document(item, "第一条 正文\n\n第二条 正文")
        self.archive.write(self.rows)

    def seed_with(self, rows):
        self.archive.write_document(rows, "第一条 正文")
        self.rows.append(rows)
        self.archive.write(self.rows)

    def site(self, extra=(), failures=(), total=None, pages=1):
        newest = [row(doc_id) for doc_id in extra]
        page1 = listing_html(newest + self.rows[::-1], total=total, pages=pages)
        site = FakeSite({"/list?size=50&page=1": page1}, failures=failures)
        for item in newest + self.rows:
            site.pages["/doc/" + item["id"]] = document_html({**item, "body": "第一条 正文\n\n第二条 正文"})
        return site

    def fetcher(self, site):
        return Fetcher(transport="direct", interval=0, opener=site, retries=1, backoff=0)

    def archive_errors(self):
        errors = []
        warnings = {key: [] for key in WARNING_LABELS}
        check_archive(self.archive.path, errors, warnings)
        return errors


class ParsingTests(unittest.TestCase):
    def test_summary_counts_changes_without_expanding_ids(self):
        report = Report("update", added=["new"], repaired=["first", "second"])
        summary = json.loads(render_report(report, "json", summary=True))
        self.assertEqual((summary["added_count"], summary["repaired_count"]), (1, 2))
        self.assertNotIn("repaired", summary)
        self.assertEqual(json.loads(render_report(report, "json"))["repaired"], ["first", "second"])

    def test_replaced_policy_keeps_site_labels_and_text_quality(self):
        html = ('<h1>湖北文件</h1><div class="kvline"><span>湖北</span><span>结算与考核</span>'
                '<span>2024-09-12</span><span>被替代</span><span>⚠ 低质文本</span></div>'
                '<div class="body-text">见原文。</div>')
        document = parse_document(html, "HB-MARKET-2024-001")
        fields = document.fields
        self.assertEqual((fields["province"], fields["category"], fields["status"]), ("湖北", "结算与考核", "被替代"))
        header, _ = read_header(render_document(fields, document.body))
        self.assertEqual(header["quality"], "低质文本")
        warning = html.replace("⚠ 低质文本", "").replace("见原文。", "OCR 文本，可能有误")
        self.assertEqual(parse_document(warning, "HB-MARKET-2024-001").fields["quality"], "扫描转录")

    def test_unpaginated_cards_still_check_document_and_unit_identity(self):
        html = ('<h1>交易规则</h1><div class="kvline"><span>低质文本</span></div>'
                '<article class="unit-card" id="U0001" data-unit="HB-RULE#U0001">'
                '<div class="u-text">第一条。</div></article>')
        doc, pages, total = document_page(html, "HB-RULE", 1)
        self.assertEqual((doc.fields["province"], pages, total), ("湖北", 1, 1))
        self.assertIn("### [#U0001]", doc.body)
        self.assertIsNone(document_page(html, "HE-RULE", 1))
        self.assertIsNone(document_page(html.replace("U0001", "U0002"), "HB-RULE", 1))

    def test_listing_and_document_parse_site_markup(self):
        html = listing_html([row("SD-SDPX-DISC-2026-001")], total=2180, pages=44)
        listing = parse_listing(html)
        self.assertEqual((listing.total, listing.pages), (2180, 44))
        self.assertEqual(listing.rows[0]["id"], "SD-SDPX-DISC-2026-001")
        self.assertEqual(listing.rows[0]["province"], "山东")
        self.assertEqual(listing.rows[0]["date"], "2026-12-01")
        self.assertEqual(listing.rows[0]["status"], "现行有效")
        self.assertEqual(listing.rows[0]["publisher"], "山东电力交易中心")
        indexed = row("SD-SDPX-DISC-2026-001", publisher="条文 9 条")
        self.assertEqual(parse_listing(listing_html([indexed])).rows[0]["publisher"], "")
        numbered = row("SD-NOTICE", title="签约安排", publisher="鲁监能市场规〔2026〕27号")
        self.assertEqual(parse_listing(listing_html([numbered])).rows[0]["publisher"], "")
        html = document_html({**numbered, "body": "按照《市场规则》（鲁监能市场规〔2026〕27号）开展签约。"})
        html = html.replace("<dd>无</dd>", "<dd>鲁监能市场规〔2026〕27号</dd>")
        document = parse_document(html, numbered["id"])
        self.assertEqual((document.fields["publisher"], document.fields["doc_no"]), ("", ""))

        document = parse_document(document_html({**row("SD-SDPX-DISC-2026-003"), "body": "第一条 正文"}), "SD-SDPX-DISC-2026-003")
        self.assertEqual(document.fields["title"], "文件 SD-SDPX-DISC-2026-003")
        self.assertEqual(document.fields["publisher"], "山东电力交易中心")
        self.assertEqual(document.body, "第一条 正文")
        field = '依据 HYPERLINK &quot;http://10.1.2.3/local?q=1&quot; 电力法，见 https://www.nea.gov.cn/'
        document = parse_document(document_html({**row("HB-RULE"), "body": field}), "HB-RULE")
        self.assertEqual(document.body, "依据 电力法，见 https://www.nea.gov.cn/")

    def test_document_uses_the_clause_cards_of_the_current_layout(self):
        html = (
            '<html><main><h1>公告</h1>'
            '<div class="kvline"><span>国家</span><span>省级政策</span><span>2026-12-03</span>'
            '<span class="pill ok">现行有效</span></div>'
            '<article class="unit-card" id="U0001"><div class="u-text">第一段条文</div></article>'
            '<article class="unit-card" id="U0002"><div class="u-text">第二段条文</div></article>'
            '<div class="meta-row"><dt>发文机关</dt><dd>国家能源局华北监管局</dd></div>'
            "</main></html>")
        document = parse_document(html, "CN-HBJ-ZCFG-2026-016")
        self.assertEqual(document.body, "第一段条文\n\n第二段条文")
        self.assertEqual(document.fields["clauses"], 2)
        self.assertEqual(document.fields["publisher"], "国家能源局华北监管局")

    def test_document_without_body_is_refused(self):
        html = "<html><main><h1>标题</h1></main></html>"
        self.assertIsNone(parse_document(html, "SD-SDPX-DISC-2026-004"))

    def test_rendered_document_round_trips_and_matches_the_index_fields(self):
        fields = {**row("SD-SDPX-DISC-2026-005"), "clauses": 2, "channel": "direct", "chars": 12,
                  "title": "关于「引号」与冒号: 的文件", "doc_no": "鲁发改〔2026〕1号", "date": "", "status": ""}
        text = render_document(fields, "第一条 正文")
        header, body = read_header(text)
        self.assertEqual(header["title"], fields["title"])
        self.assertEqual(header["doc_no"], fields["doc_no"])
        self.assertEqual((header["date"], header["status"]), ("", ""))
        self.assertTrue(all(line == line.rstrip() for line in text.splitlines()))
        self.assertEqual(header["clauses"], "2")
        self.assertEqual(header["url"], "https://ecnote.alioc17.cn/doc/SD-SDPX-DISC-2026-005")
        self.assertIn("第一条 正文", body)
        self.assertEqual(set(header), set(FIELDS[:-1]) | {"url"})


class CheckTests(ArchiveCase):
    def test_check_shares_its_budget_with_the_reader_on_a_network_outage(self):
        calls = []

        def transport(url, timeout, user_agent):
            calls.append((url, timeout))
            if len(calls) == 1:
                clock.return_value += 3.25
                raise TimeoutError()
            return listing_html(self.rows)

        fetcher = Fetcher(interval=0, opener=transport)
        with patch("ecnote_sync.time.monotonic", return_value=100.0) as clock:
            result = check(self.archive, fetcher, max_seconds=8)
        self.assertEqual((result.status, result.transport, result.requests), ("fresh", "reader", 2))
        self.assertEqual([timeout for _, timeout in calls], [4, 4.75])

    def test_check_reports_new_documents_and_caches_the_conclusion(self):
        site = self.site(extra=["SD-SDPX-DISC-2026-009"])
        report = check(self.archive, self.fetcher(site), max_age_hours=0)
        self.assertEqual(report.status, "stale")
        self.assertIn("SD-SDPX-DISC-2026-009", report.added)
        self.assertEqual(site.calls, ["/list?size=50&page=1"])

        cached = check(self.archive, self.fetcher(site), max_age_hours=24)
        self.assertTrue(cached.cached)
        self.assertEqual(cached.status, "stale")
        self.assertEqual(len(site.calls), 1, "cached check must not touch the network")

    def test_check_is_fresh_when_the_site_matches_the_snapshot(self):
        site = self.site()
        report = check(self.archive, self.fetcher(site), max_age_hours=0)
        self.assertEqual(report.status, "fresh")
        self.assertEqual(report.remote, 2)

    def test_check_marks_a_snapshot_that_holds_more_than_the_site(self):
        site = self.site(total=1)
        report = check(self.archive, self.fetcher(site), max_age_hours=0)
        self.assertEqual(report.status, "local_extra")

    def test_check_raises_when_the_site_cannot_be_read(self):
        site = FakeSite({}, failures={"/list?size=50&page=1"})
        with self.assertRaises(SyncError):
            check(self.archive, self.fetcher(site), max_age_hours=0)

    def test_echo_of_an_http_error_cannot_mark_a_snapshot_fresh(self):
        site = FakeSite({"/list?size=50&page=1": "<html><h1>暂时维护</h1></html>"})
        with self.assertRaisesRegex(SyncError, "页面缺少所需内容"):
            check(self.archive, self.fetcher(site), force=True)
        self.assertEqual(self.archive.state(), {})

    def test_check_notices_metadata_and_a_missing_body_even_with_equal_counts(self):
        changed = {**self.rows[0], "status": "已废止"}
        site = FakeSite({"/list?size=50&page=1": listing_html([changed, self.rows[1]])})
        self.assertEqual(check(self.archive, self.fetcher(site)).updated, [changed["id"]])
        (self.archive.docs / f"{changed['id']}.md").unlink()
        report = check(self.archive, self.fetcher(site))
        self.assertEqual((report.status, report.remaining, report.cached), ("partial", 1, False))


class UpdateTests(ArchiveCase):
    def test_cached_check_does_not_hide_an_empty_file(self):
        site = self.site()
        self.assertEqual(check(self.archive, self.fetcher(site)).status, "fresh")
        path = self.archive.docs / (self.rows[0]["id"] + ".md")
        path.write_bytes(b"")
        report = check(self.archive, self.fetcher(site))
        self.assertEqual((report.status, report.remaining, report.cached), ("partial", 1, False))
        self.assertEqual(update(self.archive, self.fetcher(site)).status, "fresh")
        self.assertIn("第二条 正文", path.read_text(encoding="utf-8"))

    def test_interrupted_review_cools_down_before_scheduled_refresh(self):
        from ecnote_review import review

        ids = ["SD-AAA", "SD-BBB", "SD-CCC", "SD-DDD"]
        self.archive.write([row(key) for key in ids])
        pause = self.archive.path / "pause.json"
        site = FakeSite({})
        client = Fetcher(transport="direct", interval=0, retries=1, opener=site, pause_file=pause)
        result = review(self.archive, self.archive.path / "review", ids, client, 10)
        self.assertEqual(result["remaining"], ids)
        self.assertEqual(len(result["failures"]), 3)
        with self.assertRaises(RateLimited):
            Fetcher(pause_file=pause, opener=site).get("/list")
        self.assertEqual(len(site.calls), 3)

    def test_review_uses_only_public_index_ids_and_leaves_the_source_unchanged(self):
        from ecnote_review import review

        original = self.archive.revision()
        first, second = [entry["id"] for entry in self.rows]
        output = self.archive.path / "review"
        site = FakeSite({"/doc/" + first: document_html(row(first, body="新正文"))})
        client = Fetcher(transport="direct", interval=0, retries=1, opener=site)
        with self.assertRaises(ValueError):
            review(self.archive, output, ["unknown"], client, 10)
        with patch("builtins.print"):
            result = review(self.archive, output, [first, first, second], client, 10)
        self.assertEqual((result["completed"], result["remaining"]), (1, [second]))
        self.assertEqual(site.calls, ["/doc/" + first, "/doc/" + second])
        self.assertEqual(self.archive.revision(), original)
        self.assertIn("新正文", (output / "docs" / (first + ".md")).read_text(encoding="utf-8"))
        self.assertNotIn("新正文", (self.archive.docs / (first + ".md")).read_text(encoding="utf-8"))

    def test_portal_metadata_survives_a_status_change_outside_the_search_index(self):
        link = "https://pmos.ah.sgcc.com.cn:20080/file/download?fileId=A-12"
        html = ('<h1>分时电价通知</h1><div class="meta-row"><dt>来源 URL</dt>'
                f'<dd><a href="{link}">原件</a></dd></div><div class="body-text">扫描件</div>')
        doc = parse_document(html, "AH-SCAN")
        self.assertEqual(doc.fields["source_hint"], link)
        self.assertNotIn(link, doc.body)
        self.assertNotIn("source_hint", parse_document(html.replace(link, link + "&token=private"), "AH-SCAN").fields)
        self.archive.write_document(doc.fields, doc.body)
        self.archive.write([doc.fields])
        updated = self.archive.load()[0]
        self.assertNotIn("source_hint", updated)
        self.archive.rewrite_header({**updated, "status": "已废止"}, self.archive.docs)
        header, _ = read_header((self.archive.docs / "AH-SCAN.md").read_text(encoding="utf-8"))
        self.assertEqual(header["source_hint"], link)
        self.assertEqual(header["status"], "已废止")

    def test_changed_clause_count_refreshes_existing_body_without_publishing_a_partial(self):
        key = self.rows[0]["id"]
        listing = listing_html(self.rows).replace("</span></div>", "</span><span>条文：2 条</span></div>", 1)
        url = "/doc/" + key
        site = FakeSite({"/list?size=50&page=1": listing})
        current = self.archive.docs / f"{key}.md"
        before = current.read_bytes()
        self.assertEqual(check(self.archive, self.fetcher(site), force=True).updated, [key])
        first = f'<h1>修订</h1><article class="unit-card" id="U0001" data-unit="{key}#U0001"><div class="u-text">修订一</div></article>'
        site.pages[url] = first
        failed = update(self.archive, self.fetcher(site))
        self.assertEqual((failed.status, failed.remaining), ("partial", 1))
        self.assertEqual(current.read_bytes(), before)
        site.pages[url] = first + f'<article class="unit-card" id="U0002" data-unit="{key}#U0002"><div class="u-text">修订二</div></article>'
        # It left the front page before the retry.
        site.pages["/list?size=50&page=1"] = listing_html(self.rows[1:], total=2)
        resumed = update(self.archive, self.fetcher(site))
        self.assertEqual((resumed.status, resumed.added, resumed.updated), ("fresh", [], [key]))
        self.assertIn("修订二", current.read_text(encoding="utf-8"))
        self.assertEqual(self.archive_errors(), [])
        site.calls.clear()
        site.pages["/list?size=50&page=1"] = listing
        self.assertEqual(update(self.archive, self.fetcher(site)).status, "fresh")
        self.assertNotIn(url, site.calls)

    def test_network_limit_does_not_trigger_more_requests_or_reader_fallback(self):
        site = self.site(extra=["SD-NEW"], pages=2, total=4)

        def request(url, timeout, user_agent):
            if site.calls:
                site.calls.append(url)
                raise urllib.error.HTTPError(url, 429, "limited", {}, None)
            return site(url, timeout, user_agent)

        result = update(self.archive, Fetcher(interval=0, opener=request))
        self.assertEqual(len(site.calls), 2)
        self.assertEqual(result.status, "partial")
        self.assertIn("429", result.error)
        self.assertEqual([row["id"] for row in self.archive.pending()], ["SD-NEW"])

    def test_missing_pagination_cannot_replace_a_long_document_with_the_first_page(self):
        key = "SD-NEW"
        cards = "".join(f'<article class="unit-card" id="U{i:04}" data-unit="{key}#U{i:04}">'
                        f'<div class="u-text">第{i}条</div></article>' for i in range(1, 21))
        self.assertIsNone(document_page("<h1>通知</h1>" + cards, key, 1))
        whole, pages, size = document_page("<h1>通知</h1><span>条文：20 条</span>" + cards, key, 1)
        self.assertEqual((pages, size, whole.fields["pages"]), (1, 20, 1))
        self.assertNotIn("分页尚未核齐", render_document(whole.fields, whole.body))
        legacy = dict(whole.fields, channel="reader", pages=None)
        self.assertIn("分页尚未核齐", render_document(legacy, whole.body))
        site = self.site(extra=["SD-NEW"])
        site.pages["/doc/SD-NEW"] = ('<h1>公告</h1><span>条文：30 条 / 3 章</span>'
                                      '<article class="unit-card"><div class="u-text">第一条</div></article>')
        self.assertEqual(update(self.archive, self.fetcher(site)).skipped, ["SD-NEW"])
        self.assertFalse((self.archive.docs / "SD-NEW.md").exists())

    def test_complete_document_resumes_after_repeated_page_and_checks_unit_sequence(self):
        new = "SD-SDPX-DISC-2026-112"
        url = f"/doc/{new}"
        site = self.site(extra=[new])

        def page(n):
            return (f'<h1>文件 {new}</h1>'
                    f'<article class="unit-card" id="U{n:04}" data-unit="{new}#U{n:04}">'
                    f'<div class="u-text">正文第 {n} 段</div></article>'
                    f'<div class="pager" data-total="3" data-page="{n}" data-pages="3" data-size="1"></div>')

        site.pages.update({url: page(1), url + "?page=2": page(2), url + "?page=3": page(1)})
        original = (self.archive.path / "index.csv").read_bytes()
        self.assertEqual(update(self.archive, self.fetcher(site)).skipped, [new])
        self.assertFalse((self.archive.docs / (new + ".md")).exists())
        self.assertEqual((self.archive.path / "index.csv").read_bytes(), original)
        marker = self.archive.path / ".sync-pages" / f"{new}.json"
        marker.write_text(marker.read_text(encoding="utf-8").replace("正文第 2 段", "损坏"), encoding="utf-8")
        site.calls.clear()
        self.assertEqual(update(self.archive, self.fetcher(site)).skipped, [new])
        self.assertIn(url + "?page=2", site.calls)
        site.pages[url + "?page=3"] = page(3)
        site.calls.clear()
        self.assertEqual(update(self.archive, self.fetcher(site)).added, [new])
        self.assertNotIn(url + "?page=2", site.calls)
        target = self.archive.docs / (new + ".md")
        text = target.read_text(encoding="utf-8")
        self.assertIn("正文第 2 段", text)
        self.assertIn("正文第 3 段", text)
        self.assertEqual(self.archive_errors(), [])
        target.write_text(text.replace("[#U0003]", "[#U0002]"), encoding="utf-8")
        self.assertTrue(any("条文序号" in line for line in self.archive_errors()))

    def test_larger_view_resumes_with_verified_page_boundaries_and_links(self):
        key = self.rows[0]["id"]
        first = f"/doc/{key}?size=50"
        second, last = (f"/doc/{key}?page={p}&size=50" for p in (2, 3))
        site = FakeSite({first: unit_page(key, 105), second: unit_page(key, 105, 2),
                         last: unit_page(key, 105, 2)})
        with self.assertRaises(SyncError):
            fetch_document(self.fetcher(site), key, cache=self.archive.path, large_page=True)
        site.calls.clear()
        site.pages[last] = unit_page(key, 105, 3)
        result = fetch_document(self.fetcher(site), key, cache=self.archive.path)
        self.assertEqual(site.calls, [first, last])
        self.assertEqual((result.fields["pages"], result.fields["clauses"]), (3, 105))
        self.assertEqual(result.body.count("### [#U"), 105)
        self.assertIn(f"{second})\n\n### [#U0051]", result.body)
        self.assertIsNone(document_page(unit_page(key, 50).split('<div class="pager"')[0], key, 1))

    def test_server_actual_size_overrides_requested_size(self):
        key = self.rows[0]["id"]
        site = FakeSite({f"/doc/{key}?size=50": unit_page(key, 35, size=20),
                         f"/doc/{key}?page=2": unit_page(key, 35, 2, size=20)})
        doc = fetch_document(self.fetcher(site), key, large_page=True)
        self.assertNotIn("size=50", doc.body)
        self.assertIn("?page=2)\n\n### [#U0021]", doc.body)

    def test_history_repairs_first_page_even_without_listing_badge(self):
        item = self.rows[0]
        item.update(clauses=20, channel="reader")
        self.archive.write_document(item, "前 20 段")
        self.archive.write(self.rows)
        key = item["id"]
        site = FakeSite({"/list?size=50&page=1": listing_html(self.rows[1:], total=2),
                         "/list?from=2024-01-01&to=2024-12-31&size=50&page=1": listing_html([item]),
                         f"/doc/{key}?size=50": unit_page(key, 19)})
        self.archive.write_state({"history": [["2024-01-01", "2024-12-31", 1]]})
        self.assertEqual(update(self.archive, self.fetcher(site), history_pages=1).skipped, [key])
        self.assertEqual(self.archive.inventory()[0][key]["clauses"], 20)
        site.pages[f"/doc/{key}?size=50"] = unit_page(key, 40)
        self.assertEqual(update(self.archive, self.fetcher(site)).updated, [key])
        self.assertEqual(self.archive.inventory()[0][key]["clauses"], 40)
        self.assertEqual(self.archive.pending(), [])
        self.assertEqual(self.archive_errors(), [])

    def test_new_complete_bundle_replaces_a_deployed_first_page_only_copy(self):
        bundle = Archive(self.archive.path / "bundle")
        key = self.rows[0]["id"]
        text = f"## [第 1 页](https://ecnote.alioc17.cn/doc/{key}?page=1)\n\n### [#U0001]\n\n完整正文"
        upgraded = {**self.rows[0], "pages": 1, "clauses": 1, "chars": len(text)}
        bundle.write_document(upgraded, text)
        bundle.write([upgraded])
        self.archive.seed = bundle.path
        self.assertEqual(update(self.archive, self.fetcher(self.site())).repaired, [key])
        self.assertEqual(self.archive_errors(), [])
        self.assertIn("完整正文", (self.archive.docs / f"{key}.md").read_text(encoding="utf-8"))
        self.assertEqual(update(self.archive, self.fetcher(self.site())).repaired, [])

    def test_metadata_delta_cannot_hide_repaired_pages_after_upgrade(self):
        local = Archive(self.archive.path / "delta", self.archive.path)
        key = self.rows[0]["id"]
        short = {**self.rows[0], "title": "文件…", "status": "已废止"}
        site = FakeSite({"/list?size=50&page=1": listing_html([short, self.rows[1]])})
        update(local, self.fetcher(site))
        self.assertEqual(local.local_rows()[0]["title"], self.rows[0]["title"])
        original = local.docs / (key + ".md")
        first = original.read_bytes()
        text = f"## [第 1 页](https://ecnote.alioc17.cn/doc/{key}?page=1)\n\n### [#U0001]\n\n完整正文"
        full = {**self.rows[0], "title": "文件的完整标题", "pages": 1, "clauses": 1, "chars": len(text)}
        self.archive.write_document(full, text)
        self.archive.write([full, self.rows[1]])
        self.assertEqual(check(local, self.fetcher(site)).status, "partial")
        self.assertEqual(update(local, self.fetcher(site), dry_run=True).repaired, [key])
        self.assertEqual(first, original.read_bytes())
        self.assertEqual(update(local, self.fetcher(site)).repaired, [key])
        header, body = read_header(original.read_text(encoding="utf-8"))
        self.assertEqual((header["title"], header["status"]), (full["title"], short["status"]))
        self.assertIn("完整正文", body)
        self.assertEqual(update(local, self.fetcher(site)).repaired, [])
        self.assertEqual(len(local.local_rows()), 1)

    def test_update_adds_documents_and_keeps_the_archive_consistent(self):
        site = self.site(extra=["SD-SDPX-DISC-2026-010", "SD-SDPX-DISC-2026-011"])
        report = update(self.archive, self.fetcher(site), dry_run=False)
        self.assertEqual(sorted(report.added), ["SD-SDPX-DISC-2026-010", "SD-SDPX-DISC-2026-011"])
        self.assertEqual(report.local, 4)
        self.assertEqual(report.status, "fresh")
        rows = {item["id"]: item for item in self.archive.load()}
        self.assertIn("SD-SDPX-DISC-2026-010", rows)
        self.assertEqual(rows["SD-SDPX-DISC-2026-010"]["channel"], "direct")
        header, _ = read_header((self.archive.docs / "SD-SDPX-DISC-2026-010.md").read_text(encoding="utf-8"))
        self.assertEqual(header["id"], "SD-SDPX-DISC-2026-010")
        self.assertEqual(header["title"], rows["SD-SDPX-DISC-2026-010"]["title"])
        self.assertEqual(self.archive_errors(), [])
        self.assertFalse((self.archive.path / ".sync.lock").exists())

    def test_update_leaves_everything_untouched_on_a_dry_run(self):
        before = (self.archive.path / "index.json").read_text(encoding="utf-8")
        site = self.site(extra=["SD-SDPX-DISC-2026-012"])
        report = update(self.archive, self.fetcher(site), dry_run=True)
        self.assertEqual(report.added, ["SD-SDPX-DISC-2026-012"])
        self.assertEqual((self.archive.path / "index.json").read_text(encoding="utf-8"), before)
        self.assertFalse((self.archive.docs / "SD-SDPX-DISC-2026-012.md").exists())

    def test_update_respects_the_limit(self):
        site = self.site(extra=["SD-SDPX-DISC-2026-013", "SD-SDPX-DISC-2026-014"])
        report = update(self.archive, self.fetcher(site), limit=1)
        self.assertEqual(len(report.added), 1)
        self.assertEqual(report.status, "partial")
        self.assertEqual(len(self.archive.load()), 3)

    def test_update_skips_a_document_whose_body_cannot_be_read(self):
        site = self.site(extra=["SD-SDPX-DISC-2026-015"], failures={"/doc/SD-SDPX-DISC-2026-015"})
        report = update(self.archive, self.fetcher(site))
        self.assertEqual(report.added, [])
        self.assertEqual(report.skipped, ["SD-SDPX-DISC-2026-015"])
        self.assertEqual(len(self.archive.load()), 2)

        readable = "SD-SDPX-DISC-2026-016"
        site = self.site(extra=["SD-SDPX-DISC-2026-015", readable], failures=site.failures)
        update(self.archive, self.fetcher(site), limit=1)
        report = update(self.archive, self.fetcher(site), limit=1)
        self.assertEqual(report.added, [readable], "a blocked item must not starve its backlog")

    def test_new_body_with_clipped_heading_keeps_verified_metadata(self):
        record = self.rows[0]
        record.update(title="省能源局 关于调整发电容量的通知", doc_no="能源〔2026〕1号", quality="扫描转录")
        self.archive.write_document(record, "第一条 旧版")
        self.archive.write(self.rows)
        short = {**record, "title": "关于调整发电容量...", "publisher": ""}
        listing = listing_html([short, self.rows[1]]).replace("</span></div>", "</span><span>条文：1 条</span></div>", 1)
        key = record["id"]
        card = f'<h1>{short["title"]}</h1><article class="unit-card" id="U0001" data-unit="{key}#U0001"><div class="u-text">已补齐</div></article>'
        site = FakeSite({"/list?size=50&page=1": listing, "/doc/" + key: card})
        self.assertEqual(update(self.archive, self.fetcher(site)).updated, [key])
        header, body = read_header((self.archive.docs / f"{key}.md").read_text(encoding="utf-8"))
        self.assertIn("已补齐", body)
        for name in ("title", "doc_no", "quality", "publisher"):
            self.assertEqual(header[name], record[name])
        short["title"] = "关于调整发电容量的通知"
        site.pages["/list?size=50&page=1"] = listing_html([short, self.rows[1]])
        self.assertEqual(update(self.archive, self.fetcher(site)).updated, [])
        short["title"] = "关于调整发电容量的补充通知"
        site.pages["/list?size=50&page=1"] = listing_html([short, self.rows[1]])
        self.assertEqual(update(self.archive, self.fetcher(site)).updated, [key])
        self.assertEqual(self.archive_errors(), [])

    def test_issuer_page_updates_an_exact_edition_only(self):
        item = row("GX-MARKET", title="关于调整分时价格...", date="2026-07-30", body="试行", publisher="转载单位")
        origin = {"原题": "省发展改革委关于调整分时价格的通知", "发文字号": "省发改〔2026〕8号",
                  "发布页标注机关": "省发展改革委", "发布日期": item["date"]}
        with patch("ecnote_sync.issuer_pages", return_value={item["id"]: origin}):
            listing = parse_listing(listing_html([item])).rows[0]
            self.assertEqual(listing["publisher"], origin["发布页标注机关"])
            doc = parse_document(document_html(item), item["id"])
            self.assertEqual((doc.fields["title"], doc.fields["doc_no"]), (origin["原题"], origin["发文字号"]))
            item["title"] = "（省发改〔2026〕8号）"
            origin["原题"] += item["title"]
            self.assertEqual(parse_listing(listing_html([item])).rows[0]["title"], origin["原题"])
            item["title"] = "（省发改〔2026〕88号）"
            self.assertEqual(parse_listing(listing_html([item])).rows[0]["title"], item["title"])
            item["title"] = "关于公布分时价格的公告"
            self.assertEqual(parse_listing(listing_html([item])).rows[0]["title"], item["title"])
            item.update(date="2027-01-01", title=origin["原题"])
            self.assertEqual(parse_document(document_html(item), item["id"]).fields["publisher"], "转载单位")

    def test_capital_market_alias_survives_a_detail_refresh(self):
        item = row("WX-SB-NOTICE", province="首都", title="北京地区交易日历", body="交易时序")
        self.assertEqual(parse_listing(listing_html([item])).rows[0]["province"], "北京")
        self.assertEqual(parse_document(document_html(item), item["id"]).fields["province"], "北京")

    def test_title_reference_is_not_the_local_implementing_notice_number(self):
        item = row("SD-NOTICE", title="关于贯彻发改价格〔2025〕1192号文件的通知", body="当地实施办法")
        page = document_html(item).replace("<dd>无</dd>", "<dd>关于贯彻发改价格〔2025〕1192号</dd>")
        self.assertFalse(parse_document(page, item["id"]).fields["doc_no"])
        page = page.replace("<dd>关于贯彻发改价格〔2025〕1192号</dd>", "<dd>鲁发改价格〔2026〕554号</dd>")
        self.assertEqual(parse_document(page, item["id"]).fields["doc_no"], "鲁发改价格〔2026〕554号")

    def test_update_refreshes_metadata_of_a_recent_document(self):
        changed = row("SD-SDPX-DISC-2026-001", status="已废止", title="文件 SD-SDPX-DISC-2026-001（废止）")
        site = FakeSite({"/list?size=50&page=1":
                         listing_html([changed, self.rows[1]], total=2)})
        report = update(self.archive, self.fetcher(site), refresh_meta=2)
        self.assertEqual(report.updated, ["SD-SDPX-DISC-2026-001"])
        rows = {item["id"]: item for item in self.archive.load()}
        self.assertEqual(rows["SD-SDPX-DISC-2026-001"]["status"], "已废止")
        header, body = read_header((self.archive.docs / "SD-SDPX-DISC-2026-001.md").read_text(encoding="utf-8"))
        self.assertEqual(header["status"], "已废止")
        self.assertEqual(body.strip(), f"# {changed['title']}\n\n> 山东 · 现货 · 2026-12-01 · 已废止 · 山东电力交易中心\n\n第一条 正文\n\n第二条 正文")
        self.assertIn("第一条 正文", body, "正文必须保留")
        self.assertEqual(self.archive_errors(), [])

    def test_update_stops_at_the_time_budget_and_reports_the_rest(self):
        site = self.site(extra=["SD-SDPX-DISC-2026-020", "SD-SDPX-DISC-2026-021"])

        def slow_listing(*args):
            clock.return_value += 2
            return site(*args)

        with patch("ecnote_sync.time.monotonic", return_value=100.0) as clock:
            report = update(self.archive, self.fetcher(slow_listing), max_seconds=1)
        self.assertEqual(report.added, [], "预算覆盖整轮，列表页就应停下")
        self.assertEqual(report.remaining, 2)
        self.assertEqual(report.status, "partial")
        self.assertEqual(len(self.archive.load()), 2)
        pending = json.loads((self.archive.path / ".sync-pending.json").read_text(encoding="utf-8"))
        self.assertEqual(len(pending), 2, "没抓到的条目留在待抓清单里")

    def test_a_partial_update_records_the_state_honestly(self):
        site = self.site(extra=["SD-SDPX-DISC-2026-030", "SD-SDPX-DISC-2026-031"], total=9)
        update(self.archive, self.fetcher(site), limit=1)
        state = json.loads((self.archive.path / ".sync-state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "partial")
        self.assertEqual(state["remote_total"], 9)
        self.assertEqual(state["local_total"], 3)
        again = check(self.archive, self.fetcher(site), max_age_hours=24)
        self.assertTrue(again.cached)
        self.assertEqual(again.status, "partial")

    def test_a_limited_run_keeps_a_backlog_the_next_run_resumes(self):
        site = self.site(extra=["SD-SDPX-DISC-2026-040", "SD-SDPX-DISC-2026-041"], total=4)
        first = update(self.archive, self.fetcher(site), limit=1)
        self.assertEqual(len(first.added), 1)
        pending = json.loads((self.archive.path / ".sync-pending.json").read_text(encoding="utf-8"))
        self.assertEqual([row["id"] for row in pending], ["SD-SDPX-DISC-2026-041"])
        site.calls.clear()
        second = update(self.archive, self.fetcher(site), limit=1)
        self.assertEqual(second.added, ["SD-SDPX-DISC-2026-041"])
        self.assertFalse(any(call.startswith("/list?from=") for call in site.calls))
        self.assertFalse((self.archive.path / ".sync-pending.json").exists())
        self.assertEqual(len(self.archive.load()), 4)
        self.assertEqual(self.archive_errors(), [])

    def test_rotating_history_finds_backdated_additions_despite_an_unchanged_total(self):
        site = self.site()
        older = row("SD-OLD", date="2024-04-10")
        same = {**self.rows[0], "status": "已废止"}
        key = "/list?from=2024-01-01&to=2024-12-31&size=50&page="
        site.pages["/list?size=50&page=1"] = listing_html(self.rows[1:], total=2)
        site.pages[key+"1"] = listing_html([older], pages=2, total=2)
        site.pages[key+"2"] = listing_html([same], pages=2, total=2)
        site.pages["/doc/SD-OLD"] = document_html({**older, "body": "早年通知"})
        self.archive.write_state({"history": [["2024-01-01", "2024-12-31", 1]]})
        first = update(self.archive, self.fetcher(site), history_pages=1)
        self.assertEqual(first.added, ["SD-OLD"])
        self.assertEqual(len(self.archive.load()), 3)
        self.assertNotIn(key+"2", site.calls)
        check(self.archive, self.fetcher(site), force=True)
        second = update(self.archive, self.fetcher(site), history_pages=1)
        self.assertEqual(second.updated, [same["id"]])
        self.assertEqual(site.calls.count(key+"1"), 1)
        self.assertEqual(site.calls.count(key+"2"), 1)
        self.assertEqual(self.archive_errors(), [])

    def test_a_year_over_the_page_cap_is_split_into_windows(self):
        from ecnote_sync import _sweep_years
        first = listing_html([row("SD-SDPX-DISC-2026-050")], total=1200, pages=24)
        left = listing_html([row("SD-SDPX-DISC-2026-051")], total=600, pages=12)
        right = listing_html([row("SD-SDPX-DISC-2026-052")], total=600, pages=12)
        site = FakeSite({
            "/list?from=2026-01-01&to=2026-12-31&size=50&page=1": first,
            "/list?from=2026-01-01&to=2026-07-02&size=50&page=1": left,
            "/list?from=2026-07-03&to=2026-12-31&size=50&page=1": right,
        })
        found, _ = _sweep_years(self.fetcher(site), set(), set(), 0.0)
        self.assertEqual(sorted(item["id"] for item in found),
                         ["SD-SDPX-DISC-2026-051", "SD-SDPX-DISC-2026-052"])
        self.assertIn("/list?from=2026-01-01&to=2026-07-02&size=50&page=1", site.calls)
        self.assertIn("/list?from=2026-07-03&to=2026-12-31&size=50&page=1", site.calls)
        self.assertNotIn("/list?from=2026-01-01&to=2026-12-31&size=50&page=2", site.calls)

    def test_a_paginated_run_resumes_the_exact_window(self):
        from ecnote_sync import BudgetReached, _sweep_years
        first, last = "2026-01-01", "2026-12-31"
        first_url = f"/list?from={first}&to={last}&size=50&page=1"
        second_url = first_url[:-1] + "2"
        first_html = listing_html([row("SD-SDPX-DISC-2026-075")], total=2, pages=2)
        last_html = listing_html([row("SD-SDPX-DISC-2026-076")], total=2, pages=2)
        fetcher = self.fetcher(FakeSite({first_url: first_html, second_url: last_html}))
        with patch.object(fetcher, "get", side_effect=[first_html, BudgetReached("timeout")]) as get:
            def parsed(path, *, deadline, valid):
                if path == second_url:
                    raise BudgetReached("timeout")
                valid(first_html)
                return first_html

            get.side_effect = parsed
            seen = set()
            _, resume = _sweep_years(fetcher, seen, set(), resume=[(first, last, 1)])
        self.assertEqual(resume, [(first, last, 2)])
        found, remainder = _sweep_years(fetcher, seen, set(), resume=resume)
        self.assertEqual([item["id"] for item in found], ["SD-SDPX-DISC-2026-076"])
        self.assertEqual(remainder, [])

    def test_a_split_publication_can_resume_without_refetching_a_document(self):
        new = "SD-SDPX-DISC-2026-081"
        site = self.site(extra=[new])
        replace = Path.replace

        def fail_index(path, target):
            if target == self.archive.path / "index.csv":
                raise OSError("interrupted during publication")
            return replace(path, target)

        with patch.object(Path, "replace", fail_index), self.assertRaisesRegex(OSError, "interrupted"):
            update(self.archive, self.fetcher(site))
        self.assertEqual(check(self.archive, self.fetcher(site)).status, "partial")
        site.failures.add(f"/doc/{new}")
        self.assertEqual(update(self.archive, self.fetcher(site)).status, "fresh")
        self.assertEqual(self.archive_errors(), [])

    def test_metadata_override_copies_one_body_and_does_not_change_release(self):
        key = self.rows[0]["id"]
        before = (self.archive.docs / f"{key}.md").read_bytes()
        delta = Archive(self.archive.path / "local", self.archive.path)
        for status in ("被替代", "已废止"):
            edited = {**self.rows[0], "status": status}
            site = FakeSite({"/list?size=50&page=1": listing_html([edited, self.rows[1]])})
            self.assertEqual(update(delta, self.fetcher(site)).updated, [key])
            self.assertEqual(len(delta.load()), 2)
            self.assertEqual([r["status"] for r in delta.local_rows()], [status])
            header, body = read_header((delta.docs / f"{key}.md").read_text(encoding="utf-8"))
            self.assertEqual(header["status"], status)
            self.assertIn("第二条 正文", body)
            self.assertEqual((self.archive.docs / f"{key}.md").read_bytes(), before)

    def test_recycle_only_workspace_can_complete_and_resume_publication(self):
        site = self.site(extra=["SD-NEW", "SD-NEXT"])
        blocked = RuntimeError("SAFE_DELETE_FAIL_CLOSED")
        with patch("shutil.rmtree", side_effect=blocked), patch.object(Path, "unlink", side_effect=blocked), \
                patch("sys.stderr") as notices:
            self.assertEqual(update(self.archive, self.fetcher(site), limit=1).status, "partial")
            self.assertEqual(update(self.archive, self.fetcher(site)).status, "fresh")
            self.assertEqual(self.archive.pending(), [])
            self.assertEqual(check(self.archive, self.fetcher(site), force=True).status, "fresh")
            self.assertTrue(notices.write.called)
        self.assertEqual(self.archive_errors(), [])

    def test_deployed_sync_uses_the_release_as_a_seed_and_keeps_updates_local(self):
        project = self.archive.path / "project"
        framework = project / "framework"
        bundle = Archive(framework / "knowledge" / "ecnote")
        for item in self.rows:
            bundle.write_document(item, "正文")
        bundle.write(self.rows)
        (project / ".bailu-install.json").write_text('{"framework":"framework"}', encoding="utf-8")
        archive = select_archive(None, project, framework)
        site = self.site(extra=["SD-SDPX-DISC-2026-078"])
        before = (bundle.path / "index.json").read_bytes()
        self.assertEqual(check(archive, self.fetcher(site)).status, "stale")
        self.assertFalse((archive.path / "index.json").exists())
        self.assertEqual(update(archive, self.fetcher(site)).local, 3)
        self.assertEqual(archive.root, (project / ".bailu" / "ecnote").resolve())
        self.assertEqual((bundle.path / "index.json").read_bytes(), before)
        self.assertFalse((bundle.path / ".sync-state.json").exists())

        release_update = row("SD-SDPX-DISC-2026-079")
        published = self.rows + [release_update]
        bundle.write_document(release_update, "新版正文")
        bundle.write(published)
        site.pages["/list?size=50&page=1"] = listing_html([*published, row("SD-SDPX-DISC-2026-078")])
        self.assertEqual(check(archive, self.fetcher(site)).status, "fresh")
        self.assertEqual(update(archive, self.fetcher(site)).local, 4)
        self.assertEqual([p.name for p in archive.docs.glob("*.md")], ["SD-SDPX-DISC-2026-078.md"])
        reopened = select_archive(None, project, framework)
        self.assertIn(release_update["id"], {r["id"] for r in reopened.load()})
        self.assertEqual([r["id"] for r in reopened.local_rows()], ["SD-SDPX-DISC-2026-078"])

    def test_update_keeps_the_index_when_a_page_fails_midway(self):
        before = (self.archive.path / "index.json").read_bytes()
        site = self.site(extra=["SD-SDPX-DISC-2026-016"])
        site.failures.add("/doc/SD-SDPX-DISC-2026-016")
        update(self.archive, self.fetcher(site), dry_run=True)
        self.assertEqual((self.archive.path / "index.json").read_bytes(), before)

    def test_update_repairs_a_missing_body_by_walking_the_year_windows(self):
        missing = "SD-SDPX-DISC-2026-002"
        (self.archive.docs / (missing + ".md")).unlink()
        site = self.site()
        site.pages["/list?from=2026-01-01&to=2026-12-31&size=50&page=1"] = listing_html(self.rows, total=2)
        report = update(self.archive, self.fetcher(site), repair=True)
        self.assertIn(missing, report.added)
        self.assertEqual(self.archive_errors(), [])


    def test_fail_on_stale_returns_a_distinct_exit_code(self):
        import ecnote_sync as module
        original = module.Fetcher
        site = self.site(extra=["SD-SDPX-DISC-2026-099"])
        module.Fetcher = lambda **kwargs: self.fetcher(site)
        self.addCleanup(setattr, module, "Fetcher", original)
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            stale = module.main(["--check", "--force", "--archive", str(self.archive.path), "--fail-on-stale"])
            fresh = module.main(["--check", "--force", "--archive", str(self.archive.path)])
        self.assertEqual((stale, fresh), (2, 0))


class SkillDocTests(unittest.TestCase):
    def test_skill_and_rules_document_the_commands_that_exist(self):
        root = Path(__file__).resolve().parents[1]
        skill = (root / "skills/power-trading/ecnote-sync/SKILL.md").read_text(encoding="utf-8")
        rules = (root / "AGENTS.md").read_text(encoding="utf-8")
        for flag in ("--check", "--update", "--refresh-meta", "--limit", "--no-repair", "--force"):
            self.assertIn(flag, skill, flag)
        self.assertIn("scripts/ecnote_sync.py", skill)
        self.assertIn("`ecnote-sync`", rules)

    def test_help_lists_the_check_and_update_actions(self):
        import contextlib
        import io
        module = __import__("ecnote_sync")
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer), self.assertRaises(SystemExit) as exitcode:
            module.main(["--help"])
        self.assertEqual(exitcode.exception.code, 0)
        self.assertIn("--check", buffer.getvalue())
        self.assertIn("--update", buffer.getvalue())


class LockTests(ArchiveCase):
    def test_a_second_run_is_refused_while_one_is_running(self):
        with SyncLock(self.archive):
            with self.assertRaises(SyncError):
                with SyncLock(self.archive):
                    pass
        with SyncLock(self.archive):
            pass

    def test_a_stale_lock_is_taken_over(self):
        lock = self.archive.path / ".sync.lock"
        lock.write_text("0\n", encoding="utf-8")
        old = 3600
        import os
        import time
        stamp = time.time() - old
        os.utime(lock, (stamp, stamp))
        with SyncLock(self.archive):
            self.assertTrue(lock.exists())


class FetcherTests(unittest.TestCase):
    def test_unlisted_page_and_temporary_network_errors_are_distinct(self):
        def gone(url, *_):
            raise urllib.error.HTTPError(url, 404, "absent", {}, None)

        def temporary(url, *_):
            raise urllib.error.URLError(TimeoutError("details are private"))

        direct = Fetcher(transport="direct", interval=0, opener=gone, retries=2, backoff=0)
        with self.assertRaisesRegex(SyncError, "direct HTTP 404"):
            direct.get("/doc/missing")
        self.assertEqual(direct.requests, 1)
        direct.opener = temporary
        with self.assertRaisesRegex(SyncError, "TimeoutError") as caught:
            direct.get("/doc/slow")
        self.assertEqual(direct.requests, 3)
        self.assertNotIn("private", str(caught.exception))

    def test_access_response_stops_the_whole_queue(self):
        for code in (401, 403, 429, 451, 503):
            def unavailable(url, timeout, user_agent):
                raise urllib.error.HTTPError(url, code, "unavailable", {"Retry-After": "60"}, None)

            fetcher = Fetcher(interval=0, opener=unavailable)
            for key in ("a", "b"):
                with self.assertRaisesRegex(RateLimited, f"direct HTTP {code}.*60 秒"):
                    fetcher.get("/doc/" + key)
            self.assertEqual(fetcher.requests, 1)

    def test_new_process_honours_server_pause_without_contacting_either_transport(self):
        def limit(url, *_):
            raise urllib.error.HTTPError(url, 429, "limited", {"Retry-After": "7200"}, None)

        with tempfile.TemporaryDirectory() as tmp:
            pause = Path(tmp) / "pause.json"
            first = Fetcher(pause_file=pause, opener=limit)
            with self.assertRaisesRegex(RateLimited, "7200 秒"):
                first.get("/list")
            later = Fetcher(pause_file=pause, opener=FakeSite({"/list": "ok"}))
            with self.assertRaisesRegex(RateLimited, "正在等待"):
                later.get("/list")
            self.assertEqual(later.requests, 0)
            pause.write_text('{"resume_at":"2025-01-01T00:00:00+00:00"}', encoding="utf-8")
            self.assertEqual(Fetcher(pause_file=pause, opener=later.opener).get("/list"), "ok")

    def test_rate_limit_waits_do_not_spend_the_retry_budget(self):
        calls = {"n": 0}

        def opener(url, timeout, user_agent):
            calls["n"] += 1
            if calls["n"] < 3:
                return '<html>{"code":429,"name":"RateLimitTriggeredError","retryAfter":0}</html>'
            return "<html>ok</html>"

        fetcher = Fetcher(transport="reader", interval=0, opener=opener, retries=2)
        self.assertEqual(fetcher.get("/list?size=50&page=1"), "<html>ok</html>")
        self.assertEqual(calls["n"], 3)
        self.assertEqual(fetcher.requests, 3)

    def test_a_blocked_direct_request_falls_back_to_the_reader(self):
        calls = []

        def opener(url, timeout, user_agent):
            calls.append(url)
            if url.startswith("https://ecnote"):
                raise OSError("连接被重置")
            return "<html>reader</html>"

        fetcher = Fetcher(transport="auto", interval=0, opener=opener, retries=1, backoff=0)
        self.assertEqual(fetcher.get("/list?size=50&page=1"), "<html>reader</html>")
        self.assertEqual(fetcher.used, "reader")
        self.assertEqual(len(calls), 2)


class ReportTests(unittest.TestCase):
    def test_report_renders_markdown_and_json(self):
        report = Report("update", status="stale", local=2, remote=3, added=["a"], updated=["b"],
                        skipped=["c"], transport="reader", requests=4)
        markdown = __import__("ecnote_sync").render_report(report, "markdown")
        self.assertIn("新增 1 篇", markdown)
        self.assertIn("正文或目录更新 1 篇", markdown)
        payload = json.loads(__import__("ecnote_sync").render_report(report, "json"))
        self.assertEqual(payload["status"], "stale")
        self.assertEqual(payload["requests"], 4)


if __name__ == "__main__":
    unittest.main()
