"""Install or update Bailu in a project using Git and Python."""

import argparse
import filecmp
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

MIRRORS = {
    "github": "https://github.com/Muguett-DBY/bailu-power-trading.git",
    "gitee": "https://gitee.com/Muguett/bailu-power-trading.git",
}
REQUIRED = ("AGENTS.md", "scripts/deploy.py", "knowledge/ecnote/index.json")
CLONE_TIMEOUT = 120
MIRROR_PROBE_TIMEOUT = 20
MANIFEST = ".bailu-install.json"
USER_KNOWLEDGE = ".bailu-knowledge"
PROJECT_DATA = {USER_KNOWLEDGE, ".bailu-memory"}
UPDATE_REPORT = ".bailu/update-last.md"
RELEASE_HEADING = re.compile(r"^## \[([^\]\n]+)\] - \d{4}-\d{2}-\d{2}[^\S\n]*$", re.MULTILINE)
GIT_NETWORK = ["git", "-c", "credential.helper=", "-c", "core.askPass=", "-c", "http.lowSpeedLimit=1024",
               "-c", "http.lowSpeedTime=15"]


def network_env() -> dict:
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_ASKPASS": "", "SSH_ASKPASS": ""}


def mirror_order(preferred: str) -> list[str]:
    return [preferred, *(other for other in MIRRORS if other != preferred)]


def local_git(folder: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=folder, env=os.environ, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def origin_mirror(folder: Path) -> str:
    origin = local_git(folder, "config", "--local", "--get", "remote.origin.url").stdout.strip().rstrip("/")
    return next((name for name, url in MIRRORS.items() if origin in (url, url.removesuffix(".git"))), "")


def complete_checkout(folder: Path) -> bool:
    return all((folder / name).is_file() for name in REQUIRED) and (folder / "knowledge" / "handbook").is_dir()


def checkout(project: Path, preferred: str) -> tuple[Path, str]:
    target = project if complete_checkout(project) else project / "bailu-power-trading"
    if target.resolve() != target:
        raise SystemExit(f"请选择项目内的实际目录：{target}")
    if complete_checkout(target):
        return target, origin_mirror(target) or preferred
    if target.exists():
        raise SystemExit(f"{target} 已存在，但不是完整的 Bailu 仓库。请另选一个空项目目录。")

    failures = []
    for name in mirror_order(preferred):
        with tempfile.TemporaryDirectory(dir=project, prefix=".bailu-clone-", ignore_cleanup_errors=True) as stage:
            scratch = Path(stage)
            repo = scratch / "source"
            command = [*GIT_NETWORK, "clone", "--depth", "1", "--branch", "main", "--", MIRRORS[name], str(repo)]
            with (scratch / "git.log").open("w+b") as log:
                try:
                    result = subprocess.run(command, cwd=project, env=network_env(), stdout=log, stderr=log, timeout=CLONE_TIMEOUT)
                    error = "" if result.returncode == 0 else "Git 克隆失败"
                except subprocess.TimeoutExpired:
                    error = f"克隆超过 {CLONE_TIMEOUT} 秒"
                except FileNotFoundError:
                    raise SystemExit("请用装有 Git 的环境运行部署。")
                if error:
                    log.seek(0)
                    detail = log.read().decode("utf-8", errors="replace").strip()[-1000:]
                    error = f"{error}。{detail}" if detail else error
            if not error and not complete_checkout(repo):
                error = "仓库缺少部署所需的文件"
            if not error:
                repo.rename(target)
                return target, name
            message = f"{name}: {error}"
            failures.append(message)
            print(message, flush=True)
    raise SystemExit("两个公开镜像均未完成源码克隆。\n" + "\n".join(failures))


def install_record(project: Path) -> dict:
    record = json.loads((project / MANIFEST).read_text(encoding="utf-8"))
    if not isinstance(record, dict) or not isinstance(record.get("framework", "."), str):
        raise SystemExit(f"部署记录格式无效：{MANIFEST}")
    return record


def project_path(project: Path, relative: str) -> Path:
    path = project / relative
    resolved = path.resolve()
    if not resolved.is_relative_to(project):
        raise SystemExit(f"部署路径超出项目范围：{relative}")
    for candidate in (path, resolved):
        if candidate.is_relative_to(project) and candidate != project:
            if candidate.relative_to(project).parts[0].casefold() in PROJECT_DATA:
                raise SystemExit(f"框架部署不能写入用户知识库或项目记忆：{relative}")
    return resolved


def verify_update_tree(source: Path, tip: str) -> None:
    tree = local_git(source, "ls-tree", "--name-only", tip)
    if tree.returncode:
        raise SystemExit(tree.stderr.strip() or "无法检查新版框架的目录。")
    for name in tree.stdout.splitlines():
        if name.casefold() in PROJECT_DATA:
            raise SystemExit(f"新版源码包含保留给用户的 `{name}/`，已拒绝部署。")


def release_sections(changelog: str) -> dict[str, str]:
    sections = {}
    matches = list(RELEASE_HEADING.finditer(changelog))
    for index, heading in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(changelog)
        title = heading.group().strip()
        body = changelog[heading.end():end]
        # Markdown reference definitions at the end of the file are not release notes.
        body = re.sub(r"^\[[^\]\n]+\]: .*\n?", "", body, flags=re.MULTILINE).strip()
        sections[heading.group(1)] = f"{title}\n\n{body}".strip()
    return sections


def update_notes(source: Path, current: str, tip: str) -> str:
    previous = release_sections(local_git(source, "show", f"{current}:CHANGELOG.md").stdout)
    candidate = release_sections(local_git(source, "show", f"{tip}:CHANGELOG.md").stdout)
    notes = "\n\n".join(body for version, body in candidate.items() if version not in previous)
    if notes:
        return re.sub(r"^(#{2,3}) ", r"##\1 ", notes, flags=re.MULTILINE)
    commits = local_git(source, "log", "--first-parent", "--format=- `%h` %s", f"{current}..{tip}")
    if commits.returncode:
        raise SystemExit(commits.stderr.strip() or "无法读取框架提交历史。")
    return commits.stdout.strip()


def update_report(title: str, *, current: str = "", tip: str = "", mirror: str = "", notes: str = "",
                  backup: Path | None = None) -> str:
    fields = []
    if current:
        fields.append(f"- 原版本：`{current[:12]}`")
    if tip:
        fields.append(f"- 目标版本：`{tip[:12]}`")
    if mirror:
        fields.append(f"- 更新来源：{mirror}")
    if backup is not None:
        fields.append(f"- 部署备份：`{backup.as_posix()}`")
    sections = [f"## {title}"]
    if fields:
        sections.append("\n".join(fields))
    sections.extend(("### 更新日志", notes or "- 框架源码未变更。"))
    return "\n\n".join(sections) + "\n"


def emit_update_report(project: Path, report: str, *, persist: bool) -> None:
    if persist and (project / MANIFEST).is_file():
        try:
            path = project_path(project, UPDATE_REPORT)
            path.parent.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(dir=path.parent, prefix=".report-") as stage:
                next_report = Path(stage) / path.name
                next_report.write_text(report, encoding="utf-8", newline="\n")
                next_report.replace(path)
            print(f"结果已保存到 {UPDATE_REPORT}。")
        except (OSError, SystemExit) as error:
            print(f"无法保存更新报告，以下为本次结果。{error}", file=sys.stderr)
    print(report, end="")


def verify_source_data(source: Path) -> None:
    knowledge = source / "knowledge"
    archive = knowledge / "ecnote"
    try:
        if not any(path.is_file() for path in (knowledge / "handbook").glob("*.md")):
            raise ValueError("没有手册文件")
        policy = json.loads((archive / "index.json").read_text(encoding="utf-8"))
        if not isinstance(policy, list) or not policy:
            raise ValueError("没有政策索引记录")
        documents = {path.name for path in (archive / "docs").glob("*.md") if path.is_file()}
        if any(row["id"] + ".md" not in documents for row in policy):
            raise ValueError("政策索引与原文文件不一致")
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"本地知识库文件检查失败：{error}") from None


@contextmanager
def candidate_checkout(source: Path, tip: str, preview: Path):
    created = local_git(source, "worktree", "add", "--detach", str(preview), tip)
    if created.returncode:
        raise SystemExit(created.stderr.strip() or "无法创建新版框架的临时工作区。")
    try:
        if not complete_checkout(preview):
            raise SystemExit("新版本缺少部署所需的知识库或脚本。")
        yield preview
    finally:
        local_git(source, "worktree", "remove", "--force", str(preview))


def deploy_command(project: Path, source: Path, directories: list[str], hosts=(), groups=()) -> list[str]:
    # Keep the historical flag so an older checkout can never start its native installer.
    command = [sys.executable, str(source / "scripts" / "deploy.py"), "--project", str(project), "--no-tool"]
    for flag, values in (("--skills-dir", directories), ("--host", hosts), ("--skill-group", groups)):
        for value in values:
            command.extend((flag, value))
    return command


def deploy_and_check(project: Path, source: Path, directories: list[str], *, no_skills=False, hosts=(), groups=(),
                     source_verified=False) -> None:
    if not source_verified:
        verify_source_data(source)
    command = deploy_command(project, source, directories, hosts, groups)
    if no_skills:
        command.append("--no-skills")
    result = subprocess.run(command, cwd=source, env={**os.environ, "BAILU_BOOTSTRAP_UPDATE_REPORT": "1"})
    if result.returncode:
        raise SystemExit(result.returncode)
    if install_record(project).get("deployment") != "agent-framework":
        raise SystemExit("当前源码还是旧版。已部署项目请用最新版 bootstrap.py 加 --update，从 GitHub 或 Gitee 升级框架。")
    print("本地手册、政策索引和政策原文文件已检查。")


def mirror_tip(source: Path, name: str) -> tuple[str, str]:
    command = [*GIT_NETWORK, "ls-remote", "--exit-code", "--refs", MIRRORS[name], "refs/heads/main"]
    try:
        result = subprocess.run(command, cwd=source, env=network_env(), capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=MIRROR_PROBE_TIMEOUT)
    except subprocess.TimeoutExpired:
        return "", f"{name} 查询分支超时"
    if result.returncode:
        detail = result.stderr.strip()[-600:]
        return "", f"{name} 查询分支失败" + (f"。{detail}" if detail else "。没有可用的 main 分支。")
    return result.stdout.strip().split("\t", 1)[0], ""


def is_ancestor(source: Path, previous: str, later: str) -> bool:
    return local_git(source, "merge-base", "--is-ancestor", previous, later).returncode == 0


def fetch_mirror(source: Path, name: str, ref: str, log_path: Path, *options: str) -> tuple[str, str]:
    command = [*GIT_NETWORK, "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
               *options, MIRRORS[name], f"+refs/heads/main:{ref}"]
    with log_path.open("w+b") as log:
        try:
            fetched = subprocess.run(command, cwd=source, env=network_env(), stdout=log, stderr=log,
                                     timeout=CLONE_TIMEOUT)
        except subprocess.TimeoutExpired:
            return "", f"{name} 取回超时"
        if fetched.returncode:
            log.seek(0)
            details = log.read().decode("utf-8", errors="replace").strip()[-600:]
            return "", f"{name} 取回失败。{details}"
    tip = local_git(source, "rev-parse", "--verify", ref)
    if tip.returncode:
        return "", f"{name} 取回后没有找到更新提交。"
    return tip.stdout.strip(), ""


def update_candidate(source: Path, current: str, preferred: str, log_path: Path) -> tuple[str, str] | None:
    # Probe both tips without downloading history. Fetches share a worktree and
    # may need to remove its shallow boundary, so keep those sequential.
    order = mirror_order(preferred)
    with ThreadPoolExecutor(max_workers=len(order)) as pool:
        probes = [pool.submit(mirror_tip, source, name) for name in order]
    mirrored_tips = {name: result.result() for name, result in zip(order, probes)}
    ref = "refs/bailu/update-" + uuid4().hex
    errors = []
    unchanged = False
    fetch_failed = False
    selected = None
    try:
        for name, (tip, error) in mirrored_tips.items():
            if error:
                errors.append(error)
                continue
            if tip == current:
                unchanged = True
                continue
            fast_forward = is_ancestor(source, current, tip)
            if not fast_forward:
                tip, error = fetch_mirror(source, name, ref, log_path)
                if error:
                    errors.append(error)
                    fetch_failed = True
                    continue
                if tip == current or is_ancestor(source, tip, current):
                    unchanged = True
                    continue
                fast_forward = is_ancestor(source, current, tip)
                if not fast_forward and local_git(source, "rev-parse", "--is-shallow-repository").stdout.strip() == "true":
                    # A missing ancestor can cross the shallow boundary. Request
                    # full history only after a normal incremental fetch.
                    tip, error = fetch_mirror(source, name, ref, log_path, "--unshallow")
                    if error:
                        errors.append(error)
                        fetch_failed = True
                        continue
                    if tip == current or is_ancestor(source, tip, current):
                        unchanged = True
                        continue
                    fast_forward = is_ancestor(source, current, tip)
            if not fast_forward:
                errors.append(f"{name} 的分支无法从本地 {current[:12]} 快进到 {tip[:12]}")
                continue
            if selected is None:
                selected = tip, name
                continue
            previous_tip, previous_name = selected
            if previous_tip == tip:
                continue
            if is_ancestor(source, previous_tip, tip):
                selected = tip, name
            elif not is_ancestor(source, tip, previous_tip):
                raise SystemExit(f"两个镜像都可从本地快进，但版本历史分叉：{previous_name} {previous_tip[:12]}、"
                                 f"{name} {tip[:12]}。镜像历史一致后再升级。")
    finally:
        local_git(source, "update-ref", "-d", ref)
    if selected is not None or (unchanged and not fetch_failed):
        for error in errors:
            print(error)
        return selected
    raise SystemExit("没有可安全快进的公开镜像。\n" + "\n".join(errors))


def resume_checkout(project: Path, source: Path, preferred: str) -> str:
    """Refresh an interrupted bootstrap's clean official main checkout."""
    origin = origin_mirror(source)
    if not origin or (project / MANIFEST).is_file():
        return preferred
    root = local_git(source, "rev-parse", "--show-toplevel")
    if root.returncode or Path(root.stdout.strip()).resolve() != source:
        return preferred
    if local_git(source, "symbolic-ref", "--quiet", "--short", "HEAD").stdout.strip() != "main":
        return preferred
    status = local_git(source, "status", "--porcelain", "--untracked-files=no")
    if status.returncode or status.stdout:
        raise SystemExit("上次部署留下的框架源码含未提交的修改。请保存修改后重试。")
    current = local_git(source, "rev-parse", "HEAD").stdout.strip()
    with tempfile.TemporaryDirectory(dir=project, prefix=".bailu-resume-") as stage_name:
        stage = Path(stage_name)
        candidate = update_candidate(source, current, preferred, stage / "git.log")
        if candidate is None:
            return preferred
        tip, mirror = candidate
        verify_update_tree(source, tip)
        with candidate_checkout(source, tip, stage / "candidate") as preview:
            verify_source_data(preview)
            merged = local_git(source, "merge", "--ff-only", "--no-overwrite-ignore", tip)
            if merged.returncode:
                raise SystemExit(merged.stderr.strip() or merged.stdout.strip())
    print(f"已续接上次未完成的部署。源码已更新至 {tip[:12]}（{mirror}）。")
    return mirror


def update(project: Path, preferred: str | None, directories: list[str], check_only: bool, *, hosts=(), groups=()) -> str:
    if not (project / MANIFEST).is_file():
        raise SystemExit("当前目录没有部署记录。请先运行 bootstrap.py 安装框架。")
    record = install_record(project)
    source = project_path(project, record.get("framework", "."))
    origin = origin_mirror(source) if source.is_dir() else ""
    root = local_git(source, "rev-parse", "--show-toplevel") if origin else None
    if (not root or root.returncode or Path(root.stdout.strip()).resolve() != source
            or not (source / "scripts" / "deploy.py").is_file() or not (source / "knowledge" / "handbook").is_dir()):
        raise SystemExit("部署记录没有指向 GitHub 或 Gitee 的独立 Bailu Git 工作区。")
    status = local_git(source, "status", "--porcelain", "--untracked-files=no")
    if status.returncode or (status.stdout and not check_only):
        raise SystemExit("框架源码有未提交的修改。请先提交或保存这些修改，再执行升级。")
    current = local_git(source, "rev-parse", "HEAD").stdout.strip()
    with tempfile.TemporaryDirectory(dir=project, prefix=".bailu-update-") as stage_name:
        stage = Path(stage_name)
        candidate = update_candidate(source, current, preferred or origin, stage / "git.log")
        if candidate is None:
            if check_only or not (directories or hosts or groups):
                return update_report("未发现可用更新" if check_only else "更新成功", current=current,
                                     notes="- 当前已是本次检查可用的版本，框架源码未变更。")
            tip, mirror = current, ""
            notes = "- 已按请求重新部署项目级规则和技能，框架源码未变更。"
        else:
            tip, mirror = candidate
            notes = update_notes(source, current, tip)
        verify_update_tree(source, tip)
        if check_only:
            return update_report("发现可用更新", current=current, tip=tip, mirror=mirror, notes=notes)
        with candidate_checkout(source, tip, stage / "candidate") as preview:
            deploy_and_check(preview, preview, [], no_skills=True)
            lock = project_path(source, ".bailu/update-lock")
            lock.parent.mkdir(parents=True, exist_ok=True)
            try:
                lock.mkdir()
            except FileExistsError:
                raise SystemExit(f"已有升级正在应用。若上次异常中止，确认没有升级进程后移除 {lock}。") from None
            try:
                backup = apply_update(project, source, tip, current, directories, preview, hosts=hosts, groups=groups)
            finally:
                lock.rmdir()
    return update_report("更新成功", current=current, tip=tip, mirror=mirror, notes=notes,
                         backup=backup.relative_to(project))


def apply_update(project: Path, source: Path, tip: str, current: str, directories: list[str],
                 preview: Path, *, hosts=(), groups=()) -> Path:
    if local_git(source, "rev-parse", "HEAD").stdout.strip() != current:
        raise SystemExit("预检期间框架版本发生变化，请重新检查更新。")
    status = local_git(source, "status", "--porcelain", "--untracked-files=no")
    if status.returncode or status.stdout:
        raise SystemExit("预检期间框架源码发生修改，请保存修改后重试。")
    # The candidate installer knows exactly which project adapters it writes.
    # Ask it to plan without writing so rollback includes new host paths too.
    planned = subprocess.run([*deploy_command(project, preview, directories, hosts, groups), "--plan"], cwd=preview,
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
    if planned.returncode:
        raise SystemExit(planned.stderr.strip() or planned.stdout.strip() or "无法预检部署路径。")
    plan = json.loads(planned.stdout)
    files = [project / name for name in [MANIFEST, *plan["rules"]] if name != "AGENTS.md" or project != source]
    legacy_name = ".pi/extensions/bailu-ask-user.ts"
    legacy = project / legacy_name
    record = install_record(project)
    if (legacy_name in record.get("files", []) and not legacy.is_symlink()
            and legacy.is_file() and legacy.resolve().is_relative_to(project)
            and hashlib.sha256(legacy.read_bytes()).hexdigest() == record.get("hashes", {}).get(legacy_name)):
        files.append(legacy)
    registered = (record.get("tool"), record.get("retainedTool"))
    legacy_binaries = set()
    for name in ("bailu", "bailu.exe"):
        path = source / ".bailu" / "bin" / name
        if path.relative_to(project).as_posix() in registered and path.resolve() == path and path.is_file():
            legacy_binaries.add(path.relative_to(project))
            files.append(path)
    if "skillPaths" in plan:
        files.extend(project / name for name in plan["skillPaths"])
    else:
        names = {entry.parent.name for entry in (preview / "skills").glob("*/*/SKILL.md")}
        files.extend(project_path(project, directory) / name for directory in plan["skills"] for name in sorted(names))
    relative = [path.relative_to(project) for path in dict.fromkeys(files)]
    backup = project_path(source, ".bailu/update-backups/" + uuid4().hex[:12])
    snapshots = {name: (preview.parent / "retired-tools" if name in legacy_binaries else backup / "before") / name
                 for name in relative}
    for name, saved in snapshots.items():
        path = project / name
        project_path(project, str(name))
        if path.is_symlink():
            raise SystemExit(f"升级目标包含符号链接，请先确认路径：{path}")
        if path.exists():
            saved.parent.mkdir(parents=True, exist_ok=True)
            if path.is_dir():
                shutil.copytree(path, saved, symlinks=True)
            else:
                shutil.copy2(path, saved)
    merged = local_git(source, "merge", "--ff-only", "--no-overwrite-ignore", tip)
    if merged.returncode:
        raise SystemExit(merged.stderr.strip() or merged.stdout.strip())
    try:
        deploy_and_check(project, source, directories, hosts=hosts, groups=groups, source_verified=True)
    except (OSError, ValueError, KeyError, SystemExit, KeyboardInterrupt) as error:
        reverted = local_git(source, "reset", "--keep", current)
        if reverted.returncode:
            raise SystemExit(f"无法回退源码。请保留备份 {backup}。{reverted.stderr.strip()}") from error
        try:
            for name, saved in snapshots.items():
                path = project / name
                if path.is_file() and saved.is_file() and filecmp.cmp(path, saved, shallow=False):
                    continue
                if path.exists():
                    failed = backup / "failed" / name
                    failed.parent.mkdir(parents=True, exist_ok=True)
                    path.rename(failed)
                if saved.exists():
                    saved.rename(path)
        except OSError as rollback_error:
            raise SystemExit(f"已回退源码，但未能恢复全部部署文件。请保留备份 {backup}。{rollback_error}") from error
        print(f"升级失败，已恢复 {current[:12]}。失败版本写入的文件保留在 {backup}。", file=sys.stderr)
        raise
    return backup


def run_update(project: Path, preferred: str | None, directories: list[str], check_only: bool, *, hosts=(), groups=()) -> int:
    try:
        report = update(project, preferred, directories, check_only, hosts=hosts, groups=groups)
    except (SystemExit, OSError, ValueError, KeyError, KeyboardInterrupt) as error:
        if isinstance(error, KeyboardInterrupt):
            reason = "更新操作已中止。"
        elif isinstance(error, SystemExit) and isinstance(error.code, int):
            reason = f"部署脚本未通过，退出码 {error.code}。"
        else:
            reason = str(error)
        result = "更新检查失败" if check_only else "更新失败"
        notes = "- " + reason.replace("\n", "\n  ")
        emit_update_report(project, update_report(result, notes=notes), persist=not check_only)
        return 130 if isinstance(error, KeyboardInterrupt) else 1
    emit_update_report(project, report, persist=not check_only)
    return 0


def main() -> None:
    if sys.version_info < (3, 10):
        raise SystemExit("部署需要 Python 3.10 或更新版本。")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd(), help="要部署的现有项目目录")
    parser.add_argument("--mirror", choices=MIRRORS, help="首选镜像，失败后尝试另一个")
    parser.add_argument("--skills-dir", action="append", default=[], help="项目内的技能目录，可重复指定")
    parser.add_argument("--skill-group", action="append", default=[],
                        help="替换技能组，可重复，如 power-trading、office、design、data、all")
    parser.add_argument("--host", action="append", default=[], help="项目级宿主适配，例如 workbuddy 或 claude-code，可重复")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-update", action="store_true", help="检查是否能从公开镜像快进升级")
    mode.add_argument("--update", action="store_true", help="先验收新版本，再升级当前部署")
    parser.add_argument("--no-tool", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    project = args.project.resolve()
    home = Path.home().resolve()
    if not project.is_dir() or project == home or project in home.parents:
        reason = f"请选择一个现有的独立项目目录：{project}"
        if args.check_update or args.update:
            print(update_report("更新检查失败" if args.check_update else "更新失败", notes=f"- {reason}"), end="")
            raise SystemExit(1)
        raise SystemExit(reason)
    if args.check_update or args.update:
        raise SystemExit(run_update(project, args.mirror, args.skills_dir, args.check_update,
                                    hosts=args.host, groups=args.skill_group))
    existed = complete_checkout(project) or complete_checkout(project / "bailu-power-trading")
    source, mirror = checkout(project, args.mirror or "github")
    if existed:
        mirror = resume_checkout(project, source, mirror)
    print(f"源码目录 {source}（{mirror}）")
    deploy_and_check(project, source, args.skills_dir, hosts=args.host, groups=args.skill_group)


if __name__ == "__main__":
    main()
