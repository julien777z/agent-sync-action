from __future__ import annotations

from dataclasses import asdict, dataclass
from json import dumps, load, loads
from os.path import normpath
from pathlib import Path
from subprocess import PIPE, run
from sys import argv, exit, stderr, stdin, stdout
from typing import Final, cast

CONTEXT_EVENTS: Final[frozenset[str]] = frozenset(
    {"SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse"}
)

STOP_EVENTS: Final[frozenset[str]] = frozenset({"Stop", "SubagentStop"})
GATING_EVENTS: Final[frozenset[str]] = frozenset({"PreToolUse", "UserPromptSubmit"})
EVENT_FIELDS: Final[dict[str, tuple[str, ...]]] = {
    "SessionStart": ("source",),
    "SessionEnd": ("reason",),
    "UserPromptSubmit": ("prompt",),
    "PreToolUse": ("tool_name", "tool_use_id", "tool_input"),
    "PostToolUse": ("tool_name", "tool_use_id", "tool_input", "tool_response"),
    "PreCompact": ("trigger",),
    "SubagentStop": ("agent_id", "agent_type", "agent_transcript_path", "stop_hook_active"),
    "Stop": ("stop_hook_active",),
}

FILE_EDIT_TOOLS: Final[tuple[str, ...]] = ("Edit", "Write", "MultiEdit", "NotebookEdit")
RESPONSE_FIELDS: Final[frozenset[str]] = frozenset(
    {"decision", "reason", "additional_context", "user_message"}
)


@dataclass(frozen=True)
class HookMetadata:
    """Hold the repository and file context every harness's handler receives."""

    harness: str
    project_dir: str
    edited_files: list[str]


@dataclass(frozen=True)
class SharedResponse:
    """Hold a handler's validated shared response."""

    decision: str | None = None
    reason: str = ""
    additional_context: str | None = None
    user_message: str | None = None


def required_text(value: object, message: str) -> str:
    """Return nonblank text or reject the value."""

    if not isinstance(value, str) or not value.strip():
        raise ValueError(message)

    return value


def parse_response(text: str, actions: set[str]) -> SharedResponse:
    """Validate a handler's shared response against the actions this event supports."""

    parsed: object = loads(text)

    if not isinstance(parsed, dict):
        raise ValueError("Expected a shared hook response object")

    fields = cast("dict[str, object]", parsed)

    if fields.keys() - RESPONSE_FIELDS:
        raise ValueError("Unknown shared hook response field")

    decision = None
    reason = ""

    if "decision" in fields or "reason" in fields:
        decision = fields.get("decision")

        if decision not in ("ask", "block") or decision not in actions:
            raise ValueError("Unsupported hook decision")

        reason = required_text(fields.get("reason"), "Expected a nonblank decision reason")

    messages: dict[str, str] = {}

    for field in ("additional_context", "user_message"):
        if field in fields:
            if field not in actions:
                raise ValueError(f"Unsupported {field} response")

            messages[field] = required_text(fields[field], f"Expected nonblank {field} text")

    return SharedResponse(decision=decision, reason=reason, **messages)


def edited_files(tool: object, tool_input: object, cwd: Path) -> list[str]:
    """Return the absolute paths a recognized edit tool reports."""

    if not isinstance(tool_input, dict):
        return []

    fields = cast("dict[str, object]", tool_input)
    candidates: list[object] = []

    if tool in FILE_EDIT_TOOLS:
        candidates = [fields.get("file_path"), fields.get("notebook_path")]
    elif tool == "apply_patch" and isinstance(patch := fields.get("command"), str):
        for line in patch.splitlines():
            header, _, path = line.partition(": ")

            if header in ("*** Add File", "*** Update File"):
                candidates.append(path)
            elif header == "*** Move to" and candidates:
                candidates[-1] = path

    return list(dict.fromkeys(normpath(cwd / path) for path in candidates if isinstance(path, str) and path))


def hook_metadata(harness: str, event: str, native: dict[str, object]) -> HookMetadata:
    """Extract the project directory and edited files from a native event."""

    native_cwd = native.get("cwd")
    cwd = Path(native_cwd).absolute() if isinstance(native_cwd, str) and native_cwd else Path.cwd()
    project = next((path for path in (cwd, *cwd.parents) if (path / ".git").exists()), cwd)
    files = (
        edited_files(native.get("tool_name"), native.get("tool_input"), cwd) if event == "PostToolUse" else []
    )

    return HookMetadata(harness=harness, project_dir=str(project), edited_files=files)


def shared_capabilities(event: str) -> set[str]:
    """Return the actions every harness supports at an event."""

    actions: set[str] = set()

    if event in CONTEXT_EVENTS:
        actions.add("additional_context")

    if event in STOP_EVENTS or event in GATING_EVENTS:
        actions.add("block")

    return actions


class Dialect:
    """Translate the shared protocol to and from one harness's native hook format."""

    name = ""
    session_field = "session_id"

    def capabilities(self, event: str, tool: object) -> set[str]:
        """List the actions this harness enforces at an event."""

        return shared_capabilities(event)

    def normalize_input(self, event: str, native: dict[str, object]) -> bool:
        """Rewrite native fields to their shared names; return False when the event needs no handler."""

        return True

    def render(self, event: str, response: SharedResponse) -> dict[str, object]:
        """Render a validated shared response in this harness's native output format."""

        raise NotImplementedError


class HookSpecificOutputDialect(Dialect):
    """Translate the shared protocol for harnesses using Claude Code's hook output format."""

    def block_output(self, event: str, reason: str) -> tuple[dict[str, object], dict[str, object]]:
        """Return the top-level and hook-specific fields that block at an event."""

        if event == "PreToolUse":
            return {}, {"permissionDecision": "deny", "permissionDecisionReason": reason}

        return {"decision": "block", "reason": reason}, {}

    def render(self, event: str, response: SharedResponse) -> dict[str, object]:
        """Render a response with Claude Code's top-level and hook-specific output fields."""

        output: dict[str, object] = {}
        specific: dict[str, object] = {}

        if response.decision == "ask":
            specific.update({"permissionDecision": "ask", "permissionDecisionReason": response.reason})
        elif response.decision == "block":
            output, specific = self.block_output(event, response.reason)

        if response.additional_context is not None:
            specific["additionalContext"] = response.additional_context

        if response.user_message is not None:
            output["systemMessage"] = response.user_message

        if specific:
            output["hookSpecificOutput"] = {"hookEventName": event, **specific}

        return output


class ClaudeCodeDialect(HookSpecificOutputDialect):
    """Translate the shared protocol for Claude Code."""

    name = "claude"

    def capabilities(self, event: str, tool: object) -> set[str]:
        """Add tool approval prompts, which Claude Code cannot show for a subagent handback."""

        actions = shared_capabilities(event)

        if event == "PreToolUse" and tool != "SubagentHandback":
            actions.add("ask")

        if event == "PreCompact":
            actions.add("block")

        return actions


class CodexDialect(HookSpecificOutputDialect):
    """Translate the shared protocol for Codex."""

    name = "codex"

    def capabilities(self, event: str, tool: object) -> set[str]:
        """Add compaction messages and blocking."""

        actions = shared_capabilities(event)

        if event == "PreCompact":
            actions.update({"user_message", "block"})

        return actions

    def block_output(self, event: str, reason: str) -> tuple[dict[str, object], dict[str, object]]:
        """Stop compaction through Codex's continue control."""

        if event == "PreCompact":
            return {"continue": False, "stopReason": reason}, {}

        return super().block_output(event, reason)


class CursorDialect(Dialect):
    """Translate the shared protocol for Cursor."""

    name = "cursor"
    session_field = "conversation_id"

    def capabilities(self, event: str, tool: object) -> set[str]:
        """Drop context Cursor ignores before a tool or prompt, and add compaction messages."""

        actions = shared_capabilities(event)

        if event in GATING_EVENTS:
            actions.discard("additional_context")

        if event == "PreCompact":
            actions.add("user_message")

        return actions

    def normalize_input(self, event: str, native: dict[str, object]) -> bool:
        """Rewrite Cursor's fields to their shared names; skip stops that did not complete."""

        if event in STOP_EVENTS:
            if native.get("status") in ("aborted", "error"):
                return False

            if native.get("status") != "completed":
                raise ValueError("Expected a Cursor completion status")

            count = native.get("loop_count")

            if type(count) is not int or count < 0:
                raise ValueError("Expected a nonnegative Cursor loop count")

            native["stop_hook_active"] = count > 0

        if event == "SubagentStop":
            native["agent_type"] = native.get("subagent_type")

        if event in ("PreToolUse", "PostToolUse") and native.get("tool_name") == "Shell":
            native["tool_name"] = "Bash"

        if event == "PostToolUse":
            output = native.get("tool_output")

            if not isinstance(output, str):
                raise ValueError("Expected Cursor tool output text")

            try:
                native["tool_response"] = loads(output)
            except ValueError:
                native["tool_response"] = output

        return True

    def render(self, event: str, response: SharedResponse) -> dict[str, object]:
        """Render a validated shared response in Cursor's output format."""

        output: dict[str, object] = {}

        if response.decision == "block":
            if event in STOP_EVENTS:
                output["followup_message"] = response.reason
            elif event == "UserPromptSubmit":
                output.update({"continue": False, "user_message": response.reason})
            else:
                output.update(
                    {"permission": "deny", "agent_message": response.reason, "user_message": response.reason}
                )

        if response.additional_context is not None:
            output["additional_context"] = response.additional_context

        if response.user_message is not None:
            output["user_message"] = response.user_message

        return output


DIALECTS: Final[dict[str, Dialect]] = {
    dialect.name: dialect for dialect in (ClaudeCodeDialect(), CodexDialect(), CursorDialect())
}


def shared_input(
    dialect: Dialect, event: str, native: dict[str, object], actions: set[str]
) -> dict[str, object]:
    """Build the shared event a handler reads from a normalized native event."""

    session = required_text(native.get(dialect.session_field), "Expected a session identifier")
    passthrough = ("cwd", "transcript_path", *EVENT_FIELDS[event])

    return {
        "hook_event_name": event,
        "session_id": session,
        "hook_capabilities": sorted(actions),
        "agent_sync": asdict(hook_metadata(dialect.name, event, native)),
        **{field: native[field] for field in passthrough if field in native},
    }


def run_hook(dialect: Dialect, event: str, command: str) -> None:
    """Run the configured command with the shared event and print its native response."""

    parsed: object = load(stdin)

    if not isinstance(parsed, dict):
        raise ValueError("Expected a native hook event object")

    native = cast("dict[str, object]", parsed)
    actions = dialect.capabilities(event, native.get("tool_name"))

    if not dialect.normalize_input(event, native):
        return

    payload = shared_input(dialect, event, native, actions)

    # Only the configured command goes to the shell. Event data stays on stdin.
    result = run(
        ["/bin/sh", "-c", command],
        input=dumps(payload),
        stdout=PIPE,
        text=True,
        encoding="utf-8",
        check=False,
    )

    if result.returncode:
        raise ValueError(f"Command exited with status {result.returncode}")

    if result.stdout.strip():
        output = dialect.render(event, parse_response(result.stdout, actions))

        if output:
            stdout.write(dumps(output) + "\n")


if __name__ == "__main__":
    harness, event, command = argv[1:]
    dialect = DIALECTS[harness]

    try:
        run_hook(dialect, event, command)
    except (ValueError, OSError, TypeError, AttributeError, RecursionError) as error:
        stderr.write(f"Shared {event} hook: {error}\n")

        if event not in GATING_EVENTS:
            exit(1)

        failure = SharedResponse(decision="block", reason=f"The configured {event} hook could not run.")
        stdout.write(dumps(dialect.render(event, failure)) + "\n")
