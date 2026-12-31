"""Offline hand-off to file-only chatbots."""

import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import bot_export as pack


def fixture():
    tree = io.BytesIO()
    with zipfile.ZipFile(tree, "w") as z:
        z.comment = b"a" * 40
        z.writestr("BOT.md", "机器人指令")
        z.writestr("CHANGELOG.md", "## [1.1.0] - 2026-12-23")
        z.writestr("knowledge/ecnote/index.csv",
                   "id,province,title,publisher,date,doc_no,status\nBJ-01,北京,公告,市局,2026-01-01,无,现行有效\n")
        z.writestr("knowledge/ecnote/evidence.json", "{}")
        z.writestr("knowledge/ecnote/docs/BJ-01.md", "不能把快照正文当依据")
        z.writestr(".bailu-knowledge/私有.md", "项目机密")
        z.writestr("knowledge/handbook/province-beijing.md", "# 北京\n## 绿电\n每月核对。\n依据：《示例规则》")
        z.writestr("knowledge/policy_registry.json", json.dumps({"documents": [{
            "id": "test", "title": "示例规则", "province": "北京", "basis": "待核", "checked_on": "2026-01-01",
            "kind": "征求意见稿", "attachment_no": 1, "source_url": "https://www.beijing.gov.cn/notice",
            "local_document": "北京/示例.md",
        }]}))
        z.writestr("knowledge/documents/catalogue.csv",
                   "文件,标题,省份或区域,日期,来源,附件地址\n"
                   "北京/示例.md,示例规则,北京,2026-01-01,https://www.beijing.gov.cn/notice,https://www.beijing.gov.cn/a.pdf\n")
        z.writestr("knowledge/documents/北京/示例.md", "# 示例\n\n来源\n\n## PDF 第 8 页\n" + "核对。" * 400)
    return tree.getvalue()


class PublicPacks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        git = patch.object(pack.subprocess, "check_output", return_value=fixture())
        self.run_git = git.start()
        self.addCleanup(git.stop)

    def test_text_keeps_copyable_links_without_markdown(self):
        out = self.root / "text"
        pack.export(self.root, out, "txt")
        content = next((out / "knowledge").glob("*.txt")).read_text(encoding="utf-8")
        self.assertIn("附件1 https://", content)
        self.assertNotIn("](", content)
        self.assertFalse(content.startswith("##"))

    def test_handbook_uses_a_single_revision_and_does_not_overwrite(self):
        a, b = self.root / "one", self.root / "two"
        for dest in (a, b):
            self.assertEqual(pack.export(self.root, dest), {"handbook": 1})
        self.assertIn("archive", self.run_git.call_args.args[0])
        self.assertEqual((a / "manifest.json").read_bytes(), (b / "manifest.json").read_bytes())
        manifest = json.loads((a / "manifest.json").read_bytes())
        self.assertEqual(manifest["snapshot"], "a" * 40)
        self.assertIn("instructions.md", manifest["files"])
        for name, entry in manifest["files"].items():
            self.assertEqual(hashlib.sha256((a / name).read_bytes()).hexdigest(), entry["sha256"])
        text = next((a / "knowledge").glob("*.md")).read_text(encoding="utf-8")
        self.assertIn("[附件1](", text)
        self.assertIn("征求意见稿，不能作为生效依据", text)
        with self.assertRaises(FileExistsError):
            pack.export(self.root, a)

    def test_each_chunk_keeps_its_source_and_archive_only_has_locators(self):
        out = self.root / "full"
        counts = pack.export(self.root, out, "jsonl", True)
        self.assertEqual(counts, {"handbook": 1, "registry": 1, "official": 2, "ecnote": 1})
        records = [json.loads(line) for path in (out / "knowledge").glob("*.jsonl")
                   for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len({r["id"] for r in records}), sum(counts.values()))
        for row in records:
            text = row["text"]
            self.assertNotIn("项目机密", text)
            self.assertNotIn("机器人指令", text)
            if row["source"] == "ecnote":
                self.assertIn("只供定位", text)
                self.assertNotIn("现行有效", text)
                self.assertNotIn("不能把快照正文当依据", text)
            if row["source"] == "official":
                self.assertIn("PDF 第 8 页", text)
                self.assertIn(".pdf#page=8)", text)
                self.assertIn("征求意见稿，不能作为生效依据", text)

    def test_only_public_policy_links_and_no_embedded_files(self):
        text = "![图](file:///secret) [改写](javascript:alert) http://127.0.0.1/ https://foo.gov.cn@evil.example/path"
        self.assertNotIn("secret", pack.public_text(text))
        self.assertNotIn("://", pack.public_text(text))
        self.assertFalse(pack.public_url("https://abc.gov.cn.bad.example/"))
        self.assertFalse(pack.public_url("https://a.gov.cn/path\n"))
        url = "https://www.ndrc.gov.cn/a.pdf#page=5"
        self.assertTrue(pack.public_url(url))
        self.assertEqual(pack.public_text("原文 " + url), "原文 " + url)
        self.assertEqual(pack.public_text(f"[核对原文]({url})第 5 页"), f"核对原文（{url}）第 5 页")
        self.assertEqual(pack.public_text(f"![图]({url})"), "")
        self.assertEqual(pack.public_text(r"参考 C:\secret\test.md"), "参考")
        self.assertEqual(list(pack.links(["[附件](file:///local)"])), ["附件待核"])


if __name__ == "__main__":
    unittest.main()
