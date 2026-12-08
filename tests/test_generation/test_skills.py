import pytest

from agent_sync.utils import AgentSyncError
from agent_sync.generation.artifact import generate_skills
from agent_sync.models.output import GeneratedFile, GeneratedLink, Harness
from agent_sync.models.settings import Workspace
from agent_sync.workspace import agents_dir
from tests.factories import SkillFrontMatterFactory, load_context, materialize_skill, materialize_tree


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

    def test_an_excluded_folder_is_left_out_of_every_harness_mirror(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that a skill holding an excluded folder mirrors its other entries and a SKILL.md copy."""

        workspace = Workspace(root=workspace.root, skill_excludes=("tests",))
        front_matter = SkillFrontMatterFactory.build()
        source = agents_dir(workspace) / "skills" / front_matter.name / "SKILL.md"
        materialize_skill(source, front_matter)
        materialize_tree(source.parent, {"tests/case.md": "answer\n", "references/guide.md": "guide\n"})
        context = load_context(workspace)

        for harness in Harness:
            target = harness.root(workspace.root) / "skills" / front_matter.name
            outputs = generate_skills(context, harness)
            links = {
                output.target_path: output.link_target
                for output in outputs
                if isinstance(output, GeneratedLink)
            }
            files = {
                output.target_path: output.content for output in outputs if isinstance(output, GeneratedFile)
            }

            assert links == {target / "references": source.parent / "references"}
            assert files == {target / "SKILL.md": source.read_text()}

    def test_an_excluded_name_leaves_skills_without_that_folder_linked_whole(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that a skill without an excluded folder keeps its whole-directory link."""

        workspace = Workspace(root=workspace.root, skill_excludes=("tests",))
        front_matter = SkillFrontMatterFactory.build()
        source = agents_dir(workspace) / "skills" / front_matter.name / "SKILL.md"
        materialize_skill(source, front_matter)
        materialize_tree(source.parent, {"tests": "a file, not a folder\n"})
        outputs = generate_skills(load_context(workspace), Harness.CODEX)

        assert [
            (output.target_path, output.link_target)
            for output in outputs
            if isinstance(output, GeneratedLink)
        ] == [(workspace.root / ".codex/skills/sample-skill", source.parent)]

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
