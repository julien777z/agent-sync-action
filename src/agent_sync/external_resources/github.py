import re
import shutil
from pathlib import Path
from typing import Final

from agent_sync.git import run_git
from agent_sync.utils import AgentSyncError

LEGAL_FILE_PREFIXES: Final[tuple[str, ...]] = ("LICENSE", "COPYING", "NOTICE")
COMMIT_SHA: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{40}")
REPOSITORY_URL_TEMPLATE: Final[str] = "https://github.com/{repository}.git"


def resolve_revision(repository: str) -> str:
    """Resolve a GitHub repository HEAD to one immutable commit SHA."""

    url = REPOSITORY_URL_TEMPLATE.format(repository=repository)
    listed = run_git("ls-remote", url, "HEAD", directory=Path.cwd()).stdout
    revision = listed.partition("\t")[0]

    if COMMIT_SHA.fullmatch(revision) is None:
        raise AgentSyncError(f"`git ls-remote` found no HEAD commit for {repository}: {listed!r}")

    return revision


def download_snapshot(repository: str, revision: str, destination: Path) -> Path:
    """Fetch one GitHub revision over git and return its checked-out repository root."""

    source_root = destination / "repository"
    source_root.mkdir(parents=True)

    url = REPOSITORY_URL_TEMPLATE.format(repository=repository)

    run_git("init", "--quiet", directory=source_root)
    run_git("fetch", "--quiet", "--depth", "1", url, revision, directory=source_root)
    run_git(
        "checkout",
        "--quiet",
        "--detach",
        "FETCH_HEAD",
        directory=source_root,
        environment={"GIT_LFS_SKIP_SMUDGE": "1"},
    )

    shutil.rmtree(source_root / ".git")

    reject_escaping_links(repository, source_root)

    return source_root


def reject_escaping_links(repository: str, source_root: Path) -> None:
    """Fail when a snapshot links outside itself, where vendoring would copy the runner's own files."""

    root = source_root.resolve()

    for path in source_root.rglob("*"):
        if path.is_symlink() and not path.resolve().is_relative_to(root):
            raise AgentSyncError(
                f"{repository} contains a link that leaves the repository: {path.relative_to(source_root)}"
            )


def copy_legal_files(destination: Path, source_root: Path, *, overwrite_existing: bool = False) -> None:
    """Copy repository-root legal files beside vendored content."""

    for entry in sorted(source_root.iterdir()):
        if not entry.is_file() or not entry.name.upper().startswith(LEGAL_FILE_PREFIXES):
            continue

        target = destination / entry.name

        if target.is_symlink():
            if not overwrite_existing:
                raise AgentSyncError(f"Conflicting legal link in {destination}: {entry.name}")

            target.unlink()

        if target.is_dir():
            raise AgentSyncError(f"Conflicting legal directory in {destination}: {entry.name}")

        if target.exists() and not overwrite_existing:
            if target.read_bytes() != entry.read_bytes():
                raise AgentSyncError(f"Conflicting legal file in {destination}: {entry.name}")

            continue

        shutil.copy2(entry, target)
