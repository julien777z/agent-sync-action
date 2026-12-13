import json
from pathlib import Path
from shlex import join
from typing import Final

from agent_sync.generation.notice import GENERATED_FILE_NOTICE
from agent_sync.models.generation import GenerationContext
from agent_sync.models.hooks import CommandHook, HookEvent, HookHandler, HookMatcher, HooksConfig
from agent_sync.models.output import ArtifactKind, GeneratedFile, GeneratedOutput, Harness, HarnessAdapter
from agent_sync.utils import AgentSyncError, ensure_trailing_newline
from agent_sync.workspace import agents_dir, output_root

NATIVE_HOOK_EVENTS: Final[dict[HookEvent, HarnessAdapter[str]]] = {
    "SessionStart": HarnessAdapter(claude="SessionStart", cursor="sessionStart", codex="SessionStart"),
    "SessionEnd": HarnessAdapter(claude="SessionEnd", cursor="sessionEnd", codex="SessionEnd"),
    "PreToolUse": HarnessAdapter(claude="PreToolUse", cursor="preToolUse", codex="PreToolUse"),
    "PostToolUse": HarnessAdapter(claude="PostToolUse", cursor="postToolUse", codex="PostToolUse"),
    "PreCompact": HarnessAdapter(claude="PreCompact", cursor="preCompact", codex="PreCompact"),
    "UserPromptSubmit": HarnessAdapter(
        claude="UserPromptSubmit", cursor="beforeSubmitPrompt", codex="UserPromptSubmit"
    ),
    "SubagentStop": HarnessAdapter(claude="SubagentStop", cursor="subagentStop", codex="SubagentStop"),
    "Stop": HarnessAdapter(claude="Stop", cursor="stop", codex="Stop"),
}

HOOK_RUNTIME: Final[Path] = Path(__file__).with_name("hook_runtime.py")


def shared_hook_command(harness: Harness, event: str, command: str) -> str:
    """Embed the standard-library runtime, which any python3 from 3.9 runs wherever the outputs live."""

    runtime = HOOK_RUNTIME.read_text(encoding="utf-8")

    return join(["python3", "-I", "-c", runtime, harness, event, command])


def render_hook_commands(config: HooksConfig, harness: Harness) -> HooksConfig:
    """Keep the handlers the harness runs and render their commands, keeping native registration fields intact."""

    generated = config.for_harness(harness)

    for event, groups in generated.hooks.items():
        for group in groups:
            for handler in group.hooks:
                if not isinstance(handler, CommandHook):
                    continue

                command = handler.command.replace("{{harness}}", harness.value)

                if handler.protocol == "shared":
                    command = shared_hook_command(harness, event, command)

                handler.command = command
                handler.protocol = None

    return generated


def native_hook_events(config: HooksConfig, harness: Harness) -> dict[str, list[dict[str, object]]]:
    """Dump each event's matcher groups under the harness's native event name."""

    return {
        NATIVE_HOOK_EVENTS[event].for_harness(harness): [
            group.model_dump(by_alias=True, exclude_none=True) for group in groups
        ]
        for event, groups in config.hooks.items()
    }


def generate_hook_files(context: GenerationContext, harness: Harness) -> list[GeneratedOutput]:
    """Copy every canonical hook file into one harness's hooks directory."""

    hooks_dir = harness.root(output_root(context.workspace)) / "hooks"

    return [
        GeneratedFile(
            target_path=hooks_dir / source.relative_path,
            content=ensure_trailing_newline(source.content),
            artifact=ArtifactKind.HOOK,
            source_path=source.path,
            harness=harness,
            executable=source.executable,
        )
        for source in context.hooks
    ]


def hook_registration(context: GenerationContext, harness: Harness, values: object) -> GeneratedFile:
    """Write one harness's standalone hook registration."""

    return GeneratedFile(
        target_path=harness.root(output_root(context.workspace)) / "hooks.json",
        content=ensure_trailing_newline(json.dumps(values, indent=2)),
        artifact=ArtifactKind.HOOK,
        source_path=agents_dir(context.workspace) / "hooks/hooks.json",
        harness=harness,
    )


def cursor_handler(group: HookMatcher, handler: HookHandler) -> dict[str, object]:
    """Write one handler as a flat Cursor entry, which carries only commands."""

    match handler:
        case CommandHook():
            entry = {"command": handler.command, "matcher": group.matcher, "timeout": handler.timeout}

            return {key: value for key, value in entry.items() if value is not None}
        case _:
            raise AgentSyncError(f"Cursor's hook registration cannot carry a {handler.type} handler")


def generate_cursor_hooks(context: GenerationContext, harness: Harness) -> list[GeneratedOutput]:
    """Generate Cursor's hook files and its flat, camel-cased hook registration."""

    outputs = generate_hook_files(context, harness)

    if context.hook_config is None:
        return outputs

    config = render_hook_commands(context.hook_config, harness)
    handlers = {
        NATIVE_HOOK_EVENTS[event].for_harness(harness): [
            cursor_handler(group, handler) for group in groups for handler in group.hooks
        ]
        for event, groups in config.hooks.items()
    }

    return [*outputs, hook_registration(context, harness, {"version": 1, "hooks": handlers})]


def generate_codex_hooks(context: GenerationContext, harness: Harness) -> list[GeneratedOutput]:
    """Generate Codex's hook files and its registration in the shared event format."""

    outputs = generate_hook_files(context, harness)

    if context.hook_config is None:
        return outputs

    config = render_hook_commands(context.hook_config, harness)
    values = config.model_dump(by_alias=True, exclude_none=True, exclude={"approved"})
    values["hooks"] = native_hook_events(config, harness)
    values["description"] = "\n\n".join(part for part in (GENERATED_FILE_NOTICE, config.description) if part)

    return [*outputs, hook_registration(context, harness, values)]
