import json
import subprocess
from typing import get_args

import pytest

from agent_sync.generation.hooks import generate_hook_files
from agent_sync.generation.sources import load_generation_context
from agent_sync.models.hooks import HookEvent
from agent_sync.models.output import GeneratedFile, Harness
from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import agents_dir, output_root
from test_utils.factories import HooksConfigFactory
from tests.utils.sources import materialize_hooks


class TestHookGeneration:
    """Test that hooks and their registration reach every harness."""

    @pytest.mark.parametrize("harness", list(Harness))
    @pytest.mark.parametrize(
        ("filename", "content", "mode", "executable"),
        [
            ("check", "#!/usr/bin/env python3\nprint('ok')\n", 0o644, True),
            ("scripts/check.sh", "echo ready\n", 0o644, True),
            ("scripts/check", "echo ready\n", 0o755, True),
            ("resources/context.md", "Context.\n", 0o644, False),
        ],
        ids=["shebang", "shell-extension", "source-mode", "supporting-text"],
    )
    def test_executable_intent_is_preserved(
        self,
        workspace: Workspace,
        harness: Harness,
        filename: str,
        content: str,
        mode: int,
        executable: bool,
    ) -> None:
        """Test that shell and shebang hooks are marked executable."""

        hooks_dir = agents_dir(workspace) / "hooks"
        source = hooks_dir / filename
        source.parent.mkdir(parents=True)
        source.write_text(content)
        source.chmod(mode)
        config = HooksConfigFactory.build()
        config.hooks["SessionStart"][0].hooks[0].command = f'python3 ".agents/hooks/{filename}"'
        (hooks_dir / "hooks.json").write_text(config.model_dump_json(exclude_none=True))

        context = load_generation_context(workspace)
        outputs = generate_hook_files(context, harness)

        output = next(
            output
            for output in outputs
            if output.target_path == harness.root(workspace.root) / "hooks" / filename
        )

        assert isinstance(output, GeneratedFile)
        assert output.content == content
        assert output.executable is executable

    @pytest.mark.parametrize("output_dirname", ["", ".generated"], ids=["root", "relocated"])
    @pytest.mark.parametrize("event", get_args(HookEvent.__value__))
    def test_registration_follows_source_lifecycle(
        self, git_workspace: Workspace, output_dirname: str, event: HookEvent
    ) -> None:
        """Test that hook registration and nested resources converge and are removed with their sources."""

        workspace = git_workspace.model_copy(update={"output_dirname": output_dirname})
        config = HooksConfigFactory.build()
        config.hooks = {event: config.hooks["SessionStart"]}
        materialize_hooks(workspace, config)
        canonical = agents_dir(workspace) / "hooks/hooks.json"
        original = canonical.read_bytes()
        bytecode = canonical.parent / "session/__pycache__/helpers.cpython-312.pyc"
        bytecode.parent.mkdir()
        bytecode.write_bytes(b"\xff")
        generated = output_root(workspace)

        assert mirror_harnesses(workspace, dry_run=True) is True
        assert not (generated / ".codex").exists()
        mirror_harnesses(workspace, dry_run=False)

        expected = config.model_dump(by_alias=True, exclude_none=True)["hooks"]
        codex = json.loads((generated / ".codex/hooks.json").read_text())
        claude_code = json.loads((generated / ".claude/settings.json").read_text())
        cursor = json.loads((generated / ".cursor/hooks.json").read_text())

        assert codex["hooks"] == claude_code["hooks"] == expected
        assert type(codex["hooks"][event][0]["hooks"][0]["timeout"]) is int
        assert config.description in codex["description"]
        assert cursor == {
            "version": 1,
            "hooks": {
                {
                    "SessionStart": "sessionStart",
                    "SessionEnd": "sessionEnd",
                    "PreToolUse": "preToolUse",
                    "PostToolUse": "postToolUse",
                    "PreCompact": "preCompact",
                    "UserPromptSubmit": "beforeSubmitPrompt",
                    "SubagentStop": "subagentStop",
                    "Stop": "stop",
                }[event]: [
                    {
                        "command": config.hooks[event][0].hooks[0].command,
                        "timeout": config.hooks[event][0].hooks[0].timeout,
                    }
                ],
            },
        }

        assert not (generated / ".claude/hooks/hooks.json").exists()
        assert not (generated / ".codex/hooks/hooks.json").exists()

        for harness in Harness:
            target = harness.root(generated) / "hooks/session/start.py"
            support = harness.root(generated) / "hooks/session/resources/context.md"

            assert target.read_bytes() == (canonical.parent / "session/start.py").read_bytes()
            assert target.stat().st_mode & 0o111
            assert support.read_bytes() == (canonical.parent / "session/resources/context.md").read_bytes()
            assert not support.stat().st_mode & 0o111
            assert (target.parent / "helpers.py").read_bytes() == (
                canonical.parent / "session/helpers.py"
            ).read_bytes()

            assert not (target.parent / "__pycache__").exists()

        command = codex["hooks"][event][0]["hooks"][0]["command"]
        execution = subprocess.run(
            command,
            shell=True,
            cwd=canonical.parent / "session",
            check=True,
            text=True,
            capture_output=True,
        )

        assert (
            execution.stdout.strip()
            == (canonical.parent / "session/resources/context.md").read_text().strip()
        )

        assert canonical.read_bytes() == original
        assert mirror_harnesses(workspace, dry_run=True) is False

        canonical.unlink()
        (canonical.parent / "session/start.py").unlink()
        (canonical.parent / "session/helpers.py").unlink()
        (canonical.parent / "session/resources/context.md").unlink()

        assert mirror_harnesses(workspace, dry_run=True) is True
        mirror_harnesses(workspace, dry_run=False)
        assert not (generated / ".codex/hooks.json").exists()
        assert not (generated / ".claude/settings.json").exists()
        assert all(not (harness.root(generated) / "hooks/session").exists() for harness in Harness)
        assert mirror_harnesses(workspace, dry_run=True) is False

    def test_cursor_registration_preserves_handler_fields(self, workspace: Workspace) -> None:
        """Test that Cursor receives each portable command handler field."""

        config = HooksConfigFactory.build()
        config.hooks["SessionStart"][0].matcher = "Read|Write"
        materialize_hooks(workspace, config)

        mirror_harnesses(workspace, dry_run=False)

        cursor = json.loads((workspace.root / ".cursor/hooks.json").read_text())
        handler = cursor["hooks"]["sessionStart"][0]

        assert handler == {
            "command": config.hooks["SessionStart"][0].hooks[0].command,
            "matcher": "Read|Write",
            "timeout": 3,
        }

        config.hooks["SessionStart"][0].hooks[0].timeout = None
        materialize_hooks(workspace, config)

        mirror_harnesses(workspace, dry_run=False)

        cursor = json.loads((workspace.root / ".cursor/hooks.json").read_text())
        handler = cursor["hooks"]["sessionStart"][0]

        assert "timeout" not in handler

    def test_session_end_timeout_uses_codex_limit(self, workspace: Workspace) -> None:
        """Test that SessionEnd handlers use Codex's supported timeout range."""

        config = HooksConfigFactory.build()
        config.hooks = {"SessionEnd": config.hooks["SessionStart"]}
        handler = config.hooks["SessionEnd"][0].hooks[0]
        materialize_hooks(workspace, config)

        mirror_harnesses(workspace, dry_run=False)

        target = workspace.root / ".codex/hooks.json"
        codex = json.loads(target.read_text())

        assert codex["hooks"]["SessionEnd"][0]["hooks"][0]["timeout"] == 3

        handler.timeout = None
        materialize_hooks(workspace, config)

        mirror_harnesses(workspace, dry_run=False)

        codex = json.loads(target.read_text())

        assert "timeout" not in codex["hooks"]["SessionEnd"][0]["hooks"][0]

        handler.timeout = 4
        materialize_hooks(workspace, config)
        original = target.read_bytes()

        with pytest.raises(AgentSyncError, match="Invalid source"):
            mirror_harnesses(workspace, dry_run=False)

        assert target.read_bytes() == original
