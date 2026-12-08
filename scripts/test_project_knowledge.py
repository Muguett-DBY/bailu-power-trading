import hashlib
import json
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import project_knowledge as knowledge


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
                with patch.object(knowledge, "connect_public", fixture_connection):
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
