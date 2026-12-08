from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_sync.utils import AgentSyncError
from agent_sync.models.settings import Workspace, split_skill_excludes
from agent_sync.workspace import delete_path, output_root, read_optional_text


class TestWorkspace:
    """Test that a workspace resolves its directories and observes the filesystem directly."""

    def test_output_root_defaults_to_the_repository_root(self, tmp_path: Path) -> None:
        """Test that an unset output directory writes generated trees at the repository root."""

        assert output_root(Workspace(root=tmp_path)) == tmp_path

    def test_output_root_follows_the_configured_directory(self, tmp_path: Path) -> None:
        """Test that a configured output directory nests every generated tree below it."""

        workspace = Workspace(root=tmp_path, output_dirname=".agents/.auto_generated")

        assert output_root(workspace) == tmp_path / ".agents/.auto_generated"

    @pytest.mark.parametrize(
        "output_dirname",
        ["/absolute", "../escape", "nested/../.."],
        ids=["absolute", "parent", "nested-parent"],
    )
    def test_rejects_an_output_directory_outside_the_repository(self, output_dirname: str) -> None:
        """Test that a generated output directory cannot escape the repository."""

        with pytest.raises(ValidationError, match="relative path inside the repository"):
            Workspace(output_dirname=output_dirname)

    def test_reads_current_disk_state(self, workspace: Workspace) -> None:
        """Test that workspace reads never return stale cached content."""

        path = workspace.root / "state.txt"
        path.write_text("first")

        assert read_optional_text(path) == "first"

        path.write_text("second")

        assert read_optional_text(path) == "second"

    @pytest.mark.parametrize(
        "output_dirname",
        [".agents/skills", ".agents/skills/nested", ".agents/rules", ".agents/hooks"],
        ids=["skills", "below-skills", "rules", "hooks"],
    )
    def test_rejects_an_output_directory_a_run_reads(self, output_dirname: str) -> None:
        """Test that generated trees cannot land where a later run would read them as sources."""

        with pytest.raises(ValidationError, match="outside the directories a run reads"):
            Workspace(output_dirname=output_dirname)

    def test_accepts_an_output_directory_beside_the_read_sources(self) -> None:
        """Test that a directory inside the source tree but read by nothing is allowed."""

        assert Workspace(output_dirname=".agents/.auto_generated").output_dirname

    def test_parses_comma_separated_skill_excludes(self) -> None:
        """Test that skill excludes are trimmed, deduplicated and stripped of empty entries."""

        assert split_skill_excludes(" tests, ,fixtures,tests,") == ("fixtures", "tests")
        assert split_skill_excludes("") == ()

    @pytest.mark.parametrize("skill_excludes", ["tests/cases", ".", "..", "a,..", "back\\slash"])
    def test_rejects_skill_excludes_that_are_not_folder_names(self, skill_excludes: str) -> None:
        """Test that each skill exclude names one folder directly inside a skill."""

        with pytest.raises(ValidationError, match="plain folder names"):
            Workspace(skill_excludes=split_skill_excludes(skill_excludes))

    def test_refuses_to_delete_through_a_linked_ancestor(self, tmp_path: Path) -> None:
        """Test that a link in an output path cannot reach a deletion outside the repository."""

        root = tmp_path / "repo"
        root.mkdir()
        outside = tmp_path / "outside"
        (outside / "keep").mkdir(parents=True)
        (root / "linked").symlink_to(outside, target_is_directory=True)

        with pytest.raises(AgentSyncError, match="outside the repository"):
            delete_path(Workspace(root=root), root / "linked/keep")

        assert (outside / "keep").is_dir()
