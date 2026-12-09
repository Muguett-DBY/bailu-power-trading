"""Install Bailu's project rules and skills for the current agent.

Use the framework checkout's Markdown, knowledge files and Python sources
from the project itself. Run --uninstall to remove files owned by deployment.
"""

import argparse
import filecmp
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path

FRAMEWORK = Path(__file__).resolve().parent.parent
MANIFEST = ".bailu-install.json"
USER_KNOWLEDGE = ".bailu-knowledge"
PROJECT_DATA = {USER_KNOWLEDGE, ".bailu-memory"}
SKILL_GROUPS = ("power-trading", "office", "design", "data")
COMMON_SKILLS = ".agents/skills"
NATIVE_SKILLS = {
    "claude-code": ".claude/skills",
    "workbuddy": ".codebuddy/skills",
    "zcode": ".zcode/skills",
    "windsurf": ".windsurf/skills",
    "trae": ".trae/skills",
    "qoder": ".qoder/skills",
    "kiro": ".kiro/skills",
    "cline": ".cline/skills",
}
NATIVE_RULES = {
    "claude-code": "CLAUDE.md",
    "gemini-cli": "GEMINI.md",
    "copilot": ".github/copilot-instructions.md",
}
STANDARD_HOSTS = {
    "antigravity", "codex", "cursor", "devin", "doubao-work", "generic", "opencode", "pi", "qwen-code",
}
HOST_NAMES = sorted(STANDARD_HOSTS | NATIVE_SKILLS.keys() | NATIVE_RULES.keys())
RULE_FILES = {"AGENTS.md", *NATIVE_RULES.values()}
LEGACY_QUESTION_EXTENSION = ".pi/extensions/bailu-ask-user.ts"


def inside(project: Path, target: Path) -> Path:
    resolved = target.resolve()
    if resolved == project or not resolved.is_relative_to(project):
        raise SystemExit(f"文件必须位于项目文件夹 {project} 内：{target}")
    for path in (target, resolved):
        if path.is_relative_to(project) and path != project:
            if path.relative_to(project).parts[0].casefold() in PROJECT_DATA:
                raise SystemExit(f"框架部署不能写入用户知识库或项目记忆：{target}")
    return target


def deployment_plan(project: Path, given: list[str], hosts: list[str], earlier: dict) -> tuple[list[Path], list[str]]:
    """Use portable skills and add project-local adapters only for active hosts."""
    selected = set(hosts)
    requested = [inside(project, project / folder).resolve() for folder in [*installed_skills(earlier), *given]]
    for host, folder in NATIVE_SKILLS.items():
        native = project / folder
        if native.parent.is_dir() or native.resolve() in requested:
            selected.add(host)
    # The old installer put CLAUDE.md in every workspace. Only a user-owned
    # CLAUDE.md (or the actual .claude folder) opts a workspace into that adapter.
    for host, name in NATIVE_RULES.items():
        if (project / name).is_file() and name not in earlier.get("files", []):
            selected.add(host)
    if (project / ".gemini").is_dir():
        selected.add("gemini-cli")
    folders = [inside(project, project / COMMON_SKILLS).resolve()]
    folders.extend(inside(project, project / folder).resolve() for host, folder in NATIVE_SKILLS.items() if host in selected)
    rules = ["AGENTS.md", *(name for host, name in NATIVE_RULES.items() if host in selected or name in earlier.get("files", []))]
    for name in rules:
        inside(project, project / name)
    return list(dict.fromkeys([*folders, *requested])), rules


def skills_of(groups=("all",), *, source: Path | None = None) -> list[Path]:
    return [entry.parent for group in (SKILL_GROUPS if "all" in groups else groups)
            for entry in sorted(((source or FRAMEWORK) / "skills" / group).glob("*/SKILL.md")) if entry.is_file()]


def selected_groups(requested: list[str], earlier: dict) -> list[str]:
    groups = requested or earlier.get("skillGroups", ["all"])
    if not isinstance(groups, list) or not groups or any(group not in (*SKILL_GROUPS, "all") for group in groups):
        raise SystemExit("部署记录中的技能组无效，请使用 --skill-group 选择技能组。")
    return ["all"] if "all" in groups else list(dict.fromkeys(groups))


def backup_path(project: Path, target: Path) -> Path:
    folder = inside(project, FRAMEWORK / ".bailu" / "skill-backups" / target.parent.relative_to(project))
    folder.mkdir(parents=True, exist_ok=True)
    backup = folder / (target.name + ".before-bailu")
    count = 1
    while backup.exists() or backup.is_symlink():
        count += 1
        backup = folder / f"{target.name}.before-bailu-{count}"
    return backup


def check_backup_entries(directory: str, names: list[str]) -> tuple:
    if os.name == "nt":
        for name in names:
            entry = Path(directory) / name
            if entry.lstat().st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT:
                raise OSError(f"技能备份包含 Windows 目录联接，请先处理：{entry}")
    return ()


def rules(project: Path, framework: str, hashes: dict, selected: list[str]) -> list:
    """Write the framework pointer and preserve the project's own rules."""
    own = framework == "."
    where = "AGENTS.md" if own else framework + "/AGENTS.md"
    pointer = f"- 先读 `{where}`，按其中的规则和任务入口工作。\n"
    written = []
    for name in selected:
        target = inside(project, project / name)
        if name == "AGENTS.md" and own:
            continue
        if name == "AGENTS.md" and not own:
            text = f"# 电力交易框架\n\n本项目装有 Bailu 电力交易框架。\n\n{pointer}"
        elif name in ("CLAUDE.md", "GEMINI.md"):
            # Import the project's rules and the framework directly. The
            # project's existing AGENTS.md may be intentionally left untouched.
            text = "@AGENTS.md\n" if own else f"@AGENTS.md\n@{where}\n"
        else:
            text = pointer
        if target.exists():
            current = target.read_bytes()
            if current == text.encode():
                continue
            if hashes.get(name) != hashlib.sha256(current).hexdigest():
                existing = current.decode("utf-8", errors="replace")
                follows_agents = name != "AGENTS.md" and "@AGENTS.md" in existing and (
                    (project / "AGENTS.md").is_file() and where in (project / "AGENTS.md").read_text(encoding="utf-8", errors="replace")
                )
                if not own and where not in existing and not follows_agents:
                    print(f"{name} 已存在，没有改动它。请在其中加一行，让 agent 先读 {where}。")
                continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        written.append(name)
    return written


def installed_skills(record: dict) -> dict:
    skills = record.get("skills", {})
    if isinstance(skills, list):
        directories = [record["skillsDir"]] if "skillsDir" in record else record.get("skillsDirs", [])
        return {folder: skills for folder in directories}
    return skills


def legacy_ownership(record: dict, source: Path) -> dict:
    """Recover the original digests for deployments that predate ownership hashes."""
    ownership = {}
    if "skillHashes" not in record:
        installed = installed_skills(record)
        names = {name for registered in installed.values() for name in registered}
        bundled = {skill.name: tree_digest(skill) for skill in skills_of(source=source) if skill.name in names}
        if bundled:
            ownership["skillHashes"] = {f"{directory}/{name}": bundled[name] for directory, names in installed.items()
                                        for name in names if name in bundled}
    if "skillsDir" in record and "hashes" not in record:
        framework = record.get("framework", ".")
        subject = ("本项目就是 Bailu 电力交易框架。先完整读 `AGENTS.md`" if framework == "."
                   else f"本项目装有 Bailu 电力交易框架。先完整读 `{framework}/AGENTS.md`")
        pointer = "# 电力交易框架\n\n" + subject + "，之后在这个项目里一直遵守它；其中说明了 bailu 工具的用法和技能清单。\n"
        templates = {"AGENTS.md": pointer, "CLAUDE.md": "@AGENTS.md\n\n" + pointer}
        ownership["hashes"] = {name: hashlib.sha256(templates[name].encode()).hexdigest()
                               for name in record.get("files", []) if name in templates}
    return ownership


def registration_problem(project: Path, source_commit: str) -> str | None:
    """Check the deployed generation and its registered entry points."""
    manifest = inside(project, project / MANIFEST)
    if not manifest.is_file():
        return f"缺少部署记录：{MANIFEST}"
    record = json.loads(manifest.read_text(encoding="utf-8"))
    if (not FRAMEWORK.is_relative_to(project) or record.get("deployment") != "agent-framework"
            or record.get("framework") != FRAMEWORK.relative_to(project).as_posix()
            or record.get("sourceCommit") != source_commit):
        return "部署记录还未对应当前框架提交。"
    for name in record.get("files", []):
        if not inside(project, project / name).is_file():
            return f"缺少已登记的项目规则：{name}"
    active = {skill.name for skill in skills_of(selected_groups([], record))}
    for directory, names in installed_skills(record).items():
        folder = inside(project, project / directory)
        for name in names:
            if name not in active:
                continue
            entry = skill_target(project, folder, name) / "SKILL.md"
            if not entry.is_file():
                return f"缺少已登记的技能入口：{entry.relative_to(project).as_posix()}"
    return None


def skill_target(project: Path, folder: Path, name: str) -> Path:
    if not name or Path(name).name != name or name in (".", ".."):
        raise SystemExit(f"部署记录中的技能名称无效：{name}")
    return inside(project, folder / name)


def retire_skills(project: Path, folder: Path, installed: list[str], active: set[str], hashes: dict) -> list[str]:
    kept = []
    for name in installed:
        if name in active:
            kept.append(name)
            continue
        target = skill_target(project, folder, name)
        relative = target.relative_to(project).as_posix()
        expected = hashes.pop(relative, None)
        if unchanged_skill(target, expected):
            shutil.rmtree(target)
            print(f"已取消安装 {relative}。")
        elif target.exists() or target.is_symlink():
            print(f"已保留项目中的 {relative}。")
    return kept


def unchanged_skill(target: Path, expected: str | None) -> bool:
    return bool(expected and target.is_dir() and not target.is_symlink() and tree_digest(target) == expected)


def owned_legacy_question_extension(project: Path, record: dict) -> Path | None:
    name = LEGACY_QUESTION_EXTENSION
    expected = record.get("hashes", {}).get(name)
    if not expected or name not in record.get("files", []):
        return None
    target = project / name
    if (not target.is_symlink() and target.is_file() and target.resolve().is_relative_to(project)
            and digest_of(target) == expected):
        return target
    return None


def owned_legacy_binaries(project: Path, record: dict) -> list[Path]:
    directory = FRAMEWORK / ".bailu" / "bin"
    registered = {record.get("tool"), record.get("retainedTool")}
    targets = [directory / name for name in ("bailu", "bailu.exe")]
    return [path for path in targets if path.relative_to(project).as_posix() in registered
            and path.resolve() == path and path.is_file()]


def remove_skill_entry(path: Path) -> None:
    if path.is_symlink() or not path.is_dir():
        path.unlink(missing_ok=True)
    elif path.resolve() != path:
        path.rmdir()
    else:
        shutil.rmtree(path)


def refresh_skill(source: Path, target: Path) -> None:
    """Refresh a managed directory without moving the directory itself."""
    if target.is_symlink() or (target.exists() and (not target.is_dir() or target.resolve() != target)):
        remove_skill_entry(target)
    if not target.exists():
        shutil.copytree(source, target, symlinks=True)
        return
    remaining = {os.path.normcase(path.name): path for path in target.iterdir()}
    for path in source.iterdir():
        old = remaining.pop(os.path.normcase(path.name), None)
        destination = target / path.name
        if old is not None and old.name != path.name:
            remove_skill_entry(old)
        if not path.is_symlink() and path.is_dir():
            refresh_skill(path, destination)
            continue
        if destination.is_symlink() or destination.is_dir() or path.is_symlink():
            remove_skill_entry(destination)
        if not destination.exists() or not filecmp.cmp(path, destination, shallow=False):
            shutil.copy2(path, destination, follow_symlinks=False)
    for path in remaining.values():
        remove_skill_entry(path)


def matches_bundled_subset(source: Path, target: Path) -> bool:
    if not source.is_dir() or target.resolve() != target:
        return False
    for path in target.iterdir():
        bundled = source / path.name
        if path.is_symlink() or bundled.is_symlink():
            return False
        if path.is_dir():
            if not matches_bundled_subset(bundled, path):
                return False
        elif not bundled.is_file() or not filecmp.cmp(path, bundled, shallow=False):
            return False
    return True


def copy_skills(project: Path, folders: list, manifest: dict, force: bool, *, reselect: bool) -> None:
    sources = [(skill, tree_digest(skill)) for skill in skills_of(manifest["skillGroups"])]
    active = {skill.name for skill, _ in sources}
    for folder in folders:
        folder.mkdir(parents=True, exist_ok=True)
        named = folder.relative_to(project).as_posix()
        installed = manifest["skills"].get(named, [])
        if reselect:
            installed = retire_skills(project, folder, installed, active, manifest["skillHashes"])
        for skill, digest in sources:
            target = skill_target(project, folder, skill.name)
            relative = target.relative_to(project).as_posix()
            occupied = target.exists() or target.is_symlink()
            owned = False
            if occupied:
                found = tree_digest(target) if target.is_dir() and not target.is_symlink() else None
                previous = manifest["skillHashes"].get(relative, digest)
                owned = skill.name in installed and found is not None and found == previous
                # A legacy updater may have replaced the complete skill but
                # stopped before recording the new digest.
                if skill.name in installed and found == digest:
                    manifest["skillHashes"][relative] = digest
                    continue
                if (not owned and skill.name in installed and found is not None
                        and not (target / "SKILL.md").exists() and matches_bundled_subset(skill, target)):
                    owned = True
                if not owned and not force:
                    print(f"技能 {skill.name} 在 {named} 已存在，没有覆盖。")
                    continue
            if occupied and not owned:
                backup = backup_path(project, target)
                if target.is_dir() and not target.is_symlink():
                    if target.resolve() != target:
                        raise OSError(f"技能备份路径指向其他位置：{target}")
                    shutil.copytree(target, backup, symlinks=True, ignore=check_backup_entries)
                else:
                    shutil.copy2(target, backup, follow_symlinks=False)
                saved = backup.relative_to(project).as_posix()
                manifest["backups"][saved] = relative
                print(f"{relative} 原有的内容已备份到 {saved}。")
            refresh_skill(skill, target)
            if skill.name not in installed:
                installed.append(skill.name)
            manifest["skillHashes"][relative] = digest
        if installed:
            manifest["skills"][named] = installed
        else:
            manifest["skills"].pop(named, None)


def legacy_upgrade_notes(earlier: dict) -> str:
    """Show the current release notes once to updaters predating the report."""
    changelog = FRAMEWORK / "CHANGELOG.md"
    if (not earlier or earlier.get("updateReport") or os.environ.get("BAILU_BOOTSTRAP_UPDATE_REPORT")
            or not changelog.is_file()):
        return ""
    sections = changelog.read_text(encoding="utf-8").split("\n## ")[1:]
    return next((section.strip() for section in sections if section.startswith("[")
                 and "] - " in section.split("\n", 1)[0]), "")


def clean_temporary(path: Path) -> None:
    try:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    except (OSError, RuntimeError) as error:
        print(f"临时文件清理未完成，已留在 {path}。{error}", file=sys.stderr)


def save_manifest(record: Path, manifest: dict) -> None:
    stream = tempfile.NamedTemporaryFile(mode="w", dir=record.parent, prefix=".bailu-install-",
                                         suffix=".tmp", encoding="utf-8", newline="\n", delete=False)
    pending = Path(stream.name)
    try:
        with stream:
            stream.write(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        pending.replace(record)
    except (OSError, KeyboardInterrupt):
        clean_temporary(pending)
        raise


def deploy(project: Path, requested: list[str], with_skills: bool, force: bool, hosts: list[str], *, groups=(),
           source_commit: str | None = None) -> None:
    if not (FRAMEWORK / "AGENTS.md").is_file():
        raise SystemExit("框架不完整：找不到 AGENTS.md。请重新获取整个仓库。")
    if not FRAMEWORK.is_relative_to(project):
        raise SystemExit(f"框架不在要工作的项目文件夹里（{project}）。请先把框架克隆或复制到项目里，再在框架目录中运行本脚本。")
    framework = "." if FRAMEWORK == project else FRAMEWORK.relative_to(project).as_posix()
    record = inside(project, project / MANIFEST)
    # What an earlier run put there is kept track of: a skill left alone now is
    # still removed by --uninstall.
    earlier = json.loads(record.read_text(encoding="utf-8")) if record.is_file() else {}
    if earlier.get("framework", framework) != framework:
        raise SystemExit("部署记录指向另一份框架。请先从原框架目录卸载。")
    previous_update_notes = legacy_upgrade_notes(earlier)
    skills, rule_files = deployment_plan(project, requested, hosts, earlier)
    if not earlier and framework != ".":
        # The framework was cloned into a folder that is somebody's already: say what will be written there.
        others = [entry.name for entry in project.iterdir() if entry.name not in (FRAMEWORK.name, MANIFEST)]
        if others:
            written = [folder.relative_to(project).as_posix() for folder in skills if with_skills]
            written += [name for name in rule_files if not (project / name).exists()]
            written += [framework + "/.bailu", MANIFEST]
            print(f"注意：{project} 里已经有 {len(others)} 项别的东西，不会改动它们。部署只写入：" + "、".join(written))
    manifest = {"deployment": "agent-framework", "framework": framework, "updateReport": 1,
                "skillGroups": selected_groups(list(groups), earlier), "skills": installed_skills(earlier),
                "skillHashes": earlier.get("skillHashes", {}), "backups": earlier.get("backups", {})}
    commit = source_commit or earlier.get("sourceCommit")
    if commit:
        manifest["sourceCommit"] = commit
    binaries = owned_legacy_binaries(project, earlier)
    if with_skills:
        copy_skills(project, skills, manifest, force, reselect=bool(groups))
    previous_hashes = earlier.get("hashes", {})
    written = rules(project, framework, previous_hashes, rule_files)
    # A rule file an earlier run wrote and this one left in place is still the deployment's.
    manifest["files"] = written + [name for name in earlier.get("files", [])
                                   if name != LEGACY_QUESTION_EXTENSION and name not in written and (project / name).is_file()]
    # What each rule file held when it was written: one changed since is the user's by then.
    manifest["hashes"] = {name: digest for name, digest in previous_hashes.items() if name in manifest["files"]}
    for name in written:
        manifest["hashes"][name] = digest_of(project / name)
    legacy = owned_legacy_question_extension(project, earlier)
    backup = None
    stage = Path(tempfile.mkdtemp(dir=project, prefix=".bailu-retired-")) if binaries else None
    staged_binaries = []
    try:
        if legacy is not None:
            backup = legacy.rename(backup_path(project, legacy))
            manifest["backups"][backup.relative_to(project).as_posix()] = LEGACY_QUESTION_EXTENSION
        for binary in binaries:
            staged_binaries.append((binary, binary.rename(stage / binary.name)))
        save_manifest(record, manifest)
    except (OSError, KeyboardInterrupt):
        for original, staged in staged_binaries:
            staged.rename(original)
        if backup is not None:
            backup.rename(legacy)
        if stage is not None:
            clean_temporary(stage)
        raise
    if stage is not None:
        clean_temporary(stage)
    if backup is not None:
        print(f"旧提问扩展已退出加载目录，备份位于 {backup.relative_to(project).as_posix()}。")
    if binaries:
        print("已移除旧部署管理的本机工具：" + "、".join(path.relative_to(project).as_posix() for path in binaries))
    print("部署完成。以下都在项目文件夹内，没有安装任何全局的东西：")
    print(f"  框架：{framework}")
    print("  技能组：" + "、".join(manifest["skillGroups"]))
    count = len({name for names in manifest["skills"].values() for name in names})
    if with_skills and count:
        directories = "、".join(f"{path}（{len(names)}）" for path, names in manifest["skills"].items())
        print(f"  技能：{count} 个 → {directories}")
    else:
        print("  技能：没有复制（--no-skills）" if not with_skills else "  技能：项目里都已有了，这次没有新复制")
    for name in manifest["files"]:
        print(f"  规则：{name}")
    print(f"卸载：\"{sys.executable}\" scripts/deploy.py --uninstall --project \"{project}\"（框架文件夹本身保留）")
    if previous_update_notes:
        notes = previous_update_notes.replace("\n### ", "\n#### ")
        print(f"\n## 更新日志\n\n### {notes}")


def uninstall(project: Path) -> None:
    if not FRAMEWORK.is_relative_to(project):
        raise SystemExit("框架目录不在该项目内。")
    path = inside(project, project / MANIFEST)
    if not path.is_file():
        raise SystemExit(f"{project} 里没有部署记录（{MANIFEST}）。")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    framework = FRAMEWORK.relative_to(project).as_posix()
    if manifest.get("framework", framework) != framework:
        raise SystemExit("部署记录指向另一份框架。请从原框架目录卸载。")
    skills = []
    for folder, names in installed_skills(manifest).items():
        skill_dir = inside(project, project / folder)
        skills.extend(skill_target(project, skill_dir, name) for name in names)
    rule_names = manifest.get("files", [])
    if set(rule_names).difference(RULE_FILES | {LEGACY_QUESTION_EXTENSION}):
        raise SystemExit("部署记录包含未知的规则文件。")
    rules = [inside(project, project / name) for name in rule_names if name != LEGACY_QUESTION_EXTENSION]
    legacy = owned_legacy_question_extension(project, manifest)
    skill_hashes = manifest.get("skillHashes", {})
    source_hashes = None
    changed = []
    for target in skills:
        relative = target.relative_to(project).as_posix()
        expected = skill_hashes.get(relative)
        if expected is None and target.is_dir() and not target.is_symlink():
            # Legacy manifests omitted digests. Only remove an exact source copy.
            if source_hashes is None:
                source_hashes = {skill.name: tree_digest(skill) for skill in skills_of()}
            expected = source_hashes.get(target.name)
        if unchanged_skill(target, expected):
            shutil.rmtree(target)
            continue
        if target.exists() or target.is_symlink():
            changed.append(relative)
    hashes = manifest.get("hashes", {})
    for target in rules:
        name = target.relative_to(project).as_posix()
        if (framework == "." and name == "AGENTS.md") or target.is_symlink():
            changed.append(name)
        elif target.is_file() and name in hashes and digest_of(target) == hashes[name]:
            target.unlink()
        elif target.exists():
            changed.append(name)
    for binary in owned_legacy_binaries(project, manifest):
        binary.unlink()
    if legacy is not None:
        legacy.unlink()
    path.unlink()
    print("已清理部署记录及其管理的项目文件。")
    if changed:
        print("这些技能或规则文件已改动或无法确认归属，已保留：" + "、".join(changed))
    if manifest.get("backups"):
        print("部署备份还在：" + "、".join(manifest["backups"]))


def digest_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_digest(folder: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        digest.update(path.relative_to(folder).as_posix().encode() + b"\x00")
        if path.is_symlink():
            digest.update(b"L" + os.fsencode(os.readlink(path)) + b"\x00")
        elif path.is_file():
            digest.update(b"F" + bytes.fromhex(digest_of(path)))
        else:
            digest.update(b"D")
    return digest.hexdigest()


def default_project() -> Path:
    # Recognise a previous nested deployment without inferring a project from the clone name.
    if not (FRAMEWORK / MANIFEST).is_file():
        parent = FRAMEWORK.parent
        record = parent / MANIFEST
        if record.is_file() and parent != Path.home().resolve():
            try:
                registration = json.loads(record.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return FRAMEWORK
            if isinstance(registration, dict) and registration.get("framework") == FRAMEWORK.name:
                return parent
    return FRAMEWORK


def legacy_source_commit() -> str | None:
    if not (FRAMEWORK / ".git").exists() or not (FRAMEWORK / "scripts/bootstrap.py").is_file():
        return None
    from bootstrap import local_git, origin_mirror

    try:
        if not origin_mirror(FRAMEWORK):
            return None
        revision = local_git(FRAMEWORK, "rev-parse", "--show-toplevel", "HEAD")
    except (OSError, SystemExit):
        return None
    fields = revision.stdout.splitlines()
    if revision.returncode == 0 and len(fields) == 2 and Path(fields[0]).resolve() == FRAMEWORK:
        return fields[1]
    return None


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    parser = argparse.ArgumentParser(description="把电力交易框架放进当前项目。")
    parser.add_argument("--project", help="要工作的项目文件夹")
    parser.add_argument("--skills-dir", action="append", default=[], help="另外安装到项目内的技能目录，可重复")
    skill_mode = parser.add_mutually_exclusive_group()
    skill_mode.add_argument("--skill-group", action="append", choices=(*SKILL_GROUPS, "all"), default=[],
                            help="替换项目技能组，可重复，all 恢复全量；省略沿用当前选择")
    skill_mode.add_argument("--no-skills", action="store_true", help="不复制技能")
    parser.add_argument("--host", action="append", choices=HOST_NAMES, default=[], help="增加指定宿主的项目级适配，可重复")
    parser.add_argument("--plan", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--verify", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--source-commit", help=argparse.SUPPRESS)
    parser.add_argument("--no-tool", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--force", action="store_true", help="用框架的技能覆盖已有的同名文件夹（原有内容备份为 *.before-bailu）")
    parser.add_argument("--uninstall", action="store_true", help="移除部署时放入的东西")
    options = parser.parse_args()
    project = Path(options.project).resolve() if options.project else default_project()
    home = Path.home().resolve()
    if project == home or project in home.parents:
        raise SystemExit(f"请选择单独的项目目录，部署不会写入用户目录或其上层：{project}")
    if options.uninstall:
        uninstall(project)
        return
    if options.verify:
        if not options.source_commit:
            parser.error("--verify requires --source-commit")
        problem = registration_problem(project, options.source_commit)
        if problem:
            print(problem, file=sys.stderr)
            raise SystemExit(3)
        return
    if options.plan:
        record = inside(project, project / MANIFEST)
        earlier = json.loads(record.read_text(encoding="utf-8")) if record.is_file() else {}
        folders, rule_files = deployment_plan(project, options.skills_dir, options.host, earlier)
        installed = installed_skills(earlier) if options.skill_group else {}
        names = {skill.name for skill in skills_of(selected_groups(options.skill_group, earlier))}
        destinations = [
            skill_target(project, folder, name).relative_to(project).as_posix()
            for folder in folders
            for name in sorted(names.union(installed.get(folder.relative_to(project).as_posix(), [])))
        ]
        plan = {"skills": [folder.relative_to(project).as_posix() for folder in folders],
                "skillPaths": destinations, "rules": rule_files}
        if previous_source := os.getenv("BAILU_PREVIOUS_SOURCE"):
            plan["legacyOwnership"] = legacy_ownership(earlier, Path(previous_source))
        print(json.dumps(plan))
        return
    commit = options.source_commit or os.getenv("BAILU_SOURCE_COMMIT")
    legacy_commit = None
    if commit is None and options.no_tool and not options.no_skills:
        legacy_commit = legacy_source_commit()
    try:
        deploy(project, options.skills_dir, not options.no_skills, options.force, options.host,
               groups=options.skill_group, source_commit=commit or legacy_commit)
        if legacy_commit and (problem := registration_problem(project, legacy_commit)):
            raise SystemExit(f"框架部署核对未通过：{problem}")
    except OSError as error:
        raise SystemExit(f"部署文件操作失败。{error}") from None


if __name__ == "__main__":
    main()
