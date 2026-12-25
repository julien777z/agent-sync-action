from pathlib import Path

import pytest

from agent_sync.skill_tree import discover_skill_directories, locate_skill_by_name
from agent_sync.utils import AgentSyncError


class TestSkillTree:
    """Test that walking the canonical skill tree is safe and tolerant where it should be."""

    def test_lookup_ignores_empty_folder(self, tmp_path: Path) -> None:
        """Test that an unrelated empty folder does not stop a skill from being found."""

        skills_dir = tmp_path / "skills"
        (skills_dir / "review" / "wanted").mkdir(parents=True)
        (skills_dir / "review" / "wanted" / "SKILL.md").write_text("---\nname: wanted\n---\n")
        (skills_dir / "notes").mkdir()

        assert locate_skill_by_name(skills_dir, "wanted") == skills_dir / "review" / "wanted"
        assert locate_skill_by_name(skills_dir, "absent") is None

    def test_discovery_rejects_empty_folder(self, tmp_path: Path) -> None:
        """Test that mirroring still refuses a grouping folder that resolves to nothing."""

        skills_dir = tmp_path / "skills"
        (skills_dir / "notes").mkdir(parents=True)

        with pytest.raises(AgentSyncError, match="Missing SKILL.md"):
            discover_skill_directories(skills_dir)

    def test_linked_groups_cannot_cycle(self, tmp_path: Path) -> None:
        """Test that a cycle through a linked folder is refused instead of exhausting the stack."""

        skills_dir = tmp_path / "skills"
        skills_dir.mkdir()
        (skills_dir / "loop").symlink_to(skills_dir, target_is_directory=True)

        with pytest.raises(AgentSyncError, match="links back"):
            discover_skill_directories(skills_dir)

        assert locate_skill_by_name(skills_dir, "anything") is None

    def test_discovery_follows_linked_group(self, tmp_path: Path) -> None:
        """Test that discovery follows a linked group that lookup by name ignores."""

        skills_dir = tmp_path / "skills"
        skills_dir.mkdir()
        shared = tmp_path / "shared"
        (shared / "wanted").mkdir(parents=True)
        (shared / "wanted/SKILL.md").write_text("---\nname: wanted\n---\n")
        (shared / "empty").mkdir()
        linked = skills_dir / "linked"
        linked.symlink_to(shared, target_is_directory=True)

        assert discover_skill_directories(skills_dir) == [linked / "wanted"]
        assert locate_skill_by_name(skills_dir, "wanted") is None
