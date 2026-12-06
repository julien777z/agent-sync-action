import logging
from pathlib import Path

from agent_sync.utils import AgentSyncError

logger: logging.Logger = logging.getLogger(__name__)


def child_directories(root: Path) -> list[Path]:
    """Return every directory directly under a root, in a stable order."""

    return sorted(entry for entry in root.iterdir() if entry.is_dir())


def discover_skill_directories(root: Path) -> list[Path]:
    """Return every skill directory under a root, descending through grouping folders and linked trees."""

    return search_skill_directories(root, (root.resolve(),), linked=False)


def search_skill_directories(root: Path, searching: tuple[Path, ...], linked: bool) -> list[Path]:
    """Return every skill under a grouping folder, given the resolved folders enclosing it."""

    directories: list[Path] = []

    for path in child_directories(root):
        if (path / "SKILL.md").exists():
            directories.append(path)

            continue

        resolved = path.resolve()

        if path.is_symlink() and any(
            resolved == folder or resolved in folder.parents for folder in searching
        ):
            raise AgentSyncError(
                f"Skill folder link {path} resolves to {resolved}, which encloses a folder already being searched"
            )

        nested_linked = linked or path.is_symlink()
        nested = search_skill_directories(path, (*searching, resolved), nested_linked)

        if not nested:
            # Another tree's empty folder must not stop this tree's skills from mirroring.
            if nested_linked:
                logger.warning("Skipping %s: a linked grouping folder holding no skill", path)

                continue

            raise AgentSyncError(f"Missing SKILL.md in {path}")

        directories.extend(nested)

    return directories


def reached_through_link(root: Path, directory: Path) -> bool:
    """Report whether a skill directory under a root sits inside a linked grouping folder."""

    return any(folder.is_symlink() for folder in directory.parents if root in folder.parents)


def locate_skill_by_name(skills_dir: Path, name: str) -> Path | None:
    """Return where a skill already lives under a skills directory, at any depth, outside linked trees."""

    if not skills_dir.is_dir():
        return None

    for path in child_directories(skills_dir):
        if (path / "SKILL.md").exists():
            if path.name == name:
                return path

            continue

        # A linked grouping folder belongs to another tree, which an external-skill install never writes into.
        if path.is_symlink():
            continue

        located = locate_skill_by_name(path, name)

        if located is not None:
            return located

    return None
