from pathlib import Path
from shlex import join

from agent_sync.models.hooks import HooksConfig
from agent_sync.models.output import Harness


def shared_hook_command(harness: str, event: str, command: str) -> str:
    """Embed the shared protocol so generation works with a relocated output directory."""

    runtime = Path(__file__).with_name("hook_runtime.py").read_text(encoding="utf-8")
    return join(["python3", "-I", "-c", runtime, harness, event, command])


def render_hook_commands(config: HooksConfig, harness: Harness) -> HooksConfig:
    """Render commands while keeping native hook registration fields intact."""

    generated = config.model_copy(deep=True)
    for event, groups in generated.hooks.items():
        for group in groups:
            for handler in group.hooks:
                command = handler.command.replace("{{harness}}", harness.value)
                if handler.protocol == "shared":
                    command = shared_hook_command(harness, event, command)
                handler.command = command
                handler.protocol = None

    return generated
