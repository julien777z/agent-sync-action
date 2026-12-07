from agent_sync.models.output import Harness
from agent_sync.models.settings import (
    COMMAND_PERMISSIONS_FILENAME,
    AgentModelOverride,
    ClaudeSettings,
    CodexSettings,
    CommandPermissions,
    PlatformSettings,
    SourceConfig,
    Workspace,
)
from agent_sync.utils import AgentSyncError, load_json_model, validate_slug
from agent_sync.workspace import agents_dir, models_dir, settings_dir


def load_source_config(workspace: Workspace) -> SourceConfig:
    """Load all harness settings and agent model overrides."""

    settings: dict[Harness, ClaudeSettings | CodexSettings | PlatformSettings] = {}

    if settings_dir(workspace).exists():
        for path in sorted(settings_dir(workspace).glob("*.json")):
            try:
                harness = Harness(path.stem)
            except ValueError as exc:
                raise AgentSyncError(f"Unsupported harness settings file: {path}") from exc

            match harness:
                case Harness.CLAUDE_CODE:
                    model = ClaudeSettings
                case Harness.CODEX:
                    model = CodexSettings
                case Harness.CURSOR:
                    model = PlatformSettings
            loaded = load_json_model(path, model)

            if loaded is not None:
                settings[harness] = loaded

    overrides: dict[str, AgentModelOverride] = {}

    if models_dir(workspace).exists():
        for path in sorted(models_dir(workspace).glob("*.json")):
            slug = validate_slug(path.stem, path)
            loaded = load_json_model(path, AgentModelOverride)

            if loaded is not None:
                overrides[slug] = loaded

    permissions_path = agents_dir(workspace) / COMMAND_PERMISSIONS_FILENAME
    permissions = load_json_model(permissions_path, CommandPermissions)

    return SourceConfig(settings=settings, model_overrides=overrides, permissions=permissions)


def resolve_agent_model(
    agent_slug: str,
    harness: Harness,
    source_config: SourceConfig,
) -> str | None:
    """Resolve a per-agent override before the harness default model."""

    override = source_config.model_overrides.get(agent_slug)
    resolved_override = override.for_harness(harness) if override is not None else None
    harness_settings = source_config.settings.get(harness)
    default = harness_settings.model if harness_settings is not None else None

    return resolved_override or default
