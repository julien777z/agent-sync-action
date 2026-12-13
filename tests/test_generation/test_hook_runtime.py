import json
import subprocess
from pathlib import Path
from shlex import join

import pytest

from agent_sync.generation.hooks import shared_hook_command
from agent_sync.generation.hook_runtime import DIALECTS
from agent_sync.models.hooks import HookEvent
from agent_sync.models.output import Harness
from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.workspace import agents_dir
from tests.factories import HooksConfigFactory, materialize_hooks, command_handler


@pytest.mark.parametrize(
    ("event", "cursor_event", "common", "cursor", "response", "native_output", "cursor_output"),
    [
        (
            "SessionStart",
            "sessionStart",
            {},
            {},
            {"additional_context": "Workspace context."},
            {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": "Workspace context.",
                }
            },
            {"additional_context": "Workspace context."},
        ),
        ("SessionEnd", "sessionEnd", {"reason": "other"}, {}, {}, {}, {}),
        (
            "UserPromptSubmit",
            "beforeSubmitPrompt",
            {"prompt": "Run checks."},
            {},
            {"decision": "block", "reason": "Pending approval."},
            {"decision": "block", "reason": "Pending approval."},
            {"continue": False, "user_message": "Pending approval."},
        ),
        (
            "PreToolUse",
            "preToolUse",
            {"tool_name": "Bash", "tool_input": {"command": "make"}},
            {"tool_name": "Shell"},
            {"decision": "block", "reason": "Pending approval."},
            {"decision": "block", "reason": "Pending approval."},
            {"permission": "deny", "user_message": "Pending approval.", "agent_message": "Pending approval."},
        ),
        (
            "PostToolUse",
            "postToolUse",
            {"tool_name": "Bash", "tool_response": {"exitCode": 0}},
            {"tool_name": "Shell", "tool_output": '{"exitCode":0}'},
            {"additional_context": "The check passed."},
            {
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUse",
                    "additionalContext": "The check passed.",
                }
            },
            {"additional_context": "The check passed."},
        ),
        (
            "PreCompact",
            "preCompact",
            {"trigger": "auto"},
            {},
            {},
            {},
            {},
        ),
        (
            "SubagentStop",
            "subagentStop",
            {"agent_type": "explore", "stop_hook_active": True},
            {"subagent_type": "explore", "status": "completed", "loop_count": 1},
            {"decision": "block", "reason": "Complete the check."},
            {"decision": "block", "reason": "Complete the check."},
            {"followup_message": "Complete the check."},
        ),
        (
            "Stop",
            "stop",
            {"stop_hook_active": True},
            {"status": "completed", "loop_count": 1},
            {"decision": "block", "reason": "Complete the check."},
            {"decision": "block", "reason": "Complete the check."},
            {"followup_message": "Complete the check."},
        ),
    ],
)
def test_generated_commands_run_the_shared_hook_contract(
    workspace: Workspace,
    event: HookEvent,
    cursor_event: str,
    common: dict[str, object],
    cursor: dict[str, object],
    response: dict[str, object],
    native_output: dict[str, object],
    cursor_output: dict[str, object],
) -> None:
    """One canonical handler runs unchanged under each generated configuration."""

    subprocess.run(["git", "init", "--quiet", str(workspace.root)], check=True)
    config = HooksConfigFactory.build()
    config.hooks = {event: config.hooks["SessionStart"]}
    command_handler(config, event).protocol = "shared"
    command_handler(config, event).command += " {{harness}}"
    materialize_hooks(workspace, config)
    (agents_dir(workspace) / "hooks/session/start.py").write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "event = json.load(sys.stdin)\n"
        "assert event['agent_sync']['harness'] == sys.argv[1]\n"
        "Path('observed.json').write_text(json.dumps(event))\n"
        f"print({json.dumps(json.dumps(response))})\n"
    )

    mirror_harnesses(workspace, dry_run=False)

    for harness, registration_file in (
        (Harness.CLAUDE_CODE, "settings.json"),
        (Harness.CODEX, "hooks.json"),
        (Harness.CURSOR, "hooks.json"),
    ):
        registration = json.loads((harness.root(workspace.root) / registration_file).read_text())
        if harness is Harness.CURSOR:
            command = registration["hooks"][cursor_event][0]["command"]
            payload = common | cursor | {"conversation_id": "test-session", "session_id": "decoy"}
            expected = cursor_output
        else:
            command = registration["hooks"][event][0]["hooks"][0]["command"]
            payload = common | {"session_id": "test-session"}
            expected = native_output
            if event == "PreToolUse":
                expected = {
                    "hookSpecificOutput": {
                        "hookEventName": event,
                        "permissionDecision": "deny",
                        "permissionDecisionReason": "Pending approval.",
                    }
                }

        result = subprocess.run(
            command,
            shell=True,
            cwd=workspace.root,
            input=json.dumps(payload),
            check=True,
            capture_output=True,
            text=True,
        )

        assert json.loads(result.stdout or "{}") == expected
        observed = json.loads((workspace.root / "observed.json").read_text())
        assert observed.pop("hook_event_name") == event
        assert observed.pop("session_id") == "test-session"
        actions = observed.pop("hook_capabilities")
        for action in response:
            if action not in {"decision", "reason"}:
                assert action in actions

        if "decision" in response:
            assert response["decision"] in actions

        assert observed.pop("agent_sync") == {
            "harness": harness.value,
            "project_dir": str(workspace.root.resolve()),
            "edited_files": [],
        }

        assert observed == common


@pytest.mark.parametrize(
    ("harness", "tool", "response", "expected"),
    [
        (
            Harness.CLAUDE_CODE,
            "DesignSync",
            '{"decision":"ask","reason":"Approve the change."}',
            {"permissionDecision": "ask", "permissionDecisionReason": "Approve the change."},
        ),
        (
            Harness.CLAUDE_CODE,
            "SubagentHandback",
            '{"decision":"ask","reason":"Approve the handback."}',
            {
                "permissionDecision": "deny",
                "permissionDecisionReason": "The configured PreToolUse hook could not run.",
            },
        ),
        (
            Harness.CODEX,
            "Bash",
            '{"decision":"ask","reason":"Approve the change."}',
            {
                "permissionDecision": "deny",
                "permissionDecisionReason": "The configured PreToolUse hook could not run.",
            },
        ),
        (
            Harness.CURSOR,
            "MCP:write",
            '{"updated_input":{"value":"new"}}',
            {
                "permission": "deny",
                "agent_message": "The configured PreToolUse hook could not run.",
                "user_message": "The configured PreToolUse hook could not run.",
            },
        ),
    ],
)
def test_unsupported_approval_actions_block_the_pending_tool(
    harness: Harness, tool: str, response: str, expected: dict[str, str]
) -> None:
    """An unsupported approval or rewrite never gives the original tool permission to run."""

    command = shared_hook_command(harness, "PreToolUse", join(["printf", "%s", response]))
    result = subprocess.run(
        command,
        shell=True,
        input=json.dumps({"session_id": "test", "conversation_id": "test", "tool_name": tool}),
        check=True,
        capture_output=True,
        text=True,
    )

    native = json.loads(result.stdout)
    if harness is Harness.CURSOR:
        assert native == expected
    else:
        assert native == {"hookSpecificOutput": {"hookEventName": "PreToolUse", **expected}}


@pytest.mark.parametrize(
    ("harness", "expected"),
    [
        (Harness.CLAUDE_CODE, {"decision": "block", "reason": "Save context."}),
        (Harness.CODEX, {"continue": False, "stopReason": "Save context."}),
    ],
)
def test_pre_compact_block_uses_the_native_decision(harness: Harness, expected: dict[str, object]) -> None:
    """A shared compaction block uses each native compaction control."""

    command = shared_hook_command(
        harness, "PreCompact", """printf '%s' '{"decision":"block","reason":"Save context."}'"""
    )

    result = subprocess.run(
        command,
        shell=True,
        input='{"session_id":"test","trigger":"auto"}',
        check=True,
        capture_output=True,
        text=True,
    )

    assert json.loads(result.stdout) == expected


@pytest.mark.parametrize(
    ("harness", "payload", "expected_paths"),
    [
        (
            Harness.CLAUDE_CODE,
            {"tool_name": "Edit", "tool_input": {"file_path": "../name.txt"}},
            ["name.txt"],
        ),
        (
            Harness.CODEX,
            {
                "tool_name": "apply_patch",
                "tool_input": {"command": "*** Update File: before.txt\n*** Move to: ../after.txt"},
            },
            ["after.txt"],
        ),
        (
            Harness.CURSOR,
            {"tool_name": "Write", "tool_input": {"file_path": "../notes.txt"}, "tool_output": "Saved."},
            ["notes.txt"],
        ),
        (Harness.CLAUDE_CODE, {"tool_name": "Edit", "tool_input": "not an object"}, []),
    ],
    ids=["claude-edit", "codex-patch", "cursor-write", "input-not-an-object"],
)
def test_post_tool_hook_reports_edited_files(
    tmp_path: Path, harness: Harness, payload: dict[str, object], expected_paths: list[str]
) -> None:
    """Report absolute edited paths and preserve the project root for nested working directories."""

    (tmp_path / ".git").mkdir()
    cwd = tmp_path / "subdirectory"
    cwd.mkdir()
    script = cwd / "check.py"
    expected = {
        "harness": harness.value,
        "project_dir": str(tmp_path),
        "edited_files": [str(tmp_path / path) for path in expected_paths],
    }

    script.write_text(f"import json, sys\nassert json.load(sys.stdin)['agent_sync'] == {expected!r}\n")
    command = shared_hook_command(harness, "PostToolUse", join(["python3", str(script)]))

    subprocess.run(
        command,
        shell=True,
        cwd=cwd,
        input=json.dumps({"session_id": "test", "conversation_id": "test", **payload}),
        check=True,
        capture_output=True,
        text=True,
    )


def test_every_harness_has_one_runtime_dialect() -> None:
    """Each generated harness has exactly one translation of the shared hook protocol."""

    assert set(DIALECTS) == {harness.value for harness in Harness}
