from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from repair_verify import VerificationError, verify


class RepairVerificationTests(unittest.TestCase):
    def test_shared_search_changes_run_bot_and_script_checks(self):
        with patch("repair_verify.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "", "")):
            checks = verify(Path.cwd(), ("scripts/lookup.py",))
        self.assertIn("框架脚本回归", checks)
        self.assertIn("机器人接口回归", checks)

    def test_a_failed_office_check_stops_before_go(self):
        passed = subprocess.CompletedProcess([], 0, "", "")
        failed = subprocess.CompletedProcess([], 1, "", "workbook regression")
        with (patch.dict("os.environ", {"GITEE_ACCESS_TOKEN": "fixture-only"}),
              patch("repair_verify.subprocess.run", side_effect=[passed, passed, failed]) as run):
            with self.assertRaisesRegex(VerificationError, "workbook regression"):
                verify(Path.cwd(), ("office/read_file.py", "tools/bailu/main.go"))

        self.assertEqual(run.call_count, 3)
        command = run.call_args.args[0]
        self.assertEqual(command[:4], ("uv", "run", "--project", "office"))
        self.assertIn("--locked", command)
        self.assertNotIn("GITEE_ACCESS_TOKEN", run.call_args.kwargs["env"])
