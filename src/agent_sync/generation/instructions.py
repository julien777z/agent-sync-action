from pathlib import Path

from agent_sync.generation.notice import GENERATED_FILE_NOTICE
from agent_sync.models.document import RuleFrontMatter
from agent_sync.models.generation import GenerationContext, RuleSource
from agent_sync.models.output import ArtifactKind, GeneratedFile, GeneratedOutput, Harness
from agent_sync.models.workspace import Workspace
from agent_sync.utils import ensure_trailing_newline
from agent_sync.workspace import agents_dir, is_relocated, output_root


def render_instruction_section(path: Path, body: str) -> str:
    """Render one always-on canonical rule inside the root instructions."""

    return f"<!-- Source: {path.as_posix()} -->\n\n{body}"


def render_rule_pointer(path: Path, front_matter: RuleFrontMatter) -> str:
    """Tell Codex when to read one scoped canonical rule."""

    source = f"`{path.as_posix()}`"
    description = front_matter.description or path.stem.replace("-", " ")
    patterns = front_matter.scope_patterns

    if patterns:
        scope = ", ".join(f"`{pattern}`" for pattern in patterns)

        return f"- Read {source} for files matching {scope}: {description}"

    return f"- Read {source} when its topic is relevant: {description}"


def render_document(workspace: Workspace, parts: list[str]) -> str:
    """Render an AGENTS.md from its sections."""

    present = [part for part in parts if part]

    if not present:
        return ""

    source_dirname = agents_dir(workspace).relative_to(workspace.root).as_posix()
    header = f"# AGENTS.md\n\n{GENERATED_FILE_NOTICE}\n\nCanonical guidance lives in `{source_dirname}/`.\n"

    return ensure_trailing_newline(header + "\n" + "\n\n".join(present))


def shared_sections(
    workspace: Workspace, rules: list[RuleSource], global_rule: RuleSource | None
) -> list[str]:
    """Render global guidance and the always-on rules."""

    return [
        global_rule.body if global_rule else "",
        *(
            render_instruction_section(rule.path.relative_to(workspace.root), rule.body)
            for rule in rules
            if rule.body and rule.front_matter.always_apply
        ),
    ]


def render_instructions(
    workspace: Workspace, rules: list[RuleSource], global_rule: RuleSource | None, project_instructions: str
) -> str:
    """Render the root AGENTS.md: shared guidance, project guidance, then scoped rule pointers."""

    pointers = [
        render_rule_pointer(rule.path.relative_to(workspace.root), rule.front_matter)
        for rule in rules
        if rule.body and not rule.front_matter.always_apply
    ]

    scoped_rules = "## Scoped rules\n\n" + "\n".join(pointers) if pointers else ""
    shared = [] if is_relocated(workspace) else shared_sections(workspace, rules, global_rule)

    return render_document(workspace, [*shared, project_instructions, scoped_rules])


def generate_instructions(context: GenerationContext) -> list[GeneratedOutput]:
    """Write the root AGENTS.md when any canonical guidance produced it."""

    if not context.instructions:
        return []

    return [
        GeneratedFile(
            target_path=context.workspace.root / "AGENTS.md",
            content=context.instructions,
            artifact=ArtifactKind.INSTRUCTIONS,
            source_path=agents_dir(context.workspace) / "rules",
        )
    ]


def generate_shared_instructions(context: GenerationContext, harness: Harness) -> list[GeneratedOutput]:
    """Write the shared guidance beside a relocated harness tree, for a harness that reads only AGENTS.md."""

    if not is_relocated(context.workspace):
        return []

    content = render_document(
        context.workspace, shared_sections(context.workspace, [*context.rules], context.global_rule)
    )

    if not content:
        return []

    return [
        GeneratedFile(
            target_path=harness.root(output_root(context.workspace)) / "AGENTS.md",
            content=content,
            artifact=ArtifactKind.INSTRUCTIONS,
            source_path=agents_dir(context.workspace) / "rules",
            harness=harness,
        )
    ]
