from agent_sync.document import render_front_matter
from agent_sync.generation.notice import GENERATED_FILE_NOTICE
from agent_sync.models.generation import GenerationContext
from agent_sync.models.output import ArtifactKind, GeneratedFile, GeneratedOutput, Harness
from agent_sync.models.settings import SourceConfig
from agent_sync.workspace import output_root


def resolve_agent_model(agent_slug: str, harness: Harness, source_config: SourceConfig) -> str | None:
    """Resolve a per-agent override before the harness default model."""

    override = source_config.model_overrides.get(agent_slug)
    resolved_override = override.for_harness(harness) if override is not None else None
    harness_settings = source_config.settings.get(harness)
    default = harness_settings.model if harness_settings is not None else None

    return resolved_override or default


def generate_agents(context: GenerationContext, harness: Harness) -> list[GeneratedOutput]:
    """Generate one harness's agent files with resolved models."""

    agents_dir = harness.root(output_root(context.workspace)) / "agents"
    outputs: list[GeneratedOutput] = []

    for source in context.agents:
        front_matter = source.front_matter.model_copy(
            update={"model": resolve_agent_model(source.slug, harness, context.source_config)}
        )

        body = "\n\n".join(part for part in (f"<!-- {GENERATED_FILE_NOTICE} -->", source.body) if part)

        outputs.append(
            GeneratedFile(
                target_path=agents_dir / f"{source.slug}.md",
                content=render_front_matter(front_matter, body),
                artifact=ArtifactKind.AGENT,
                source_path=source.path,
                harness=harness,
            )
        )

    return outputs
