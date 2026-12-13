import json
from pathlib import Path

import pytest

from agent_sync.hook_approval import codex
from agent_sync.models.hooks import CommandHook, HookMatcher, PromptHook
from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import agents_dir
from tests.factories import HooksConfigFactory, list_codex_hook_trust, materialize_hooks, command_handler


class TestCodexHookApproval:
    """Test that an approved hook registration is recorded through Codex's own app server."""

    def test_approval_trusts_the_root_and_every_generated_hook(
        self, workspace: Workspace, fake_codex: Path
    ) -> None:
        """Test that approval follows the registration, writing to Codex only when something lacks approval."""

        config = HooksConfigFactory.build()
        handler = command_handler(config, "SessionStart")
        config.hooks["SessionStart"][0].hooks.append(
            CommandHook(type="command", command=f"{handler.command} --resume", timeout=handler.timeout)
        )

        materialize_hooks(workspace, config)

        assert mirror_harnesses(workspace, dry_run=False) is False

        config.approved = True
        materialize_hooks(workspace, config)

        assert mirror_harnesses(workspace, dry_run=True) is False
        assert mirror_harnesses(workspace, dry_run=False) is False
        assert "approved" not in json.loads((workspace.root / ".codex/hooks.json").read_text())

        writes = fake_codex / "writes.log"

        assert list(list_codex_hook_trust(workspace.root.resolve()).values()) == ["trusted", "trusted"]
        assert writes.read_text().splitlines() == ["projects", "hooks.state"]

        assert mirror_harnesses(workspace, dry_run=False) is False
        assert writes.read_text().splitlines() == ["projects", "hooks.state"]

        handler.command = f"{handler.command} --verbose"
        materialize_hooks(workspace, config)

        assert mirror_harnesses(workspace, dry_run=False) is False
        assert list(list_codex_hook_trust(workspace.root.resolve()).values()) == ["trusted", "trusted"]
        assert writes.read_text().splitlines() == ["projects", "hooks.state", "hooks.state"]

    def test_approval_counts_only_the_hooks_codex_runs(self, workspace: Workspace, fake_codex: Path) -> None:
        """Test that a prompt handler, which Codex never loads, leaves approval to the hooks Codex runs."""

        config = HooksConfigFactory.build()
        config.approved = True
        config.hooks["Stop"] = [HookMatcher(hooks=[PromptHook(type="prompt", prompt="Judge: $ARGUMENTS")])]
        materialize_hooks(workspace, config)

        assert mirror_harnesses(workspace, dry_run=False) is False
        assert list(list_codex_hook_trust(workspace.root.resolve()).values()) == ["trusted"]

    @pytest.mark.parametrize(
        ("approved", "dry_run"), [(False, False), (True, True)], ids=["unapproved", "dry-run"]
    )
    def test_nothing_is_recorded_without_a_written_approval(
        self, workspace: Workspace, fake_codex: Path, approved: bool, dry_run: bool
    ) -> None:
        """Test that Codex is never started unless an approved registration is mirrored for real."""

        materialize_hooks(workspace, HooksConfigFactory.build(approved=approved))

        mirror_harnesses(workspace, dry_run=dry_run)

        assert not fake_codex.exists()

    def test_absent_codex_is_skipped(
        self, workspace: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test that an approved registration still mirrors where Codex is not installed."""

        monkeypatch.setenv("PATH", str(tmp_path / "empty"))
        monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))

        materialize_hooks(workspace, HooksConfigFactory.build(approved=True))

        assert mirror_harnesses(workspace, dry_run=False) is False
        assert (workspace.root / ".codex/hooks.json").exists()
        assert not (tmp_path / "codex-home").exists()

    @pytest.mark.parametrize(
        ("behavior", "output_dirname", "message"),
        [
            ("forgets-approval", "", "did not keep the approval"),
            ("unresponsive", "", "did not finish within"),
            ("complete", ".generated", "loads 0 of the 1 hook"),
        ],
        ids=["approval-not-kept", "unresponsive", "registration-not-loaded"],
    )
    def test_unrecorded_approval_fails(
        self,
        workspace: Workspace,
        fake_codex: Path,
        monkeypatch: pytest.MonkeyPatch,
        behavior: str,
        output_dirname: str,
        message: str,
    ) -> None:
        """Test that approval Codex does not end up holding fails the run instead of passing silently."""

        monkeypatch.setenv("FAKE_CODEX_BEHAVIOR", behavior)
        monkeypatch.setattr(codex, "APP_SERVER_DEADLINE_SECONDS", 1.0)

        workspace = Workspace(root=workspace.root, output_dirname=output_dirname)
        materialize_hooks(workspace, HooksConfigFactory.build(approved=True))

        with pytest.raises(AgentSyncError, match=message):
            mirror_harnesses(workspace, dry_run=False)

        assert (agents_dir(workspace) / "hooks/hooks.json").exists()
