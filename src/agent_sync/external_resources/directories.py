import json
import shutil
import tempfile
from pathlib import Path
from typing import Final

from agent_sync.external_resources.github import copy_legal_files, download_snapshot, resolve_revision
from agent_sync.models.registry import DirectorySourceMarker, ExternalDirectory
from agent_sync.models.workspace import Workspace
from agent_sync.utils import AgentSyncError, replace_tree, trees_differ
from agent_sync.workspace import agents_dir, contains, find_parent_blocker

SOURCE_MARKER: Final[str] = ".agent-sync-source.json"


def directory_destination(workspace: Workspace, resource: ExternalDirectory) -> Path:
    """Return where a reference directory is vendored."""

    return agents_dir(workspace) / "resources" / resource.name


def update_external_directory(workspace: Workspace, resource: ExternalDirectory, dry_run: bool) -> bool:
    """Replace one managed directory while preserving upstream file contents."""

    destination = directory_destination(workspace, resource)

    if not contains(workspace, destination) or find_parent_blocker(workspace, destination) is not None:
        raise AgentSyncError(f"Resource directory has an unsafe parent: {destination}")

    marker = DirectorySourceMarker(repo=resource.repo, source_path=resource.source_path)
    marker_text = json.dumps(marker.model_dump(), indent=2) + "\n"

    if destination.is_symlink():
        raise AgentSyncError(f"Resource directory is a link: {destination}")

    if destination.exists():
        marker_path = destination / SOURCE_MARKER

        if (
            marker_path.is_symlink()
            or not marker_path.is_file()
            or marker_path.read_text(encoding="utf-8") != marker_text
        ):
            raise AgentSyncError(f"Resource directory is not managed by {resource.repo}: {destination}")

    with tempfile.TemporaryDirectory(prefix="agent-sync-resource-") as temporary_directory:
        working_directory = Path(temporary_directory)
        revision = resolve_revision(resource.repo)
        source_root = download_snapshot(resource.repo, revision, working_directory / "source")
        source = source_root / resource.source_path
        source_chain = (source, *source.parents)

        if (
            any(path.is_symlink() for path in source_chain if path.is_relative_to(source_root))
            or not source.is_dir()
        ):
            raise AgentSyncError(
                f"Resource source directory does not exist: {resource.repo}/{resource.source_path}"
            )

        if any(path.is_symlink() for path in source.rglob("*")):
            raise AgentSyncError(f"Resource source contains a link: {resource.repo}/{resource.source_path}")

        if (source / SOURCE_MARKER).exists():
            raise AgentSyncError(
                f"Resource source uses reserved marker name: {resource.repo}/{resource.source_path}"
            )

        staged = working_directory / "resource"
        shutil.copytree(source, staged)

        copy_legal_files(staged, source_root)

        (staged / SOURCE_MARKER).write_text(marker_text, encoding="utf-8")

        changed = trees_differ(staged, destination)

        if changed and not dry_run:
            replace_tree(staged, destination, destination if destination.exists() else None)

    return changed
