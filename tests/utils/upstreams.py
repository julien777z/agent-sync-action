from pathlib import Path
from typing import Final

import pytest

from agent_sync.models.registry import ExternalDirectory
from tests.utils.sources import materialize_tree

PINNED_REVISION: Final[str] = "a" * 40


def resolve_pinned_revision(repository: str) -> str:
    """Return the one revision the synthetic upstreams serve."""

    return PINNED_REVISION


def materialize_snapshot(root: Path, files: dict[str, str], links: dict[str, str]) -> Path:
    """Write the files and symbolic links of one downloaded repository and return its root."""

    materialize_tree(root, files)

    for link, target in links.items():
        link_path = root / link
        link_path.parent.mkdir(parents=True, exist_ok=True)
        link_path.symlink_to(target)

    return root


def stub_skill_upstream(
    monkeypatch: pytest.MonkeyPatch,
    upstream_document: str = "---\nname: upstream-skill\ndescription: A skill.\n---\n\nContent.\n",
    files: dict[str, str] | None = None,
    source_directory: str = "",
    links: dict[str, str] | None = None,
) -> None:
    """Serve a synthetic upstream repository holding the skill in one of its directories."""

    def fake_download(repository: str, revision: str, destination: Path) -> Path:
        """Write the repository's files, with the skill document in its directory."""

        assert revision == PINNED_REVISION

        return materialize_snapshot(
            destination / "repository",
            {str(Path(source_directory, "SKILL.md")): upstream_document, **(files or {})},
            links or {},
        )

    monkeypatch.setattr("agent_sync.external_resources.skills.resolve_revision", resolve_pinned_revision)
    monkeypatch.setattr("agent_sync.external_resources.skills.download_snapshot", fake_download)


def stub_external_directory_upstream(
    monkeypatch: pytest.MonkeyPatch,
    resource: ExternalDirectory,
    files: dict[str, str],
    root_license: str | None = None,
    snapshot_path: str | None = None,
    links: dict[str, str] | None = None,
) -> None:
    """Serve a synthetic upstream reference directory from an immutable snapshot."""

    def fake_download(repository: str, revision: str, destination: Path) -> Path:
        """Materialize the selected directory in a synthetic snapshot."""

        assert revision == PINNED_REVISION

        source = Path(snapshot_path or resource.source_path)
        snapshot = {str(source / name): content for name, content in files.items()}

        if root_license is not None:
            snapshot["LICENSE"] = root_license

        return materialize_snapshot(destination / "repository", snapshot, links or {})

    monkeypatch.setattr("agent_sync.external_resources.directories.resolve_revision", resolve_pinned_revision)
    monkeypatch.setattr("agent_sync.external_resources.directories.download_snapshot", fake_download)
