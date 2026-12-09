import logging
import tempfile
from pathlib import Path
from typing import Final

from agent_sync.config import ActionConfig
from agent_sync.document import parse_markdown, render_front_matter
from agent_sync.external_resources.github import copy_legal_files, download_snapshot, resolve_revision
from agent_sync.external_resources.installer import (
    install_skill,
    locate_skill_directory,
    supplement_root_assets,
)
from agent_sync.models.document import SkillFrontMatter
from agent_sync.models.registry import ExternalSkill
from agent_sync.skill_tree import locate_skill_by_name
from agent_sync.utils import replace_tree, trees_differ

logger = logging.getLogger(__name__)

UPSTREAM_SHORT_DESCRIPTION_KEY: Final[str] = "agent_sync_upstream_short_description"
LOCAL_SHORT_DESCRIPTION_KEY: Final[str] = "agent_sync_local_short_description"


def install_upstream_skill(skill: ExternalSkill, working_directory: Path, config: ActionConfig) -> Path:
    """Install one skill from a pinned upstream snapshot, with its root assets and legal files."""

    revision = resolve_revision(skill.repo)
    source_root = download_snapshot(skill.repo, revision, working_directory / "source")
    selected_root = source_root

    if skill.source_path is not None:
        selected_root = source_root / skill.source_path
        document = selected_root / "SKILL.md"

        if (
            any(path.is_symlink() for path in document.parents if path.is_relative_to(source_root))
            or document.is_symlink()
            or not document.is_file()
            or any(path.is_symlink() for path in selected_root.rglob("*"))
        ):
            raise RuntimeError(f"Skill source must have SKILL.md and contain no links: {skill.source_path}")

    install_skill(skill, working_directory, selected_root, config)

    installed = locate_skill_directory(working_directory, skill.upstream_skill, excluded_root=source_root)
    source_skill = (
        selected_root
        if skill.source_path is not None
        else locate_skill_directory(source_root, skill.upstream_skill)
    )

    if source_skill == source_root:
        supplement_root_assets(installed, source_root)

    copy_legal_files(installed, source_root, overwrite_existing=True)

    return installed


def locate_vendored_skill(skill: ExternalSkill, skills_dir: Path) -> Path | None:
    """Find where the skill is vendored now, under its local name or the name it is renamed from."""

    current = locate_skill_by_name(skills_dir, skill.local_name)
    previous = (
        locate_skill_by_name(skills_dir, skill.name)
        if skill.skill_name_override is not None and skill.name != skill.local_name
        else None
    )

    if current is None:
        return previous

    if previous is not None and previous != current:
        raise RuntimeError(
            f"Both '{skill.name}' and '{skill.local_name}' exist; resolve the old skill before syncing"
        )

    return current


def read_local_short_description(skill: ExternalSkill, current: Path) -> str | None:
    """Return the vendored copy's summary when it is a local edit to keep across refreshes."""

    if current.is_symlink():
        raise RuntimeError(f"Skill directory is a link, not a managed installation: {current}")

    document = current / "SKILL.md"
    front_matter, _ = parse_markdown(document.read_text(encoding="utf-8"), SkillFrontMatter, str(document))
    metadata = front_matter.metadata or {}

    if metadata.get("source") != f"https://github.com/{skill.repo}":
        raise RuntimeError(f"Skill directory is not managed by {skill.repo}: {current}")

    local_summary = (front_matter.model_extra or {}).get("short_description")

    if not isinstance(local_summary, str):
        return None

    if UPSTREAM_SHORT_DESCRIPTION_KEY not in metadata and LOCAL_SHORT_DESCRIPTION_KEY not in metadata:
        raise RuntimeError(
            f"Skill summary origin is unknown: {document}. "
            f"Set metadata.{LOCAL_SHORT_DESCRIPTION_KEY}: true to keep the local summary, "
            "or remove short_description to use the upstream value."
        )

    locally_authored = metadata.get(LOCAL_SHORT_DESCRIPTION_KEY) is True

    return (
        local_summary
        if locally_authored or local_summary != metadata.get(UPSTREAM_SHORT_DESCRIPTION_KEY)
        else None
    )


def move_skill_into_place(installed: Path, destination: Path, current: Path | None, skills_dir: Path) -> None:
    """Replace or move the vendored skill to its declared folder, removing folders it empties."""

    if (destination.exists() or destination.is_symlink()) and current != destination:
        raise RuntimeError(f"Skill destination already exists: {destination}")

    for parent in destination.parents:
        if parent == skills_dir:
            break

        if parent.is_symlink() or (parent / "SKILL.md").exists():
            raise RuntimeError(f"Skill category is occupied by a skill or link: {parent}")

    if current is not None and current != destination and current in destination.parents:
        raise RuntimeError(f"Skill destination is inside its existing directory: {destination}")

    replace_tree(installed, destination, current)

    if current is None or current == destination:
        return

    folder = current.parent

    while folder != skills_dir and folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
        folder = folder.parent


def update_external_skill(
    skill: ExternalSkill, skills_dir: Path, dry_run: bool, config: ActionConfig
) -> bool:
    """Update one external skill from a single immutable source snapshot."""

    logger.info("Updating %s from %s", skill.local_name, skill.repo)

    with tempfile.TemporaryDirectory(prefix="agent-sync-skill-") as temporary_directory:
        installed = install_upstream_skill(skill, Path(temporary_directory), config)
        current = locate_vendored_skill(skill, skills_dir)
        short_description = read_local_short_description(skill, current) if current is not None else None

        normalize_skill_metadata(installed, skill, short_description)

        destination = skills_dir / skill.relative_path
        changed = current not in (None, destination) or trees_differ(installed, destination)

        if changed and not dry_run:
            move_skill_into_place(installed, destination, current, skills_dir)

    return changed


def normalize_skill_metadata(
    installed: Path, skill: ExternalSkill, short_description: str | None = None
) -> None:
    """Rewrite installed skill metadata for its local canonical directory."""

    document = installed / "SKILL.md"
    content = document.read_text(encoding="utf-8")
    front_matter, body = parse_markdown(content, SkillFrontMatter, str(document))
    metadata = dict(front_matter.metadata or {})
    metadata["source"] = f"https://github.com/{skill.repo}"

    upstream_summary = (front_matter.model_extra or {}).get("short_description")

    if isinstance(upstream_summary, str):
        metadata[UPSTREAM_SHORT_DESCRIPTION_KEY] = upstream_summary
    else:
        metadata.pop(UPSTREAM_SHORT_DESCRIPTION_KEY, None)

    if short_description is not None:
        metadata[LOCAL_SHORT_DESCRIPTION_KEY] = True
    else:
        metadata.pop(LOCAL_SHORT_DESCRIPTION_KEY, None)

    local_summary = {} if short_description is None else {"short_description": short_description}
    updated = front_matter.model_copy(
        update={"name": skill.local_name, "metadata": metadata, **local_summary}
    )

    document.write_text(render_front_matter(updated, body), encoding="utf-8")

    harness_metadata = installed / "agents"

    if harness_metadata.is_symlink():
        raise RuntimeError(f"Skill harness metadata directory is a link: {harness_metadata}")

    forbidden_metadata = harness_metadata / "openai.yaml"

    if forbidden_metadata.is_symlink() or forbidden_metadata.is_file():
        forbidden_metadata.unlink()

        if not any(harness_metadata.iterdir()):
            harness_metadata.rmdir()
