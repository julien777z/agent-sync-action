import logging
from enum import Enum, auto
from pathlib import Path
from typing import Final

from agent_sync.config import ActionConfig
from agent_sync.external_resources.directories import directory_destination, update_external_directory
from agent_sync.external_resources.skills import update_external_skill
from agent_sync.git import run_git
from agent_sync.models.registry import ExternalDirectory, ExternalSkill, ResourcesRegistry
from agent_sync.models.workspace import Workspace
from agent_sync.utils import load_optional_json_model
from agent_sync.workspace import SKILLS_DIRNAME, agents_dir

logger = logging.getLogger(__name__)

EXTERNAL_RESOURCES_FILENAME: Final[str] = "external_resources.json"


class ResourceUpdateStatus(Enum):
    """Describe the result of syncing one external resource."""

    WOULD_UPDATE = auto()
    UPDATED = auto()
    UNCHANGED = auto()


def load_updatable_resources(workspace: Workspace) -> list[ExternalSkill | ExternalDirectory]:
    """Return every registered resource that a refresh updates."""

    registry = load_optional_json_model(
        agents_dir(workspace) / EXTERNAL_RESOURCES_FILENAME, ResourcesRegistry
    )

    return [resource for resource in registry.resources if resource.update_on_sync] if registry else []


def vendored_directories(workspace: Workspace) -> list[Path]:
    """Return where each updated resource is vendored."""

    return [
        (
            agents_dir(workspace) / SKILLS_DIRNAME / resource.relative_path
            if isinstance(resource, ExternalSkill)
            else directory_destination(workspace, resource)
        )
        for resource in load_updatable_resources(workspace)
    ]


def registry_changed(workspace: Workspace, before: str) -> bool:
    """Report whether the registry differs from an earlier revision, or that revision is unavailable."""

    registry = agents_dir(workspace) / EXTERNAL_RESOURCES_FILENAME
    commit = ("cat-file", "-e", f"{before}^{{commit}}")

    if run_git(*commit, directory=workspace.root, expected=(0, 1, 128)).returncode != 0:
        fetched = run_git(
            "fetch", "--depth=1", "origin", before, directory=workspace.root, expected=(0, 1, 128)
        )

        if fetched.returncode != 0:
            logger.info("Earlier revision %s is unavailable: %s", before, fetched.stderr.strip())

            return registry.exists()

    compared = run_git(
        "diff", "--quiet", before, "HEAD", "--", str(registry), directory=workspace.root, expected=(0, 1)
    )

    return compared.returncode == 1


def sync_external_resources(workspace: Workspace, dry_run: bool, config: ActionConfig) -> None:
    """Update all registered external resources from their upstream sources."""

    updatable_resources = load_updatable_resources(workspace)

    if not updatable_resources:
        logger.info("No external resources are enabled for sync; nothing to update.")

        return

    changed_count = 0

    for resource in updatable_resources:
        if isinstance(resource, ExternalSkill):
            changed = update_external_skill(resource, agents_dir(workspace) / SKILLS_DIRNAME, dry_run, config)
            name = resource.local_name
        else:
            changed = update_external_directory(workspace, resource, dry_run)
            name = resource.name

        status = ResourceUpdateStatus.UNCHANGED

        if changed:
            changed_count += 1
            status = ResourceUpdateStatus.WOULD_UPDATE if dry_run else ResourceUpdateStatus.UPDATED

        logger.info("  %s (%s): %s", name, resource.repo, status.name.lower().replace("_", " "))

    if dry_run:
        logger.info("%d of %d external resource(s) would change.", changed_count, len(updatable_resources))
    else:
        logger.info("%d of %d external resource(s) changed.", changed_count, len(updatable_resources))
