import hashlib
import json
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import project_knowledge as knowledge
import project_source


SCRIPT = Path(__file__).with_name("project_knowledge.py")
HTML = "<html><h1>市场规则</h1><p>电量偏差调整</p><script>隐藏的脚本</script></html>".encode("gb18030")


class PolicyFixture(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/notice":
            self.send_response(302)
            self.send_header("Location", "/rule.html?from=notice")
            self.end_headers()
            return
        if self.path == "/rule.html?from=notice":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=gb18030")
            self.end_headers()
            self.wfile.write(HTML)
            return
        self.send_error(404)

    def log_message(self, *args):
        pass


class ProjectKnowledgeTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.project = Path(area.name).resolve() / "部署的项目"
        self.project.mkdir()
        self.store = self.project / knowledge.STORE

    def invoke(self, *args, expected=0):
        command = [sys.executable, str(SCRIPT), "--project", str(self.project), *args]
        result = subprocess.run(command, cwd=self.project.parent, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, expected, result.stderr)
        return json.loads(result.stdout)

    def test_suffixless_portal_download_uses_package_type(self):
        from io import BytesIO
        from zipfile import ZipFile

        for name, suffix in (("OFD.xml", ".ofd"), ("word/document.xml", ".docx")):
            stream = BytesIO()
            with ZipFile(stream, "w") as z:
                z.writestr(name, "<document/>")
            self.assertEqual(knowledge.file_format("download", stream.getvalue(), "application/octet-stream"), suffix)
        with self.assertRaises(ValueError):
            knowledge.file_format("download", b"PK\x03\x04", "application/octet-stream")

    def test_copies_local_policy_and_keeps_separate_revisions(self):
        source = self.project / "电力政策.md"
        original = "第一条，天津有偏差考核。".encode()
        source.write_bytes(original)
        args = ("import", source.name, "--kind", "policy", "--region", "天津", "--effective-date", "2026-09-01")
        first = self.invoke(*args)["entries"][0]
        duplicate = self.invoke(*args)["entries"][0]
        self.assertEqual(first["id"], duplicate["id"])
        self.assertEqual(duplicate["status"], "already_imported")
        self.assertEqual(first["source"], {"type": "local", "original": source.name})
        self.assertEqual(first["sha256"], hashlib.sha256(original).hexdigest())
        self.assertEqual(first["effective_date"], "2026-09-01")
        self.assertEqual((self.store / ".gitignore").read_text(encoding="utf-8"), knowledge.IGNORE)

        source.write_text("第一条调整为其他结算口径。", encoding="utf-8")
        newer = self.invoke(*args)["entries"][0]
        self.assertNotEqual(first["id"], newer["id"])
        self.assertEqual((self.project / first["path"]).read_bytes(), original)
        self.assertEqual(len(self.invoke("list", "--limit", "0")), 2)
        hits = self.invoke("search", "偏差考核", "--kind", "policy", "--region", "天津")
        self.assertEqual([hit["id"] for hit in hits], [first["id"]])
        self.assertIn("第一条", hits[0]["excerpt"])
        self.assertEqual(self.invoke("search", "偏差考核", "--region", "河北"), [])

    def test_bulk_import_indexes_text_preserves_binary_and_reports_failed_files(self):
        sources = self.project / "资料"
        nested = sources / "子目录"
        nested.mkdir(parents=True)
        (nested / "古文.txt").write_bytes("年度购电协议".encode("gb18030"))
        (sources / "报告.pdf").write_bytes(b"%PDF-1.4\ntest fixture")
        (sources / "空文档.txt").touch()
        (sources / ".root.md").write_text("hidden document", encoding="utf-8")
        (sources / "tool.exe").write_bytes(b"unrelated")
        result = self.invoke("import", str(sources), expected=1)
        self.assertEqual(result["summary"], {"imported": 2, "already_imported": 0, "failed": 1})
        self.assertEqual(len(result["entries"]), 2)
        self.assertEqual(len(result["errors"]), 1)
        record = self.invoke("search", "报告")[0]
        self.assertEqual(record["indexing"], "metadata")
        self.assertNotIn("text_path", record)
        self.assertEqual(self.invoke("search", "年度购电协议")[0]["filename"], "古文.txt")

    def test_project_batch_excludes_hidden_directories_and_installed_framework(self):
        framework = self.project / "bailu-power-trading"
        framework.mkdir()
        (framework / "AGENTS.md").write_text("framework instructions", encoding="utf-8")
        (self.project / ".bailu-install.json").write_text(
            '{"framework":"bailu-power-trading"}', encoding="utf-8"
        )
        hidden = self.project / ".cache"
        hidden.mkdir()
        (hidden / "debug.md").write_text("temporary text", encoding="utf-8")
        source = self.project / "业务规则.md"
        source.write_text("采购合同规则", encoding="utf-8")
        result = self.invoke("import", ".")
        self.assertEqual([entry["filename"] for entry in result["entries"]], [source.name])

    def test_inline_install_excludes_managed_files_from_broad_import_only(self):
        (self.project / ".bailu-install.json").write_text("{}", encoding="utf-8")
        (self.project / "AGENTS.md").write_text("framework instructions", encoding="utf-8")
        (self.project / "BOT.md").write_text("bot instructions", encoding="utf-8")
        (self.project / "bot").mkdir()
        (self.project / "bot/example.json").write_text("{}", encoding="utf-8")
        bundled = self.project / "knowledge"
        bundled.mkdir()
        (bundled / "内置规则.md").write_text("随框架附带", encoding="utf-8")
        unique = self.project / "项目规则.md"
        unique.write_text("本项目特有", encoding="utf-8")
        result = self.invoke("import", ".")
        self.assertEqual([entry["filename"] for entry in result["entries"]], [unique.name])
        explicit = self.invoke("import", "knowledge")
        self.assertEqual([entry["filename"] for entry in explicit["entries"]], ["内置规则.md"])

    def test_trade_date_precedes_import_order_and_limit(self):
        policy = self.project / "按月结算.md"
        for day in ("2026-10-01", "2026-01-01", "2027-01-01"):
            policy.write_text("合同电量 " + day, encoding="utf-8")
            self.invoke("import", policy.name, "--kind", "policy", "--effective-date", day)
        hit, = self.invoke("search", "合同电量", "--date", "2026-10-01", "--limit", "1")
        self.assertEqual(hit["effective_date"], "2026-10-01")
        self.assertEqual(len(self.invoke("list", "--date", "2026-09-30")), 1)
        self.assertEqual(len(self.invoke("list")), 3)

    def test_import_stops_before_writing_private_data_if_ignore_is_disabled(self):
        self.store.mkdir()
        path = self.store / ".gitignore"
        path.write_text("*\n!*/\n!*.md\n", encoding="utf-8")
        (self.project / "合同.md").write_text("模拟合同", encoding="utf-8")
        result = self.invoke("import", "合同.md", expected=1)
        self.assertIn(".gitignore", result["errors"][0]["error"])
        self.assertEqual(list(self.store.iterdir()), [path])

    def test_damaged_record_does_not_hide_valid_results(self):
        for name in ("有效", "损坏"):
            source = self.project / (name + ".txt")
            source.write_text("购电费率", encoding="utf-8")
            record = self.invoke("import", source.name)["entries"][0]
            if name == "损坏":
                path = self.store / record["id"] / "source.json"
                path.write_text(json.dumps(dict(record, path=None)), encoding="utf-8")
        process = subprocess.run(
            [sys.executable, str(SCRIPT), "--project", str(self.project), "search", "购电费率"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(process.returncode, 1)
        self.assertEqual([item["title"] for item in json.loads(process.stdout)], ["有效"])
        self.assertIn(record["id"], process.stderr)
        retry = self.invoke("import", source.name, expected=1)
        self.assertEqual(retry["summary"]["failed"], 1)
        self.assertIn(record["id"], retry["errors"][0]["error"])

    def test_html_index_preserves_exponents_and_upgrades_in_place(self):
        data = b"<p>U2=Q x X<sup>2</sup> + 1</p>"
        args = SimpleNamespace(kind="policy", title="", region="", effective_date="")
        def save():
            return knowledge.save_source(self.store, "rule.html", data, {"type": "local", "original": "rule.html"}, args)
        first = save()
        folder = self.store / first["id"]
        index = folder / "text.txt"
        self.assertEqual(index.read_text(encoding="utf8"), "U2=Q x X² + 1")
        meta = json.loads((folder / "source.json").read_text(encoding="utf8"))
        del meta["text_format"], meta["text_sha256"]
        knowledge.write_record(folder, meta)
        index.write_bytes(b"U2=Q x X2 + 1")
        self.assertEqual(knowledge.read_index(index, meta), "U2=Q x X2 + 1")
        renewed = save()
        self.assertEqual((renewed["id"], renewed["status"]), (first["id"], "indexed"))
        self.assertEqual(knowledge.read_index(index, renewed), "U2=Q x X² + 1")
        self.assertEqual(knowledge.query_terms(["Ｕ２", "Ｘ²", "X2"]), ["u2", "x²", "x2"])
        self.assertEqual(save()["status"], "already_imported")

    def test_duplicate_import_skips_indexing_and_same_second_revisions_order(self):
        args = SimpleNamespace(kind="policy", title="", region="", effective_date="")
        provenance = {"type": "local", "original": "policy.html"}
        early = datetime(2026, 12, 8, 12, tzinfo=timezone.utc, microsecond=100)
        late = early.replace(microsecond=800)
        with patch.object(knowledge, "datetime") as clock:
            clock.now.side_effect = [early, late]
            first = knowledge.save_source(self.store, "policy.html", b"<p>First</p>", provenance, args)
            second = knowledge.save_source(self.store, "policy.html", b"<p>Second</p>", provenance, args)
        with patch.object(knowledge, "text_for", side_effect=AssertionError("indexed duplicate")):
            repeated = knowledge.save_source(self.store, "policy.html", b"<p>First</p>", provenance, args)
        self.assertEqual(repeated["id"], first["id"])
        self.assertEqual(repeated["status"], "already_imported")
        self.assertGreater(second["imported_at"], first["imported_at"])
        self.assertEqual([item["id"] for item in self.invoke("list")], [second["id"], first["id"]])

    def test_reimport_repairs_original_and_index_without_discarding_local_edits(self):
        source = self.project / "规则.md"
        data = "现货结算依据\n以原文为准".encode()
        changed = "用户修改的副本".encode()
        source.write_bytes(data)
        args = ("import", source.name, "--kind", "policy")
        before = self.invoke(*args)["entries"][0]
        original = self.project / before["path"]
        original.write_bytes(changed)
        self.assertEqual(self.invoke("search", "现货结算", expected=1), [])
        repaired = self.invoke(*args)
        restored = repaired["entries"][0]
        self.assertEqual(repaired["summary"]["repaired"], 1)
        self.assertEqual(restored["id"], before["id"])
        self.assertEqual(restored["imported_at"], before["imported_at"])
        self.assertEqual(original.read_bytes(), data)
        self.assertEqual((self.project / restored["preserved_path"]).read_bytes(), changed)
        result = self.invoke("search", "现货结算")[0]
        self.assertEqual(result["id"], before["id"])
        self.assertEqual(result["preserved_path"], restored["preserved_path"])

        index = original.with_name("text.txt")
        index.unlink()
        self.assertEqual(self.invoke("search", "现货结算", expected=1), [])
        self.assertEqual(self.invoke(*args)["entries"][0]["status"], "repaired")
        index.write_text("索引和原件不一致", encoding="utf-8")
        self.assertEqual(self.invoke("verify", expected=1), [])
        self.assertEqual(self.invoke(*args)["entries"][0]["status"], "repaired")
        self.assertEqual(self.invoke("verify")[0]["id"], before["id"])
        self.assertEqual(self.invoke(*args)["entries"][0]["status"], "already_imported")

        manifest = original.with_name("source.json")
        legacy_record = json.loads(manifest.read_text(encoding="utf-8"))
        del legacy_record["text_sha256"]
        manifest.write_text(json.dumps(legacy_record), encoding="utf-8")
        index.write_bytes(data.replace(b"\n", b"\r\n"))
        self.assertEqual(self.invoke("search", "现货结算")[0]["id"], before["id"])
        index.write_text("虚假的索引正文", encoding="utf-8")
        self.assertEqual(self.invoke("search", "虚假的索引正文", expected=1), [])
        self.assertEqual(self.invoke(*args)["entries"][0]["status"], "repaired")

    def test_archive_is_independent_of_framework_and_relative_defaults(self):
        framework = self.project / "framework"
        framework.mkdir()
        (self.project / ".bailu-install.json").write_text('{"framework":"framework"}', encoding="utf-8")
        (self.project / "规则.txt").write_text("可保留的规则正文", encoding="utf-8")
        run = subprocess.run([sys.executable, str(SCRIPT), "import", "规则.txt"], cwd=framework,
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertFalse((framework / knowledge.STORE).exists())
        self.assertTrue((self.project / self.invoke("list")[0]["path"]).is_file())

    def test_public_url_keeps_redirect_chain_source_and_only_indexes_visible_text(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), PolicyFixture) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def fixture_connection(address, timeout, source_address):
                    self.assertEqual(address, ("policy.example.org", 80))
                    return socket.create_connection(server.server_address, timeout, source_address)

                url = "http://policy.example.org/notice"
                args = SimpleNamespace(source=url, kind="policy", title="现货交易通知", region="山东", effective_date="")
                with patch.object(project_source, "connect_public", fixture_connection):
                    entries, errors = knowledge.import_source(self.store, args)
                self.assertEqual(errors, [])
                self.assertEqual(entries[0]["source"], {
                    "type": "url", "original": url, "final": "http://policy.example.org/rule.html?from=notice",
                })
                self.assertEqual((self.project / entries[0]["path"]).read_bytes(), HTML)
                self.assertEqual(self.invoke("search", "电量偏差调整")[0]["id"], entries[0]["id"])
                self.assertEqual(self.invoke("search", "隐藏的脚本"), [])
            finally:
                server.shutdown()
                thread.join()

    def test_public_fetch_refuses_credentials_and_private_addresses(self):
        with self.assertRaisesRegex(ValueError, "登录凭据"):
            knowledge.fetch_source("http://user:pass@example.org/policy")
        with self.assertRaisesRegex(ValueError, "公共网络"):
            knowledge.fetch_source("http://127.0.0.1/private")
        with self.assertRaisesRegex(ValueError, "公共网络"):
            knowledge.fetch_source("http://[::1]/private")
        self.assertFalse(self.store.exists())


if __name__ == "__main__":
    unittest.main()
