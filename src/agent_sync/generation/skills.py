from agent_sync.models.generation import GenerationContext
from agent_sync.models.output import ArtifactKind, GeneratedLink, GeneratedOutput, Harness
from agent_sync.workspace import output_root


def generate_skills(context: GenerationContext, harness: Harness) -> list[GeneratedOutput]:
    """Link each harness skill to its canonical directory."""

    skills_dir = harness.root(output_root(context.workspace)) / "skills"

    return [
        GeneratedLink(
            target_path=skills_dir / source.slug,
            link_target=source.directory,
            artifact=ArtifactKind.SKILL,
            source_path=source.path,
            harness=harness,
        )
        for source in context.skills
    ]
