from pathlib import Path

import pytest

from agent_sync.utils import AgentSyncError
from agent_sync.skills import discover_skill_directories, locate_skill_by_name


class TestSkillTree:
    """Test that walking the canonical skill tree is safe and tolerant where it should be."""

    def test_locating_a_skill_ignores_a_folder_holding_none(self, tmp_path: Path) -> None:
        """Test that an unrelated empty folder does not stop a skill from being found."""

        skills_dir = tmp_path / "skills"
        (skills_dir / "review" / "wanted").mkdir(parents=True)
        (skills_dir / "review" / "wanted" / "SKILL.md").write_text("---\nname: wanted\n---\n")
        (skills_dir / "notes").mkdir()

        assert locate_skill_by_name(skills_dir, "wanted") == skills_dir / "review" / "wanted"
        assert locate_skill_by_name(skills_dir, "absent") is None

    def test_discovery_rejects_a_folder_holding_no_skill(self, tmp_path: Path) -> None:
        """Test that mirroring still refuses a grouping folder that resolves to nothing."""

        skills_dir = tmp_path / "skills"
        (skills_dir / "notes").mkdir(parents=True)

        with pytest.raises(AgentSyncError, match="Missing SKILL.md"):
            discover_skill_directories(skills_dir)

    @pytest.mark.parametrize("empty", ["", "notes"], ids=["link", "inside-link"])
    def test_a_linked_folder_holding_no_skill_is_skipped(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture, empty: str
    ) -> None:
        """Test that a linked tree's folder without skills is left out with a warning, not an error."""

        linked_tree = tmp_path / "member" / "skills"
        (linked_tree / empty).mkdir(parents=True, exist_ok=True)
        skills_dir = tmp_path / "skills"
        (skills_dir / "wanted").mkdir(parents=True)
        (skills_dir / "wanted" / "SKILL.md").write_text("---\nname: wanted\n---\n")
        (skills_dir / "member").symlink_to(linked_tree, target_is_directory=True)

        assert discover_skill_directories(skills_dir) == [skills_dir / "wanted"]
        assert f"Skipping {skills_dir / 'member'}" in caplog.text

    @pytest.mark.parametrize(
        "target", ["skills", ".", "skills/group"], ids=["itself", "ancestor", "own-group"]
    )
    def test_a_linked_folder_enclosing_the_search_is_rejected(self, tmp_path: Path, target: str) -> None:
        """Test that a link back into the folders being searched is refused instead of recursing."""

        skills_dir = tmp_path / "skills"
        (skills_dir / "group" / "wanted").mkdir(parents=True)
        (skills_dir / "group" / "wanted" / "SKILL.md").write_text("---\nname: wanted\n---\n")
        (skills_dir / "group" / "loop").symlink_to(tmp_path / target, target_is_directory=True)

        with pytest.raises(AgentSyncError, match="encloses a folder already being searched"):
            discover_skill_directories(skills_dir)

    def test_a_linked_grouping_folder_is_searched_for_discovery_only(self, tmp_path: Path) -> None:
        """Test that skills in a linked tree are discovered through the link but never located for installs."""

        linked_tree = tmp_path / "member" / "skills"
        (linked_tree / "review" / "wanted").mkdir(parents=True)
        (linked_tree / "review" / "wanted" / "SKILL.md").write_text("---\nname: wanted\n---\n")
        skills_dir = tmp_path / "skills"
        skills_dir.mkdir()
        (skills_dir / "member").symlink_to(linked_tree, target_is_directory=True)

        assert discover_skill_directories(skills_dir) == [skills_dir / "member" / "review" / "wanted"]
        assert locate_skill_by_name(skills_dir, "wanted") is None
