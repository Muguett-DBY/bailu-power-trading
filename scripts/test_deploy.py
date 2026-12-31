"""The deployment script: where the skills go, what it writes for the agent,
and that --uninstall takes away what the deployment put and nothing else.

    python -m unittest discover -s scripts -p "test_*.py"
"""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def load():
    spec = importlib.util.spec_from_file_location("deploy", Path(__file__).with_name("deploy.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DeploymentTest(unittest.TestCase):
    def setUp(self):
        self.deploy = load()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        # Match the CLI's resolved project path, including Windows 8.3 aliases.
        self.unresolved_home = Path(temporary.name)
        self.home = self.unresolved_home.resolve()
        self.said = io.StringIO()

    def framework_at(self, folder: Path, skills=("one",)) -> Path:
        """A framework in its smallest form: its rules and its skills."""
        folder.mkdir(parents=True)
        (folder / "AGENTS.md").write_text("# 电力交易框架\n\n规则。\n", encoding="utf-8")
        for name in skills:
            (folder / "skills" / "power-trading" / name).mkdir(parents=True)
            (folder / "skills" / "power-trading" / name / "SKILL.md").write_text(f"---\nname: {name}\n---\n", encoding="utf-8")
        self.deploy.FRAMEWORK = folder
        return folder

    def quietly(self, work, *args, **kwargs):
        """Call a function of the script with what it prints kept out of the test's own output."""
        with contextlib.redirect_stdout(self.said):
            return work(*args, **kwargs)

    def deploy_into(self, project: Path, force=False, with_skills=True, hosts=None, directories=None):
        self.quietly(self.deploy.deploy, project, directories or [], with_skills, force, hosts or [])
        return json.loads((project / self.deploy.MANIFEST).read_text(encoding="utf-8"))

    def test_cli_resolves_the_project_alias_before_installing(self):
        project = self.home / "project"
        framework = self.framework_at(project / "bailu-power-trading")
        script = framework / "scripts/deploy.py"
        script.parent.mkdir()
        script.write_bytes(Path(self.deploy.__file__).read_bytes())
        alias = self.unresolved_home / "project" / ".." / "project"
        result = subprocess.run([sys.executable, str(script), "--project", str(alias), "--host", "workbuddy"],
                                capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((project / ".agents/skills/one/SKILL.md").is_file())
        self.assertTrue((project / ".workbuddy/skills/one/SKILL.md").is_file())
        self.assertFalse((project / ".codebuddy").exists())

    def test_legacy_workbuddy_update_adds_native_skills_and_preserves_project_edits(self):
        project = self.home / "project"
        framework = self.framework_at(project / "bailu-power-trading")
        legacy = self.deploy_into(project, hosts=["codebuddy"])
        legacy.pop("hostLayout", None)
        legacy["sourceCommit"] = "a" * 40
        rule = project / "AGENTS.md"
        rule.write_bytes(b"old managed pointer")
        legacy["hashes"]["AGENTS.md"] = self.deploy.digest_of(rule)
        self.deploy.save_manifest(project / self.deploy.MANIFEST, legacy)
        edited = project / ".codebuddy/skills/one/SKILL.md"
        edited.write_bytes(b"custom instructions")
        (framework / "skills/power-trading/one/SKILL.md").write_bytes(b"new stock")

        current = self.deploy_into(project)
        self.assertEqual(set(current["skills"]), {".agents/skills", ".codebuddy/skills", ".workbuddy/skills"})
        self.assertEqual(edited.read_bytes(), b"custom instructions")
        self.assertEqual((project / ".workbuddy/skills/one/SKILL.md").read_bytes(), b"new stock")
        self.assertIn("官方发布页", rule.read_text(encoding="utf-8"))
        self.assertIsNone(self.deploy.registration_problem(project, legacy["sourceCommit"]))

    def test_codebuddy_only_keeps_its_own_adapter_on_update(self):
        project = self.home / "project"
        self.framework_at(project / "bailu-power-trading")
        self.deploy_into(project, hosts=["codebuddy"])
        self.assertEqual(set(self.deploy_into(project)["skills"]), {".agents/skills", ".codebuddy/skills"})
        self.assertFalse((project / ".workbuddy").exists())

    def test_verify_reports_old_owned_entry_but_respects_user_rules(self):
        project = self.home / "project"
        self.framework_at(project / "bailu-power-trading")
        record = self.deploy_into(project)
        record["sourceCommit"] = "b" * 40
        rule = project / "AGENTS.md"
        rule.write_bytes(b"old stock entry")
        record["hashes"]["AGENTS.md"] = self.deploy.digest_of(rule)
        self.deploy.save_manifest(project / self.deploy.MANIFEST, record)
        self.assertIn("AGENTS.md", self.deploy.registration_problem(project, record["sourceCommit"]) or "")
        rule.write_bytes(b"my local instructions")
        self.assertIsNone(self.deploy.registration_problem(project, record["sourceCommit"]))
        self.deploy_into(project)
        self.assertEqual(rule.read_bytes(), b"my local instructions")

    def test_legacy_bootstrap_records_the_git_commit_it_deployed(self):
        project = self.home / "project"
        framework = self.framework_at(project / "bailu-power-trading")
        scripts = framework / "scripts"
        scripts.mkdir()
        script = scripts / "deploy.py"
        script.write_bytes(Path(self.deploy.__file__).read_bytes())
        (scripts / "bootstrap.py").write_bytes(Path(self.deploy.__file__).with_name("bootstrap.py").read_bytes())

        def git(*args):
            result = subprocess.run(["git", *args], cwd=framework, capture_output=True, text=True, check=True)
            return result.stdout.strip()

        git("init", "--quiet")
        git("remote", "add", "origin", "https://github.com/Muguett-DBY/bailu-power-trading.git")
        git("-c", "user.name=Bailu test", "-c", "user.email=test@example.invalid", "-c",
            "commit.gpgsign=false", "commit", "--quiet", "--allow-empty", "-m", "legacy fixture")
        expected = git("rev-parse", "HEAD")
        env = os.environ.copy()
        env.pop("BAILU_SOURCE_COMMIT", None)
        result = subprocess.run([sys.executable, str(script), "--project", str(project), "--no-tool"],
                                env=env, capture_output=True, encoding="utf-8")

        self.assertEqual(result.returncode, 0, result.stderr)
        record = json.loads((project / self.deploy.MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(record["sourceCommit"], expected)
        self.assertTrue((project / ".agents/skills/one/SKILL.md").is_file())

    def test_legacy_installer_gets_release_notes_once(self):
        project = self.home / "project"
        framework = self.framework_at(project / "bailu-power-trading")
        release = "## [0.7.0] - 2026-12-08\n\n### Added\n\n- Local imports.\n"
        (framework / "CHANGELOG.md").write_text("# Changelog\n\n" + release, encoding="utf-8")
        record = project / self.deploy.MANIFEST
        record.write_text('{"framework":"bailu-power-trading"}', encoding="utf-8")
        self.assertEqual(self.deploy_into(project)["updateReport"], 1)
        self.assertIn("## 更新日志\n\n### [0.7.0]", self.said.getvalue())
        self.said = io.StringIO()
        self.deploy_into(project)
        self.assertNotIn("## 更新日志", self.said.getvalue())

    def test_project_knowledge_cannot_be_selected_as_managed_skills(self):
        project = self.home / "project"
        self.framework_at(project / "bailu-power-trading")
        with self.assertRaisesRegex(SystemExit, "用户知识库"):
            self.deploy_into(project, directories=[".bailu-knowledge/skills"])
        self.assertFalse((project / self.deploy.USER_KNOWLEDGE).exists())
        self.assertFalse((project / self.deploy.MANIFEST).exists())

    def test_project_memory_cannot_be_selected_as_managed_skills(self):
        project = self.home / "project"
        self.framework_at(project / "bailu-power-trading")
        with self.assertRaisesRegex(SystemExit, "项目记忆"):
            self.deploy_into(project, directories=[".bailu-memory/skills"])
        self.assertFalse((project / ".bailu-memory").exists())
        self.assertFalse((project / self.deploy.MANIFEST).exists())

    def test_skills_cannot_be_installed_over_sources_or_private_workspaces(self):
        project = self.home / "project"
        framework = self.framework_at(project / "bailu-power-trading")
        original = framework / "skills/power-trading/one/SKILL.md"
        (project / "notes.md").write_bytes(b"local notes")
        for folder in ("bailu-power-trading/skills/power-trading", "bailu-power-trading/knowledge",
                       ".bailu/ecnote", "bailu-workspace/data", "bailu-power-trading/.git/hooks",
                       ".bailu-install.json", "AGENTS.md/skills", ".github/copilot-instructions.md",
                       ".pi/extensions/bailu-ask-user.ts/mine", "notes.md", "notes.md/mine",
                       "bailu-power-trading/scripts/mine", "bailu-power-trading/analysis"):
            with self.subTest(folder=folder), self.assertRaises(SystemExit):
                self.deploy_into(project, directories=[folder])
        (project / ".github").write_bytes(b"local file")
        with self.assertRaisesRegex(SystemExit, "项目文件路径"):
            self.deploy_into(project, hosts=["copilot"])
        self.assertFalse((project / ".agents").exists())
        self.assertFalse((project / self.deploy.MANIFEST).exists())
        record = self.deploy_into(project)
        record["skills"]["bailu-power-trading/skills/power-trading"] = ["one"]
        self.deploy.save_manifest(project / self.deploy.MANIFEST, record)
        with self.assertRaises(SystemExit):
            self.quietly(self.deploy.uninstall, project)
        self.assertTrue(original.is_file())
        self.assertTrue((project / ".agents/skills/one/SKILL.md").is_file())
        installed = self.deploy_into(framework, hosts=["workbuddy"])
        self.assertEqual(set(installed["skills"]), {".agents/skills", ".workbuddy/skills"})

    def test_skills_go_to_the_common_folder_and_to_each_agent_the_project_uses(self):
        project = self.home / "项目 with spaces"
        (project / ".claude").mkdir(parents=True)
        (project / ".gemini").mkdir()
        folders, rules = self.deploy.deployment_plan(project, [], [], {})
        self.assertEqual(folders, [project / ".agents/skills", project / ".claude/skills"])
        self.assertEqual(rules, ["AGENTS.md", "CLAUDE.md", "GEMINI.md"])
        # Custom folders supplement the portable and autodetected locations.
        folders, _ = self.deploy.deployment_plan(project, ["mine", str(project / "mine")], [], {})
        self.assertEqual(folders, [project / ".agents/skills", project / ".claude/skills", project / "mine"])
        with self.assertRaises(SystemExit) as stopped:
            self.deploy.deployment_plan(project, [str(self.home / "elsewhere")], [], {})
        self.assertIn("必须位于项目文件夹", str(stopped.exception))

    def test_project_rules_point_to_framework_without_binary_paths(self):
        project = self.home / "project"
        self.framework_at(project / "bailu-power-trading")
        names = ["AGENTS.md", "CLAUDE.md"]
        written = self.quietly(self.deploy.rules, project, "bailu-power-trading", {}, names)
        self.assertEqual(written, ["AGENTS.md", "CLAUDE.md"])
        rules = (project / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("bailu-power-trading/AGENTS.md", rules)
        self.assertIn("官方发布页", rules)
        self.assertIn("附件直链", rules)
        self.assertNotIn(".bailu/bin", rules)
        claude = (project / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertEqual(claude.splitlines()[0], "@AGENTS.md")
        self.assertIn("bailu-power-trading/AGENTS.md", claude)
        self.assertNotIn(".bailu/bin", claude)
        (project / "CLAUDE.md").write_text("the project's own notes\n", encoding="utf-8")
        self.assertEqual(self.quietly(self.deploy.rules, project, "bailu-power-trading", {}, names), ["AGENTS.md"])
        self.assertEqual((project / "CLAUDE.md").read_text(encoding="utf-8"), "the project's own notes\n")

    def test_the_framework_is_the_project_itself(self):
        project = self.framework_at(self.home / "clone")
        self.assertEqual(self.quietly(self.deploy.rules, project, ".", {}, ["AGENTS.md", "CLAUDE.md"]), ["CLAUDE.md"])
        claude = (project / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertNotIn("bailu-power-trading", claude)
        self.assertIn("AGENTS.md", claude)
        self.assertNotIn(".bailu/bin", claude)

    def test_named_checkout_defaults_to_itself(self):
        framework = self.framework_at(self.home / "bailu-power-trading")
        self.assertEqual(self.deploy.default_project(), framework)
        self.assertFalse((self.home / "AGENTS.md").exists())

    def test_nested_legacy_install_still_defaults_to_the_recorded_parent(self):
        project = self.home / "project"
        self.framework_at(project / "bailu-power-trading")
        self.deploy_into(project)
        self.assertEqual(self.deploy.default_project(), project)

    def test_redeploy_updates_unchanged_skill_but_keeps_edited_skill(self):
        project = self.home / "project"
        framework = self.framework_at(project / "bailu-power-trading", skills=("one", "two", "three"))
        self.deploy_into(project)
        installed = project / ".agents" / "skills"
        edited = installed / "two" / "local-notes.md"
        edited.write_text("personal instructions", encoding="utf-8")
        updated = framework / "skills" / "power-trading" / "one" / "SKILL.md"
        updated.write_text("# new instructions", encoding="utf-8")
        # Simulate a previous process that refreshed a skill but not its manifest.
        adopted = installed / "three" / "SKILL.md"
        current = framework / "skills" / "power-trading" / "three" / "SKILL.md"
        current.write_text("# refreshed before interruption", encoding="utf-8")
        adopted.write_bytes(current.read_bytes())
        commit = "c" * 40
        self.assertIn("部署记录", self.deploy.registration_problem(project, commit))
        with contextlib.redirect_stdout(self.said):
            self.deploy.deploy(project, [], True, False, [], source_commit=commit)
        self.assertEqual((installed / "one" / "SKILL.md").read_text(encoding="utf-8"), "# new instructions")
        record = json.loads((project / self.deploy.MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(record["skillHashes"][".agents/skills/three"], self.deploy.tree_digest(adopted.parent))
        self.assertIsNone(self.deploy.registration_problem(project, commit))
        adopted.unlink()
        self.assertIn(".agents/skills/three/SKILL.md", self.deploy.registration_problem(project, commit))
        (adopted.parent / "user-reference.txt").write_text("local evidence", encoding="utf-8")
        self.deploy_into(project)
        self.assertFalse(adopted.exists())
        self.assertIsNone(self.deploy.registration_problem(project, commit))
        (adopted.parent / "user-reference.txt").unlink()
        self.assertIn("SKILL.md", self.deploy.registration_problem(project, commit))
        self.deploy_into(project)
        self.assertEqual(adopted.read_bytes(), current.read_bytes())
        self.assertIsNone(self.deploy.registration_problem(project, commit))
        self.quietly(self.deploy.uninstall, project)
        self.assertFalse((installed / "one").exists())
        self.assertEqual(edited.read_text(encoding="utf-8"), "personal instructions")

    def test_plan_skips_equal_copies_and_bytecode_but_preserves_notes(self):
        project = self.home / "project"
        framework = self.framework_at(project / "bailu-power-trading", skills=("bill-review", "other"))
        self.deploy_into(project)
        folder = project / ".agents/skills"
        cache = folder / "bill-review/__pycache__"
        cache.mkdir()
        (cache / "helpers.cpython-311.pyc").write_bytes(b"regenerable")
        record = json.loads((project / self.deploy.MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(list(self.deploy.changing_skill_paths(project, [folder], ["all"], record)), [])
        self.assertEqual(list(self.deploy.changing_skill_paths(project, [folder], ["core"], record)),
                         [".agents/skills/other"])
        (folder / "other/note.md").write_bytes(b"mine")
        (framework / "skills/power-trading/bill-review/SKILL.md").write_bytes(b"new")
        self.quietly(self.deploy.deploy, project, [], True, False, [], groups=["core"])
        self.assertEqual((folder / "bill-review/SKILL.md").read_bytes(), b"new")
        self.assertEqual((folder / "other/note.md").read_bytes(), b"mine")
        self.assertEqual([p.name for p in self.deploy.skills_of(["core", "power-trading"])], ["bill-review", "other"])

    def test_retry_registers_stock_and_repairs_interrupted_skill_refresh(self):
        project = self.home / "project"
        framework = self.framework_at(project / "bailu-power-trading")
        stock = framework / "skills/power-trading/one"
        helper = stock / "helper.py"
        helper.write_text("version = 1", encoding="utf-8")
        commit = "b" * 40
        with patch.object(self.deploy, "save_manifest", side_effect=PermissionError), self.assertRaises(PermissionError):
            self.deploy_into(project)
        installed = project / ".agents/skills/one"
        self.assertTrue((installed / "helper.py").is_file())
        self.assertFalse((project / self.deploy.MANIFEST).exists())
        self.quietly(self.deploy.deploy, project, [], True, False, [], source_commit=commit)
        record = json.loads((project / self.deploy.MANIFEST).read_text(encoding="utf-8"))
        self.assertIn("one", record["skills"][".agents/skills"])
        self.assertIn("AGENTS.md", record["files"])
        self.assertIsNone(self.deploy.registration_problem(project, commit))

        (installed / "helper.py").unlink()
        self.assertIn(".agents/skills/one", self.deploy.registration_problem(project, commit))
        self.quietly(self.deploy.deploy, project, [], True, False, [], source_commit=commit)
        self.assertEqual((installed / "helper.py").read_bytes(), helper.read_bytes())

        helper.write_text("version = 2", encoding="utf-8")
        (stock / "SKILL.md").write_text("# Updated entry", encoding="utf-8")
        (installed / "SKILL.md").write_text("# Updated entry", encoding="utf-8")
        self.assertIn(".agents/skills/one", self.deploy.registration_problem(project, commit))
        self.quietly(self.deploy.deploy, project, [], True, False, [], source_commit=commit)
        self.assertEqual((installed / "helper.py").read_bytes(), helper.read_bytes())
        self.assertIsNone(self.deploy.registration_problem(project, commit))

    def test_failed_file_copy_never_publishes_partial_skill_data(self):
        project = self.home / "project"
        framework = self.framework_at(project / "bailu-power-trading")
        stock = framework / "skills/power-trading/one"
        helper = stock / "helper.py"
        helper.write_text("version = 1", encoding="utf-8")
        installed = project / ".agents/skills/one/helper.py"
        real_copy = self.deploy.shutil.copy2

        def stop_halfway(source, target, **kwargs):
            if Path(source) == helper:
                self.assertEqual(Path(target).parent.parent, installed.parents[1])
                Path(target).write_bytes(b"partial")
                raise KeyboardInterrupt()
            return real_copy(source, target, **kwargs)

        with patch.object(self.deploy.shutil, "copy2", side_effect=stop_halfway), self.assertRaises(KeyboardInterrupt):
            self.deploy_into(project)
        self.assertFalse(installed.exists())
        self.deploy_into(project)
        self.assertEqual(installed.read_text(encoding="utf-8"), "version = 1")

        helper.write_text("version = 2", encoding="utf-8")
        with patch.object(self.deploy.shutil, "copy2", side_effect=stop_halfway), self.assertRaises(KeyboardInterrupt):
            self.deploy_into(project)
        self.assertEqual(installed.read_text(encoding="utf-8"), "version = 1")
        self.deploy_into(project)
        self.assertEqual(installed.read_text(encoding="utf-8"), "version = 2")

    def test_redeploy_removes_only_manifest_owned_legacy_binaries(self):
        project = self.home / "project"
        framework = self.framework_at(project / "bailu-power-trading")
        tool = framework / ".bailu" / "bin" / "bailu.exe"
        tool.parent.mkdir(parents=True)
        tool.write_bytes(b"legacy release tool")
        other = tool.with_name("bailu")
        other.write_bytes(b"unregistered local file")
        local = framework / "tools/bailu/bailu.exe"
        local.parent.mkdir(parents=True)
        local.write_bytes(b"developer's local build")
        memory = project / ".bailu-memory" / "preference.json"
        memory.parent.mkdir()
        memory.write_text('{"key":"report style","value":"decision first"}', encoding="utf-8")
        readme = project / "AGENTS.md"
        readme.write_text("pointer with old binary path", encoding="utf-8")
        earlier = {"framework": framework.name, "tool": tool.relative_to(project).as_posix(),
                   "toolStatus": "available", "toolOrigin": "github.com", "files": ["AGENTS.md"],
                   "hashes": {"AGENTS.md": self.deploy.digest_of(readme)}}
        (project / self.deploy.MANIFEST).write_text(json.dumps(earlier), encoding="utf-8")
        record = self.deploy_into(project)

        self.assertEqual(record["deployment"], "agent-framework")
        self.assertLessEqual({"framework", "skills", "files"}, record.keys())
        self.assertFalse({"tool", "toolStatus", "toolOrigin", "retainedTool"}.intersection(record))
        self.assertIn("bailu-power-trading/AGENTS.md", readme.read_text(encoding="utf-8"))
        self.assertNotIn("binary", readme.read_text(encoding="utf-8"))
        self.assertFalse(tool.exists())
        self.assertEqual(other.read_bytes(), b"unregistered local file")
        self.assertEqual(local.read_bytes(), b"developer's local build")
        self.quietly(self.deploy.uninstall, project)
        self.assertTrue(other.is_file())
        self.assertEqual(memory.read_text(encoding="utf-8"), '{"key":"report style","value":"decision first"}')

    def test_uninstall_removes_a_binary_from_a_legacy_deployment(self):
        project = self.home / "project"
        framework = self.framework_at(project / "bailu-power-trading")
        retired = framework / ".bailu/bin/bailu"
        retired.parent.mkdir(parents=True)
        retired.write_bytes(b"legacy release")
        record = {"framework": framework.name, "retainedTool": retired.relative_to(project).as_posix()}
        (project / self.deploy.MANIFEST).write_text(json.dumps(record), encoding="utf-8")
        self.quietly(self.deploy.uninstall, project)
        self.assertFalse(retired.exists())

    def test_clarification_skill_installs_for_the_projects_agent_directories(self):
        project = self.home / "project"
        self.framework_at(project / "bailu-power-trading", skills=("clarify-request",))
        for directory in (".workbuddy", ".zcode", ".claude"):
            (project / directory).mkdir()
        record = self.deploy_into(project)
        self.assertEqual(set(record["skills"]), {".agents/skills", ".workbuddy/skills", ".zcode/skills", ".claude/skills"})
        for directory in record["skills"]:
            self.assertTrue((project / directory / "clarify-request/SKILL.md").is_file())
        self.assertFalse((project / ".pi").exists())

    def test_selected_hosts_create_only_project_adapters_and_keep_user_rules(self):
        project = self.home / "project"
        self.framework_at(project / "bailu-power-trading", skills=("clarify-request",))
        local_rules = project / "AGENTS.md"
        local_rules.write_bytes(b"existing user rules")
        hosts = self.deploy.HOST_NAMES
        record = self.deploy_into(project, hosts=hosts)
        self.assertEqual(set(record["skills"]), {".agents/skills", *self.deploy.NATIVE_SKILLS.values()})
        self.assertEqual(set(record["files"]), {"CLAUDE.md", "GEMINI.md", ".github/copilot-instructions.md"})
        for name in ("CLAUDE.md", "GEMINI.md"):
            value = (project / name).read_text(encoding="utf-8")
            self.assertEqual(value.splitlines()[:2], ["@AGENTS.md", "@bailu-power-trading/AGENTS.md"])
        for name in record["files"]:
            value = (project / name).read_text(encoding="utf-8")
            for requirement in ("追问", "官方发布页", "附件直链", "待核"):
                self.assertIn(requirement, value)
        self.assertFalse((project / ".pi").exists())
        self.assertFalse((project / ".doubao").exists())
        self.assertEqual(local_rules.read_bytes(), b"existing user rules")
        self.quietly(self.deploy.uninstall, project)
        self.assertEqual(local_rules.read_bytes(), b"existing user rules")
        self.assertFalse((project / ".github/copilot-instructions.md").exists())

    def test_default_portable_install_has_no_unselected_adapters(self):
        project = self.home / "project"
        self.framework_at(project / "bailu-power-trading")
        record = self.deploy_into(project)
        self.assertEqual(list(record["skills"]), [".agents/skills"])
        self.assertEqual(record["files"], ["AGENTS.md"])

    def test_redeploy_archives_the_unchanged_legacy_extension(self):
        project = self.home / "project"
        self.framework_at(project / "bailu-power-trading")
        name = self.deploy.LEGACY_QUESTION_EXTENSION
        target = project / name
        target.parent.mkdir(parents=True)
        target.write_bytes(b"prior deployment")
        settings = project / ".pi" / "settings.json"
        settings.write_bytes(b"{\"local\":true}")
        record = {"framework": "bailu-power-trading", "files": [name],
                  "hashes": {name: self.deploy.digest_of(target)}}
        (project / self.deploy.MANIFEST).write_text(json.dumps(record), encoding="utf-8")

        result = self.deploy_into(project, with_skills=False)
        self.assertNotIn(name, result["files"])
        self.assertNotIn(name, result["hashes"])
        self.assertFalse(target.exists())
        backup, original = next(iter(result["backups"].items()))
        self.assertEqual(original, name)
        self.assertEqual((project / backup).read_bytes(), b"prior deployment")
        self.assertEqual(settings.read_bytes(), b"{\"local\":true}")

    def test_redeploy_and_uninstall_preserve_edited_or_unowned_legacy_extensions(self):
        name = self.deploy.LEGACY_QUESTION_EXTENSION
        for case, files, hashes in (("edited", [name], {name: hashlib.sha256(b"original").hexdigest()}),
                                    ("hashless", [name], {}), ("unowned", [], {})):
            with self.subTest(case=case):
                project = self.home / case
                self.framework_at(project / "bailu-power-trading")
                target = project / name
                target.parent.mkdir(parents=True)
                target.write_bytes(b"project-owned extension")
                record = {"framework": "bailu-power-trading", "files": files, "hashes": hashes}
                (project / self.deploy.MANIFEST).write_text(json.dumps(record), encoding="utf-8")
                result = self.deploy_into(project)
                self.assertNotIn(name, result["files"])
                self.assertNotIn(name, result["hashes"])
                self.quietly(self.deploy.uninstall, project)
                self.assertEqual(target.read_bytes(), b"project-owned extension")

    def test_uninstall_understands_an_older_manifest_with_unchanged_legacy_file(self):
        project = self.home / "project"
        self.framework_at(project / "bailu-power-trading")
        name = self.deploy.LEGACY_QUESTION_EXTENSION
        target = project / name
        target.parent.mkdir(parents=True)
        target.write_bytes(b"prior deployment")
        other = target.with_name("another-extension.ts")
        other.write_bytes(b"another extension")
        record = {"framework": "bailu-power-trading", "files": [name],
                  "hashes": {name: self.deploy.digest_of(target)}}
        (project / self.deploy.MANIFEST).write_text(json.dumps(record), encoding="utf-8")
        self.quietly(self.deploy.uninstall, project)
        self.assertFalse(target.exists())
        self.assertEqual(other.read_bytes(), b"another extension")


    def test_uninstall_refuses_an_escaping_path_before_deleting_any_installation_files(self):
        project = self.home / "project"
        self.framework_at(project / "bailu-power-trading")
        self.deploy_into(project)
        manifest = project / self.deploy.MANIFEST
        record = json.loads(manifest.read_text(encoding="utf-8"))
        record["files"].append("../other.txt")
        manifest.write_text(json.dumps(record), encoding="utf-8")
        other = self.home / "other.txt"
        other.write_text("keep", encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.quietly(self.deploy.uninstall, project)
        self.assertTrue(other.is_file())
        self.assertTrue(manifest.is_file())
        self.assertTrue((project / ".agents" / "skills" / "one" / "SKILL.md").is_file())

    def test_a_second_run_keeps_the_record_so_that_uninstall_removes_what_the_first_put(self):
        project = self.home / "project"
        project.mkdir()
        self.framework_at(project / "bailu-power-trading")
        first = self.deploy_into(project)
        self.assertEqual(first["skills"], {".agents/skills": ["one"]})
        second = self.deploy_into(project)
        self.assertEqual(second["skills"], first["skills"], "a skill left alone must stay recorded")
        # The second run reads as a deployment that is in place, not as one that copied nothing.
        self.assertIn("技能：1 个 → .agents/skills", self.said.getvalue().rsplit("部署完成", 1)[1])
        self.quietly(self.deploy.uninstall, project)
        self.assertFalse((project / ".agents" / "skills" / "one").exists())
        self.assertFalse((project / "AGENTS.md").exists() or (project / "CLAUDE.md").exists())
        self.assertFalse((project / self.deploy.MANIFEST).exists())
        self.assertTrue((project / "bailu-power-trading" / "AGENTS.md").exists(), "the framework folder itself stays")

    def test_owned_skills_refresh_without_directory_renames(self):
        project = self.home / "project"
        framework = self.framework_at(project / "bailu-power-trading")
        skill = framework / "skills/power-trading/one"
        (skill / "old.txt").write_bytes(b"retired")
        self.deploy_into(project, hosts=["workbuddy"])
        copies = [project / entry / "one" for entry in (".agents/skills", ".workbuddy/skills")]
        identities = [folder.stat().st_ino for folder in copies]
        (skill / "old.txt").unlink()
        (skill / "new").mkdir()
        (skill / "new/example.txt").write_bytes(b"replacement")
        (skill / "SKILL.md").write_bytes(b"new skill")
        rename = Path.rename

        def deny_directory_rename(path, destination):
            if path.is_dir():
                raise PermissionError(5, "directory rename blocked", path)
            return rename(path, destination)

        with patch.object(Path, "rename", deny_directory_rename):
            record = self.deploy_into(project)

        self.assertEqual([folder.stat().st_ino for folder in copies], identities)
        self.assertIn("技能：1 个 → .agents/skills（1）、.workbuddy/skills（1）", self.said.getvalue())
        for folder in copies:
            self.assertEqual((folder / "SKILL.md").read_bytes(), b"new skill")
            self.assertEqual((folder / "new/example.txt").read_bytes(), b"replacement")
            self.assertFalse((folder / "old.txt").exists())
            self.assertEqual(record["skillHashes"][folder.relative_to(project).as_posix()],
                             self.deploy.tree_digest(folder))

    def test_uninstall_leaves_a_skill_of_the_projects_own_also_in_another_agents_folder(self):
        project = self.home / "project"
        (project / ".claude" / "skills" / "pdf").mkdir(parents=True)
        (project / ".claude" / "skills" / "pdf" / "OWN.txt").write_text("the user's own\n", encoding="utf-8")
        self.framework_at(project / "bailu-power-trading", skills=("pdf", "one"))
        record = self.deploy_into(project)
        self.assertEqual(record["skills"], {".agents/skills": ["one", "pdf"], ".claude/skills": ["one"]})
        record["sourceCommit"] = "e" * 40
        self.deploy.save_manifest(project / self.deploy.MANIFEST, record)
        self.assertIsNone(self.deploy.registration_problem(project, record["sourceCommit"]))
        self.assertIn("技能 pdf 在 .claude/skills 已存在，没有覆盖。", self.said.getvalue())
        self.quietly(self.deploy.uninstall, project)
        self.assertEqual((project / ".claude" / "skills" / "pdf" / "OWN.txt").read_text(encoding="utf-8"), "the user's own\n")
        self.assertFalse((project / ".claude" / "skills" / "one").exists())
        self.assertFalse((project / ".agents" / "skills" / "pdf").exists())

    def test_force_keeps_what_was_there_under_another_name(self):
        project = self.home / "project"
        (project / ".agents" / "skills" / "one").mkdir(parents=True)
        (project / ".agents" / "skills" / "one" / "OWN.txt").write_text("before\n", encoding="utf-8")
        self.framework_at(project / "bailu-power-trading")
        record = self.deploy_into(project, force=True)
        self.assertEqual((project / ".agents" / "skills" / "one" / "SKILL.md").exists(), True)
        backup, original = next(iter(record["backups"].items()))
        self.assertEqual(original, ".agents/skills/one")
        self.assertFalse((project / backup).is_relative_to(project / ".agents" / "skills"))
        self.assertEqual((project / backup / "OWN.txt").read_text(encoding="utf-8"), "before\n")
        self.quietly(self.deploy.uninstall, project)
        self.assertTrue((project / backup / "OWN.txt").exists(), "the backup outlives the uninstall")
        self.assertIn("one.before-bailu", self.said.getvalue())

    def test_the_record_of_the_first_release_is_still_understood(self):
        project = self.home / "project"
        framework = self.framework_at(project / "bailu-power-trading")
        (project / ".agents" / "skills" / "one").mkdir(parents=True)
        managed = project / ".agents" / "skills" / "one" / "SKILL.md"
        managed.write_bytes((framework / "skills/power-trading/one/SKILL.md").read_bytes())
        (project / "AGENTS.md").write_text("written once\n", encoding="utf-8")
        (project / self.deploy.MANIFEST).write_text(json.dumps({"skills": ["one"], "skillsDirs": [".agents/skills"], "files": ["AGENTS.md"]}), encoding="utf-8")
        self.quietly(self.deploy.uninstall, project)
        self.assertFalse((project / ".agents" / "skills" / "one").exists())
        self.assertEqual((project / "AGENTS.md").read_text(encoding="utf-8"), "written once\n")

    def test_uninstall_preserves_edits_when_an_old_record_has_no_hashes(self):
        project = self.home / "project"
        self.framework_at(project / "bailu-power-trading")
        record = self.deploy_into(project)
        record.pop("hashes")
        record.pop("skillHashes")
        (project / self.deploy.MANIFEST).write_text(json.dumps(record), encoding="utf-8")
        rule = project / "AGENTS.md"
        skill = project / ".agents" / "skills" / "one" / "SKILL.md"
        rule.write_bytes(b"project-owned rule")
        skill.write_bytes(b"edited skill")

        self.quietly(self.deploy.uninstall, project)

        self.assertEqual(rule.read_bytes(), b"project-owned rule")
        self.assertEqual(skill.read_bytes(), b"edited skill")
        self.assertFalse((project / self.deploy.MANIFEST).exists())


    def test_deploying_from_outside_the_project_is_refused(self):
        project = self.home / "project"
        project.mkdir()
        self.framework_at(self.home / "elsewhere")
        with self.assertRaises(SystemExit) as stopped:
            self.quietly(self.deploy.deploy, project, [], True, False, [])
        self.assertIn("不在要工作的项目文件夹里", str(stopped.exception))

    def test_a_framework_without_rules_is_refused(self):
        project = self.home / "project"
        framework = self.framework_at(project / "bailu-power-trading")
        (framework / "AGENTS.md").unlink()
        with self.assertRaises(SystemExit) as stopped:
            self.quietly(self.deploy.deploy, project, [], True, False, [])
        self.assertIn("框架不完整", str(stopped.exception))


if __name__ == "__main__":
    unittest.main()
