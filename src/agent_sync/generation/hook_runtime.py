"""Runtime embedded in generated hook commands. Keep it usable with Python 3.9."""

from __future__ import annotations

from json import dumps, load, loads
from os.path import normpath
from pathlib import Path
from subprocess import PIPE, run
from sys import argv, exit, stderr, stdin, stdout
from typing import TypedDict, cast

CONTEXT_EVENTS = {"SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse"}
STOP_EVENTS = {"Stop", "SubagentStop"}
GATING_EVENTS = {"PreToolUse", "UserPromptSubmit"}
EVENT_FIELDS = {
    "SessionStart": ("source",),
    "SessionEnd": ("reason",),
    "UserPromptSubmit": ("prompt",),
    "PreToolUse": ("tool_name", "tool_use_id", "tool_input"),
    "PostToolUse": ("tool_name", "tool_use_id", "tool_input", "tool_response"),
    "PreCompact": ("trigger",),
    "SubagentStop": ("agent_id", "agent_type", "agent_transcript_path", "stop_hook_active"),
    "Stop": ("stop_hook_active",),
}


def capabilities(harness: str, event: str, tool: object) -> set[str]:
    """List the actions the generated command can apply at this event."""

    actions: set[str] = set()
    if event in CONTEXT_EVENTS and not (harness == "cursor" and event in {"PreToolUse", "UserPromptSubmit"}):
        actions.add("additional_context")
    if event in STOP_EVENTS or event in GATING_EVENTS:
        actions.add("block")
    if event == "PreToolUse" and harness == "claude" and tool != "SubagentHandback":
        actions.add("ask")
    if event == "PreCompact":
        if harness != "claude":
            actions.add("user_message")
        if harness != "cursor":
            actions.add("block")
    return actions


class HookMetadata(TypedDict):
    """Describe portable repository and file context."""

    harness: str
    project_dir: str
    edited_files: list[str]


class EditInput(TypedDict, total=False):
    """Describe native edit fields the runtime can interpret."""

    file_path: object
    notebook_path: object
    command: object


class HookResponse(TypedDict, total=False):
    """Describe the supported shared response fields."""

    decision: object
    reason: object
    additional_context: object
    user_message: object


def edited_files(tool: object, raw_input: object, cwd: Path) -> list[str]:
    """Return paths reported by recognized successful edit tools."""

    fields = EditInput(**cast(EditInput, raw_input))
    candidates: list[object]
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        candidates = [fields.get("file_path"), fields.get("notebook_path")]
    elif tool == "apply_patch" and isinstance(patch := fields.get("command"), str):
        candidates = []
        for line in patch.splitlines():
            header, _, path = line.partition(": ")
            if header in ("*** Add File", "*** Update File"):
                candidates.append(path)
            elif header == "*** Move to" and candidates:
                candidates[-1] = path
    else:
        return []

    return list(dict.fromkeys(normpath(cwd / path) for path in candidates if isinstance(path, str) and path))


def hook_metadata(harness: str, event: str, raw: dict[str, object]) -> HookMetadata:
    """Extract context available across harnesses from a native event."""

    native_cwd = raw.get("cwd")
    cwd = Path(native_cwd).absolute() if isinstance(native_cwd, str) and native_cwd else Path.cwd()
    project = next((path for path in (cwd, *cwd.parents) if (path / ".git").exists()), cwd)
    tool_input = raw.get("tool_input")
    files = (
        edited_files(raw.get("tool_name"), tool_input, cwd)
        if event == "PostToolUse" and tool_input is not None
        else []
    )

    return HookMetadata(harness=harness, project_dir=str(project), edited_files=files)


def required_text(value: object, message: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(message)
    return value


def canonical_input(
    harness: str, event: str, raw: dict[str, object], actions: set[str]
) -> dict[str, object] | None:
    """Translate native input to the fields of the shared event."""

    cursor = harness == "cursor"
    if cursor and event in STOP_EVENTS:
        if raw.get("status") in ("aborted", "error"):
            return None
        if raw.get("status") != "completed":
            raise ValueError("Expected a Cursor completion status")
        count = raw.get("loop_count")
        if type(count) is not int or count < 0:
            raise ValueError("Expected a nonnegative Cursor loop count")
        raw["stop_hook_active"] = count > 0

    if cursor and event == "SubagentStop":
        raw["agent_type"] = raw.get("subagent_type")
    if cursor and event in {"PreToolUse", "PostToolUse"} and raw.get("tool_name") == "Shell":
        raw["tool_name"] = "Bash"
    if cursor and event == "PostToolUse":
        output = raw.get("tool_output")
        if not isinstance(output, str):
            raise ValueError("Expected Cursor tool output text")
        try:
            raw["tool_response"] = loads(output)
        except ValueError:
            raw["tool_response"] = output

    session_key = "conversation_id" if cursor else "session_id"
    session = required_text(raw.get(session_key), "Expected a session identifier")
    return {
        "hook_event_name": event,
        "session_id": session,
        "hook_capabilities": sorted(actions),
        "agent_sync": hook_metadata(harness, event, raw),
        **{field: raw[field] for field in ("cwd", "transcript_path", *EVENT_FIELDS[event]) if field in raw},
    }


def native_output(harness: str, event: str, response: HookResponse, actions: set[str]) -> dict[str, object]:
    """Translate only the actions this event and harness can enforce."""

    cursor = harness == "cursor"
    output: dict[str, object] = {}
    specific: dict[str, object] = {}
    keys = response.keys()
    if keys - {"decision", "reason", "additional_context", "user_message"}:
        raise ValueError("Unknown shared hook response field")
    if keys & {"decision", "reason"}:
        decision = response.get("decision")
        if not isinstance(decision, str) or decision not in {"ask", "block"} or decision not in actions:
            raise ValueError("Unsupported hook decision")
        reason = required_text(response.get("reason"), "Expected a nonblank decision reason")
        if decision == "ask":
            specific.update({"permissionDecision": "ask", "permissionDecisionReason": reason})
        elif cursor and event in STOP_EVENTS:
            output["followup_message"] = reason
        elif cursor and event == "UserPromptSubmit":
            output.update({"continue": False, "user_message": reason})
        elif cursor:
            output.update({"permission": "deny", "agent_message": reason, "user_message": reason})
        elif event == "PreCompact" and harness == "codex":
            output.update({"continue": False, "stopReason": reason})
        elif event == "PreToolUse":
            specific.update({"permissionDecision": "deny", "permissionDecisionReason": reason})
        else:
            output.update({"decision": "block", "reason": reason})

    for field in ("additional_context", "user_message"):
        if field not in response:
            continue
        if field not in actions:
            raise ValueError(f"Unsupported {field} response")
        message = required_text(response.get(field), f"Expected nonblank {field} text")
        if cursor:
            output[field] = message
        elif field == "additional_context":
            specific["additionalContext"] = message
        else:
            output["systemMessage"] = message

    if specific:
        output["hookSpecificOutput"] = {"hookEventName": event, **specific}
    return output


def run_hook(harness: str, event: str, command: str) -> int:
    raw = dict[str, object](**load(stdin))
    actions = capabilities(harness, event, raw.get("tool_name"))
    payload = canonical_input(harness, event, raw, actions)
    if payload is None:
        return 0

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
        response = HookResponse(**loads(result.stdout))
        if output := native_output(harness, event, response, actions):
            stdout.write(dumps(output) + "\n")
    return 0


if __name__ == "__main__":
    harness, event, command = argv[1:]
    try:
        exit(run_hook(harness, event, command))
    except (ValueError, OSError, TypeError, AttributeError, RecursionError) as error:
        stderr.write(f"Shared {event} hook: {error}\n")
        if event in GATING_EVENTS:
            response: HookResponse = {
                "decision": "block",
                "reason": f"The configured {event} hook could not run.",
            }
            stdout.write(dumps(native_output(harness, event, response, {"block"})) + "\n")
            exit(0)
        exit(1)
