import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bootstrap


class BootstrapTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name).resolve()

    def populate(self, root):
        for name in bootstrap.REQUIRED:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        (root / "knowledge" / "handbook").mkdir()

    def populate_data(self):
        self.populate(self.project)
        (self.project / "knowledge/handbook/entry.md").write_text("# Handbook", encoding="utf-8")
        archive = self.project / "knowledge/ecnote"
        (archive / "index.json").write_text(json.dumps([{"id": "policy"}]), encoding="utf-8")
        (archive / "docs").mkdir()
        (archive / "docs/policy.md").write_text("# Policy", encoding="utf-8")
        for name in bootstrap.KNOWLEDGE_REQUIRED:
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()

    def successful_checker(self):
        return subprocess.CompletedProcess([], 0, stdout='{"totals": {}, "missing_files": []}', stderr="")

    def test_clone_timeout_falls_back_in_both_directions(self):
        for first, backup in (("github", "gitee"), ("gitee", "github")):
            with self.subTest(first=first):
                project = self.project / first
                project.mkdir()
                attempts = []

                def run(command, *, cwd, env, stdout, stderr, timeout):
                    self.assertEqual(cwd, project)
                    self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
                    self.assertEqual(timeout, bootstrap.CLONE_TIMEOUT)
                    scratch = Path(command[-1])
                    attempts.append(scratch)
                    if len(attempts) == 1:
                        self.assertEqual(command[-2], bootstrap.MIRRORS[first])
                        scratch.mkdir()
                        (scratch / "incomplete.txt").touch()
                        raise subprocess.TimeoutExpired(command, timeout)
                    self.assertEqual(command[-2], bootstrap.MIRRORS[backup])
                    self.populate(scratch)
                    return subprocess.CompletedProcess(command, 0)

                with patch.object(bootstrap.subprocess, "run", side_effect=run), contextlib.redirect_stdout(io.StringIO()):
                    target, mirror = bootstrap.checkout(project, first)
                self.assertEqual(mirror, backup)
                self.assertTrue(bootstrap.complete_checkout(target))
                self.assertNotEqual(attempts[0], attempts[1])
                self.assertFalse((target / "incomplete.txt").exists())
                self.assertEqual(list(project.glob(".bailu-clone-*")), [])

    def test_incomplete_destination_is_preserved(self):
        directory = self.project / "bailu-power-trading"
        directory.mkdir()
        document = directory / "notes.txt"
        document.write_text("keep", encoding="utf-8")
        with patch.object(bootstrap.subprocess, "run") as run:
            with self.assertRaises(SystemExit):
                bootstrap.checkout(self.project, "github")
        run.assert_not_called()
        self.assertEqual(document.read_text(encoding="utf-8"), "keep")

    def test_existing_checkout_uses_its_source_mirror(self):
        self.populate(self.project)
        origin = subprocess.CompletedProcess([], 0, bootstrap.MIRRORS["gitee"] + "\n")
        root = subprocess.CompletedProcess([], 0, str(self.project) + "\n")
        with patch.object(bootstrap.subprocess, "run", side_effect=[origin, root]) as run:
            self.assertEqual(bootstrap.checkout(self.project, "github"), (self.project, "gitee"))
        self.assertEqual(run.call_count, 2)

    def test_existing_checkout_requires_independent_official_origin(self):
        self.populate(self.project)
        with patch.object(bootstrap, "origin_mirror", return_value=""), self.assertRaisesRegex(SystemExit, "官方镜像"):
            bootstrap.checkout(self.project, "github")

    def test_explicit_git_does_not_require_search_path(self):
        executable = self.project / "git.exe"
        executable.touch()
        with patch.object(bootstrap.shutil, "which", return_value=None) as search:
            self.assertEqual(bootstrap.resolve_git(executable), str(executable))
        search.assert_not_called()
        with self.assertRaisesRegex(SystemExit, "绝对路径"):
            bootstrap.resolve_git(Path("git.exe"))

    def test_default_install_checks_source_and_only_runs_python_deployment(self):
        self.populate_data()
        record = {"deployment": "agent-framework", "framework": ".", "files": []}
        (self.project / bootstrap.MANIFEST).write_text(json.dumps(record), encoding="utf-8")
        output = io.StringIO()
        with patch.object(bootstrap.subprocess, "run",
                          side_effect=[self.successful_checker(), subprocess.CompletedProcess([], 0)]) as run, contextlib.redirect_stdout(output):
            bootstrap.deploy_and_check(self.project, self.project, [".codebuddy/skills"], hosts=("claude-code",))
        self.assertEqual(run.call_count, 2)
        command = run.call_args.args[0]
        self.assertEqual(command[1], str(self.project / "scripts/deploy.py"))
        self.assertEqual(command[-4:], ["--skills-dir", ".codebuddy/skills", "--host", "claude-code"])
        self.assertIn("--no-tool", command)
        self.assertIn("政策原文文件已检查", output.getvalue())

    def test_data_validation_precedes_the_deployment(self):
        self.populate_data()
        (self.project / "knowledge/ecnote/docs/policy.md").unlink()
        with patch.object(bootstrap.subprocess, "run") as run, self.assertRaisesRegex(SystemExit, "与原文文件不一致"):
            bootstrap.deploy_and_check(self.project, self.project, [])
        run.assert_not_called()

    def test_minimal_archive_does_not_pass_without_official_knowledge(self):
        self.populate_data()
        (self.project / "knowledge/documents/catalogue.csv").unlink()
        with self.assertRaisesRegex(SystemExit, "缺少知识库验收文件"):
            bootstrap.verify_source_data(self.project)

    def test_stale_checkout_never_runs_its_legacy_binary(self):
        self.populate_data()
        record = {"framework": ".", "tool": ".bailu/bin/bailu.exe"}
        (self.project / bootstrap.MANIFEST).write_text(json.dumps(record), encoding="utf-8")
        with patch.object(bootstrap.subprocess, "run",
                          side_effect=[self.successful_checker(), subprocess.CompletedProcess([], 0)]) as run:
            with self.assertRaisesRegex(SystemExit, "源码还是旧版"):
                bootstrap.deploy_and_check(self.project, self.project, [])
        self.assertEqual(run.call_count, 2)
        self.assertIn("--no-tool", run.call_args.args[0])
