import json
from datetime import timedelta
from pathlib import Path

import pytest

from agent_sync.models.hooks import CommandHook
from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.utils import AgentSyncError
from test_utils.factories import HooksConfigFactory
from tests.utils.programs import list_codex_hook_trust
from tests.utils.sources import materialize_hooks


class TestCodexHookApproval:
    """Test that an approved hook registration is recorded through Codex's own app server."""

    def test_written_registration_is_trusted(self, workspace: Workspace, codex_home: Path) -> None:
        """Test that approval follows the registration, writing to Codex only when something lacks approval."""

        config = HooksConfigFactory.build()
        handler = config.hooks["SessionStart"][0].hooks[0]
        config.hooks["SessionStart"][0].hooks.append(
            CommandHook(type="command", command=f"{handler.command} --resume", timeout=handler.timeout)
        )

        materialize_hooks(workspace, config)

        mirror_harnesses(workspace, dry_run=False)

        config.approved = True
        materialize_hooks(workspace, config)

        assert mirror_harnesses(workspace, dry_run=True) is False
        mirror_harnesses(workspace, dry_run=False)
        assert "approved" not in json.loads((workspace.root / ".codex/hooks.json").read_text())

        writes = codex_home / "writes.log"

        assert list(list_codex_hook_trust(workspace.root.resolve()).values()) == ["trusted", "trusted"]
        assert writes.read_text().splitlines() == ["projects", "hooks.state"]

        mirror_harnesses(workspace, dry_run=False)
        assert writes.read_text().splitlines() == ["projects", "hooks.state"]

        handler.command = f"{handler.command} --verbose"
        materialize_hooks(workspace, config)

        mirror_harnesses(workspace, dry_run=False)
        assert list(list_codex_hook_trust(workspace.root.resolve()).values()) == ["trusted", "trusted"]
        assert writes.read_text().splitlines() == ["projects", "hooks.state", "hooks.state"]

    @pytest.mark.parametrize(
        ("approved", "dry_run"), [(False, False), (True, True)], ids=["unapproved", "dry-run"]
    )
    def test_unapproved_or_dry_run_records_nothing(
        self, workspace: Workspace, codex_home: Path, approved: bool, dry_run: bool
    ) -> None:
        """Test that Codex is never started unless an approved registration is mirrored for real."""

        materialize_hooks(workspace, HooksConfigFactory.build(approved=approved))

        mirror_harnesses(workspace, dry_run=dry_run)

        assert not codex_home.exists()

    def test_missing_executable_is_skipped(
        self, workspace: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test that an approved registration still mirrors where Codex is not installed."""

        monkeypatch.setenv("PATH", str(tmp_path / "empty"))
        monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))

        materialize_hooks(workspace, HooksConfigFactory.build(approved=True))

        mirror_harnesses(workspace, dry_run=False)
        assert (workspace.root / ".codex/hooks.json").exists()
        assert not (tmp_path / "codex-home").exists()

    @pytest.mark.parametrize(
        ("behavior", "output_dirname", "message"),
        [
            ("forgets-approval", "", "did not keep the approval"),
            ("unresponsive", "", "did not finish within"),
            ("rejects", "", "rejected initialize"),
            ("exits", "", "exited during initialize"),
            ("complete", ".generated", "loads 0 of the 1 hook"),
        ],
        ids=["approval-not-kept", "unresponsive", "rejected", "exited", "registration-not-loaded"],
    )
    def test_unrecorded_trust_fails(
        self,
        workspace: Workspace,
        codex_home: Path,
        monkeypatch: pytest.MonkeyPatch,
        behavior: str,
        output_dirname: str,
        message: str,
    ) -> None:
        """Test that approval Codex does not end up holding fails the run instead of passing silently."""

        monkeypatch.setenv("FAKE_CODEX_BEHAVIOR", behavior)

        if behavior == "unresponsive":
            monkeypatch.setattr("agent_sync.hook_approval.codex.APP_SERVER_DEADLINE", timedelta(seconds=1))

        workspace = workspace.model_copy(update={"output_dirname": output_dirname})
        materialize_hooks(workspace, HooksConfigFactory.build(approved=True))

        with pytest.raises(AgentSyncError, match=message):
            mirror_harnesses(workspace, dry_run=False)
