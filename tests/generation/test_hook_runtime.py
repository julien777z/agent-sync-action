import json
import subprocess
from pathlib import Path
from shlex import join
from typing import Final

import pytest

from agent_sync.generation.hook_runtime import DIALECTS
from agent_sync.generation.hooks import shared_hook_command
from agent_sync.models.hooks import HookEvent
from agent_sync.models.output import Harness, HarnessAdapter
from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.workspace import agents_dir
from test_utils.factories import HooksConfigFactory
from tests.utils.sources import materialize_hooks

NOT_RUN: Final[str] = "The configured PreToolUse hook could not run."

DENIED_TOOL: Final[HarnessAdapter[dict[str, object]]] = HarnessAdapter(
    claude={
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": NOT_RUN,
        }
    },
    cursor={"permission": "deny", "agent_message": NOT_RUN, "user_message": NOT_RUN},
    codex={
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": NOT_RUN,
        }
    },
)

CAPABILITIES: Final[dict[HookEvent, HarnessAdapter[list[str]]]] = {
    "SessionStart": HarnessAdapter(
        claude=["additional_context"], cursor=["additional_context"], codex=["additional_context"]
    ),
    "SessionEnd": HarnessAdapter(claude=[], cursor=[], codex=[]),
    "UserPromptSubmit": HarnessAdapter(
        claude=["additional_context", "block"], cursor=["block"], codex=["additional_context", "block"]
    ),
    "PreToolUse": HarnessAdapter(
        claude=["additional_context", "ask", "block"],
        cursor=["block"],
        codex=["additional_context", "block"],
    ),
    "PostToolUse": HarnessAdapter(
        claude=["additional_context"], cursor=["additional_context"], codex=["additional_context"]
    ),
    "PreCompact": HarnessAdapter(claude=["block"], cursor=["user_message"], codex=["block", "user_message"]),
    "SubagentStop": HarnessAdapter(claude=["block"], cursor=["block"], codex=["block"]),
    "Stop": HarnessAdapter(claude=["block"], cursor=["block"], codex=["block"]),
}

PROMPT_FAILURE: Final[str] = "The configured UserPromptSubmit hook could not run."
DENIED_PROMPT: Final[HarnessAdapter[dict[str, object]]] = HarnessAdapter(
    claude={"decision": "block", "reason": PROMPT_FAILURE},
    cursor={"continue": False, "user_message": PROMPT_FAILURE},
    codex={"decision": "block", "reason": PROMPT_FAILURE},
)


class TestHookRuntime:
    """Test that the shared protocol is translated for each harness."""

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
                {
                    "permission": "deny",
                    "user_message": "Pending approval.",
                    "agent_message": "Pending approval.",
                },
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
            (
                "Stop",
                "stop",
                {"stop_hook_active": False},
                {"status": "completed", "loop_count": 0},
                {},
                {},
                {},
            ),
        ],
        ids=[
            "session-start",
            "session-end",
            "prompt",
            "pre-tool",
            "post-tool",
            "pre-compact",
            "subagent-stop",
            "repeated-stop",
            "first-stop",
        ],
    )
    def test_generated_commands_translate_shared_protocol(
        self,
        git_workspace: Workspace,
        event: HookEvent,
        cursor_event: str,
        common: dict[str, object],
        cursor: dict[str, object],
        response: dict[str, object],
        native_output: dict[str, object],
        cursor_output: dict[str, object],
    ) -> None:
        """Test that one canonical handler runs unchanged under each harness registration."""

        config = HooksConfigFactory.build()
        config.hooks = {event: config.hooks["SessionStart"]}
        config.hooks[event][0].hooks[0].protocol = "shared"
        config.hooks[event][0].hooks[0].command += " {{harness}}"
        materialize_hooks(git_workspace, config)
        (agents_dir(git_workspace) / "hooks/session/start.py").write_text(
            "import json, sys\n"
            "from pathlib import Path\n"
            "event = json.load(sys.stdin)\n"
            "assert event['agent_sync']['harness'] == sys.argv[1]\n"
            "Path('observed.json').write_text(json.dumps(event))\n"
            f"print({json.dumps(json.dumps(response))})\n"
        )

        mirror_harnesses(git_workspace, dry_run=False)

        for harness, registration_file in (
            (Harness.CLAUDE_CODE, "settings.json"),
            (Harness.CODEX, "hooks.json"),
            (Harness.CURSOR, "hooks.json"),
        ):
            registration = json.loads((harness.root(git_workspace.root) / registration_file).read_text())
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
                cwd=git_workspace.root,
                input=json.dumps(payload),
                check=True,
                capture_output=True,
                text=True,
            )

            assert json.loads(result.stdout or "{}") == expected
            observed = json.loads((git_workspace.root / "observed.json").read_text())
            assert observed.pop("hook_event_name") == event
            assert observed.pop("session_id") == "test-session"
            assert observed.pop("hook_capabilities") == CAPABILITIES[event].for_harness(harness)
            assert observed.pop("agent_sync") == {
                "harness": harness.value,
                "project_dir": str(git_workspace.root.resolve()),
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
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "ask",
                        "permissionDecisionReason": "Approve the change.",
                    }
                },
            ),
            (
                Harness.CLAUDE_CODE,
                "SubagentHandback",
                '{"decision":"ask","reason":"Approve the handback."}',
                DENIED_TOOL.claude,
            ),
            (
                Harness.CODEX,
                "Bash",
                '{"decision":"ask","reason":"Approve the change."}',
                DENIED_TOOL.codex,
            ),
            (
                Harness.CURSOR,
                "Shell",
                '{"decision":"ask","reason":"Approve the change."}',
                DENIED_TOOL.cursor,
            ),
            (Harness.CURSOR, "MCP:write", '{"updated_input":{"value":"new"}}', DENIED_TOOL.cursor),
        ],
        ids=["claude-ask", "claude-handback", "codex-ask", "cursor-ask", "cursor-rewrite"],
    )
    def test_unsupported_approval_blocks_tool(
        self, harness: Harness, tool: str, response: str, expected: dict[str, object]
    ) -> None:
        """Test that an unsupported approval or rewrite denies the pending tool."""

        result = subprocess.run(
            shared_hook_command(harness, "PreToolUse", join(["printf", "%s", response])),
            shell=True,
            input=json.dumps({"session_id": "test", "conversation_id": "test", "tool_name": tool}),
            check=True,
            capture_output=True,
            text=True,
        )

        assert json.loads(result.stdout) == expected

    @pytest.mark.parametrize("harness", list(Harness))
    @pytest.mark.parametrize(
        ("event", "expected"),
        [("PreToolUse", DENIED_TOOL), ("UserPromptSubmit", DENIED_PROMPT)],
        ids=["tool", "prompt"],
    )
    def test_failed_handler_blocks_action(
        self, harness: Harness, event: str, expected: HarnessAdapter[dict[str, object]]
    ) -> None:
        """Test that a handler that exits with an error denies the pending tool or prompt."""

        result = subprocess.run(
            shared_hook_command(harness, event, "exit 3"),
            shell=True,
            input='{"session_id":"test","conversation_id":"test","tool_name":"Bash"}',
            check=True,
            capture_output=True,
            text=True,
        )

        assert json.loads(result.stdout) == expected.for_harness(harness)

    @pytest.mark.parametrize("harness", list(Harness))
    def test_failed_session_handler_is_reported(self, harness: Harness) -> None:
        """Test that a failing handler with nothing to block exits with an error."""

        result = subprocess.run(
            shared_hook_command(harness, "SessionStart", "exit 3"),
            shell=True,
            input='{"session_id":"test","conversation_id":"test"}',
            check=False,
            capture_output=True,
            text=True,
        )

        assert (result.returncode, result.stdout) == (1, "")

    @pytest.mark.parametrize("status", ["aborted", "error"])
    def test_incomplete_cursor_stop_is_skipped(self, status: str) -> None:
        """Test that a Cursor stop that did not complete never runs its handler."""

        result = subprocess.run(
            shared_hook_command(Harness.CURSOR, "Stop", "exit 3"),
            shell=True,
            input=json.dumps({"conversation_id": "test", "status": status}),
            check=False,
            capture_output=True,
            text=True,
        )

        assert (result.returncode, result.stdout) == (0, "")

    @pytest.mark.parametrize(
        ("harness", "response", "expected"),
        [
            (
                Harness.CLAUDE_CODE,
                '{"decision":"block","reason":"Save context."}',
                {"decision": "block", "reason": "Save context."},
            ),
            (
                Harness.CODEX,
                '{"decision":"block","reason":"Save context."}',
                {"continue": False, "stopReason": "Save context."},
            ),
            (Harness.CODEX, '{"user_message":"Context saved."}', {"systemMessage": "Context saved."}),
            (Harness.CURSOR, '{"user_message":"Context saved."}', {"user_message": "Context saved."}),
        ],
        ids=["claude-block", "codex-block", "codex-message", "cursor-message"],
    )
    def test_pre_compact_response_is_native(
        self, harness: Harness, response: str, expected: dict[str, object]
    ) -> None:
        """Test that a shared compaction block or message uses the native control of each harness."""

        result = subprocess.run(
            shared_hook_command(harness, "PreCompact", join(["printf", "%s", response])),
            shell=True,
            input='{"session_id":"test","conversation_id":"test","trigger":"auto"}',
            check=True,
            capture_output=True,
            text=True,
        )

        assert json.loads(result.stdout) == expected

    @pytest.mark.parametrize(
        ("harness", "payload", "reports_cwd", "expected_paths"),
        [
            (
                Harness.CLAUDE_CODE,
                {"tool_name": "Edit", "tool_input": {"file_path": "../name.txt"}},
                False,
                ["name.txt"],
            ),
            (
                Harness.CLAUDE_CODE,
                {"tool_name": "Edit", "tool_input": {"file_path": "../name.txt"}},
                True,
                ["name.txt"],
            ),
            (
                Harness.CODEX,
                {
                    "tool_name": "apply_patch",
                    "tool_input": {"command": "*** Update File: before.txt\n*** Move to: ../after.txt"},
                },
                False,
                ["after.txt"],
            ),
            (
                Harness.CURSOR,
                {"tool_name": "Write", "tool_input": {"file_path": "../notes.txt"}, "tool_output": "Saved."},
                False,
                ["notes.txt"],
            ),
            (Harness.CLAUDE_CODE, {"tool_name": "Edit", "tool_input": "not an object"}, False, []),
        ],
        ids=["claude-edit", "native-cwd", "codex-patch", "cursor-write", "input-not-an-object"],
    )
    def test_post_tool_reports_edited_files(
        self,
        tmp_path: Path,
        harness: Harness,
        payload: dict[str, object],
        reports_cwd: bool,
        expected_paths: list[str],
    ) -> None:
        """Test that edited paths are absolute and the project root survives a nested working directory."""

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
            cwd=tmp_path if reports_cwd else cwd,
            input=json.dumps(
                {
                    "session_id": "test",
                    "conversation_id": "test",
                    **payload,
                    **({"cwd": str(cwd)} if reports_cwd else {}),
                }
            ),
            check=True,
            capture_output=True,
            text=True,
        )

    def test_every_harness_has_one_dialect(self) -> None:
        """Test that each harness has exactly one translation of the shared protocol."""

        assert set(DIALECTS) == {harness.value for harness in Harness}
