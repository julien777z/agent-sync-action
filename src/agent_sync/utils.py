import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ValidationError


class AgentSyncError(ValueError):
    """Report invalid canonical input or an unsafe generated state."""


COMMAND_TIMEOUT: Final[timedelta] = timedelta(minutes=5)
SAFE_SLUG_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
type TreeEntry = tuple[Literal["file", "directory", "link", "other"], bytes]


def ensure_trailing_newline(text: str) -> str:
    """Return text with a trailing newline."""

    return text if text.endswith("\n") else text + "\n"


def escapes_base_directory(value: Path) -> bool:
    """Report whether a path is absolute or reaches outside its base with a parent segment."""

    return value.is_absolute() or ".." in value.parts


def run_command(
    command: list[str], *, cwd: Path | None = None, env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run one command to completion within the time limit and capture its output."""

    try:
        return subprocess.run(
            command,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=COMMAND_TIMEOUT.total_seconds(),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"`{' '.join(command)}` timed out after {COMMAND_TIMEOUT}") from exc


def load_json_model[T: BaseModel](
    path: Path,
    model: type[T],
) -> T | None:
    """Load and validate a typed JSON file when it exists."""

    if not path.exists():
        return None

    raw = path.read_text(encoding="utf-8")

    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AgentSyncError(f"Invalid JSON in {path}: {exc}") from exc

    try:
        return model.model_validate(value)
    except ValidationError as exc:
        raise AgentSyncError(f"Invalid source at {path}: {exc}") from exc


def validate_slug(slug: str, source_path: Path) -> str:
    """Return a safe canonical slug or reject the source path."""

    if not SAFE_SLUG_PATTERN.fullmatch(slug):
        raise AgentSyncError(f"Invalid slug '{slug}' from {source_path}")

    return slug


def trees_differ(source: Path, destination: Path) -> bool:
    """Report whether two directory trees contain different files."""

    return snapshot_tree(source) != snapshot_tree(destination)


def replace_tree(source: Path, destination: Path, current: Path | None) -> None:
    """Replace a directory from a sibling staging area, restoring the original on failure."""

    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".agent-sync-stage-", dir=destination.parent) as stage_root:
        stage = Path(stage_root)
        replacement = stage / "replacement"
        previous = stage / "previous"
        shutil.copytree(source, replacement)

        if current is not None:
            os.replace(current, previous)
        try:
            os.replace(replacement, destination)
        except OSError:
            if current is not None:
                os.replace(previous, current)
            raise


def snapshot_tree(directory: Path) -> dict[str, TreeEntry]:
    """Read every tree entry without following links into a comparable snapshot."""

    if not directory.is_dir():
        return {}

    entries: dict[str, TreeEntry] = {}
    for path in sorted(directory.rglob("*")):
        relative_path = str(path.relative_to(directory))

        if path.is_symlink():
            entries[relative_path] = ("link", os.fsencode(os.readlink(path)))
        elif path.is_file():
            entries[relative_path] = ("file", path.read_bytes())
        elif path.is_dir():
            entries[relative_path] = ("directory", b"")
        else:
            entries[relative_path] = ("other", b"")

    return entries
