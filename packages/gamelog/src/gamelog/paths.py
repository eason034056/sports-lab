"""Refuse a game-log directory that sits inside a git checkout.

The check is the one the schedule publisher and the SPO-185 and SPO-186
writers use. The path itself counts, not only its parents, because a
checkout root contains ``.git`` directly. ``..`` is collapsed with
``abspath``, and a symlink is checked at its target via ``resolve``.
"""

from __future__ import annotations

import os
from pathlib import Path


class PublishPathError(ValueError):
    """The output directory is inside a git work tree, or the version is unsafe."""


def path_inside_repository(path: Path) -> bool:
    """True when ``path``, a ``..`` form of it, or its symlink target is in git."""
    return any(_under_git_root(view) for view in _path_views(path))


def ensure_outside_repository(path: Path) -> Path:
    """Return the absolute output directory, or raise ``PublishPathError``.

    Nothing is created. Call this before ``mkdir`` so a refused path leaves
    the checkout untouched.
    """
    if path_inside_repository(path):
        raise PublishPathError(f"refusing to write inside the git repository: {path}")
    return Path(os.path.abspath(Path(os.path.expanduser(path))))


def _path_views(path: Path) -> tuple[Path, Path]:
    """Return the absolute path and the symlink-resolved path."""
    expanded = Path(os.path.expanduser(path))
    return Path(os.path.abspath(expanded)), expanded.resolve(strict=False)


def _under_git_root(path: Path) -> bool:
    """True when ``path`` is a work tree or a directory inside one."""
    for candidate in (path, *path.parents):
        if (candidate / ".git").exists():
            return True
    return False
