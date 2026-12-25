from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_sync.utils import AgentSyncError
from agent_sync.models.workspace import Workspace
from agent_sync.workspace import delete_path, output_root
from tests.conftest import create_workspace


class TestWorkspace:
    """Test that a workspace resolves its directories and observes the filesystem directly."""

    def test_output_root_defaults_to_the_repository_root(self, workspace: Workspace) -> None:
        """Test that an unset output directory writes generated trees at the repository root."""

        assert output_root(workspace) == workspace.root

    def test_output_root_follows_the_configured_directory(self, tmp_path: Path) -> None:
        """Test that a configured output directory nests every generated tree below it."""

        workspace = Workspace(
            root=tmp_path, agents_dirname=".agents", output_dirname=".agents/.auto_generated"
        )

        assert output_root(workspace) == tmp_path / ".agents/.auto_generated"

    @pytest.mark.parametrize("field", ["agents_dirname", "output_dirname"])
    @pytest.mark.parametrize(
        "dirname",
        ["/absolute", "../escape", "nested/../.."],
        ids=["absolute", "parent", "nested-parent"],
    )
    def test_rejects_directories_outside_the_repository(
        self, workspace: Workspace, field: str, dirname: str
    ) -> None:
        """Test that neither the source nor the output directory can escape the repository."""

        with pytest.raises(ValidationError, match=rf"{field}\n.*relative path inside the repository"):
            Workspace.model_validate({**workspace.model_dump(), field: dirname})

    def test_rejects_an_empty_agents_directory(self, workspace: Workspace) -> None:
        """Test that the repository root itself cannot be the source directory."""

        with pytest.raises(ValidationError, match=r"agents_dirname\n.*at least 1 character"):
            Workspace(root=workspace.root, agents_dirname="", output_dirname="")

    @pytest.mark.parametrize(
        "output_dirname",
        [".agents/skills", ".agents/skills/nested", ".agents/rules", ".agents/hooks"],
        ids=["skills", "below-skills", "rules", "hooks"],
    )
    def test_rejects_an_output_directory_a_run_reads(self, workspace: Workspace, output_dirname: str) -> None:
        """Test that generated trees cannot land where a later run would read them as sources."""

        with pytest.raises(ValidationError, match="outside the directories a run reads"):
            Workspace(root=workspace.root, agents_dirname=".agents", output_dirname=output_dirname)

    def test_refuses_to_delete_through_a_linked_ancestor(self, tmp_path: Path) -> None:
        """Test that a link in an output path cannot reach a deletion outside the repository."""

        root = tmp_path / "repo"
        root.mkdir()
        outside = tmp_path / "outside"
        (outside / "keep").mkdir(parents=True)
        (root / "linked").symlink_to(outside, target_is_directory=True)

        with pytest.raises(AgentSyncError, match="outside the repository"):
            delete_path(create_workspace(root), root / "linked/keep")

        assert (outside / "keep").is_dir()
