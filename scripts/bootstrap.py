"""Install or update Bailu in a project using Git and Python."""

import argparse
import filecmp
import hashlib
import json
import os
import re
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from pathlib import Path
from uuid import uuid4

MIRRORS = {
    "github": "https://github.com/Muguett-DBY/bailu-power-trading.git",
    "gitee": "https://gitee.com/Muguett/bailu-power-trading.git",
}
REQUIRED = ("AGENTS.md", "scripts/deploy.py", "knowledge/ecnote/index.json")
KNOWLEDGE_REQUIRED = ("knowledge/ecnote/index.csv", "knowledge/documents/catalogue.csv",
                      "knowledge/policy_registry.json", "knowledge/data/tariffs.txt",
                      "knowledge/data/tariffs-526.txt", "scripts/knowledge_coverage.py")
CLONE_TIMEOUT = 120
MIRROR_PROBE_TIMEOUT = 20
MANIFEST = ".bailu-install.json"
BAILU_APPLY_PROTOCOL = 1
USER_KNOWLEDGE = ".bailu-knowledge"
PROJECT_DATA = {USER_KNOWLEDGE, ".bailu-memory"}
RESERVED_TREE = PROJECT_DATA | {".bailu", MANIFEST, "bailu-workspace"}
UPDATE_REPORT = ".bailu/update-last.md"
UPDATE_BACKUP_KEEP = 3
RELEASE_HEADING = re.compile(r"^## \[([^\]\n]+)\] - \d{4}-\d{2}-\d{2}[^\S\n]*$", re.MULTILINE)
RELEASE_TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
GIT_NETWORK = ["-c", "credential.helper=", "-c", "core.askPass=", "-c", "http.lowSpeedLimit=1024",
               "-c", "http.lowSpeedTime=15"]
GIT_EXECUTABLE: str | None = None


def resolve_git(explicit: Path | None = None) -> str:
    if explicit is not None:
        if not explicit.is_absolute() or not explicit.is_file():
            raise SystemExit("--git 需要已安装的 Git 可执行文件的绝对路径。")
        return str(explicit)
    executable = shutil.which("git")
    if executable and Path(executable).is_absolute():
        return executable
    if os.name == "nt":
        import winreg

        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\GitForWindows") as key:
                    installed, _ = winreg.QueryValueEx(key, "InstallPath")
            except OSError:
                continue
            candidate = Path(installed) / "cmd" / "git.exe"
            if candidate.is_absolute() and candidate.is_file():
                return str(candidate)
    raise SystemExit("找不到已安装的 Git。请在宿主中启用 Git，或用 --git 后接本机 Git 可执行文件的绝对路径。")


def git_executable() -> str:
    global GIT_EXECUTABLE
    if GIT_EXECUTABLE is None:
        GIT_EXECUTABLE = resolve_git()
    return GIT_EXECUTABLE


def network_env() -> dict:
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_ASKPASS": "", "SSH_ASKPASS": ""}


def mirror_order(preferred: str) -> list[str]:
    return [preferred, *(other for other in MIRRORS if other != preferred)]


def local_git(folder: Path, *args: str) -> subprocess.CompletedProcess:
    command = [git_executable(), "--no-replace-objects", "-c", "core.fsmonitor=false",
               "-c", f"core.hooksPath={os.devnull}", *args]
    return subprocess.run(command, cwd=folder, env=os.environ, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def origin_mirror(folder: Path) -> str:
    origin = local_git(folder, "config", "--local", "--get", "remote.origin.url").stdout.strip().rstrip("/")
    return next((name for name, url in MIRRORS.items() if origin in (url, url.removesuffix(".git"))), "")


def complete_checkout(folder: Path) -> bool:
    return all((folder / name).is_file() for name in REQUIRED) and (folder / "knowledge" / "handbook").is_dir()


def official_checkout(folder: Path) -> str:
    origin = origin_mirror(folder)
    root = local_git(folder, "rev-parse", "--show-toplevel") if origin else None
    if not root or root.returncode or Path(root.stdout.strip()).resolve() != folder:
        raise SystemExit(f"{folder} 不是官方镜像的独立 Git 工作区。选用已有本地源码时，请在该源码目录明确运行 scripts/deploy.py。")
    return origin


def cleanup_warning(notices: list[str] | None, message: str) -> None:
    if notices is None:
        print(message, file=sys.stderr)
    else:
        notices.append(message)


@contextmanager
def scratch_workspace(project: Path, prefix: str, notices: list[str] | None = None):
    scratch = Path(tempfile.mkdtemp(dir=project, prefix=prefix))
    try:
        yield scratch
    finally:
        # A failed Git removal leaves a registered worktree for the user to inspect.
        if not (scratch / "candidate" / ".git").is_file():
            try:
                shutil.rmtree(scratch)
            except (OSError, RuntimeError) as error:
                cleanup_warning(notices, f"临时目录保留在 `{scratch.as_posix()}`，清理失败：{error}")


def checkout(project: Path, preferred: str) -> tuple[Path, str]:
    target = project if complete_checkout(project) else project / "bailu-power-trading"
    if target.resolve() != target:
        raise SystemExit(f"请选择项目内的实际目录：{target}")
    if complete_checkout(target):
        return target, official_checkout(target)
    if target.exists():
        raise SystemExit(f"{target} 已存在，但不是完整的 Bailu 仓库。请另选一个空项目目录。")

    failures = []
    for name in mirror_order(preferred):
        with scratch_workspace(project, ".bailu-clone-") as scratch:
            repo = scratch / "source"
            command = [git_executable(), *GIT_NETWORK, "clone", "--depth", "1", "--branch", "main", "--", MIRRORS[name], str(repo)]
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
        if name.casefold() in RESERVED_TREE:
            raise SystemExit(f"新版源码包含保留给用户的路径 `{name}`，已拒绝部署。")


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


def update_notes(source: Path, current: str, tip: str, version_tag: str = "") -> str:
    previous = release_sections(local_git(source, "show", f"{current}:CHANGELOG.md").stdout)
    candidate = release_sections(local_git(source, "show", f"{tip}:CHANGELOG.md").stdout)
    # A pre-release checkout may already contain a draft with the final heading.
    notes = "\n\n".join(body for version, body in candidate.items()
                        if version not in previous or version_tag == "v" + version)
    if notes:
        return re.sub(r"^(#{2,3}) ", r"##\1 ", notes, flags=re.MULTILINE)
    if "（快照 " in version_tag:
        diff = local_git(source, "diff", "--name-status", "--no-renames", current, tip, "--", "knowledge/ecnote/docs")
        if diff.returncode:
            raise SystemExit(diff.stderr.strip() or "无法核对 ECNote 快照差异。")
        kinds = [line[:1] for line in diff.stdout.splitlines() if line.endswith(".md")]
        if kinds:
            return (f"- ECNote 随框架附带的资料新增 {kinds.count('A')} 篇，修订 {kinds.count('M')} 篇，"
                    f"移除 {kinds.count('D')} 篇。项目自行导入的资料保持原样。")
    commits = local_git(source, "log", "--first-parent", "--format=- `%h` %s", f"{current}..{tip}")
    if commits.returncode:
        raise SystemExit(commits.stderr.strip() or "无法读取框架提交历史。")
    return commits.stdout.strip()


def version_label(source: Path, commit: str, tags_by_mirror: dict[str, dict[str, str]], mirror: str) -> str:
    # Older releases sometimes published the same tag on different commits.
    tags = {}
    for name in reversed(mirror_order(mirror)):
        tags.update(tags_by_mirror.get(name, {}))
    exact = [tag for tag, target in tags.items() if target == commit]
    if not exact:
        exact = [tag for tag in local_git(source, "tag", "--points-at", commit).stdout.splitlines()
                 if tags.get(tag, commit) == commit]
    releases = [(tuple(map(int, match.groups())), tag) for tag in exact if (match := RELEASE_TAG.fullmatch(tag))]
    if releases:
        return max(releases)[1]
    # Snapshot pushes are untagged. A depth-one checkout may not contain
    # the release commit, but it has its changelog and the mirror's tag list.
    if tags and local_git(source, "log", "-1", "--format=%s", commit).stdout.strip() == "Update the ECNote policy snapshot":
        latest = RELEASE_HEADING.search(local_git(source, "show", f"{commit}:CHANGELOG.md").stdout)
        if latest and (tag := "v" + latest[1]) in tags:
            return f"{tag}（快照 {commit[:7]}）"
    return commit[:12]


def update_report(title: str, *, current: str = "", tip: str = "", mirror: str = "", notes: str = "",
                  backup: Path | None = None, versions: tuple[str, str] = ("", "")) -> str:
    fields = []
    before, after = (versions[0] or current[:12], versions[1] or tip[:12])
    if tip and tip != current:
        fields.append(f"- 版本：`{before}` → `{after}`")
        if before != current[:12] or after != tip[:12]:
            fields.append(f"- 提交：`{current[:12]}` → `{tip[:12]}`")
    elif current:
        fields.append(f"- 当前版本：`{before}`")
        if before != current[:12]:
            fields.append(f"- 提交：`{current[:12]}`")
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
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent,
                                             prefix=".update-report-", suffix=".md", delete=False) as output:
                output.write(report)
            next_report = Path(output.name)
            try:
                next_report.replace(path)
            except OSError:
                print(f"更新报告保留在 {next_report}。", file=sys.stderr)
                raise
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
        documents = set()
        if (archive / "docs").is_dir():
            with os.scandir(archive / "docs") as entries:
                documents = {e.name for e in entries if e.name.endswith(".md") and e.is_file(follow_symlinks=False)}
        if any(row["id"] + ".md" not in documents for row in policy):
            raise ValueError("政策索引与原文文件不一致")
        missing = [name for name in KNOWLEDGE_REQUIRED if not (source / name).is_file()]
        if missing:
            raise ValueError("缺少知识库验收文件：" + "、".join(missing))
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"本地知识库文件检查失败：{error}") from None
    checker = source / "scripts/knowledge_coverage.py"
    # The initial manifest used --format only; releases with --check validate contents.
    checker_source = checker.read_text(encoding="utf-8")
    mode = ["--check"] if "--check" in checker_source else []
    if mode and "--summary" in checker_source:
        mode.append("--summary")
    checked = subprocess.run([sys.executable, str(checker), *mode, "--format", "json"], cwd=source,
                             capture_output=True, text=True, encoding="utf-8", errors="replace",
                             env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    if checked.returncode:
        raise SystemExit("本地知识库完整性检查失败：" + (checked.stderr.strip() or checked.stdout.strip()))
    try:
        report = json.loads(checked.stdout)
        missing = report.get("missing_files", [])
        errors = report.get("audit", {}).get("errors", [])
        if not isinstance(report.get("totals"), dict) or mode and not isinstance(report.get("audit"), dict):
            raise ValueError("验收报告缺少知识库统计或检查结果")
        if missing or errors:
            raise ValueError("；".join([*errors, *missing]))
    except (ValueError, TypeError, AttributeError) as error:
        raise SystemExit(f"本地知识库完整性检查失败：{error}") from None


@contextmanager
def candidate_checkout(source: Path, tip: str, preview: Path, notices: list[str] | None = None):
    try:
        created = local_git(source, "worktree", "add", "--detach", str(preview), tip)
        if created.returncode:
            raise SystemExit(created.stderr.strip() or "无法创建新版框架的临时工作区。")
        if not complete_checkout(preview):
            raise SystemExit("新版本缺少部署所需的知识库或脚本。")
        yield preview
    finally:
        if (preview / ".git").is_file():
            try:
                removed = local_git(source, "worktree", "remove", "--force", str(preview))
                if removed.returncode:
                    cleanup_warning(notices, f"临时 Git 工作树保留在 `{preview.as_posix()}`：{removed.stderr.strip()}")
            except OSError as error:
                cleanup_warning(notices, f"临时 Git 工作树未清理 `{preview.as_posix()}`：{error}")


@contextmanager
def update_lock(source: Path):
    lock_path = project_path(source, ".bailu/update.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    # The operating system releases the lock when the handle closes, even on interruption.
    with lock_path.open("a+b") as handle:
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise SystemExit(f"无法取得更新锁，请检查有没有其他更新正在运行：{error}") from None
        yield


def deploy_command(project: Path, source: Path, directories: list[str], hosts=(), groups=()) -> list[str]:
    # Keep the historical flag so an older checkout can never start its native installer.
    command = [sys.executable, str(source / "scripts" / "deploy.py"), "--project", str(project), "--no-tool"]
    for flag, values in (("--skills-dir", directories), ("--host", hosts), ("--skill-group", groups)):
        for value in values:
            command.extend((flag, value))
    return command


def deployment_problem(project: Path, source: Path, source_commit: str) -> str | None:
    if install_record(project).get("sourceCommit") != source_commit:
        return "部署记录还未对应当前框架提交。"
    checked = subprocess.run([*deploy_command(project, source, []), "--verify", "--source-commit", source_commit],
                             cwd=source, capture_output=True, text=True, encoding="utf-8", errors="replace",
                             env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    if checked.returncode == 3:
        return checked.stderr.strip() or "存在未完成的技能或规则部署。"
    if checked.returncode:
        raise SystemExit(checked.stderr.strip() or "无法核对框架部署记录。")
    return None


def needs_redeployment(project: Path, source: Path, current: str) -> bool:
    return deployment_problem(project, source, current) is not None


def deploy_and_check(project: Path, source: Path, directories: list[str], *, no_skills=False, hosts=(), groups=(),
                     source_verified=False, source_commit: str | None = None) -> None:
    if not source_verified:
        verify_source_data(source)
    command = deploy_command(project, source, directories, hosts, groups)
    if no_skills:
        command.append("--no-skills")
    result = subprocess.run(command, cwd=source, env={**os.environ, "BAILU_BOOTSTRAP_UPDATE_REPORT": "1",
                                                     "PYTHONIOENCODING": "utf-8", "BAILU_SOURCE_COMMIT": source_commit or ""},
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if result.stderr:
        print(result.stderr.rstrip(), file=sys.stderr)
    if result.returncode:
        raise SystemExit(result.stderr.strip() if result.stderr else f"部署脚本未通过，退出码 {result.returncode}。")
    installed = install_record(project)
    if installed.get("deployment") != "agent-framework":
        raise SystemExit("当前源码还是旧版。已部署项目请用最新版 bootstrap.py 加 --update，从 GitHub 或 Gitee 升级框架。")
    if source_commit:
        problem = deployment_problem(project, source, source_commit)
        if problem:
            raise SystemExit(f"框架部署核对未通过：{problem}")
    print("本地手册、政策索引和政策原文文件已检查。")


def mirror_tip(source: Path, name: str) -> tuple[str, str, dict[str, str]]:
    command = [git_executable(), *GIT_NETWORK, "ls-remote", "--exit-code", MIRRORS[name], "refs/heads/main", "refs/tags/v[0-9]*"]
    try:
        result = subprocess.run(command, cwd=source, env=network_env(), capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=MIRROR_PROBE_TIMEOUT)
    except subprocess.TimeoutExpired:
        return "", f"{name} 查询分支超时", {}
    if result.returncode:
        detail = result.stderr.strip()[-600:]
        message = f"{name} 查询分支失败" + (f"。{detail}" if detail else "。没有可用的 main 分支。")
        return "", message, {}
    refs = {}
    for row in result.stdout.splitlines():
        commit, separator, ref = row.partition("\t")
        if separator:
            refs[ref] = commit
    tip = refs.get("refs/heads/main")
    if not tip:
        return "", f"{name} 没有可用的 main 分支。", {}
    tags = {ref.removeprefix("refs/tags/"): refs.get(ref + "^{}", commit) for ref, commit in refs.items()
            if ref.startswith("refs/tags/") and RELEASE_TAG.fullmatch(ref.removeprefix("refs/tags/"))}
    return tip, "", tags


def is_ancestor(source: Path, previous: str, later: str) -> bool:
    return local_git(source, "merge-base", "--is-ancestor", previous, later).returncode == 0


def fetch_mirror(source: Path, name: str, ref: str, log_path: Path, *options: str) -> tuple[str, str]:
    command = [git_executable(), *GIT_NETWORK, "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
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


def update_candidate(source: Path, current: str, preferred: str, log_path: Path,
                     *, release_tags: dict[str, dict[str, str]] | None = None,
                     require_public: bool = False) -> tuple[str, str] | None:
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

    def relationship(tip: str) -> str | None:
        if tip == current:
            return "current"
        if is_ancestor(source, current, tip):
            return "forward"
        if is_ancestor(source, tip, current):
            return "behind"
        return None

    try:
        for name, (tip, error, tags) in mirrored_tips.items():
            if error:
                errors.append(error)
                continue
            if release_tags is not None:
                release_tags[name] = tags
            relation = relationship(tip)
            if relation is None:
                tip, error = fetch_mirror(source, name, ref, log_path)
                if error:
                    errors.append(error)
                    fetch_failed = True
                    continue
                relation = relationship(tip)
                if relation is None and local_git(source, "rev-parse", "--is-shallow-repository").stdout.strip() == "true":
                    # A missing ancestor can cross the shallow boundary. Request
                    # full history only after a normal incremental fetch.
                    tip, error = fetch_mirror(source, name, ref, log_path, "--unshallow")
                    if error:
                        errors.append(error)
                        fetch_failed = True
                        continue
                    relation = relationship(tip)
            if relation == "current" or (relation == "behind" and not require_public):
                unchanged = True
                continue
            if relation == "behind":
                errors.append(f"{name} 镜像落后于本地版本（镜像 {tip[:12]}，本地 {current[:12]}）。")
                continue
            if relation is None:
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
    """Confirm that a previously cloned checkout is in published history."""
    official_checkout(source)
    status = local_git(source, "status", "--porcelain", "--untracked-files=no")
    if status.returncode or status.stdout:
        raise SystemExit("上次部署留下的框架源码含未提交的修改。请保存修改后重试。")
    current = local_git(source, "rev-parse", "HEAD").stdout.strip()
    with scratch_workspace(project, ".bailu-resume-") as stage:
        candidate = update_candidate(source, current, preferred, stage / "git.log", require_public=True)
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


def update(project: Path, preferred: str | None, directories: list[str], check_only: bool, *, hosts=(), groups=(),
           notices: list[str] | None = None) -> str:
    if not (project / MANIFEST).is_file():
        raise SystemExit("当前目录没有部署记录。请先运行 bootstrap.py 安装框架。")
    record = install_record(project)
    source = project_path(project, record.get("framework", "."))
    if not (source / "scripts" / "deploy.py").is_file() or not (source / "knowledge" / "handbook").is_dir():
        raise SystemExit("部署记录没有指向 GitHub 或 Gitee 的独立 Bailu Git 工作区。")
    origin = official_checkout(source)
    status = local_git(source, "status", "--porcelain", "--untracked-files=no")
    if status.returncode or (status.stdout and not check_only):
        raise SystemExit("框架源码有未提交的修改。请先提交或保存这些修改，再执行升级。")
    current = local_git(source, "rev-parse", "HEAD").stdout.strip()
    with scratch_workspace(project, ".bailu-update-", notices) as stage:
        tags = {}
        candidate = update_candidate(source, current, preferred or origin, stage / "git.log", release_tags=tags,
                                     require_public=True)
        installed_version = version_label(source, current, tags, origin)
        if candidate is None:
            needs_repair = not check_only and needs_redeployment(project, source, current)
            if check_only or not (directories or hosts or groups or needs_repair):
                return update_report("未发现可用更新" if check_only else "更新成功", current=current,
                                     notes="- 当前已是本次检查可用的版本，框架源码未变更。",
                                     versions=(installed_version, ""))
            tip, mirror, target_version = current, "", installed_version
            notes = ("- 已修复项目部署，框架源码未变更。" if needs_repair
                     else "- 已重新部署项目级规则和技能，框架源码未变更。")
        else:
            tip, mirror = candidate
            target_version = version_label(source, tip, tags, mirror)
            notes = update_notes(source, current, tip, target_version)
        versions = (installed_version, target_version)
        verify_update_tree(source, tip)
        if check_only:
            return update_report("发现可用更新", current=current, tip=tip, mirror=mirror, notes=notes, versions=versions)
        apply = successor_apply(source, tip, stage) if tip != current else apply_candidate
        backup = apply(project, source, tip, current, stage, directories, hosts=hosts, groups=groups,
                       notices=notices, git=git_executable())
    return update_report("更新成功", current=current, tip=tip, mirror=mirror, notes=notes,
                         backup=backup.relative_to(project), versions=versions)


def successor_apply(source: Path, tip: str, stage: Path):
    # Use only the updater blob from the already-selected fast-forward commit.
    result = subprocess.run([git_executable(), "--no-replace-objects", "show", f"{tip}:scripts/bootstrap.py"], cwd=source,
                            env=os.environ, capture_output=True)
    marker = re.search(rb"^BAILU_APPLY_PROTOCOL[ \t]*=[ \t]*(\S+)", result.stdout, re.MULTILINE)
    if result.returncode or marker is None:
        return apply_candidate
    if marker[1] != str(BAILU_APPLY_PROTOCOL).encode("ascii"):
        raise SystemExit("目标版本需要更高版本的更新器。请使用官方最新版 bootstrap.py 继续当前更新。")
    script = stage / "bootstrap-candidate.py"
    script.write_bytes(result.stdout)
    return runpy.run_path(str(script), run_name="bailu_candidate")["apply_candidate"]


def apply_candidate(project: Path, source: Path, tip: str, current: str, stage: Path, directories: list[str], *,
                    hosts=(), groups=(), notices: list[str] | None = None, git: str) -> Path:
    """Apply the selected commit without reselecting mirrors or fetching."""
    global GIT_EXECUTABLE
    GIT_EXECUTABLE = git
    if tip != current:
        # Older launchers use their own path checks before delegating to this entry.
        verify_update_tree(source, tip)
    checkout = candidate_checkout(source, tip, stage / "candidate", notices) if tip != current else nullcontext(source)
    with checkout as preview:
        if tip == current:
            # Repairing a local adapter needs no second checkout of the policy library.
            verify_source_data(source)
        else:
            deploy_and_check(preview, preview, [], no_skills=True)
        with update_lock(source):
            backup = apply_update(project, source, tip, current, directories, preview, stage, hosts=hosts, groups=groups)
            finish_backup(backup, notices)
            return backup


def finish_backup(backup: Path, notices: list[str] | None) -> None:
    """Keep a short journal of successful updates; leave recovery and manual copies alone."""
    try:
        marker = "bailu-success-v1"
        (backup / marker).write_text(backup.name, encoding="ascii")
        completed = []
        for candidate in backup.parent.iterdir():
            metadata = candidate / marker
            if (re.fullmatch(r"[0-9a-f]{12}", candidate.name) and candidate.resolve() == candidate
                    and not (candidate / "failed").exists() and not metadata.is_symlink() and metadata.is_file()
                    and metadata.read_bytes() == candidate.name.encode("ascii")):
                completed.append((metadata.stat().st_mtime_ns, candidate))
        others = sorted((item for item in completed if item[1] != backup), reverse=True)
        for _, expired in others[UPDATE_BACKUP_KEEP - 1:]:
            shutil.rmtree(expired)
    except (OSError, RuntimeError) as error:
        cleanup_warning(notices, f"更新备份保留在 {backup.parent.as_posix()}：{error}")


def copy_deployment_tree(source: Path, destination: Path) -> None:
    def reject_junctions(folder, names):
        for name in names:
            path = Path(folder) / name
            if path.lstat().st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT:
                raise ValueError(f"部署目录含目录联接：{path}")
        return ()

    # copytree preserves symlinks but follows directory junctions on Windows.
    shutil.copytree(source, destination, symlinks=True, ignore=reject_junctions if sys.platform == "win32" else None)


def restore_snapshot(path: Path, before: Path, failed: Path, errors: list[str]) -> None:
    """Restore affected files in place and keep both versions for recovery."""
    try:
        current_link, saved_link = path.is_symlink(), before.is_symlink()
        current_dir, saved_dir = path.is_dir() and not current_link, before.is_dir() and not saved_link
        if current_dir and path.resolve() != path:
            raise ValueError("还原目标指向其他目录")
        if current_dir and saved_dir:
            names = {entry.name for entry in path.iterdir()} | {entry.name for entry in before.iterdir()}
            for name in sorted(names):
                restore_snapshot(path / name, before / name, failed / name, errors)
            return
        if current_link and saved_link and path.readlink() == before.readlink():
            return
        if not current_link and not saved_link and path.is_file() and before.is_file():
            if filecmp.cmp(path, before, shallow=False):
                return

        saved = before.exists() or saved_link
        if path.exists() or current_link:
            failed.parent.mkdir(parents=True, exist_ok=True)
            if current_dir:
                copy_deployment_tree(path, failed)
                shutil.rmtree(path)
            else:
                shutil.copy2(path, failed, follow_symlinks=False)
                if current_link or saved_link or saved_dir or not saved:
                    path.unlink()
        if saved:
            path.parent.mkdir(parents=True, exist_ok=True)
            if saved_dir:
                copy_deployment_tree(before, path)
            else:
                shutil.copy2(before, path, follow_symlinks=False)
    except (OSError, ValueError, RuntimeError) as error:
        errors.append(f"`{path.as_posix()}`：{error}")


def update_failure_reason(error: BaseException) -> str:
    if isinstance(error, KeyboardInterrupt):
        return "更新操作已中止。"
    if isinstance(error, SystemExit) and isinstance(error.code, int):
        return f"部署脚本未通过，退出码 {error.code}。"
    return str(error)


def apply_update(project: Path, source: Path, tip: str, current: str, directories: list[str],
                 preview: Path, stage: Path, *, hosts=(), groups=()) -> Path:
    if local_git(source, "rev-parse", "HEAD").stdout.strip() != current:
        raise SystemExit("预检期间框架版本发生变化，请重新检查更新。")
    status = local_git(source, "status", "--porcelain", "--untracked-files=no")
    if status.returncode or status.stdout:
        raise SystemExit("预检期间框架源码发生修改，请保存修改后重试。")
    # The candidate installer knows exactly which project adapters it writes.
    # Ask it to plan without writing so rollback includes new host paths too.
    record = install_record(project)
    no_skills = not (record.get("skillsEnabled", True) or groups or directories)
    plan_command = deploy_command(project, preview, directories, hosts, groups)
    if no_skills:
        plan_command.append("--no-skills")
    planned = subprocess.run([*plan_command, "--plan"], cwd=preview,
                             capture_output=True, text=True, encoding="utf-8", errors="replace",
                             env={**os.environ, "BAILU_PREVIOUS_SOURCE": str(source),
                                  "BAILU_GIT_EXECUTABLE": git_executable()})
    if planned.returncode:
        raise SystemExit(planned.stderr.strip() or planned.stdout.strip() or "无法预检部署路径。")
    plan = json.loads(planned.stdout)
    files = [project / name for name in [MANIFEST, *plan["rules"]] if name != "AGENTS.md" or project != source]
    legacy_name = ".pi/extensions/bailu-ask-user.ts"
    legacy = project / legacy_name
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
    # An empty .workbuddy or .claude activates an adapter on the next run.
    # Track only missing parents so rollback preserves existing host directories.
    new_parents = set()
    for parent in {project / name.parent for name in relative}:
        while parent != project and not parent.exists():
            new_parents.add(parent)
            parent = parent.parent
    backup = project_path(source, ".bailu/update-backups/" + uuid4().hex[:12])
    snapshots = {name: (stage / "retired-tools" if name in legacy_binaries else backup / "before") / name
                 for name in relative}
    for name, saved in snapshots.items():
        path = project / name
        project_path(project, str(name))
        if path.is_symlink():
            raise SystemExit(f"升级目标包含符号链接，请先确认路径：{path}")
        if path.exists():
            saved.parent.mkdir(parents=True, exist_ok=True)
            if path.is_dir():
                copy_deployment_tree(path, saved)
            else:
                shutil.copy2(path, saved)
    if tip != current:
        merged = local_git(source, "merge", "--ff-only", "--no-overwrite-ignore", tip)
        if merged.returncode:
            raise SystemExit(merged.stderr.strip() or merged.stdout.strip())
    try:
        if legacy_ownership := plan.get("legacyOwnership"):
            record.update(legacy_ownership)
            staged_record = stage / MANIFEST
            staged_record.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            staged_record.replace(project / MANIFEST)
        deploy_and_check(project, source, directories, no_skills=no_skills, hosts=hosts, groups=groups,
                         source_verified=True, source_commit=tip)
    except (OSError, ValueError, KeyError, SystemExit, KeyboardInterrupt) as error:
        rollback_errors = []
        if tip != current:
            try:
                reverted = local_git(source, "reset", "--keep", current)
                if reverted.returncode:
                    rollback_errors.append(f"源码：{reverted.stderr.strip() or reverted.stdout.strip()}")
            except OSError as rollback_error:
                rollback_errors.append(f"源码：{rollback_error}")
        for name, saved in snapshots.items():
            restore_snapshot(project / name, saved, backup / "failed" / name, rollback_errors)
        for parent in sorted(new_parents, key=lambda path: len(path.parts), reverse=True):
            try:
                if parent.is_dir() and parent.resolve() == parent and not any(parent.iterdir()):
                    parent.rmdir()
            except (OSError, RuntimeError) as cleanup_error:
                rollback_errors.append(f"`{parent.as_posix()}`：{cleanup_error}")
        reason = update_failure_reason(error)
        if rollback_errors:
            details = "\n".join(rollback_errors)
            raise SystemExit(f"{reason}\n回滚有未完成项，请保留备份 `{backup.as_posix()}`。\n{details}") from error
        restored = f"已恢复 {current[:12]} 的源码和部署文件，备份在 `{backup.as_posix()}`。"
        if isinstance(error, KeyboardInterrupt):
            print(restored, file=sys.stderr)
            raise
        raise SystemExit(f"{reason}\n{restored}") from error
    return backup


def run_update(project: Path, preferred: str | None, directories: list[str], check_only: bool, *, hosts=(), groups=()) -> int:
    notices = []
    try:
        report = update(project, preferred, directories, check_only, hosts=hosts, groups=groups, notices=notices)
    except (SystemExit, OSError, ValueError, KeyError, KeyboardInterrupt) as error:
        reason = update_failure_reason(error)
        result = "更新检查失败" if check_only else "更新失败"
        notes = "- " + reason.replace("\n", "\n  ")
        report = update_report(result, notes=notes)
        status = 130 if isinstance(error, KeyboardInterrupt) else 1
    else:
        status = 0
    if notices:
        lines = ["- " + notice.replace("\n", "\n  ") for notice in notices]
        report += "\n### 清理提示\n\n" + "\n".join(lines) + "\n"
    emit_update_report(project, report, persist=not check_only)
    return status


def main() -> None:
    global GIT_EXECUTABLE
    if sys.version_info < (3, 10):
        raise SystemExit("部署需要 Python 3.10 或更新版本。")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd(), help="要部署的现有项目目录")
    parser.add_argument("--git", type=Path, help="指定本机 Git 可执行文件的绝对路径")
    parser.add_argument("--mirror", choices=MIRRORS, help="首选镜像，失败后尝试另一个")
    parser.add_argument("--skills-dir", action="append", default=[], help="项目内的技能目录，可重复指定")
    parser.add_argument("--skill-group", action="append", default=[],
                        help="替换技能组，可重复，如 core、power-trading、office、design、data、all")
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
    if args.git is not None:
        GIT_EXECUTABLE = resolve_git(args.git)
    if args.check_update or args.update:
        raise SystemExit(run_update(project, args.mirror, args.skills_dir, args.check_update,
                                    hosts=args.host, groups=args.skill_group))
    existed = complete_checkout(project) or complete_checkout(project / "bailu-power-trading")
    source, mirror = checkout(project, args.mirror or "github")
    if existed:
        if (project / MANIFEST).is_file():
            raise SystemExit(run_update(project, args.mirror, args.skills_dir, False,
                                        hosts=args.host, groups=args.skill_group))
        mirror = resume_checkout(project, source, mirror)
    print(f"源码目录 {source}（{mirror}）")
    revision = local_git(source, "rev-parse", "HEAD") if (source / ".git").exists() else None
    source_commit = revision.stdout.strip() if revision and not revision.returncode else None
    deploy_and_check(project, source, args.skills_dir, hosts=args.host, groups=args.skill_group,
                     source_commit=source_commit)


if __name__ == "__main__":
    main()
