from typing import Final

from agent_sync.document import render_front_matter
from agent_sync.generation.notice import GENERATED_FILE_NOTICE
from agent_sync.models.document import FrontMatterValues
from agent_sync.models.generation import GenerationContext, RuleMirrorFormat
from agent_sync.models.output import ArtifactKind, GeneratedFile, GeneratedOutput, Harness, HarnessAdapter
from agent_sync.utils import ensure_trailing_newline
from agent_sync.workspace import is_relocated, output_root

RULE_MIRROR_FORMATS: Final[HarnessAdapter[RuleMirrorFormat | None]] = HarnessAdapter(
    claude=RuleMirrorFormat(extension=".md", scope_key="paths"),
    cursor=RuleMirrorFormat(extension=".mdc", scope_key="globs"),
    codex=None,
)


def generate_rule_mirrors(context: GenerationContext, harness: Harness) -> list[GeneratedOutput]:
    """Render each canonical rule the root AGENTS.md leaves out in one harness's native rule format."""

    rule_format = RULE_MIRROR_FORMATS.for_harness(harness)

    if rule_format is None:
        return []

    rules_dir = harness.root(output_root(context.workspace)) / "rules"
    outputs: list[GeneratedOutput] = []

    relocated = is_relocated(context.workspace)
    shared = [context.global_rule] if relocated and context.global_rule else []

    for source in [*shared, *context.rules]:
        if not source.body or (source.front_matter.always_apply and not relocated):
            continue

        values = FrontMatterValues.model_validate(
            source.front_matter.model_dump(by_alias=True, exclude_none=True, exclude={"paths", "name"})
        ).root

        if source.front_matter.paths is not None:
            values[rule_format.scope_key] = [*source.front_matter.scope_patterns]

        outputs.append(
            GeneratedFile(
                target_path=rules_dir / f"{source.slug}{rule_format.extension}",
                content=render_front_matter(values, f"<!-- {GENERATED_FILE_NOTICE} -->\n\n{source.body}"),
                artifact=ArtifactKind.RULE,
                source_path=source.path,
                harness=harness,
            )
        )

    return outputs


def generate_codex_rules(context: GenerationContext, harness: Harness) -> list[GeneratedOutput]:
    """Generate Codex Starlark rule files from canonical rules that define them."""

    rules_dir = harness.root(output_root(context.workspace)) / "rules"

    return [
        GeneratedFile(
            target_path=rules_dir / f"{source.slug}.rules",
            content=ensure_trailing_newline(
                f"# {GENERATED_FILE_NOTICE}\n"
                f"# Source: {source.path.relative_to(context.workspace.root).as_posix()}\n"
                f"{source.front_matter.starlark.strip()}"
            ),
            artifact=ArtifactKind.RULE,
            source_path=source.path,
            harness=harness,
        )
        for source in context.rules
        if source.front_matter.starlark and source.front_matter.starlark.strip()
    ]
