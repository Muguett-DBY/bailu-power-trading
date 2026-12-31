"""Resolve the project and its user-owned stores consistently across commands."""

import json
import os
from pathlib import Path


ECNOTE_OVERLAY = ".overlay-v1"


def archive_ids(archive, *, include_empty=False):
    """One scan for regular snapshot files. Audit also needs to see empty orphans."""
    if not (archive / "docs").is_dir():
        return set()
    with os.scandir(archive / "docs") as entries:
        return {e.name[:-3] for e in entries if e.name.endswith(".md") and e.is_file(follow_symlinks=False)
                and (include_empty or e.stat(follow_symlinks=False).st_size)}


def project_arguments(parser, actions):
    """The directory can precede or follow a subcommand in all project tools."""
    parser.add_argument("--project", type=Path, help="项目根目录")
    for action in actions.choices.values():
        action.add_argument("--project", type=Path, dest="action_project", metavar="PROJECT", help="项目根目录")
    args = parser.parse_args()
    if args.action_project:
        if args.project and args.project.resolve() != args.action_project.resolve():
            parser.error("请为本次操作指定同一项目目录。")
        args.project = args.action_project
    return args


def unredirected(path: Path, label: str) -> Path:
    if path.resolve() != path:
        raise ValueError(f"{label}路径指向其他位置：{path}")
    return path


def deployment_project(framework: Path, project_arg: Path | None = None) -> Path | None:
    framework = framework.resolve()
    current = Path.cwd()
    choices = (project_arg.resolve(strict=True),) if project_arg is not None else dict.fromkeys(
        (current, *current.parents, framework, *framework.parents)
    )
    for project in choices:
        manifest = project / ".bailu-install.json"
        if manifest.is_file():
            record = json.loads(manifest.read_text(encoding="utf-8"))
            if (project / record.get("framework", ".")).resolve() == framework:
                return project
    if project_arg is not None:
        raise ValueError(f"部署记录未指向当前框架：{project_arg}")
    return None


def user_store(project_arg: Path | None, name: str, label: str) -> Path:
    if project_arg is None:
        current = Path.cwd()
        project_arg = next(
            (path for path in (current, *current.parents) if (path / ".bailu-install.json").is_file()),
            current,
        )
    project = project_arg.resolve(strict=True)
    home = Path.home().resolve()
    if not project.is_dir() or project == project.parent or project == home or project in home.parents:
        raise ValueError("请选择现有的独立项目目录")
    return unredirected(project / name, label)
