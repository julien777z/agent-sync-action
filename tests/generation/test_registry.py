import pytest

from agent_sync.generation.registry import ARTIFACT_REGISTRY, generate_manifest
from agent_sync.generation.sources import load_generation_context
from agent_sync.models.output import ArtifactKind, Harness
from agent_sync.models.workspace import Workspace
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import models_dir


class TestArtifactRegistry:
    """Test that the harness support matrix is explicit."""

    def test_supported_harness_matrix(self) -> None:
        """Test that the registry contains the stable harness support matrix."""

        assert {
            artifact: {
                harness for harness in Harness if registration.handlers.for_harness(harness) is not None
            }
            for artifact, registration in ARTIFACT_REGISTRY.items()
        } == {
            ArtifactKind.SKILL: {Harness.CLAUDE_CODE, Harness.CURSOR, Harness.CODEX},
            ArtifactKind.AGENT: {Harness.CLAUDE_CODE, Harness.CURSOR},
            ArtifactKind.RULE: {Harness.CLAUDE_CODE, Harness.CURSOR, Harness.CODEX},
            ArtifactKind.HOOK: {Harness.CLAUDE_CODE, Harness.CURSOR, Harness.CODEX},
            ArtifactKind.SETTING: {Harness.CLAUDE_CODE, Harness.CODEX},
            ArtifactKind.INSTRUCTIONS: {Harness.CODEX},
        }

    def test_unused_codex_agent_override_fails(self, workspace: Workspace) -> None:
        """Test that a model override for a harness without agents fails the run."""

        models_dir(workspace).mkdir()
        (models_dir(workspace) / "review.json").write_text('{"codex":"unused"}')

        with pytest.raises(AgentSyncError, match="codex model, which has no agents"):
            generate_manifest(load_generation_context(workspace))
