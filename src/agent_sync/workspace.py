import os
import shutil
from pathlib import Path
from typing import Final

from agent_sync.models.workspace import Workspace
from agent_sync.utils import AgentSyncError

SKILLS_DIRNAME: Final[str] = "skills"


def agents_dir(workspace: Workspace) -> Path:
    """Return the canonical agent source directory."""

    return workspace.root / workspace.agents_dirname


def output_root(workspace: Workspace) -> Path:
    """Return the directory that holds every generated harness tree."""

    return workspace.root / workspace.output_dirname if workspace.output_dirname else workspace.root


def is_relocated(workspace: Workspace) -> bool:
    """Report whether generated harness trees sit outside the repository root."""

    return output_root(workspace) != workspace.root


def settings_dir(workspace: Workspace) -> Path:
    """Return the canonical harness settings directory."""

    return agents_dir(workspace) / "settings"


def models_dir(workspace: Workspace) -> Path:
    """Return the canonical agent model override directory."""

    return agents_dir(workspace) / "models"


def read_output_text(path: Path) -> str | None:
    """Read an output's text when it exists, replacing undecodable bytes so it compares as changed."""

    if not path.exists():
        return None

    return path.read_text(encoding="utf-8", errors="replace")


def read_link(path: Path) -> str | None:
    """Read a symlink target without following it."""

    if not path.is_symlink():
        return None

    return os.readlink(path)


def replace_text(workspace: Workspace, path: Path, content: str, executable: bool) -> None:
    """Replace a path with a generated UTF-8 file."""

    prepare_parent(workspace, path)

    if path.is_symlink() or path.is_dir():
        delete_path(workspace, path)

    path.write_text(content, encoding="utf-8")

    path.chmod(0o755 if executable else 0o644)


def replace_link(workspace: Workspace, path: Path, target: Path) -> None:
    """Replace a path with a relative symlink."""

    prepare_parent(workspace, path)

    if path.exists(follow_symlinks=False):
        delete_path(workspace, path)

    path.symlink_to(os.path.relpath(target, path.parent))


def find_parent_blocker(workspace: Workspace, path: Path) -> Path | None:
    """Return the outermost non-directory ancestor that would make an output unsafe to write."""

    current = workspace.root

    for part in path.parent.relative_to(workspace.root).parts:
        current /= part

        if current.is_symlink() or (current.exists() and not current.is_dir()):
            return current

    return None


def prepare_parent(workspace: Workspace, path: Path) -> None:
    """Replace an unsafe output ancestor, then create the output parent directory."""

    blocker = find_parent_blocker(workspace, path)

    if blocker is not None:
        delete_path(workspace, blocker)

    path.parent.mkdir(parents=True, exist_ok=True)


def contains(workspace: Workspace, path: Path) -> bool:
    """Report whether a path resolves to somewhere inside this repository."""

    return (path.parent.resolve() / path.name).is_relative_to(workspace.root.resolve())


def delete_path(workspace: Workspace, path: Path) -> None:
    """Delete a file, directory, or symlink without following links."""

    if not contains(workspace, path):
        raise AgentSyncError(f"Refusing to delete {path}, which resolves outside the repository")

    if path.is_symlink():
        path.unlink()

        return

    if not path.exists():
        return

    if path.is_dir():
        shutil.rmtree(path)

        return

    path.unlink()
