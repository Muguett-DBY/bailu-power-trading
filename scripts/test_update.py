import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bootstrap


class UpdateTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name).resolve()
        self.remote = home / "mirror"
        self.remote.mkdir()
        self.git(self.remote, "init", "--initial-branch=main")
        self.git(self.remote, "config", "user.name", "Bailu test")
        self.git(self.remote, "config", "user.email", "bailu-test@example.invalid")
        self.git(self.remote, "config", "commit.gpgsign", "false")
        self.write(self.remote / ".gitignore", b".bailu/\n.bailu-install.json\n")
        self.write(self.remote / "AGENTS.md", b"project guidance\n")
        self.write(self.remote / "scripts/deploy.py", b"# deployment\n")
        self.write(self.remote / "knowledge/handbook/entry.md", b"previous handbook\n")
        self.write(self.remote / "skills/power-trading/policy/SKILL.md", b"previous guidance\n")
        self.write(self.remote / "skills/power-trading/new-policy/SKILL.md", b"previous second skill\n")
        self.old = self.commit("previous version without archive")

        self.project = home / "project"
        self.project.mkdir()
        self.checkout = self.project / "bailu-power-trading"
        self.mirrors = {"gitee": self.remote.as_uri(), "github": (home / "unavailable").as_uri()}
        self.git(self.project, "clone", "--depth", "1", self.mirrors["gitee"], str(self.checkout))
        self.exe = "bailu.exe" if sys.platform == "win32" else "bailu"
        self.binary = self.checkout / ".bailu/bin" / self.exe
        self.write(self.binary, b"previous binary")
        self.write(self.project / "AGENTS.md", b"my own project guidance\n")
        self.write(self.project / "invoice.txt", b"business data")
        self.skill = self.project / ".agents/skills/policy/SKILL.md"
        self.write(self.skill, b"my edited skill\n")
        self.manifest = self.project / bootstrap.MANIFEST
        self.write(self.manifest, json.dumps({"framework": self.checkout.name, "toolOrigin": "earlier release",
                                              "tool": self.binary.relative_to(self.project).as_posix(),
                                              "skills": {".agents/skills": ["policy"]}}).encode("utf-8"))
        self.old_manifest = self.manifest.read_bytes()

        self.write(self.remote / "scripts/deploy.py", Path(bootstrap.__file__).with_name("deploy.py").read_bytes())
        self.write(self.remote / "knowledge/ecnote/index.json", b'[{"id":"policy"}]\n')
        self.write(self.remote / "knowledge/ecnote/docs/policy.md", b"# Test policy\n")
        for name in bootstrap.KNOWLEDGE_REQUIRED:
            if name.endswith(".py"):
                self.write(self.remote / name, b"print('{\"totals\": {}, \"missing_files\": []}')\n")
            else:
                self.write(self.remote / name, b"test data\n")
        self.write(self.remote / "skills/power-trading/policy/SKILL.md", b"new guidance\n")
        self.write(self.remote / "skills/power-trading/new-policy/SKILL.md", b"# New policy skill\n")
        self.new = self.commit("new version with archive")
        mirrors = patch.object(bootstrap, "MIRRORS", self.mirrors)
        mirrors.start()
        self.addCleanup(mirrors.stop)

    def write(self, path, contents):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)

    def git(self, cwd, *args):
        result = subprocess.run(["git", *args], cwd=cwd, env=os.environ, capture_output=True, text=True,
                                encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def commit(self, message):
        self.git(self.remote, "add", ".")
        self.git(self.remote, "commit", "-m", message)
        return self.git(self.remote, "rev-parse", "HEAD")

    def run_update(self, check_only=False, *, hosts=(), groups=()):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            bootstrap.update(self.project, "github", [], check_only, hosts=hosts, groups=groups)

    def test_rule_only_upgrade_keeps_skills_disabled_until_an_explicit_selection(self):
        record = json.loads(self.old_manifest)
        record["skillsEnabled"] = False
        self.write(self.manifest, json.dumps(record).encode())
        self.run_update()
        self.assertFalse(json.loads(self.manifest.read_text(encoding="utf-8"))["skillsEnabled"])
        new_skill = self.project / ".agents/skills/new-policy/SKILL.md"
        self.assertFalse(new_skill.exists())
        self.run_update(groups=("all",))
        self.assertTrue(new_skill.is_file())
        self.assertEqual(self.skill.read_bytes(), b"my edited skill\n")

    def test_oldest_manifest_refreshes_stock_skills_in_their_existing_directory(self):
        record = json.loads(self.old_manifest)
        record.update(skillsDir="custom-skills", skills=["policy", "new-policy"], files=["AGENTS.md", "CLAUDE.md"])
        self.write(self.manifest, json.dumps(record).encode())
        original_rules = ("# 电力交易框架\n\n本项目装有 Bailu 电力交易框架。先完整读 `bailu-power-trading/AGENTS.md`，"
                          "之后在这个项目里一直遵守它；其中说明了 bailu 工具的用法和技能清单。\n")
        self.write(self.project / "AGENTS.md", original_rules.encode())
        custom_rules = b"@AGENTS.md\n\nMy own preferences.\n"
        self.write(self.project / "CLAUDE.md", custom_rules)
        stock = self.project / "custom-skills/policy/SKILL.md"
        edited = self.project / "custom-skills/new-policy/SKILL.md"
        self.write(stock, (self.checkout / "skills/power-trading/policy/SKILL.md").read_bytes())
        self.write(edited, b"my edited second skill\n")

        self.run_update()

        self.assertEqual(stock.read_bytes(), (self.checkout / "skills/power-trading/policy/SKILL.md").read_bytes())
        self.assertEqual(edited.read_bytes(), b"my edited second skill\n")
        self.assertEqual(self.skill.read_bytes(), b"my edited skill\n")
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.new)
        current = json.loads(self.manifest.read_bytes())
        self.assertEqual(current["sourceCommit"], self.new)
        self.assertEqual(current["skills"]["custom-skills"], ["policy", "new-policy"])
        self.assertNotIn("bailu 工具", (self.project / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertEqual((self.project / "CLAUDE.md").read_bytes(), custom_rules)

    def test_partial_legacy_ownership_recovers_stock_before_same_version_repair(self):
        self.write(self.skill, b"previous guidance\n")
        edited = self.project / ".agents/skills/new-policy/SKILL.md"
        self.write(edited, b"previous second skill with user edits\r\n")
        record = json.loads(self.old_manifest)
        record.update(deployment="agent-framework", sourceCommit=self.new, skillHashes={})
        record["skills"][".agents/skills"].append("new-policy")
        self.write(self.manifest, json.dumps(record).encode())

        with patch.dict(os.environ, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.autocrlf", GIT_CONFIG_VALUE_0="true"):
            self.git(self.checkout, "pull", "--ff-only")
            self.run_update()

        self.assertEqual(self.skill.read_bytes(), b"new guidance\r\n")
        self.assertEqual(edited.read_bytes(), b"previous second skill with user edits\r\n")
        final_record = json.loads(self.manifest.read_bytes())
        self.assertIn(".agents/skills/policy", final_record["skillFiles"])
        self.assertEqual(final_record["sourceCommit"], self.new)

    def test_resume_requires_public_history_even_with_matching_origin(self):
        self.git(self.checkout, "config", "user.name", "Bailu test")
        self.git(self.checkout, "config", "user.email", "bailu-test@example.invalid")
        self.git(self.checkout, "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "local unpublished commit")
        self.manifest.unlink()
        local = self.git(self.checkout, "rev-parse", "HEAD")
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(SystemExit, "没有可安全快进"):
            bootstrap.resume_checkout(self.project, self.checkout, "gitee")
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), local)

    def test_backup_rotation_keeps_manual_and_recovery_copies(self):
        backups = self.checkout / ".bailu/update-backups"
        backups.mkdir(parents=True)
        manual = backups / "manual"
        manual.mkdir()
        recovery = backups / "beef00112233"
        recovery.mkdir()
        (recovery / "failed").mkdir()
        notices = []
        for value in range(bootstrap.UPDATE_BACKUP_KEEP + 3):
            backup = backups / f"{value:012x}"
            backup.mkdir()
            bootstrap.finish_backup(backup, notices)
        self.assertEqual(len(list(backups.glob("*/bailu-success-v1"))), bootstrap.UPDATE_BACKUP_KEEP)
        self.assertTrue(manual.is_dir())
        self.assertTrue((recovery / "failed").is_dir())
        self.assertEqual(notices, [])

    def test_check_falls_back_without_changing_deployment(self):
        stale = self.remote.parent / "stale"
        self.git(self.project, "clone", self.mirrors["gitee"], str(stale))
        self.git(stale, "reset", "--hard", self.old)
        self.mirrors["github"] = stale.as_uri()
        with patch.object(bootstrap, "deploy_and_check") as deploy:
            with tempfile.TemporaryDirectory() as stage:
                self.assertEqual(bootstrap.update_candidate(self.checkout, self.old, "github", Path(stage) / "git.log"),
                                 (self.new, "gitee"))
            self.run_update(check_only=True)
        deploy.assert_not_called()
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.old)
        self.assertEqual(self.manifest.read_bytes(), self.old_manifest)
        self.assertEqual(self.binary.read_bytes(), b"previous binary")
        self.assertEqual(self.git(self.checkout, "for-each-ref", "refs/bailu"), "")

    def test_promotion_of_a_draft_and_later_snapshot_have_different_notes(self):
        changelog = self.remote / "CHANGELOG.md"
        self.write(changelog, b"## [1.0.0] - 2026-12-11\n\n- Draft.\n")
        draft = self.commit("trial")
        self.write(changelog, b"## [1.0.0] - 2026-12-12\n\n- Release notes.\n")
        tagged = self.commit("publish")
        self.assertIn("- Release notes.", bootstrap.update_notes(self.remote, draft, tagged, "v1.0.0"))
        self.write(self.remote / "knowledge/ecnote/docs/item.md", b"public text")
        snap = self.commit("Update the ECNote policy snapshot")
        notes = bootstrap.update_notes(self.remote, tagged, snap, "v1.0.0（快照 abcd123）")
        self.assertIn("新增 1 篇", notes)
        self.assertNotIn("Release notes", notes)

    def test_update_writes_release_notes_and_check_preserves_the_last_update_report(self):
        self.write(self.remote / "CHANGELOG.md", (
            "# Changelog\n\n## [0.7.0] - 2026-12-08\n\n### Added\n\n- Project knowledge imports.\n"
        ).encode("utf-8"))
        tip = self.commit("publish release notes")
        self.git(self.remote, "tag", "v0.6.0", self.old)
        self.git(self.remote, "tag", "-a", "v0.7.0", tip, "-m", "annotated release")
        other = self.remote.parent / "other-mirror"
        self.git(self.project, "clone", self.mirrors["gitee"], str(other))
        self.git(other, "tag", "--force", "v0.6.0", self.new)
        self.mirrors["github"] = other.as_uri()
        self.assertEqual(self.git(self.checkout, "tag", "--list"), "")
        report = self.project / bootstrap.UPDATE_REPORT
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = bootstrap.run_update(self.project, "gitee", [], False)
        self.assertEqual(status, 0)
        result = report.read_text(encoding="utf-8")
        self.assertTrue(result.startswith("## 更新成功\n"))
        self.assertIn("- 版本：`v0.6.0` → `v0.7.0`", result)
        self.assertIn(f"- 提交：`{self.old[:12]}` → `{tip[:12]}`", result)
        self.assertIn("- 更新来源：gitee", result)
        self.assertIn("#### [0.7.0] - 2026-12-08", result)
        self.assertIn("##### Added\n\n- Project knowledge imports.", result)
        self.assertTrue(output.getvalue().endswith(result))

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = bootstrap.run_update(self.project, "github", [], True)
        self.assertEqual(status, 0)
        self.assertIn("## 未发现可用更新", output.getvalue())
        self.assertIn("- 当前版本：`v0.7.0`", output.getvalue())
        self.assertEqual(report.read_text(encoding="utf-8"), result)

    def test_snapshot_shows_the_release_version_on_shallow_installs(self):
        self.write(self.remote / "CHANGELOG.md", b"# Changes\n\n## [1.0.0] - 2026-12-12\n")
        release = self.commit("release")
        tags = {"gitee": {"v1.0.0": release}}
        self.write(self.remote / "knowledge/ecnote/docs/policy.md", b"Updated record\n")
        snapshot = self.commit("Update the ECNote policy snapshot")
        shallow = self.remote.parent / "shallow"
        self.git(self.project, "clone", "--depth", "1", self.mirrors["gitee"], str(shallow))
        label = bootstrap.version_label(shallow, snapshot, tags, "gitee")
        self.assertTrue(label.startswith("v1.0.0") and "快照" in label, label)
        self.write(self.remote / "AGENTS.md", b"updated rules\n")
        change = self.commit("rule development")
        self.assertEqual(bootstrap.version_label(self.remote, change, tags, "gitee"), change[:12])

    def test_update_uses_selected_commits_updater_without_fetching_again(self):
        source = Path(bootstrap.__file__).read_text(encoding="utf-8")
        successor = source + (
            "\n_original_apply = apply_candidate\n"
            "def apply_candidate(*args, **kwargs):\n"
            "    kwargs['notices'].append('候选更新器已执行')\n"
            "    return _original_apply(*args, **kwargs)\n"
        )
        self.write(self.remote / "scripts/bootstrap.py", successor.encode("utf-8"))
        tip = self.commit("candidate with newer updater")
        output = io.StringIO()
        with (patch.object(bootstrap, "successor_apply", side_effect=AssertionError("updater ran during preview")),
              contextlib.redirect_stdout(output)):
            self.assertEqual(bootstrap.run_update(self.project, "github", [], True), 0)
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.old)
        with (patch.object(bootstrap, "update_candidate", wraps=bootstrap.update_candidate) as discover,
              contextlib.redirect_stdout(output)):
            self.assertEqual(bootstrap.run_update(self.project, "github", [], False), 0)
        discover.assert_called_once()
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), tip)
        self.assertIn("候选更新器已执行", (self.project / bootstrap.UPDATE_REPORT).read_text(encoding="utf-8"))
        unsupported = successor.replace("BAILU_APPLY_PROTOCOL = 1\n", "BAILU_APPLY_PROTOCOL = 2\n", 1)
        self.write(self.remote / "scripts/bootstrap.py", unsupported.encode("utf-8"))
        self.commit("candidate changes updater protocol")
        with contextlib.redirect_stdout(output):
            self.assertEqual(bootstrap.run_update(self.project, "github", [], False), 1)
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), tip)
        self.assertIn("目标版本需要更高版本的更新器", (self.project / bootstrap.UPDATE_REPORT).read_text(encoding="utf-8"))

    def test_failed_update_records_reason_and_nonzero_status(self):
        self.write(self.checkout / "knowledge/handbook/entry.md", b"local edit")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = bootstrap.run_update(self.project, "github", [], False)
        self.assertEqual(status, 1)
        report = (self.project / bootstrap.UPDATE_REPORT).read_text(encoding="utf-8")
        self.assertTrue(report.startswith("## 更新失败\n"))
        self.assertIn("未提交", report)
        self.assertTrue(output.getvalue().endswith(report))
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.old)
        self.assertEqual(self.manifest.read_bytes(), self.old_manifest)

    def test_update_remains_successful_when_host_blocks_scratch_cleanup(self):
        remove_tree = shutil.rmtree

        def guarded_remove_tree(target, *args, **kwargs):
            path = Path(target)
            if path.parent == self.project and path.name.startswith(".bailu-update-"):
                raise PermissionError("SAFE_DELETE_FAIL_CLOSED")
            return remove_tree(target, *args, **kwargs)

        with patch.object(bootstrap.shutil, "rmtree", side_effect=guarded_remove_tree):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                status = bootstrap.run_update(self.project, "github", [], False)
        self.assertEqual(status, 0)
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.new)
        report = (self.project / bootstrap.UPDATE_REPORT).read_text(encoding="utf-8")
        self.assertIn("## 更新成功", report)
        self.assertIn("SAFE_DELETE_FAIL_CLOSED", report)
        self.assertEqual(len(self.git(self.checkout, "worktree", "list").splitlines()), 1)
        with bootstrap.update_lock(self.checkout):
            pass

    def test_in_place_upgrades_leave_user_knowledge_untouched(self):
        project = self.checkout
        record = project / bootstrap.MANIFEST
        self.write(record, b'{"framework":".","deployment":"agent-framework"}')
        policy = project / bootstrap.USER_KNOWLEDGE / "original-policy.md"
        self.write(policy, b"user policy")
        with contextlib.redirect_stdout(io.StringIO()):
            status = bootstrap.run_update(project, "github", [], False)
        self.assertEqual(status, 0)
        self.assertEqual(policy.read_bytes(), b"user policy")
        self.assertEqual(self.git(project, "rev-parse", "HEAD"), self.new)
        self.assertIn("new version with archive", (project / bootstrap.UPDATE_REPORT).read_text(encoding="utf-8"))

    def test_update_preserves_a_project_link_and_a_conflicting_notes_directory(self):
        notes = self.project / ".agents/skills/new-policy/local.md"
        self.write(notes, b"local references")
        custom = self.project / "my-skills/policy"
        self.write(custom / "SKILL.md", b"my local policy")
        linked = self.project / ".workbuddy/skills/policy"
        linked.parent.mkdir(parents=True)
        try:
            linked.symlink_to(custom, target_is_directory=True)
        except OSError:
            self.skipTest("This account cannot create symbolic links")
        self.run_update()
        self.assertTrue(linked.is_symlink())
        self.assertEqual((custom / "SKILL.md").read_bytes(), b"my local policy")
        self.assertEqual(notes.read_bytes(), b"local references")
        self.assertFalse((notes.parent / "SKILL.md").exists())
        self.assertTrue((linked.parent / "new-policy/SKILL.md").is_file())
        self.assertFalse(bootstrap.needs_redeployment(self.project, self.checkout, self.new))
        self.assertFalse(list((self.checkout / ".bailu/update-backups").rglob("local.md")))
        notes.unlink()
        self.assertTrue(bootstrap.needs_redeployment(self.project, self.checkout, self.new))
        self.run_update()
        self.assertTrue((notes.parent / "SKILL.md").is_file())
        self.assertNotIn("skillConflicts", json.loads(self.manifest.read_bytes()))

    def test_upgrade_rejects_sources_that_claim_project_working_data(self):
        self.write(self.remote / "scripts/bootstrap.py", Path(bootstrap.__file__).read_bytes())
        for name in (".bailu/ecnote/index.json", "bailu-workspace/data/input.csv", ".bailu-install.json"):
            with self.subTest(name=name):
                self.write(self.remote / name, b"claimed data")
                self.git(self.remote, "add", "-f", name)
                tip = self.commit("claim a project store")
                with self.assertRaisesRegex(SystemExit, "保留给用户"):
                    bootstrap.verify_update_tree(self.remote, tip)
                if name == ".bailu/ecnote/index.json":
                    # Simulate an old launcher that only protected memory and imported files.
                    with patch.object(bootstrap, "RESERVED_TREE", bootstrap.PROJECT_DATA):
                        with self.assertRaisesRegex(SystemExit, "保留给用户"):
                            self.run_update()
                    self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.old)
                self.git(self.remote, "rm", name)

    def test_upgrade_refuses_incoming_tracked_user_knowledge_directory(self):
        self.write(self.remote / ".BAILU-KNOWLEDGE" / "policy.md", b"incoming data")
        self.commit("claim a reserved directory")
        original = self.project / bootstrap.USER_KNOWLEDGE / "policy.md"
        self.write(original, b"user content")
        with self.assertRaisesRegex(SystemExit, "保留给用户"):
            self.run_update()
        self.assertEqual(original.read_bytes(), b"user content")
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.old)

    def test_in_place_upgrade_refuses_incoming_tracked_project_memory(self):
        self.write(self.checkout / bootstrap.MANIFEST, b'{"framework":".","deployment":"agent-framework"}')
        original = self.checkout / ".bailu-memory" / "memory.json"
        self.write(original, b"user memory")
        self.write(self.remote / ".BAILU-MEMORY" / "memory.json", b"incoming data")
        self.commit("claim project memory")

        with self.assertRaisesRegex(SystemExit, "保留给用户"):
            bootstrap.update(self.checkout, "gitee", [], False)

        self.assertEqual(original.read_bytes(), b"user memory")
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.old)

    def test_comparable_mirrors_choose_newer_commit_even_when_preferred_is_ahead(self):
        older = self.remote.parent / "older"
        self.git(self.project, "clone", self.mirrors["gitee"], str(older))
        self.mirrors["github"] = older.as_uri()
        self.write(self.remote / "knowledge/handbook/entry.md", b"updated handbook\n")
        newest = self.commit("newest version")
        with tempfile.TemporaryDirectory() as stage:
            log = Path(stage) / "git.log"
            self.assertEqual(bootstrap.update_candidate(self.checkout, self.old, "github", log), (newest, "gitee"))
            self.assertEqual(bootstrap.update_candidate(self.checkout, self.old, "gitee", log), (newest, "gitee"))

    def test_equal_mirrors_keep_shallow_checkout_when_current_and_prefer_requested_mirror(self):
        same = self.remote.parent / "same"
        self.git(self.project, "clone", self.mirrors["gitee"], str(same))
        self.git(same, "reset", "--hard", self.old)
        self.git(self.remote, "reset", "--hard", self.old)
        self.mirrors["github"] = same.as_uri()
        with tempfile.TemporaryDirectory() as stage:
            log = Path(stage) / "git.log"
            self.assertIsNone(bootstrap.update_candidate(self.checkout, self.old, "github", log))
            self.assertFalse(log.exists())
            self.assertEqual(self.git(self.checkout, "rev-parse", "--is-shallow-repository"), "true")
            self.git(same, "reset", "--hard", self.new)
            self.git(self.remote, "reset", "--hard", self.new)
            self.assertEqual(bootstrap.update_candidate(self.checkout, self.old, "github", log), (self.new, "github"))

    def test_shallow_update_does_not_download_obsolete_history(self):
        self.git(self.remote, "reset", "--hard", self.old)
        obsolete = self.remote / "retired-asset.bin"
        obsolete.write_bytes(os.urandom(1024 * 1024))
        self.commit("historic release with retired asset")
        historical_blob = self.git(self.remote, "rev-parse", "HEAD:retired-asset.bin")
        obsolete.unlink()
        current = self.commit("previous release without retired asset")
        lightweight = self.project / "lightweight"
        self.git(self.project, "clone", "--depth", "1", self.mirrors["gitee"], str(lightweight))
        self.write(self.remote / "AGENTS.md", b"new project guidance\n")
        self.commit("intermediate upgrade")
        self.write(self.remote / "knowledge/handbook/entry.md", b"new handbook\n")
        latest = self.commit("latest upgrade")

        self.assertEqual(bootstrap.update_candidate(lightweight, current, "gitee", self.project / "git.log"),
                         (latest, "gitee"))
        self.assertEqual(self.git(lightweight, "rev-parse", "--is-shallow-repository"), "true")
        self.assertNotEqual(bootstrap.local_git(lightweight, "cat-file", "-e", historical_blob).returncode, 0)

    def test_unreachable_update_is_a_failure_even_when_another_mirror_is_current(self):
        def advertised_tip(_source, mirror):
            return (self.new if mirror == "github" else self.old), "", {}

        output = io.StringIO()
        with patch.object(bootstrap, "mirror_tip", side_effect=advertised_tip), contextlib.redirect_stdout(output):
            status = bootstrap.run_update(self.project, "github", [], False)
        self.assertEqual(status, 1)
        self.assertIn("更新失败", output.getvalue())
        self.assertIn("github 取回失败", (self.project / bootstrap.UPDATE_REPORT).read_text(encoding="utf-8"))
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.old)
        self.assertEqual(self.manifest.read_bytes(), self.old_manifest)

    def test_current_public_checkout_does_not_fetch_a_known_behind_mirror(self):
        self.git(self.checkout, "pull", "--ff-only")
        tips = {"github": (self.new, "", {}), "gitee": (self.old, "", {})}
        output = io.StringIO()
        with (patch.object(bootstrap, "mirror_tip", side_effect=lambda _source, name: tips[name]),
              patch.object(bootstrap, "fetch_mirror", return_value=("", "gitee 取回超时")) as fetch,
              contextlib.redirect_stdout(output)):
            self.assertIsNone(bootstrap.update_candidate(self.checkout, self.new, "gitee",
                                                        self.project / "git.log", require_public=True))
        fetch.assert_not_called()
        self.assertIn("gitee 镜像落后", output.getvalue())
        self.assertNotIn("无法从本地", output.getvalue())

    def test_a_behind_mirror_alone_cannot_verify_a_public_checkout(self):
        self.git(self.checkout, "pull", "--ff-only")
        tips = {"github": ("", "github 查询分支超时", {}), "gitee": (self.old, "", {})}
        with (patch.object(bootstrap, "mirror_tip", side_effect=lambda _source, name: tips[name]),
              patch.object(bootstrap, "fetch_mirror", return_value=(self.old, "")) as fetch,
              self.assertRaisesRegex(SystemExit, "gitee 镜像落后")):
            bootstrap.update_candidate(self.checkout, self.new, "github", self.project / "git.log",
                                       require_public=True)
        fetch.assert_not_called()

    def test_incomparable_updates_refuse_to_choose_either_mirror(self):
        divergent = self.remote.parent / "divergent"
        self.git(self.project, "clone", self.mirrors["gitee"], str(divergent))
        self.git(divergent, "reset", "--hard", self.old)
        self.write(divergent / "knowledge/handbook/entry.md", b"different next version\n")
        self.git(divergent, "add", ".")
        self.git(divergent, "-c", "user.name=Bailu test", "-c", "user.email=bailu-test@example.invalid", "-c",
                 "commit.gpgsign=false", "commit", "-m", "divergent version")
        other = self.git(divergent, "rev-parse", "HEAD")
        self.mirrors["github"] = divergent.as_uri()
        with self.assertRaises(SystemExit) as error:
            self.run_update(check_only=True)
        self.assertIn(f"github {other[:12]}", str(error.exception))
        self.assertIn(f"gitee {self.new[:12]}", str(error.exception))
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.old)
        self.assertEqual(self.manifest.read_bytes(), self.old_manifest)

    def test_upgrade_preflights_and_retires_the_managed_binary(self):
        memory = self.project / ".bailu-memory" / "project-fact.json"
        self.write(memory, b'{"key":"report style","value":"decision first"}')
        deploy_and_check = bootstrap.deploy_and_check

        def deploy(project, source, directories, *, no_skills=False, hosts=(), groups=(), source_verified=False,
                   source_commit=None):
            self.assertEqual(source_verified, not no_skills)
            if no_skills:
                self.assertEqual(project, source)
                self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.old)
                self.assertEqual(self.git(source, "rev-parse", "HEAD"), self.new)
                self.assertFalse((source / ".bailu/bin").exists())
            else:
                self.assertEqual(project, self.project)
                self.assertEqual(self.git(source, "rev-parse", "HEAD"), self.new)
                self.assertEqual(hosts, ("claude-code", "gemini-cli", "copilot"))
            deploy_and_check(project, source, directories, no_skills=no_skills, hosts=hosts, groups=groups,
                             source_verified=source_verified, source_commit=source_commit)

        with patch.object(bootstrap, "deploy_and_check", side_effect=deploy) as preflight:
            self.run_update(hosts=("claude-code", "gemini-cli", "copilot"))
        self.assertEqual(preflight.call_count, 2)
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.new)
        self.assertEqual(self.skill.read_bytes(), b"my edited skill\n")
        self.assertEqual((self.project / "invoice.txt").read_bytes(), b"business data")
        self.assertEqual(memory.read_bytes(), b'{"key":"report style","value":"decision first"}')
        new_skill = "new-policy/SKILL.md"
        source_skill = self.checkout / "skills/power-trading" / new_skill
        self.assertEqual(source_skill.read_text(encoding="utf-8"), "# New policy skill\n")
        for directory in (".agents/skills", ".claude/skills"):
            self.assertEqual((self.project / directory / new_skill).read_bytes(), source_skill.read_bytes())
        self.assertEqual((self.project / "AGENTS.md").read_bytes(), b"my own project guidance\n")
        for name in ("CLAUDE.md", "GEMINI.md"):
            self.assertIn(b"@bailu-power-trading/AGENTS.md", (self.project / name).read_bytes())
        self.assertTrue((self.project / ".github/copilot-instructions.md").is_file())
        backups = self.checkout / ".bailu/update-backups"
        self.assertTrue(backups.is_dir())
        self.assertEqual(list(backups.rglob(self.exe)), [])
        self.assertFalse(self.binary.exists())
        record = json.loads(self.manifest.read_bytes())
        self.assertEqual(record["deployment"], "agent-framework")
        self.assertNotIn("tool", record)
        self.assertEqual(list(self.project.glob(".bailu-update-*")), [])
        self.assertFalse((self.checkout / ".bailu/update-lock").exists())

    def test_dirty_checkout_is_rejected_before_fetch(self):
        handbook = self.checkout / "knowledge/handbook/entry.md"
        self.write(handbook, b"unsaved local edits\n")
        with patch.object(bootstrap, "update_candidate") as candidate, self.assertRaisesRegex(SystemExit, "未提交"):
            self.run_update()
        candidate.assert_not_called()
        self.assertEqual(handbook.read_bytes(), b"unsaved local edits\n")

    def test_selecting_new_host_at_current_commit_installs_its_adapter(self):
        office = "handout/SKILL.md"
        self.write(self.remote / "skills/office" / office, b"# Office handout\n")
        latest = self.commit("add office group skill")
        self.run_update()
        ordinary = self.project / ".agents/skills/new-policy/SKILL.md"
        self.assertTrue(ordinary.is_file())
        self.run_update(hosts=("workbuddy",), groups=("office",))
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), latest)
        record = json.loads(self.manifest.read_bytes())
        self.assertEqual(record["skillGroups"], ["office"])
        self.assertEqual(record["skills"], {".agents/skills": ["handout"], ".workbuddy/skills": ["handout"]})
        self.assertFalse(ordinary.exists())
        self.assertEqual(self.skill.read_bytes(), b"my edited skill\n")
        self.run_update(hosts=("claude-code",))
        self.assertTrue((self.project / ".claude/skills" / office).is_file())
        self.assertFalse(ordinary.exists())
        self.run_update(groups=("all",))
        self.assertTrue(ordinary.is_file())
        ordinary.unlink()
        ordinary.parent.rmdir()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with patch.object(bootstrap, "candidate_checkout", side_effect=AssertionError("redundant checkout")):
                report = bootstrap.update(self.project, "github", [], False)
            self.assertIn("已修复项目部署", report)
            self.assertIn("已是本次检查可用的版本", bootstrap.update(self.project, "github", [], False))
        self.assertTrue(ordinary.is_file())
        self.assertEqual(json.loads(self.manifest.read_bytes())["sourceCommit"], latest)

    def test_resume_refreshes_old_clean_checkout_before_first_installation(self):
        self.git(self.checkout, "pull", "--ff-only")
        self.manifest.unlink()
        self.write(self.remote / "scripts/deploy.py", b"# deployment with policy diagnosis\n")
        latest = self.commit("recover interrupted installation")
        with contextlib.redirect_stdout(io.StringIO()):
            mirror = bootstrap.resume_checkout(self.project, self.checkout, "gitee")
        self.assertEqual(mirror, "gitee")
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), latest)
        self.assertFalse(self.manifest.exists())
        self.assertEqual((self.project / "invoice.txt").read_bytes(), b"business data")
        self.assertEqual(self.binary.read_bytes(), b"previous binary")

    def test_resume_preserves_dirty_source_and_does_not_fetch(self):
        self.manifest.unlink()
        guidance = self.checkout / "AGENTS.md"
        guidance.write_bytes(b"local instructions")
        with patch.object(bootstrap, "update_candidate") as candidate, self.assertRaisesRegex(SystemExit, "未提交"):
            bootstrap.resume_checkout(self.project, self.checkout, "gitee")
        candidate.assert_not_called()
        self.assertEqual(guidance.read_bytes(), b"local instructions")
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.old)

    def test_resume_rejects_broken_knowledge_before_merging(self):
        self.git(self.checkout, "pull", "--ff-only")
        self.manifest.unlink()
        (self.remote / "knowledge/ecnote/docs/policy.md").unlink()
        self.commit("incomplete next source")

        with self.assertRaisesRegex(SystemExit, "与原文文件不一致"):
            bootstrap.resume_checkout(self.project, self.checkout, "gitee")

        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.new)
        self.assertTrue((self.checkout / "knowledge/ecnote/docs/policy.md").is_file())
        self.assertEqual(list(self.project.glob(".bailu-resume-*")), [])

    def test_upgrade_rejects_a_candidate_with_inconsistent_knowledge_files(self):
        (self.remote / "knowledge/ecnote/docs/policy.md").unlink()
        self.commit("candidate misses the document")
        with self.assertRaisesRegex(SystemExit, "与原文文件不一致"):
            self.run_update()
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.old)
        self.assertEqual(self.manifest.read_bytes(), self.old_manifest)
        self.assertEqual(self.binary.read_bytes(), b"previous binary")

    def test_upgrade_retires_binary_retained_after_application_control_failure(self):
        record = json.loads(self.old_manifest)
        record["retainedTool"] = record.pop("tool")
        record["toolStatus"] = "app-control-blocked"
        self.write(self.manifest, json.dumps(record).encode("utf-8"))

        self.run_update()

        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.new)
        updated = json.loads(self.manifest.read_bytes())
        self.assertEqual(updated["deployment"], "agent-framework")
        self.assertNotIn("retainedTool", updated)
        self.assertFalse(self.binary.exists())

    def test_failed_apply_restores_version_and_deployment(self):
        # Empty host directories opt the next update into that adapter.
        # Keep an existing one but undo the new ones if deployment fails.
        (self.project / ".claude").mkdir()
        private = {".bailu-memory/choice.json": b'{"name":"project"}',
                   ".bailu-knowledge/record/original.md": b"project policy"}
        for name, data in private.items():
            self.write(self.project / name, data)
        legacy = ".pi/extensions/bailu-ask-user.ts"
        extension = self.project / legacy
        self.write(extension, b"previous extension")
        recorded = json.loads(self.old_manifest)
        recorded["files"] = [legacy]
        recorded["hashes"] = {legacy: hashlib.sha256(b"previous extension").hexdigest()}
        retired = self.project / ".agents/skills/retired/SKILL.md"
        self.write(retired, b"old bundle only\n")
        recorded["skills"][".agents/skills"].append("retired")
        self.old_manifest = json.dumps(recorded).encode("utf-8")
        self.write(self.manifest, self.old_manifest)

        def deploy(project, source, directories, *, no_skills=False, hosts=(), groups=(), source_verified=False,
                   source_commit=None):
            if no_skills:
                return
            self.write(self.manifest, b"new deployment record")
            self.write(self.skill, b"broken new copy")
            retired.unlink()
            retired.parent.rmdir()
            extension.unlink()
            self.binary.unlink()
            self.write(project / "CLAUDE.md", b"new rule")
            self.write(project / ".github/copilot-instructions.md", b"new copilot rule")
            self.write(project / ".claude/skills/new-policy/SKILL.md", b"failed skill install")
            self.write(project / ".workbuddy/skills/new-policy/SKILL.md", b"partial deployment")
            raise SystemExit("policy check failed")

        original_rename = Path.rename

        def guarded_rename(path, target):
            if path.is_dir() and path.is_relative_to(self.project / ".agents/skills"):
                raise PermissionError("WinError 5: installed skill directory rename denied")
            return original_rename(path, target)

        with (patch.object(bootstrap, "deploy_and_check", side_effect=deploy),
              patch.object(Path, "rename", guarded_rename),
              self.assertRaisesRegex(SystemExit, "policy check failed")):
            self.run_update(hosts=("claude-code", "copilot", "workbuddy"), groups=("power-trading",))
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.old)
        self.assertEqual(self.manifest.read_bytes(), self.old_manifest)
        self.assertEqual(self.binary.read_bytes(), b"previous binary")
        self.assertEqual(self.skill.read_bytes(), b"my edited skill\n")
        self.assertEqual(retired.read_bytes(), b"old bundle only\n")
        self.assertEqual(extension.read_bytes(), b"previous extension")
        self.assertFalse((self.project / "CLAUDE.md").exists())
        for name, data in private.items():
            self.assertEqual((self.project / name).read_bytes(), data)
        self.assertFalse((self.project / ".workbuddy").exists())
        self.assertFalse((self.project / ".github").exists())
        self.assertTrue((self.project / ".claude").is_dir())
        self.assertFalse((self.project / ".claude/skills").exists())
        self.assertFalse((self.checkout / ".bailu/update-lock").exists())
        backups = list((self.checkout / ".bailu/update-backups").glob("*/failed/CLAUDE.md"))
        self.assertEqual([file.read_bytes() for file in backups], [b"new rule"])

    def test_failed_rollback_restores_other_paths_and_reports_the_blocked_file(self):
        def deploy(project, source, directories, *, no_skills=False, hosts=(), groups=(), source_verified=False,
                   source_commit=None):
            if no_skills:
                return
            self.write(self.manifest, b"new deployment record")
            self.write(self.skill, b"broken new copy")
            raise SystemExit("policy check failed")

        copy_file = shutil.copy2

        def guarded_copy(source, destination, *args, **kwargs):
            if destination == self.manifest:
                raise PermissionError("manifest overwrite denied")
            return copy_file(source, destination, *args, **kwargs)

        with (patch.object(bootstrap, "deploy_and_check", side_effect=deploy),
              patch.object(bootstrap.shutil, "copy2", side_effect=guarded_copy),
              contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO())):
            status = bootstrap.run_update(self.project, "github", [], False)

        self.assertEqual(status, 1)
        self.assertEqual(self.git(self.checkout, "rev-parse", "HEAD"), self.old)
        self.assertEqual(self.skill.read_bytes(), b"my edited skill\n")
        self.assertEqual(self.manifest.read_bytes(), b"new deployment record")
        report = (self.project / bootstrap.UPDATE_REPORT).read_text(encoding="utf-8")
        self.assertIn("policy check failed", report)
        self.assertIn("manifest overwrite denied", report)
        backups = list((self.checkout / ".bailu/update-backups").glob("*/before/.bailu-install.json"))
        self.assertEqual([file.read_bytes() for file in backups], [self.old_manifest])
