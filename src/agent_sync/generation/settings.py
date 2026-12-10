import json
import re
from pathlib import Path
from typing import Final

from agent_sync.generation.hooks import render_hook_commands
from agent_sync.generation.notice import GENERATED_FILE_NOTICE
from agent_sync.generation.sources import canonical_skill_script, load_generation_context
from agent_sync.models.generation import GenerationContext
from agent_sync.models.workspace import Workspace
from agent_sync.models.output import ArtifactKind, GeneratedFile, GeneratedOutput, Harness
from agent_sync.models.settings import (
    COMMAND_DECISIONS,
    COMMAND_PERMISSIONS_FILENAME,
    COMMAND_TOKEN_PATTERN,
    ClaudePermissions,
    ClaudeSettings,
    CodexSettings,
    CommandDecision,
    SkillScriptCommand,
)
from agent_sync.utils import AgentSyncError, ensure_trailing_newline
from agent_sync.workspace import agents_dir, output_root, settings_dir

CODEX_DECISIONS: Final[dict[CommandDecision, str]] = {"allow": "allow", "ask": "prompt", "deny": "forbidden"}


def installed_skill_script(context: GenerationContext, entry: SkillScriptCommand, skills_root: Path) -> str:
    """Return the path a harness shows for a skill script, proven to be the canonical file."""

    installed = skills_root / entry.skill / entry.script

    if installed.resolve() != canonical_skill_script(entry, context.skills):
        raise AgentSyncError(f"{installed} is not the canonical {entry.script} of skill {entry.skill!r}")

    if not re.fullmatch(COMMAND_TOKEN_PATTERN, str(installed)):
        raise AgentSyncError(f"{installed} has characters a command rule cannot match exactly")

    return str(installed)


def command_prefixes(context: GenerationContext, decision: CommandDecision) -> list[list[str]]:
    """Return one decision's argument prefixes, with skill scripts only for a known installation."""

    permissions = context.source_config.permissions
    root = context.installed_skills_root

    if permissions is None:
        return []

    prefixes: list[list[str]] = []

    for entry in permissions.entries(decision):
        if not isinstance(entry, SkillScriptCommand):
            prefixes.append(entry)
        elif root is not None:
            prefixes.append(entry.command(installed_skill_script(context, entry, root)))

    return prefixes


def add_claude_command_rules(native: ClaudePermissions, context: GenerationContext) -> ClaudePermissions:
    """Append each shared command prefix to Claude Code's native Bash rule of the same decision."""

    rules = {
        decision: list(
            dict.fromkeys(
                [*getattr(native, decision), *(f"Bash({' '.join(prefix)}:*)" for prefix in prefixes)]
            )
        )
        for decision in COMMAND_DECISIONS
        if (prefixes := command_prefixes(context, decision))
    }

    return native.model_copy(update=rules)


def claude_settings_source(context: GenerationContext, harness: Harness) -> Path:
    """Name the canonical source a generated Claude Code settings file is attributed to."""

    if context.hook_config is not None:
        return agents_dir(context.workspace) / "hooks/hooks.json"

    if context.source_config.permissions is not None:
        return agents_dir(context.workspace) / COMMAND_PERMISSIONS_FILENAME

    return settings_dir(context.workspace) / f"{harness.value}.json"


def generate_claude_code_settings(context: GenerationContext, harness: Harness) -> list[GeneratedOutput]:
    """Generate Claude Code's settings.json from its settings, shared permissions and hooks."""

    configured = context.source_config.settings.get(harness)
    permissions = context.source_config.permissions

    if not isinstance(configured, ClaudeSettings) and context.hook_config is None and permissions is None:
        return []

    settings = configured if isinstance(configured, ClaudeSettings) else ClaudeSettings()

    if "hooks" in (settings.model_extra or {}):
        raise AgentSyncError(
            f"Define hooks in {agents_dir(context.workspace) / 'hooks/hooks.json'}; "
            f"{settings_dir(context.workspace) / 'claude.json'} must omit hooks"
        )

    if permissions is not None:
        settings = settings.model_copy(
            update={"permissions": add_claude_command_rules(settings.permissions, context)}
        )

    values = settings.model_dump(exclude_none=True, exclude_unset=True, exclude={"$comment"})

    if context.hook_config is not None:
        hooks = render_hook_commands(context.hook_config, harness)
        values["hooks"] = hooks.model_dump(by_alias=True, exclude_none=True)["hooks"]

    return [
        GeneratedFile(
            target_path=harness.root(output_root(context.workspace)) / "settings.json",
            content=ensure_trailing_newline(
                json.dumps({"$comment": GENERATED_FILE_NOTICE, **values}, indent=2)
            ),
            artifact=ArtifactKind.SETTING,
            source_path=claude_settings_source(context, harness),
            harness=harness,
        )
    ]


def generate_codex_config(context: GenerationContext, harness: Harness) -> list[GeneratedOutput]:
    """Generate Codex's config.toml, sizing its document limit to the generated AGENTS.md."""

    settings = context.source_config.settings.get(harness)

    if not isinstance(settings, CodexSettings):
        if not context.instructions:
            return []

        settings = CodexSettings()

    if context.instructions:
        settings = settings.model_copy(
            update={"project_doc_max_bytes": len(context.instructions.encode("utf-8"))}
        )

    return [
        GeneratedFile(
            target_path=harness.root(output_root(context.workspace)) / "config.toml",
            content=settings.render_toml(GENERATED_FILE_NOTICE),
            artifact=ArtifactKind.SETTING,
            source_path=settings_dir(context.workspace) / "codex.json",
            harness=harness,
        )
    ]


def generate_codex_command_rules(context: GenerationContext, harness: Harness) -> list[GeneratedOutput]:
    """Render the shared command permissions as Codex prefix rules."""

    rules = [
        f'prefix_rule(pattern={json.dumps(prefix)}, decision="{CODEX_DECISIONS[decision]}")'
        for decision in COMMAND_DECISIONS
        for prefix in command_prefixes(context, decision)
    ]

    if not rules:
        return []

    return [
        GeneratedFile(
            target_path=harness.root(output_root(context.workspace)) / "rules/agent-sync-permissions.rules",
            content=ensure_trailing_newline("\n".join([f"# {GENERATED_FILE_NOTICE}", *rules])),
            artifact=ArtifactKind.SETTING,
            source_path=agents_dir(context.workspace) / COMMAND_PERMISSIONS_FILENAME,
            harness=harness,
        ),
    ]


def generate_codex_settings(context: GenerationContext, harness: Harness) -> list[GeneratedOutput]:
    """Generate Codex's configuration and its shared command rules."""

    return [*generate_codex_config(context, harness), *generate_codex_command_rules(context, harness)]


def render_command_rules(workspace: Workspace, harness: Harness, skills_root: Path) -> str:
    """Render the file holding one harness's shared command rules for one skills installation."""

    if not skills_root.is_absolute() or ".." in skills_root.parts:
        raise AgentSyncError(f"The skills root must be an absolute path without '..': {skills_root}")

    context = load_generation_context(workspace).model_copy(update={"installed_skills_root": skills_root})
    generate = (
        generate_claude_code_settings if harness is Harness.CLAUDE_CODE else generate_codex_command_rules
    )

    return "".join(
        output.content for output in generate(context, harness) if isinstance(output, GeneratedFile)
    )
