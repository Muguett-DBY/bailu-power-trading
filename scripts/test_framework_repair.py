import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import framework_repair as repair


class FrameworkRepairTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name).resolve() / "project"
        self.project.mkdir()
        self.store = repair.store_path(self.project)
        self.folder = repair.case_folder(self.store, "example-failure")
        self.original = self.project / "用户台账.csv"
        self.original.write_bytes(b"private fixture")
        self.source = self.folder / repair.SOURCE

        def offline_checkout(_folder, mirror):
            self.source.mkdir()
            self.git("init", "-b", "main")
            (self.source / ".gitignore").write_text(".bailu/\n", encoding="utf-8")
            (self.source / "scripts").mkdir()
            self.code = self.source / "scripts" / "calculate.py"
            self.code.write_text("def calculate():\n    return 0\n", encoding="utf-8")
            self.git("add", ".")
            self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                     "-c", "commit.gpgsign=false", "commit", "-m", "Fixture base")
            return self.source, mirror

        with patch.object(repair.bootstrap, "checkout", side_effect=offline_checkout):
            self.initial = repair.start(self.store, self.folder, "github")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.source, encoding="utf-8",
                                       stderr=subprocess.PIPE).strip()

    def change(self, value=1):
        self.code.write_text(f"def calculate():\n    return {value}\n", encoding="utf-8")

    def verified(self):
        with patch.object(repair, "verify", return_value=["合成输入回归"]) as run:
            result = repair.verify_case(self.store, self.folder)
        run.assert_called_once_with(self.source, ("scripts/calculate.py",))
        return result

    def test_verify_publish_resume_and_follow_up_in_same_branch(self):
        self.assertEqual(self.initial["auto_publish"], "off")
        self.assertEqual(repair.start(self.store, self.folder, "gitee"), self.initial)
        self.change()
        with patch.object(repair, "verify", side_effect=RuntimeError("仍能复现")):
            with self.assertRaisesRegex(RuntimeError, "仍能复现"):
                repair.verify_case(self.store, self.folder)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.initial["base_commit"])
        verified = self.verified()
        self.assertEqual(verified["status"], "verified")
        with patch.object(repair, "publish") as publish:
            with self.assertRaisesRegex(ValueError, "自动提交已关闭"):
                repair.submit_case(self.store, self.folder, None, "示例故障", "以合成输入验证")
            publish.assert_not_called()

        repair.save_json(self.store / "config.json", {"auto_publish": "both"})
        with patch.object(repair, "publish", side_effect=[
            {"status": "created", "url": "https://example.invalid/github/1"},
            {"status": "pending", "reason": "镜像暂未追上"},
        ]) as publish:
            partial = repair.submit_case(self.store, self.folder, None, "示例故障", "以合成输入验证")
        self.assertEqual(partial["status"], "pending")
        self.assertEqual([call.args[1] for call in publish.call_args_list], ["github", "gitee"])
        self.assertIn("合成输入回归", publish.call_args.args[-1])

        self.change(2)
        with self.assertRaisesRegex(ValueError, "出现改动"):
            repair.submit_case(self.store, self.folder, "gitee", "示例故障", "以合成输入验证")
        follow_up = self.verified()
        self.assertEqual(follow_up["branch"], verified["branch"])
        self.assertEqual(self.git("rev-parse", "HEAD^"), verified["commit"])
        with patch.object(repair, "publish", return_value={"status": "existing", "url": "https://example.invalid/gitee/1"}):
            result = repair.submit_case(self.store, self.folder, "gitee", "示例故障", "以合成输入验证")
        self.assertEqual(result["status"], "pending", "GitHub still has the previous patch")
        self.assertEqual(result["submissions"]["gitee"]["commit"], follow_up["commit"])
        before = (self.folder / "case.json").read_bytes()
        current = {"status": "ok", "checks": "passed", "head": follow_up["commit"], "state": "open"}
        with patch.object(repair, "inspect_pull", return_value=current) as inspect:
            remote = repair.case_status(self.store, self.folder, remote=True)
        self.assertEqual(inspect.call_count, 2)
        self.assertEqual(remote["status"], "submitted")
        self.assertEqual(remote["upstream"]["github"]["checks"], "passed")
        for override, state in [({"head": verified["commit"]}, "pending"), ({"checks": "pending"}, "pending"),
                                ({"head": verified["commit"], "checks": "failed"}, "pending"),
                                ({"checks": "failed"}, "failed"), ({"state": "closed"}, "failed"),
                                ({"state": "merged"}, "merged"), ({"status": "pending"}, "pending")]:
            with self.subTest(override=override), patch.object(repair, "inspect_pull", return_value={**current, **override}):
                self.assertEqual(repair.case_status(self.store, self.folder, remote=True)["status"], state)
        self.assertEqual((self.folder / "case.json").read_bytes(), before)
        self.assertEqual(self.original.read_bytes(), b"private fixture")

    def test_project_artifacts_and_credentials_do_not_enter_a_patch(self):
        (self.source / "invoice.csv").write_bytes(self.original.read_bytes())
        with patch.object(repair, "verify") as test:
            with self.assertRaisesRegex(ValueError, "其他文件"):
                repair.verify_case(self.store, self.folder)
            (self.source / "invoice.csv").unlink()
            self.code.write_text(f"secret = 'github_pat_{'a' * 30}'\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "凭据"):
                repair.verify_case(self.store, self.folder)
            test.assert_not_called()

    def test_verification_cannot_change_the_tree_being_approved(self):
        self.change()
        def write_during_checks(_source, _paths):
            self.change(2)
            return ["changed fixture"]

        with patch.object(repair, "verify", side_effect=write_during_checks):
            with self.assertRaisesRegex(RuntimeError, "改变了准备提交"):
                repair.verify_case(self.store, self.folder)
        record = json.loads((self.folder / "case.json").read_text(encoding="utf-8"))
        self.assertEqual(record["status"], "ready")
        self.assertEqual(self.git("rev-parse", "HEAD"), record["base_commit"])


if __name__ == "__main__":
    unittest.main()
