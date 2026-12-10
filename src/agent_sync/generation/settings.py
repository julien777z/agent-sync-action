import json
import re
from pathlib import Path
from typing import Final

from agent_sync.generation.hooks import native_hook_events, render_hook_commands
from agent_sync.generation.notice import GENERATED_FILE_NOTICE
from agent_sync.generation.skills import installed_skill_directory
from agent_sync.models.generation import CommandRule, GenerationContext
from agent_sync.models.output import ArtifactKind, GeneratedFile, GeneratedOutput, Harness, PerHarness
from agent_sync.models.settings import (
    COMMAND_PERMISSIONS_FILENAME,
    COMMAND_TOKEN_PATTERN,
    NATIVE_COMMAND_DECISIONS,
    ClaudePermissions,
    ClaudeSettings,
    CodexSettings,
    CommandDecision,
    SkillScriptCommand,
)
from agent_sync.utils import AgentSyncError, ensure_trailing_newline
from agent_sync.workspace import agents_dir, output_root, settings_dir


def installed_skill_script(context: GenerationContext, entry: SkillScriptCommand, harness: Harness) -> str:
    """Return a skill script's path from the repository root, where Agent Sync installs it for a harness."""

    directory = installed_skill_directory(context.workspace, harness, entry.skill)
    script = f"{directory.relative_to(context.workspace.root).as_posix()}/{entry.script}"

    if not re.fullmatch(COMMAND_TOKEN_PATTERN, script):
        raise AgentSyncError(f"{script} has characters a command rule cannot match exactly")

    return script


def command_prefixes(
    context: GenerationContext, decision: CommandDecision, harness: Harness
) -> list[list[str]]:
    """Return one decision's argument prefixes, naming each skill script where the harness finds it."""

    permissions = context.source_config.permissions

    if permissions is None:
        return []

    return [
        (
            entry.command(installed_skill_script(context, entry, harness))
            if isinstance(entry, SkillScriptCommand)
            else entry
        )
        for entry in permissions.entries(decision)
    ]


def native_command_rules(context: GenerationContext, harness: Harness) -> dict[str, list[str]]:
    """Return one harness's command rules grouped by its native decision name."""

    rule = COMMAND_RULES.for_harness(harness)

    if rule is None:
        return {}

    return {
        native: [rule(prefix, native) for prefix in prefixes]
        for decision, natives in NATIVE_COMMAND_DECISIONS.items()
        if (native := natives.for_harness(harness)) is not None
        and (prefixes := command_prefixes(context, decision, harness))
    }


def add_claude_command_rules(
    native: ClaudePermissions, context: GenerationContext, harness: Harness
) -> ClaudePermissions:
    """Append each shared command rule to Claude Code's native rule list of the same decision."""

    rules = {
        decision: list(dict.fromkeys([*getattr(native, decision), *added]))
        for decision, added in native_command_rules(context, harness).items()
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
            update={"permissions": add_claude_command_rules(settings.permissions, context, harness)}
        )

    values = settings.model_dump(exclude_none=True, exclude_unset=True, exclude={"$comment"})

    if context.hook_config is not None:
        values["hooks"] = native_hook_events(render_hook_commands(context.hook_config, harness), harness)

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

    if context.source_config.permissions is None:
        return []

    rules = [rule for rules in native_command_rules(context, harness).values() for rule in rules]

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


def bash_permission_rule(prefix: list[str], decision: str) -> str:
    """Write a prefix as a Bash permission rule, which the decision's rule list carries."""

    return f"Bash({' '.join(prefix)}:*)"


def exec_policy_prefix_rule(prefix: list[str], decision: str) -> str:
    """Write a prefix as an exec-policy prefix rule carrying its decision."""

    return f'prefix_rule(pattern={json.dumps(prefix)}, decision="{decision}")'


COMMAND_RULES: Final[PerHarness[CommandRule | None]] = PerHarness(
    claude=bash_permission_rule,
    cursor=None,
    codex=exec_policy_prefix_rule,
)
