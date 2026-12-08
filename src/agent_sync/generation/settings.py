import json
from pathlib import Path

from agent_sync.generation.hooks import render_hook_commands
from agent_sync.generation.notice import GENERATED_FILE_NOTICE
from agent_sync.models.generation import GenerationContext
from agent_sync.models.output import ArtifactKind, GeneratedFile, GeneratedOutput, Harness
from agent_sync.models.settings import (
    COMMAND_PERMISSIONS_FILENAME,
    ClaudePermissions,
    ClaudeSettings,
    CodexSettings,
    CommandPermissions,
)
from agent_sync.utils import AgentSyncError, ensure_trailing_newline
from agent_sync.workspace import agents_dir, output_root, settings_dir


def add_claude_command_rules(native: ClaudePermissions, permissions: CommandPermissions) -> ClaudePermissions:
    """Append each shared command prefix to Claude Code's native Bash rule of the same decision."""

    rules = {
        decision: list(dict.fromkeys([*existing, *(f"Bash({' '.join(prefix)}:*)" for prefix in prefixes)]))
        for decision, existing, prefixes in (
            ("allow", native.allow, permissions.allow),
            ("ask", native.ask, permissions.ask),
            ("deny", native.deny, permissions.deny),
        )
        if prefixes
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
            update={"permissions": add_claude_command_rules(settings.permissions, permissions)}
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

    permissions = context.source_config.permissions

    if permissions is None:
        return []

    rules = [
        f'prefix_rule(pattern={json.dumps(prefix)}, decision="{decision}")'
        for decision, prefixes in (
            ("allow", permissions.allow),
            ("prompt", permissions.ask),
            ("forbidden", permissions.deny),
        )
        for prefix in prefixes
    ]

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
