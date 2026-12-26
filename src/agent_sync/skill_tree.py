from pathlib import Path

from agent_sync.utils import AgentSyncError


def child_directories(root: Path) -> list[Path]:
    """Return every directory directly under a root, in a stable order."""

    return sorted(entry for entry in root.iterdir() if entry.is_dir())


def discover_skill_directories(root: Path) -> list[Path]:
    """Return skills under canonical grouping folders, including linked groups."""

    return discover_group(root, {root.resolve()}, linked=root.is_symlink())


def discover_group(root: Path, ancestors: set[Path], linked: bool) -> list[Path]:
    """Walk a grouping folder without revisiting one of its ancestors."""

    directories: list[Path] = []

    for path in child_directories(root):
        if (path / "SKILL.md").is_file():
            directories.append(path)

            continue

        resolved = path.resolve()

        if resolved in ancestors:
            raise AgentSyncError(f"Skill grouping folder {path} links back to {resolved}")

        nested_linked = linked or path.is_symlink()
        nested = discover_group(path, ancestors | {resolved}, nested_linked)

        if not nested and not nested_linked:
            raise AgentSyncError(f"Missing SKILL.md in {path}")

        directories.extend(nested)

    return directories


def reached_through_link(root: Path, directory: Path) -> bool:
    """Report whether a skill directory under a root sits inside a linked grouping folder."""

    return any(folder.is_symlink() for folder in directory.parents if root in folder.parents)


def locate_skill_by_name(skills_dir: Path, name: str) -> Path | None:
    """Return where a skill already lives under a skills directory, at any depth."""

    if not skills_dir.is_dir():
        return None

    for path in child_directories(skills_dir):
        if (path / "SKILL.md").exists():
            if path.name == name:
                return path

            continue

        if path.is_symlink():
            continue

        located = locate_skill_by_name(path, name)

        if located is not None:
            return located

    return None
