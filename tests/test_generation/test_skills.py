import os

import pytest

from agent_sync.utils import AgentSyncError
from agent_sync.generation.artifact import generate_skills
from agent_sync.models.output import GeneratedLink, Harness
from agent_sync.models.settings import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.workspace import agents_dir
from tests.factories import SkillFrontMatterFactory, load_context, materialize_skill


class TestSkillGeneration:
    """Test that canonical skills become harness directory links."""

    def test_links_every_harness_to_the_canonical_directory(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that all harness skill paths link to one canonical directory."""

        front_matter = SkillFrontMatterFactory.build()
        source = agents_dir(workspace) / "skills" / front_matter.name / "SKILL.md"
        materialize_skill(source, front_matter)
        context = load_context(workspace)
        outputs = [output for harness in Harness for output in generate_skills(context, harness)]
        links = {
            output.target_path: output.link_target for output in outputs if isinstance(output, GeneratedLink)
        }

        assert links == {
            workspace.root / ".claude/skills/sample-skill": source.parent,
            workspace.root / ".cursor/skills/sample-skill": source.parent,
            workspace.root / ".codex/skills/sample-skill": source.parent,
        }

    def test_a_grouped_skill_still_mirrors_at_its_slug(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that a skill inside a grouping folder links from the flat harness path."""

        front_matter = SkillFrontMatterFactory.build()
        source = agents_dir(workspace) / "skills" / "doctors" / front_matter.name / "SKILL.md"
        materialize_skill(source, front_matter)
        context = load_context(workspace)
        outputs = [output for harness in Harness for output in generate_skills(context, harness)]
        links = {
            output.target_path: output.link_target for output in outputs if isinstance(output, GeneratedLink)
        }

        assert links == {
            workspace.root / ".claude/skills/sample-skill": source.parent,
            workspace.root / ".cursor/skills/sample-skill": source.parent,
            workspace.root / ".codex/skills/sample-skill": source.parent,
        }

    def test_a_skill_in_a_linked_grouping_folder_mirrors_through_the_link(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that harness links reach a linked tree's skill through the canonical skills path."""

        front_matter = SkillFrontMatterFactory.build()
        linked_tree = workspace.root / "member" / "skills"
        materialize_skill(linked_tree / "review" / front_matter.name / "SKILL.md", front_matter)
        (agents_dir(workspace) / "skills").mkdir()
        (agents_dir(workspace) / "skills" / "member").symlink_to(linked_tree, target_is_directory=True)

        assert mirror_harnesses(workspace, dry_run=False) is False

        for harness in Harness:
            link = harness.root(workspace.root) / "skills" / front_matter.name

            assert os.readlink(link) == f"../../.agents/skills/member/review/{front_matter.name}"
            assert (link / "SKILL.md").read_text() == (
                linked_tree / "review" / front_matter.name / "SKILL.md"
            ).read_text()

        assert mirror_harnesses(workspace, dry_run=True) is False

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
            load_context(workspace)

    @pytest.mark.parametrize(
        "second_copy", ["member-b/skills", ".agents/skills/local"], ids=["linked", "local"]
    )
    def test_a_name_shared_with_a_linked_tree_is_skipped(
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

        assert [source.slug for source in load_context(workspace).skills] == [other.name]
        assert f"Skipping skill {shared.name!r}" in caplog.text
        assert str(skills_dir / "member-a" / shared.name) in caplog.text

    def test_a_folder_holding_no_skill_is_rejected(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that a directory with neither a SKILL.md nor a nested skill is still an error."""

        (agents_dir(workspace) / "skills" / "doctors" / "references").mkdir(parents=True)

        with pytest.raises(AgentSyncError, match="Missing SKILL.md"):
            load_context(workspace)

    def test_explicit_only_skill_links_to_one_canonical_directory(self, workspace: Workspace) -> None:
        front_matter = SkillFrontMatterFactory.build(disable_model_invocation=True)
        source = agents_dir(workspace) / "skills" / front_matter.name / "SKILL.md"
        materialize_skill(source, front_matter)

        outputs = [
            output for harness in Harness for output in generate_skills(load_context(workspace), harness)
        ]
        assert all(isinstance(output, GeneratedLink) for output in outputs)
        assert {output.link_target for output in outputs if isinstance(output, GeneratedLink)} == {
            source.parent
        }
        assert {output.harness for output in outputs} == set(Harness)

    @pytest.mark.parametrize("as_symlink", [False, True], ids=["file", "symlink"])
    def test_rejects_harness_metadata_in_canonical_skill(
        self, workspace: Workspace, as_symlink: bool
    ) -> None:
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
            load_context(workspace)

    @pytest.mark.parametrize(
        "front_matter",
        [
            "description: Does a thing.",
            "name: sample-skill",
            "name: another-skill\ndescription: Does a thing.",
            "name: sample-skill\ndescription: '   '",
        ],
        ids=["missing-name", "missing-description", "mismatched-name", "blank-description"],
    )
    def test_rejects_invalid_metadata(
        self,
        workspace: Workspace,
        front_matter: str,
    ) -> None:
        """Test that incomplete or misaligned skill metadata fails generation."""

        skill_dir = agents_dir(workspace) / "skills/sample-skill"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            f"---\n{front_matter}\n---\n\n# Sample Skill\n",
            encoding="utf-8",
        )

        with pytest.raises(AgentSyncError):
            load_context(workspace)

    def test_rejects_skill_directories_without_skill_documents(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that every canonical skill directory contains its required document."""

        (agents_dir(workspace) / "skills/sample-skill").mkdir(parents=True)

        with pytest.raises(AgentSyncError, match="Missing SKILL.md"):
            load_context(workspace)
