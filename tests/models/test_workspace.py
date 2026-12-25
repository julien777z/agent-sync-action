import pytest
from pydantic import ValidationError

from agent_sync.models.workspace import Workspace


class TestWorkspaceValidation:
    """Test that workspace directories are validated."""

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
        [
            ".agents/skills",
            ".agents/skills/nested",
            ".agents/agents",
            ".agents/rules",
            ".agents/hooks",
            ".agents/settings",
            ".agents/models",
            ".agents/resources",
            ".agents/permissions.json",
        ],
        ids=[
            "skills",
            "below-skills",
            "agents",
            "rules",
            "hooks",
            "settings",
            "models",
            "resources",
            "permissions",
        ],
    )
    def test_rejects_an_output_directory_a_run_reads(self, workspace: Workspace, output_dirname: str) -> None:
        """Test that generated trees cannot land where a later run would read them as sources."""

        with pytest.raises(ValidationError, match="outside the directories a run reads"):
            Workspace(root=workspace.root, agents_dirname=".agents", output_dirname=output_dirname)
