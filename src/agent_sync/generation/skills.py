from agent_sync.models.generation import GenerationContext
from agent_sync.models.output import ArtifactKind, GeneratedLink, GeneratedOutput, Harness
from agent_sync.workspace import SKILLS_DIRNAME, output_root


def generate_skills(context: GenerationContext, harness: Harness) -> list[GeneratedOutput]:
    """Link each harness skill to its canonical directory."""

    skills_dir = harness.root(output_root(context.workspace)) / SKILLS_DIRNAME

    return [
        GeneratedLink(
            target_path=skills_dir / source.slug,
            link_target=source.directory,
            artifact=ArtifactKind.SKILL,
            harness=harness,
        )
        for source in context.skills
    ]
