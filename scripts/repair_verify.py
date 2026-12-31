"""Run the framework's existing checks on an isolated, staged repair."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

if __package__:
    from .bootstrap import git_executable
else:
    from bootstrap import git_executable


class VerificationError(RuntimeError):
    """A local verification check could not pass."""


def verify(repo: Path, paths: tuple[str, ...]) -> list[str]:
    """Return the names of the checks that passed, or raise with local diagnostics."""
    roots = {path.split("/", 1)[0] for path in paths}
    checks = [
        ("Git 补丁检查", (git_executable(), "diff", "--check", "HEAD", "--")),
        ("知识库完整性", (sys.executable, "scripts/knowledge_coverage.py", "--check", "--summary")),
    ]
    if roots & {".github", "AGENTS.md", "BOT.md", "scripts", "skills", "skills-lock.json", "knowledge"}:
        checks.append(("框架脚本回归", (sys.executable, "-m", "unittest", "discover", "-s", "scripts")))
    if any(path.startswith(".github/workflows/") for path in paths) and (lint := shutil.which("actionlint")):
        checks.append(("GitHub Actions 检查", (lint,)))
    for package, skill_group, label in (("office", "office", "办公回归"), ("analysis", "data", "分析回归")):
        if (package in roots or any(path.startswith(f"skills/{skill_group}/") for path in paths)
                or (package == "office" and "scripts/project_knowledge.py" in paths)):
            checks.append((label, ("uv", "run", "--project", package, "--locked", "--isolated", "--python", "3.10",
                                   "python", "-m", "unittest", "discover", "-s", package)))
    retrieval = {"scripts/bot_search.py", "scripts/bot_export.py", "scripts/lookup.py", "scripts/policy_text.py",
                 "scripts/handbook_questions.py", "scripts/knowledge_coverage.py"}
    if "bot" in roots or "BOT.md" in roots or retrieval.intersection(paths):
        checks.append(("机器人接口回归", ("uv", "run", "--project", "bot", "--locked", "--isolated", "--python", "3.13",
                                   "python", "-m", "unittest", "discover", "-s", "bot")))
    if roots & {"knowledge", "tools"}:
        checks.append(("Go 回归", ("go", "-C", "tools/bailu", "test", "-count=1", "./...")))

    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1", "GIT_TERMINAL_PROMPT": "0"}
    for name in ("GH_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "GITEE_TOKEN",
                 "GITEE_ACCESS_TOKEN", "BAILU_GITEE_TOKEN"):
        env.pop(name, None)
    completed = []
    for label, command in checks:
        timeout = 900 if label == "框架脚本回归" else 240
        try:
            result = subprocess.run(command, cwd=repo, env=env, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            raise VerificationError(f"{label}超时（{timeout} 秒）") from None
        except OSError as error:
            raise VerificationError(f"{label}无法启动：{error}") from None
        if result.returncode:
            detail = (result.stderr.strip() or result.stdout.strip())[-4000:]
            raise VerificationError(f"{label}失败（退出码 {result.returncode}）\n{detail}".rstrip())
        completed.append(label)
    return completed
