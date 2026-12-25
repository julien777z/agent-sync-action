from agent_sync.generation.agents import generate_agents
from agent_sync.generation.notice import GENERATED_FILE_NOTICE
from agent_sync.generation.sources import load_generation_context
from agent_sync.models.output import GeneratedFile, Harness
from agent_sync.models.workspace import Workspace
from agent_sync.workspace import agents_dir, models_dir, settings_dir


class TestAgentGeneration:
    """Test that agents are generated in each harness's format."""

    def test_model_override_precedes_harness_default(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that agent-specific models override harness-wide settings."""

        agent_sources = agents_dir(workspace) / "agents"
        agent_sources.mkdir()
        (agent_sources / "review.md").write_text("---\nname: review\n---\n\nReview.\n")
        settings_dir(workspace).mkdir()
        (settings_dir(workspace) / "claude.json").write_text('{"model":"default"}')
        models_dir(workspace).mkdir()
        (models_dir(workspace) / "review.json").write_text('{"claude":"override","cursor":"cursor-model"}')

        context = load_generation_context(workspace)
        outputs = [
            *generate_agents(context, Harness.CLAUDE_CODE),
            *generate_agents(context, Harness.CURSOR),
        ]

        files = {output.harness: output.content for output in outputs if isinstance(output, GeneratedFile)}

        assert "model: override" in files[Harness.CLAUDE_CODE]
        assert "model: cursor-model" in files[Harness.CURSOR]

        assert all(
            f"\n---\n\n<!-- {GENERATED_FILE_NOTICE} -->\n\nReview." in content for content in files.values()
        )
