from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from repair_verify import VerificationError, verify


class RepairVerificationTests(unittest.TestCase):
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
