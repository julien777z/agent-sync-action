import pytest

from agent_sync.generation.skills import generate_skills
from agent_sync.generation.sources import load_generation_context
from agent_sync.models.output import GeneratedLink, Harness
from agent_sync.models.workspace import Workspace
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import agents_dir
from tests.factories import SkillFrontMatterFactory, materialize_skill


class TestSkillGeneration:
    """Test that canonical skills become harness directory links."""

    @pytest.mark.parametrize("folder", ["", "doctors"], ids=["flat", "grouped"])
    def test_links_every_harness_to_the_canonical_directory(self, workspace: Workspace, folder: str) -> None:
        """Test that every harness links a skill's slug, flat or grouped, to its one canonical directory."""

        front_matter = SkillFrontMatterFactory.build()
        source = agents_dir(workspace) / "skills" / folder / front_matter.name / "SKILL.md"
        materialize_skill(source, front_matter)
        context = load_generation_context(workspace)
        outputs = [output for harness in Harness for output in generate_skills(context, harness)]

        assert all(isinstance(output, GeneratedLink) for output in outputs)
        assert {
            output.target_path: output.link_target for output in outputs if isinstance(output, GeneratedLink)
        } == {
            workspace.root / ".claude/skills/sample-skill": source.parent,
            workspace.root / ".cursor/skills/sample-skill": source.parent,
            workspace.root / ".codex/skills/sample-skill": source.parent,
        }

    def test_a_grouping_folder_does_not_namespace_a_skill(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that the same slug in two grouping folders is rejected rather than silently shadowed."""

        front_matter = SkillFrontMatterFactory.build()
        skills_dir = agents_dir(workspace) / "skills"
        materialize_skill(skills_dir / "doctors" / front_matter.name / "SKILL.md", front_matter)
        materialize_skill(skills_dir / "git" / front_matter.name / "SKILL.md", front_matter)

        with pytest.raises(AgentSyncError, match="defined twice"):
            load_generation_context(workspace)

    @pytest.mark.parametrize(
        "second_copy", ["member-b/skills", ".agents/skills/local"], ids=["linked", "local"]
    )
    def test_name_shared_with_linked_tree_is_skipped(
        self,
        workspace: Workspace,
        caplog: pytest.LogCaptureFixture,
        second_copy: str,
    ) -> None:
        """Test that every copy of a name a linked tree shares is left out while other skills mirror."""

        shared = SkillFrontMatterFactory.build()
        other = SkillFrontMatterFactory.build(name="other-skill")
        skills_dir = agents_dir(workspace) / "skills"
        linked_copy = workspace.root / "member-a" / "skills" / shared.name / "SKILL.md"
        second = workspace.root / second_copy / shared.name / "SKILL.md"
        materialize_skill(linked_copy, shared)
        materialize_skill(second, shared)
        materialize_skill(workspace.root / "member-a" / "skills" / other.name / "SKILL.md", other)
        skills_dir.mkdir(exist_ok=True)

        for tree in {linked_copy.parent.parent, second.parent.parent} - {skills_dir / "local"}:
            (skills_dir / tree.parent.name).symlink_to(tree, target_is_directory=True)

        assert [source.slug for source in load_generation_context(workspace).skills] == [other.name]
        assert f"Skipping skill {shared.name!r}" in caplog.text
        assert str(skills_dir / "member-a" / shared.name) in caplog.text

    def test_a_folder_holding_no_skill_is_rejected(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that a directory with neither a SKILL.md nor a nested skill is still an error."""

        (agents_dir(workspace) / "skills" / "doctors" / "references").mkdir(parents=True)

        with pytest.raises(AgentSyncError, match="Missing SKILL.md"):
            load_generation_context(workspace)

    @pytest.mark.parametrize("as_symlink", [False, True], ids=["file", "symlink"])
    def test_rejects_harness_metadata_in_canonical_skill(
        self, workspace: Workspace, as_symlink: bool
    ) -> None:
        """Test that metadata only one harness reads cannot live in a canonical skill."""

        front_matter = SkillFrontMatterFactory.build()
        source = agents_dir(workspace) / "skills" / front_matter.name / "SKILL.md"
        materialize_skill(source, front_matter)
        metadata = source.parent / "agents/openai.yaml"
        metadata.parent.mkdir()
        if as_symlink:
            metadata.symlink_to("missing-openai.yaml")
        else:
            metadata.write_text("policy: {}\n")

        with pytest.raises(AgentSyncError, match="Repository skills cannot contain"):
            load_generation_context(workspace)

    @pytest.mark.parametrize(
        ("front_matter", "error"),
        [
            ("description: Does a thing.", "name\n  Field required"),
            ("name: sample-skill", "description\n  Field required"),
            ("name: another-skill\ndescription: Does a thing.", "must use directory name 'sample-skill'"),
            ("name: sample-skill\ndescription: '   '", "description\n.*must not be empty"),
        ],
        ids=["missing-name", "missing-description", "mismatched-name", "blank-description"],
    )
    def test_rejects_invalid_metadata(
        self,
        workspace: Workspace,
        front_matter: str,
        error: str,
    ) -> None:
        """Test that incomplete or misaligned skill metadata fails generation."""

        skill_dir = agents_dir(workspace) / "skills/sample-skill"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            f"---\n{front_matter}\n---\n\n# Sample Skill\n",
            encoding="utf-8",
        )

        with pytest.raises(AgentSyncError, match=error):
            load_generation_context(workspace)
