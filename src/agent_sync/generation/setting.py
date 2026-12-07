import json

from agent_sync.generation.artifact import GENERATED_FILE_NOTICE
from agent_sync.generation.hook_command import render_hook_commands
from agent_sync.models.generation import GenerationContext
from agent_sync.models.output import ArtifactKind, GeneratedFile, GeneratedOutput, Harness
from agent_sync.models.settings import COMMAND_PERMISSIONS_FILENAME, ClaudeSettings, CodexSettings
from agent_sync.utils import AgentSyncError, ensure_trailing_newline
from agent_sync.workspace import agents_dir, output_root, settings_dir


def generate_claude_code_settings(
    context: GenerationContext,
    harness: Harness,
) -> list[GeneratedOutput]:
    """Generate complete Claude Code settings when configured."""

    settings = context.source_config.settings.get(harness)

    permissions = context.source_config.permissions

    if not isinstance(settings, ClaudeSettings):
        if context.hook_config is None and permissions is None:
            return []

        settings = ClaudeSettings()

    if permissions is not None:
        native = settings.permissions
        rules = {
            decision: list(
                dict.fromkeys([*existing, *(f"Bash({' '.join(prefix)}:*)" for prefix in prefixes)])
            )
            for decision, existing, prefixes in (
                ("allow", native.allow, permissions.allow),
                ("ask", native.ask, permissions.ask),
                ("deny", native.deny, permissions.deny),
            )
            if prefixes
        }
        settings = settings.model_copy(update={"permissions": native.model_copy(update=rules)})

    if "hooks" in (settings.model_extra or {}):
        raise AgentSyncError(
            f"Define hooks in {agents_dir(context.workspace) / 'hooks/hooks.json'}; "
            f"{settings_dir(context.workspace) / 'claude.json'} must omit hooks"
        )

    values = settings.model_dump(exclude_none=True, exclude_unset=True, exclude={"$comment"})

    if context.hook_config is not None:
        hooks = render_hook_commands(context.hook_config, harness)
        values["hooks"] = hooks.model_dump(by_alias=True, exclude_none=True)["hooks"]

    return [
        GeneratedFile(
            target_path=harness.root(output_root(context.workspace)) / "settings.json",
            content=ensure_trailing_newline(
                json.dumps(
                    {
                        "$comment": GENERATED_FILE_NOTICE,
                        **values,
                    },
                    indent=2,
                )
            ),
            artifact=ArtifactKind.SETTING,
            source_path=(
                agents_dir(context.workspace) / "hooks/hooks.json"
                if context.hook_config is not None
                else (
                    agents_dir(context.workspace) / COMMAND_PERMISSIONS_FILENAME
                    if permissions is not None
                    else settings_dir(context.workspace) / f"{harness.value}.json"
                )
            ),
            harness=harness,
        )
    ]


def generate_codex_settings(
    context: GenerationContext,
    harness: Harness,
) -> list[GeneratedOutput]:
    """Generate synchronized Codex settings and source capacity."""

    settings = context.source_config.settings.get(harness)

    if not isinstance(settings, CodexSettings):
        if not context.instructions:
            return generate_command_permissions(context, harness)

        settings = CodexSettings()

    synchronized = settings

    if context.instructions:
        synchronized = settings.model_copy(
            update={"project_doc_max_bytes": len(context.instructions.encode("utf-8"))}
        )

    source_path = settings_dir(context.workspace) / "codex.json"

    return [
        GeneratedFile(
            target_path=harness.root(output_root(context.workspace)) / "config.toml",
            content=synchronized.render_toml(GENERATED_FILE_NOTICE),
            artifact=ArtifactKind.SETTING,
            source_path=source_path,
            harness=harness,
        ),
        *generate_command_permissions(context, harness),
    ]


def generate_command_permissions(
    context: GenerationContext,
    harness: Harness,
) -> list[GeneratedOutput]:
    """Render portable command grants in the native Codex format."""

    permissions = context.source_config.permissions
    if permissions is None:
        return []

    content = "\n".join(
        [
            f"# {GENERATED_FILE_NOTICE}",
            *(
                f'prefix_rule(pattern={json.dumps(prefix)}, decision="{decision}")'
                for decision, prefixes in (
                    ("allow", permissions.allow),
                    ("prompt", permissions.ask),
                    ("forbidden", permissions.deny),
                )
                for prefix in prefixes
            ),
        ]
    )

    return [
        GeneratedFile(
            target_path=harness.root(output_root(context.workspace)) / "rules/agent-sync-permissions.rules",
            content=ensure_trailing_newline(content),
            artifact=ArtifactKind.SETTING,
            source_path=agents_dir(context.workspace) / COMMAND_PERMISSIONS_FILENAME,
            harness=harness,
        ),
    ]
