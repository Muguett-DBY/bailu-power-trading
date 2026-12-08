"""Resolve the project and its user-owned stores consistently across commands."""

from pathlib import Path


def unredirected(path: Path, label: str) -> Path:
    if path.resolve() != path:
        raise ValueError(f"{label}路径指向其他位置：{path}")
    return path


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
