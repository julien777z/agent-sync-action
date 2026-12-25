import json
from pathlib import Path

import pytest

from agent_sync.config import ActionConfig
from agent_sync.external_resources.directories import SOURCE_MARKER, update_external_directory
from agent_sync.external_resources.sync import sync_external_resources
from agent_sync.models.registry import DirectorySourceMarker, ResourcesRegistry
from agent_sync.models.workspace import Workspace
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import agents_dir
from test_utils.factories import ExternalDirectoryFactory
from tests.utils.sources import materialize_registry, materialize_tree
from tests.utils.upstreams import stub_external_directory_upstream


class TestExternalDirectories:
    """Test that vendored directories are refreshed only where managed."""

    def test_refresh_removes_stale_files(self, workspace: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that refresh preserves upstream files and removes stale local files."""

        resource = ExternalDirectoryFactory.build()
        materialize_registry(
            agents_dir(workspace) / "external_resources.json",
            ResourcesRegistry(resources=[resource]),
        )

        source_files = {"guide.md": "# Guide\n", "nested/example.txt": "example\n"}

        stub_external_directory_upstream(monkeypatch, resource, source_files, root_license="Sample license\n")

        destination = agents_dir(workspace) / "resources" / resource.name
        sync_external_resources(workspace, dry_run=False, config=ActionConfig())

        assert (destination / "guide.md").read_text() == source_files["guide.md"]
        assert (destination / "nested/example.txt").read_text() == source_files["nested/example.txt"]
        assert (destination / SOURCE_MARKER).is_file()
        assert (destination / "LICENSE").read_text() == "Sample license\n"

        (destination / "stale.md").write_text("stale", encoding="utf-8")
        sync_external_resources(workspace, dry_run=True, config=ActionConfig())

        assert (destination / "stale.md").exists()

        sync_external_resources(workspace, dry_run=False, config=ActionConfig())

        assert not (destination / "stale.md").exists()
        assert not update_external_directory(workspace, resource, dry_run=False)

    def test_removes_stale_link(self, workspace: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that refresh removes a stale link when upstream files are unchanged."""

        resource = ExternalDirectoryFactory.build(name="stale-link-reference", repo="example/stale-link")
        stub_external_directory_upstream(monkeypatch, resource, {"guide.md": "upstream"})
        destination = agents_dir(workspace) / "resources" / resource.name
        assert update_external_directory(workspace, resource, dry_run=False)

        stale_link = destination / "stale-link"
        stale_link.symlink_to("missing")

        assert update_external_directory(workspace, resource, dry_run=False)

        assert not stale_link.is_symlink()
        assert not update_external_directory(workspace, resource, dry_run=False)

    def test_refuses_unmanaged_destination(self, workspace: Workspace) -> None:
        """Test that an unmanaged directory is preserved."""

        resource = ExternalDirectoryFactory.build()
        materialize_registry(
            agents_dir(workspace) / "external_resources.json",
            ResourcesRegistry(resources=[resource]),
        )

        destination = agents_dir(workspace) / "resources" / resource.name
        destination.mkdir(parents=True)
        (destination / "notes.md").write_text("local", encoding="utf-8")

        with pytest.raises(AgentSyncError, match="not managed"):
            sync_external_resources(workspace, dry_run=False, config=ActionConfig())

        assert (destination / "notes.md").read_text() == "local"

    def test_refuses_linked_source_marker(
        self, workspace: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test that a linked ownership marker cannot claim a local directory."""

        resource = ExternalDirectoryFactory.build(
            name="linked-source-reference", repo="example/linked-source"
        )

        destination = agents_dir(workspace) / "resources" / resource.name
        destination.mkdir(parents=True)
        local_note = destination / "notes.md"
        materialize_tree(destination, {"notes.md": "local"})
        marker_content = (
            json.dumps(
                DirectorySourceMarker(repo=resource.repo, source_path=resource.source_path).model_dump(),
                indent=2,
            )
            + "\n"
        )

        outside_marker = tmp_path / "matching-source.json"
        outside_marker.write_text(marker_content, encoding="utf-8")
        marker = destination / SOURCE_MARKER
        marker.symlink_to(outside_marker)

        stub_external_directory_upstream(monkeypatch, resource, {"guide.md": "upstream"})

        with pytest.raises(AgentSyncError, match="not managed"):
            update_external_directory(workspace, resource, dry_run=False)

        assert local_note.read_text(encoding="utf-8") == "local"
        assert marker.is_symlink()
        assert outside_marker.read_text(encoding="utf-8") == marker_content

    @pytest.mark.parametrize(
        ("snapshot_path", "files", "links", "error"),
        [
            ("docs/sub", {}, {"references": "docs"}, "source directory does not exist"),
            ("references/sub", {}, {"references/sub/linked.md": "guide.md"}, "source contains a link"),
            ("references/sub", {SOURCE_MARKER: "{}"}, {}, "uses reserved marker name"),
        ],
        ids=["linked-parent", "linked-file", "reserved-marker"],
    )
    def test_refuses_unsafe_source(
        self,
        workspace: Workspace,
        monkeypatch: pytest.MonkeyPatch,
        snapshot_path: str,
        files: dict[str, str],
        links: dict[str, str],
        error: str,
    ) -> None:
        """Test that a source reached through a link, holding one or claiming the marker is not vendored."""

        resource = ExternalDirectoryFactory.build(source_path="references/sub")
        stub_external_directory_upstream(
            monkeypatch,
            resource,
            {"guide.md": "upstream", **files},
            snapshot_path=snapshot_path,
            links=links,
        )

        with pytest.raises(AgentSyncError, match=error):
            update_external_directory(workspace, resource, dry_run=False)

        assert not (agents_dir(workspace) / "resources" / resource.name).exists()

    @pytest.mark.parametrize(
        ("linked", "error"),
        [("resources", "unsafe parent"), (f"resources/{ExternalDirectoryFactory.name}", "is a link")],
        ids=["parent", "destination"],
    )
    def test_refuses_linked_destination(
        self, workspace: Workspace, tmp_path: Path, linked: str, error: str
    ) -> None:
        """Test that resource writes cannot follow a link outside the workspace."""

        resource = ExternalDirectoryFactory.build()
        materialize_registry(
            agents_dir(workspace) / "external_resources.json",
            ResourcesRegistry(resources=[resource]),
        )

        outside = tmp_path / "outside"
        outside.mkdir()
        link = agents_dir(workspace) / linked
        link.parent.mkdir(exist_ok=True)
        link.symlink_to(outside, target_is_directory=True)

        with pytest.raises(AgentSyncError, match=error):
            sync_external_resources(workspace, dry_run=False, config=ActionConfig())

        assert not any(outside.iterdir())
