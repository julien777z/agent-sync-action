from pathlib import Path

from agent_sync.generation.notice import GENERATED_FILE_NOTICE
from agent_sync.models.document import RuleFrontMatter
from agent_sync.models.generation import GenerationContext, RuleSource
from agent_sync.models.output import ArtifactKind, GeneratedFile, GeneratedOutput
from agent_sync.models.workspace import Workspace
from agent_sync.utils import ensure_trailing_newline
from agent_sync.workspace import agents_dir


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


def render_instructions(
    workspace: Workspace, rules: list[RuleSource], global_instructions: str, project_instructions: str
) -> str:
    """Render AGENTS.md: global guidance, always-on rules, project guidance, then scoped rule pointers."""

    sections = [
        render_instruction_section(rule.path.relative_to(workspace.root), rule.body)
        for rule in rules
        if rule.body and rule.front_matter.always_apply
    ]

    pointers = [
        render_rule_pointer(rule.path.relative_to(workspace.root), rule.front_matter)
        for rule in rules
        if rule.body and not rule.front_matter.always_apply
    ]

    scoped_rules = "## Scoped rules\n\n" + "\n".join(pointers) if pointers else ""
    parts = [part for part in (global_instructions, *sections, project_instructions, scoped_rules) if part]

    if not parts:
        return ""

    source_dirname = agents_dir(workspace).relative_to(workspace.root).as_posix()
    header = f"# AGENTS.md\n\n{GENERATED_FILE_NOTICE}\n\nCanonical guidance lives in `{source_dirname}/`.\n"

    return ensure_trailing_newline(header + "\n" + "\n\n".join(parts))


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
