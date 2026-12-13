import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from knowledge_coverage import (ARCHIVE_FIELDS, ARCHIVE_URL, WARNING_LABELS, archive_evidence,
                                check_archive, check_official_library, check_registry, snapshot_freshness)
from make_tariff_data import load_tables, render


class KnowledgeCoverageTests(unittest.TestCase):
    def test_transmission_table_links_point_to_the_grid_not_the_annex_number(self):
        source = Path(__file__).resolve().parents[1] / "knowledge"
        rendered, _ = render(*load_tables(source / "data" / "source"))
        history = (source / "data/tariffs-526.txt").read_text(encoding="utf-8")
        grid_lists = []
        for number, data in (("1077", rendered), ("526", history)):
            headers = [line.split("|")[1:] for line in data.splitlines() if line.startswith("@grid ")]
            grid_lists.append(headers)
            pdf = next((source / "documents/国家").glob(f"*{number}号-*省级电网输配电价表.md"))
            pages = pdf.read_text(encoding="utf-8").split("## PDF 第 ")[1:]
            self.assertEqual(len(headers), len(pages))
            for name, page in headers:
                self.assertIn(name, "".join(pages[int(page)-1].split())[:56])
        # Billing lookups use a stable grid index when switching periods.
        self.assertEqual(grid_lists[0], grid_lists[1])

    def test_same_length_change_in_an_official_document_is_detected(self):
        source = Path(__file__).resolve().parents[1] / "knowledge" / "documents"
        with (source / "catalogue.csv").open(encoding="utf-8", newline="") as stream:
            row = next(r for r in csv.DictReader(stream) if r["PDF页数"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with (root / "catalogue.csv").open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=row)
                writer.writeheader()
                writer.writerow(row)
            target = root / row["文件"]
            target.parent.mkdir()
            text = (source / row["文件"]).read_text(encoding="utf-8")
            target.write_text(text.replace("## PDF 第 1 页", "## PDF 第 2 页", 1), encoding="utf-8")
            errors = []
            check_official_library(root, errors)
            self.assertTrue(any("正文校验值" in issue for issue in errors))
            self.assertTrue(any("页码" in issue for issue in errors))

    def test_page_headings_cannot_hide_attachment_only_documents(self):
        from knowledge_coverage import original_only, transcription_warnings

        quantified = "单位为元/兆瓦时，电价为 112 元/兆瓦时。交易周期结束后 6 个月，申报量不低于 5%。"
        self.assertEqual(list(transcription_warnings({}, quantified)), [])

        self.assertTrue(original_only("---\n---\n## [第 1 页](url)\n\n### [#U0001] 正文\n\n扫一扫在手机打开当前页面相关稿件："))

    def test_cached_freshness_belongs_to_the_checked_indexes(self):
        from ecnote_sync import Archive

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "index.json").write_text("[]", encoding="utf-8")
            state = {"checked_at": "2025-01-01T10:00:00Z", "status": "fresh",
                     "index_revision": Archive(path).revision()}
            (path / ".sync-state.json").write_text(json.dumps(state), encoding="utf-8")
            self.assertEqual(snapshot_freshness(path)["status"], "fresh")
            state["index_revision"] = "old index"
            (path / ".sync-state.json").write_text(json.dumps(state), encoding="utf-8")
            self.assertEqual(snapshot_freshness(path), {})

    def test_document_evidence_exposes_unsafe_snapshot_and_repeal(self):
        with tempfile.TemporaryDirectory() as stage:
            knowledge = Path(stage)
            docs = knowledge / "ecnote" / "docs"
            docs.mkdir(parents=True)
            reference = "https://example.invalid/policy.pdf"
            version = {"archive_ids": ["old"], "checked_on": "2026-11-27", "repealed_on": "2026-03-01"}
            (knowledge / "policy_registry.json").write_text(json.dumps({"documents": [version]}), encoding="utf-8")
            (docs.parent / "evidence.json").write_text(json.dumps({"damaged": [reference]}), encoding="utf-8")
            cases = (
                ("repeal", "现行有效", "原《办法》（发改价格规〔2021〕1455 号）同时废止。", "ecnote_edition_conflict", True),
                ("damaged", "现行有效", "正文乱码\ufffd", "ecnote_extraction_damage", True),
                ("scan", "现行有效", "[本件原件为扫描件/无文本层]", "ecnote_original_only", True),
                ("date", "现行有效", "本方案自发布之日起执行，有效期至月３１日。", "ecnote_original_only", True),
                ("period", "现行有效", "适用于截至年 12 月 31 日止执行的交易。", "ecnote_original_only", True),
                ("ocr", "现行有效", "OCR 文本，可能有误 · 置信度 92%\n\n第十条 价格", "ecnote_scan", True),
                ("login", "现行有效", "公告已发布，请登录交易平台查看具体内容。", "ecnote_original_only", True),
                ("route", "现行有效", "结算细则的附件查看路径：交易平台-市场信息。", "ecnote_original_only", True),
                ("files", "现行有效", "附件1 用户授权书.pdf 附件2 注册流程.docx", "ecnote_original_only", True),
                ("footer", "现行有效", "扫一扫在手机打开当前页面相关稿件：", "ecnote_original_only", True),
                ("cover", "现行有效", "采集站点：发布机构 电力报告扉页.indd 1", "ecnote_original_only", True),
                ("map", "现行有效", "承载力评估展示图，红色禁止，黄色预警。", "ecnote_original_only", True),
                ("old", "现行有效", "第一条 政策条款。", "ecnote_status_conflicts", False),
                ("missing", "", "第一条 政策条款。", "ecnote_missing_status", False),
                ("unnumbered", "现行有效", "所据文件为发改能源〔2024〕号。", "ecnote_missing_number", True),
                ("price", "现行有效", "本月限价为 元/兆瓦时。", "ecnote_missing_parameter", True),
                ("term", "现行有效", "交割周期结束后个月。", "ecnote_missing_parameter", True),
                ("rate", "现行有效", "申报量不低于％。", "ecnote_missing_parameter", True),
                ("power", "现行有效", "调节能力不小于兆瓦。", "ecnote_missing_parameter", True),
                ("clipped", "现行有效", "第一条 具体内容。", "ecnote_title_clipped", True),
                ("draft", "现行有效", "第一条 具体内容。", "ecnote_consultation", True),
                ("consult", "征求意见", "第一条 具体内容。", "ecnote_consultation", True),
            )
            for doc_id, status, body, warning, locator in cases:
                with self.subTest(doc_id=doc_id):
                    label = json.dumps(status, ensure_ascii=False)
                    title = {"clipped": "测试文件…", "draft": "关于征求《市场实施细则》意见的通知"}.get(doc_id, "测试文件")
                    text = f"---\nid: {doc_id}\ntitle: {title}\nstatus: {label}\ndoc_no: 发改价格规〔2021〕1455号\n---\n\n{body}\n"
                    (docs / f"{doc_id}.md").write_text(text, encoding="utf-8")
                    evidence = archive_evidence(knowledge, doc_id)
                    self.assertEqual(evidence["warnings"], [warning])
                    self.assertEqual("仅用于定位" in evidence["body_usage"], locator)
                    self.assertEqual(evidence["official_version"], version if doc_id == "old" else None)
                    self.assertEqual(evidence["official_references"], [reference] if doc_id == "damaged" else [])

    def test_source_hint_is_not_verified_evidence_and_missing_pages_use_the_seed(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            seed, local = root / "ecnote", root / "project"
            for archive in (seed, local):
                (archive / "docs").mkdir(parents=True)
            path = seed / "docs/SCAN.md"
            link = "https://pmos.ah.sgcc.com.cn:20080/file/download?fileId=abc-12"
            snapshot = (f"---\nid: SCAN\npages: 1\nclauses: 0\n---\n\n## [第 1 页](url)\n\n来源：{link} "
                        "采集时间：2026-05-21 [本件原件为扫描件/无文本层]")
            path.write_text(snapshot, encoding="utf-8")
            (local / "docs/SCAN.md").write_text("---\nid: SCAN\n---\n\nold", encoding="utf-8")
            result = archive_evidence(root, "SCAN", local, records=[], evidence={})
            self.assertEqual(result["path"], "knowledge/ecnote/docs/SCAN.md")
            self.assertEqual(result["source_hint"], link)
            self.assertFalse(result["official_references"])
            self.assertIn("仅用于定位", result["body_usage"])
            path.write_text(snapshot.replace(".cn:", ".cn.example.org:"), encoding="utf-8")
            self.assertNotIn("source_hint", archive_evidence(root, "SCAN", local, records=[], evidence={}))
            meta = f"---\nid: SCAN\nquality: 低质文本\nsource_hint: {link}\n---\n\n文字待核"
            result = archive_evidence(root, "SCAN", seed, records=[], evidence={}, text=meta)
            self.assertEqual(result["source_hint"], link)
            reviewed = archive_evidence(root, "SCAN", seed, records=[], evidence={"SCAN": [link]}, text=meta)
            self.assertNotIn("source_hint", reviewed)

    def test_corpus_integrity_and_tianjin_grouped_region_coverage(self):
        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("knowledge_coverage.py")),
             "--check", "--region", "天津", "--format", "json"],
            check=True, capture_output=True, text=True, encoding="utf-8",
        )
        report = json.loads(result.stdout)
        self.assertEqual(report["audit"]["errors"], [])
        self.assertEqual(report["missing_files"], [])
        self.assertGreater(report["totals"]["official_library_files"], 0)
        self.assertTrue(any("、天津、" in row["region"] for row in report["regions"]))

    def test_archive_check_reports_corrupt_header_and_orphan_body(self):
        with tempfile.TemporaryDirectory() as stage:
            root = Path(stage)
            docs = root / "docs"
            docs.mkdir()
            row = {field: "" for field in ARCHIVE_FIELDS}
            row.update(id="sample", title="标题", clauses=0, chars=10)
            (root / "index.json").write_text(json.dumps([row]), encoding="utf-8")
            with (root / "index.csv").open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=(*ARCHIVE_FIELDS, "url"))
                writer.writeheader()
                writer.writerow({**row, "url": ARCHIVE_URL + row["id"]})
            (docs / "sample.md").write_text("---\nid: wrong-id\n---\n\n正文\ufffd\n", encoding="utf-8")
            (docs / "orphan.md").write_text("未登记的正文", encoding="utf-8")
            errors = []
            warnings = {key: [] for key in WARNING_LABELS}
            check_archive(root, errors, warnings)
            self.assertTrue(any("正文头部" in error and "id" in error for error in errors))
            self.assertTrue(any("仅单侧" in error and "orphan" in error for error in errors))
            self.assertEqual(warnings["ecnote_extraction_damage"], [{"archive_id": "sample", "replacement_characters": 1}])

    def test_repealed_official_record_takes_priority_over_archive_status(self):
        with tempfile.TemporaryDirectory() as stage:
            registry = Path(stage) / "registry.json"
            row = {"id": "official", "title": "文件", "province": "国家", "category": "中长期",
                   "issuer": "发文机关", "basis": "修订通知", "source_url": "https://example.invalid/rule",
                   "checked_on": "2026-11-27", "repealed_on": "2026-03-01", "archive_ids": ["copy"]}
            registry.write_text(json.dumps({"documents": [row]}), encoding="utf-8")
            errors = []
            warnings = {key: [] for key in WARNING_LABELS}
            check_registry(registry, {"copy": {"status": "现行有效"}}, {}, errors, warnings)
            self.assertEqual(errors, [])
            self.assertEqual(warnings["ecnote_status_conflicts"], [{"archive_id": "copy", "policy_id": "official"}])


if __name__ == "__main__":
    unittest.main()
