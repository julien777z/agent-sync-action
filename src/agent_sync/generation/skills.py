from pathlib import Path
from typing import Final

from agent_sync.models.generation import GenerationContext
from agent_sync.models.output import ArtifactKind, GeneratedLink, GeneratedOutput, Harness, PerHarness
from agent_sync.models.workspace import Workspace
from agent_sync.workspace import output_root

SKILLS_DIRECTORIES: Final[PerHarness[str]] = PerHarness(claude="skills", cursor="skills", codex="skills")


def installed_skill_directory(workspace: Workspace, harness: Harness, slug: str) -> Path:
    """Return where Agent Sync installs one skill for a harness."""

    return harness.root(output_root(workspace)) / SKILLS_DIRECTORIES.for_harness(harness) / slug


def generate_skills(context: GenerationContext, harness: Harness) -> list[GeneratedOutput]:
    """Link each harness skill to its canonical directory."""

    return [
        GeneratedLink(
            target_path=installed_skill_directory(context.workspace, harness, source.slug),
            link_target=source.directory,
            artifact=ArtifactKind.SKILL,
            source_path=source.path,
            harness=harness,
        )
        for source in context.skills
    ]
