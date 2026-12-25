import pytest

from agent_sync.generation.skills import generate_skills
from agent_sync.generation.sources import load_generation_context
from agent_sync.models.output import GeneratedLink, Harness
from agent_sync.models.workspace import Workspace
from agent_sync.workspace import agents_dir
from test_utils.factories import SkillFrontMatterFactory
from tests.utils.sources import materialize_skill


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
