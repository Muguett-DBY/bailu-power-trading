"""Prepare, verify and submit an isolated repair to the Bailu framework."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import contextlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
from uuid import uuid4

if __package__:
    from . import bootstrap
    from .project_paths import project_arguments, user_store
    from .repair_publish import inspect_pull, publish
    from .repair_verify import verify
else:
    import bootstrap
    from project_paths import project_arguments, user_store
    from repair_publish import inspect_pull, publish
    from repair_verify import verify


STORE = ".bailu/repairs"
SOURCE = "bailu-power-trading"
PLATFORMS = ("github", "gitee", "both")
CASE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
SOURCE_ROOTS = {".github", "analysis", "docs", "integrations", "office", "scripts", "skills", "tools"}
ROOT_FILES = {".gitattributes", ".gitignore", "AGENTS.md", "CHANGELOG.md", "README.md", "README.en.md", "skills-lock.json"}
EXCLUDED_PARTS = {".cache", ".venv", "__pycache__", "downloads", "research", "work"}
SOURCE_EXTENSIONS = {".go", ".json", ".md", ".mod", ".ps1", ".py", ".sh", ".sum", ".toml", ".ts", ".yml", ".yaml", ".lock"}
CREDENTIAL = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{20,}"
    r"|https?://[^\s/:]+:[^\s/@]+@"
    r"|(?:access_token|api[_-]?key|password|secret)[\"']?\s*[:=]\s*[\"'][A-Za-z0-9_./+=-]{24,}[\"']",
    re.IGNORECASE,
)


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        [bootstrap.git_executable(), "--no-replace-objects", *args], cwd=repo, env=os.environ,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode:
        raise RuntimeError(f"Git {args[0]} 失败：{result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, value: dict) -> None:
    stream = tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def store_path(project: Path | None) -> Path:
    return user_store(project, STORE, "框架修复目录")


def prepare_store(store: Path) -> None:
    store.mkdir(parents=True, exist_ok=True)
    ignore = store / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n!.gitignore\n", encoding="utf-8")


def configured_platform(store: Path) -> str:
    config = store / "config.json"
    return read_json(config)["auto_publish"] if config.is_file() else "off"


def case_folder(store: Path, name: str) -> Path:
    if not CASE_ID.fullmatch(name):
        raise ValueError("修复编号只接受小写字母、数字和连字符，长度为 1 至 48。")
    folder = store / name
    if folder.resolve() != folder:
        raise ValueError("修复目录必须位于当前项目中。")
    return folder


def case_status(store: Path, folder: Path, *, remote: bool = False) -> dict:
    source = folder / SOURCE
    record = {**read_json(folder / "case.json"), "source": str(source), "auto_publish": configured_platform(store)}
    submissions = record.get("submissions", {})
    if remote and submissions:
        with ThreadPoolExecutor(max_workers=2) as pool:
            queries = {name: pool.submit(inspect_pull, source, name, result["url"])
                       for name, result in submissions.items() if result.get("url")}
        upstream = {name: query.result() for name, query in queries.items()}
        record["upstream"] = upstream
        for name, result in upstream.items():
            if result["status"] == "ok" and result.get("head") != record.get("commit"):
                result.update(status="pending", reason="远端 PR 与本地验证的提交不一致。")
        if any(r["status"] == "ok" and (r.get("checks") == "failed" or r.get("state") == "closed")
               for r in upstream.values()):
            record["status"] = "failed"
        elif len(upstream) < len(submissions) or any(
                r["status"] != "ok" or r.get("checks") == "pending" or
                (name == "github" and r.get("state") == "open" and r.get("checks") == "unavailable")
                for name, r in upstream.items()):
            record["status"] = "pending"
        else:
            record["status"] = "merged" if all(r.get("state") == "merged" for r in upstream.values()) else "submitted"
    return record


def start(store: Path, folder: Path, preferred: str) -> dict:
    prepare_store(store)
    folder.mkdir(exist_ok=True)
    record_path = folder / "case.json"
    with bootstrap.update_lock(folder):
        if not record_path.is_file():
            with contextlib.redirect_stdout(sys.stderr):
                if (folder / SOURCE).exists():
                    mirror = bootstrap.resume_checkout(folder, folder / SOURCE, preferred)
                    source = folder / SOURCE
                else:
                    source, mirror = bootstrap.checkout(folder, preferred)
            base = git(source, "rev-parse", "HEAD").strip()
            branch = f"bailu-repair/{folder.name}-{uuid4().hex[:10]}"
            git(source, "switch", "-c", branch)
            save_json(record_path, {"case": folder.name, "base_commit": base, "branch": branch,
                                    "mirror": mirror, "status": "ready"})
    return case_status(store, folder)


def worktree_paths(source: Path) -> tuple[str, ...]:
    entries = git(source, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    return tuple(entry[3:] for entry in entries.rstrip("\0").split("\0") if entry)


def source_path(path: str) -> bool:
    file = PurePosixPath(path)
    parts = file.parts
    if len(parts) == 1:
        return path in ROOT_FILES
    if set(parts) & EXCLUDED_PARTS or file.suffix.lower() not in SOURCE_EXTENSIONS:
        return False
    if parts[0] == "knowledge":
        return len(parts) == 3 and parts[1] == "handbook" and file.suffix.lower() == ".md"
    if parts[0] == ".github":
        return len(parts) == 3 and parts[1] == "workflows" and file.suffix.lower() in {".yml", ".yaml"}
    return parts[0] in SOURCE_ROOTS and not any(part.startswith(".") for part in parts)


def check_paths(paths: tuple[str, ...]) -> None:
    rejected = [path for path in paths if not source_path(path)]
    if rejected:
        raise ValueError("修复只提交框架源码和文档。请移出副本中的其他文件：" + "、".join(rejected))


def check_text(value: str) -> None:
    if CREDENTIAL.search(value):
        raise ValueError("提交内容疑似包含凭据，请在修复副本内移除后重新验证。")


def verify_case(store: Path, folder: Path) -> dict:
    path = folder / "case.json"
    source = folder / SOURCE
    with bootstrap.update_lock(folder):
        record = read_json(path)
        base = record["base_commit"]
        if git(source, "rev-parse", "HEAD").strip() != record.get("commit", base):
            raise ValueError("修复副本的 Git 提交已变化，请在原修复分支用验证命令生成补丁。")
        if git(source, "branch", "--show-current").strip() != record["branch"]:
            raise ValueError("请切换回该修复的分支后再验证。")
        changed = worktree_paths(source)
        if not changed:
            if record.get("commit"):
                return case_status(store, folder)
            raise ValueError("修复副本里还没有源码改动。")
        check_paths(changed)
        git(source, "add", "--all", "--", *changed)
        pending = git(source, "diff", "--cached", "--name-only", "--no-renames", "-z", base)
        paths = tuple(path for path in pending.split("\0") if path)
        if not paths:
            raise ValueError("修复副本和官方起点没有差异。")
        check_paths(paths)
        if any(line.startswith("-\t-\t") for line in git(source, "diff", "--cached", "--numstat", base).splitlines()):
            raise ValueError("修复提交需要可审查的文本补丁。业务原件和二进制样例留在项目内。")
        entries = git(source, "ls-files", "--stage", "-z", "--", *paths).rstrip("\0").split("\0")
        if any(entry.split(" ", 1)[0] not in {"100644", "100755"} for entry in entries if entry):
            raise ValueError("修复补丁只包含普通文件。")
        diff = git(source, "diff", "--cached", "--no-ext-diff", "--unified=0", base)
        check_text("\n".join(line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++")))
        tree = git(source, "write-tree").strip()
        checks = verify(source, paths)
        if git(source, "write-tree").strip() != tree or git(source, "diff-files", "--name-only").strip() or git(
                source, "ls-files", "--others", "--exclude-standard").strip():
            raise RuntimeError("验证改变了准备提交的文件，请核对改动后重试。")
        if git(source, "rev-parse", "HEAD^{tree}").strip() == tree:
            raise ValueError("修复副本中没有新的源码改动。")
        git(source, "-c", "user.name=Bailu Repair", "-c", "user.email=bailu-repair@users.noreply.github.com", "-c",
            f"core.hooksPath={os.devnull}", "-c", "commit.gpgsign=false", "commit", "-m", f"Verify framework repair {folder.name}")
        record.update(status="verified", commit=git(source, "rev-parse", "HEAD").strip(), tree=tree,
                      paths=list(paths), checks=checks)
        save_json(path, record)
    return case_status(store, folder)


def submit_case(store: Path, folder: Path, platform: str | None, title: str, summary: str) -> dict:
    target = platform or configured_platform(store)
    if target not in PLATFORMS:
        raise ValueError("当前项目自动提交已关闭。获得本轮授权后可指定提交平台。")
    title, summary = title.strip(), summary.strip()
    if not title or len(title) > 120 or "\n" in title or not summary or len(summary) > 4000:
        raise ValueError("请填写简短的修复标题和可公开的复现、改动及预期结果。")
    check_text(title + "\n" + summary)
    path = folder / "case.json"
    source = folder / SOURCE
    with bootstrap.update_lock(folder):
        record = read_json(path)
        commit = record.get("commit")
        if not commit or worktree_paths(source) or git(source, "rev-parse", "HEAD").strip() != commit or git(
                source, "rev-parse", f"refs/heads/{record['branch']}").strip() != commit:
            raise ValueError("修复补丁尚未验证，或验证后出现改动。请先运行 verify。")
        checks = "\n".join(f"- {check}" for check in record["checks"])
        body = f"## 问题与修复\n\n{summary}\n\n## 验证\n\n{checks}\n"
        results = record.setdefault("submissions", {})
        requested = PLATFORMS[:2] if target == "both" else (target,)
        record["status"] = "pending"
        for name in requested:
            results.setdefault(name, {"status": "pending", "reason": "等待提交到该平台"})
        for name in requested:
            result = publish(source, name, record["branch"], record["base_commit"], title, body)
            if result["status"] == "pending":
                result["attempted_commit"] = commit
                if old_url := results.get(name, {}).get("url"):
                    result.setdefault("url", old_url)
            else:
                result["commit"] = commit
            results[name] = result
            save_json(path, record)
        if all(result.get("commit") == commit and result["status"] != "pending" for result in results.values()):
            record["status"] = "submitted"
        save_json(path, record)
    return case_status(store, folder)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    init = actions.add_parser("start")
    init.add_argument("case")
    init.add_argument("--mirror", choices=bootstrap.MIRRORS, default="github")
    actions.add_parser("verify").add_argument("case")
    status = actions.add_parser("status")
    status.add_argument("case", nargs="?")
    status.add_argument("--remote", action="store_true", help="查询已提交 PR 的审阅与检查状态")
    config = actions.add_parser("configure")
    config.add_argument("--auto-publish", choices=("off", *PLATFORMS), required=True)
    submission = actions.add_parser("publish")
    submission.add_argument("case")
    submission.add_argument("--platform", choices=PLATFORMS)
    submission.add_argument("--title", required=True)
    submission.add_argument("--summary", required=True)
    args = project_arguments(parser, actions)
    try:
        store = store_path(args.project)
        if args.action == "configure":
            prepare_store(store)
            save_json(store / "config.json", {"auto_publish": args.auto_publish})
            result = {"auto_publish": args.auto_publish}
        elif args.action == "status" and args.case is None:
            if args.remote:
                raise ValueError("查询远端 PR 状态时请指定修复编号。")
            result = {"auto_publish": configured_platform(store),
                      "cases": sorted(path.parent.name for path in store.glob("*/case.json"))}
        else:
            folder = case_folder(store, args.case)
            if args.action != "start" and not (folder / "case.json").is_file():
                raise ValueError("未找到该修复编号。请先用 start 建立修复副本。")
            if args.action == "start":
                result = start(store, folder, args.mirror)
            elif args.action == "verify":
                result = verify_case(store, folder)
            elif args.action == "publish":
                result = submit_case(store, folder, args.platform, args.title, args.summary)
            else:
                result = case_status(store, folder, remote=args.remote)
    except (OSError, ValueError, RuntimeError, SystemExit) as error:
        print(json.dumps({"status": "failed", "reason": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return {"pending": 3, "failed": 1}.get(result.get("status"), 0)


if __name__ == "__main__":
    raise SystemExit(main())
