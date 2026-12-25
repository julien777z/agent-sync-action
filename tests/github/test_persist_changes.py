import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent_sync.models.registry import ResourcesRegistry
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.utils import AgentSyncError
from persist_changes import (
    COMMIT_AUTHOR_NAME,
    PUSH_ATTEMPTS,
    SYNC_COMMIT_MESSAGE,
    configure_push_access,
    persist_changes,
)
from test_utils.factories import ExternalDirectoryFactory
from test_utils.models.checkout import RacingSyncCheckout
from test_utils.models.upstream import GitHubUpstream
from tests.utils.programs import SCRIPTS_DIR
from tests.utils.repositories import commit_files, remote_log


class TestPersistChanges:
    """Test that generated changes are committed, pushed and proposed."""

    def test_push_access_clears_included_token(
        self, racing_sync_checkout: RacingSyncCheckout, tmp_path: Path
    ) -> None:
        """Test that a token header set by an included configuration file no longer reaches GitHub."""

        root = racing_sync_checkout.workspace.root
        header = "http.https://github.com/.extraheader"
        included = tmp_path / "credentials.config"

        for arguments in (
            ["--file", str(included), header, "AUTHORIZATION: basic example"],
            ["--local", f"includeIf.gitdir:{root.resolve()}/.git.path", str(included)],
        ):
            subprocess.run(["git", "config", *arguments], cwd=root, check=True)

        configure_push_access(root)

        headers = subprocess.check_output(["git", "config", "--get-all", header], cwd=root, text=True)
        assert headers == "AUTHORIZATION: basic example\n\n"

    def test_push_access_failure_hides_token(self, racing_sync_checkout: RacingSyncCheckout) -> None:
        """Test that a checkout without an origin fails without printing the token its URL holds."""

        root = racing_sync_checkout.workspace.root
        subprocess.run(["git", "remote", "remove", "origin"], cwd=root, check=True)

        with pytest.raises(AgentSyncError, match="`git remote` failed") as failure:
            configure_push_access(root)

        assert os.environ["GH_TOKEN"] not in str(failure.value)

    def test_clean_run_leaves_branch_alone(self, racing_sync_checkout: RacingSyncCheckout) -> None:
        """Test that a second run with nothing to commit succeeds and leaves the branch alone."""

        workspace = racing_sync_checkout.workspace
        persist_changes(workspace, "commit", "main")
        persisted = remote_log(racing_sync_checkout, "%H")

        subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "persist_changes.py"),
                "--agents-dir",
                workspace.agents_dirname,
                "--output-dir",
                workspace.output_dirname,
                "--mode",
                "commit",
                "--ref",
                "main",
            ],
            cwd=workspace.root,
            check=True,
        )

        assert remote_log(racing_sync_checkout, "%H") == persisted

    def test_overtaken_push_is_retried(
        self,
        racing_sync_checkout: RacingSyncCheckout,
    ) -> None:
        """Test that a sync push overtaken by a new commit on the branch is retried on top of it."""

        racing_sync_checkout.races.write_text("1")

        persist_changes(racing_sync_checkout.workspace, "commit", "main")

        assert remote_log(racing_sync_checkout, "%s")[:3] == [
            SYNC_COMMIT_MESSAGE,
            "compete",
            "initial",
        ]

    def test_push_overtaken_every_attempt_fails(
        self,
        racing_sync_checkout: RacingSyncCheckout,
    ) -> None:
        """Test that a sync push overtaken on every attempt fails after the last one."""

        racing_sync_checkout.races.write_text("99")

        with pytest.raises(AgentSyncError, match="to main after 3 attempts"):
            persist_changes(racing_sync_checkout.workspace, "commit", "main")

        assert racing_sync_checkout.races.read_text() == str(99 - PUSH_ATTEMPTS)

    def test_rebase_conflict_names_the_file(
        self,
        racing_sync_checkout: RacingSyncCheckout,
    ) -> None:
        """Test that a sync commit conflicting with a newer push fails with the conflicting path."""

        mirror = "generated/.claude/rules/sample.md"
        commit_files(racing_sync_checkout.racer, {mirror: "Competing.\n"}, "compete")
        subprocess.run(
            ["git", "push", "--quiet", "origin", "HEAD:main"], cwd=racing_sync_checkout.racer, check=True
        )

        with pytest.raises(AgentSyncError, match=f"CONFLICT.*{mirror}"):
            persist_changes(racing_sync_checkout.workspace, "commit", "main")

    def test_rebased_registry_is_vendored(
        self, racing_sync_checkout: RacingSyncCheckout, github_upstream: GitHubUpstream
    ) -> None:
        """Test that a registry pushed meanwhile is vendored into the one sync commit."""

        resource = ExternalDirectoryFactory.build(repo=github_upstream.repository, source_path=".")
        registry = ResourcesRegistry(resources=[resource]).model_dump_json()
        racer = racing_sync_checkout.racer
        commit_files(racer, {".agents/external_resources.json": registry}, "register")
        subprocess.run(["git", "push", "--quiet", "origin", "HEAD:main"], cwd=racer, check=True)

        persist_changes(racing_sync_checkout.workspace, "commit", "main")

        assert remote_log(racing_sync_checkout, "%s") == [SYNC_COMMIT_MESSAGE, "register", "initial"]

        vendored = subprocess.check_output(
            ["git", "show", f"main:.agents/resources/{resource.name}/SKILL.md"],
            cwd=racing_sync_checkout.remote,
            text=True,
        )

        assert vendored == (github_upstream.directory / "SKILL.md").read_text()

    def test_dropped_sync_commit_is_recommitted(
        self,
        racing_sync_checkout: RacingSyncCheckout,
    ) -> None:
        """Test that a sync commit the rebase drops is made again rather than amending the branch's tip."""

        racer = racing_sync_checkout.racer
        mirror_harnesses(racing_sync_checkout.workspace.model_copy(update={"root": racer}), dry_run=False)
        commit_files(racer, {}, SYNC_COMMIT_MESSAGE)
        commit_files(racer, {".agents/rules/sample.md": "Changed.\n"}, "source change")
        racing_sync_checkout.races.write_text("1")

        persist_changes(racing_sync_checkout.workspace, "commit", "main")

        assert remote_log(racing_sync_checkout, "%s by %an")[:2] == [
            f"{SYNC_COMMIT_MESSAGE} by {COMMIT_AUTHOR_NAME}",
            "source change by Racer",
        ]

    @pytest.mark.parametrize(
        ("existing_state", "from_fork", "expected_states"),
        [
            ("open", False, ["open"]),
            ("open", True, ["open", "open"]),
            ("merged", False, ["merged", "open"]),
            ("closed", False, ["closed", "open"]),
        ],
        ids=["open", "open-from-fork", "merged", "closed"],
    )
    def test_opens_pull_request_unless_one_is_open(
        self,
        racing_sync_checkout: RacingSyncCheckout,
        github_pull_requests: Path,
        existing_state: str,
        from_fork: bool,
        expected_states: list[str],
    ) -> None:
        """Test that a sync opens a pull request unless one from its own branch is already open."""

        existing = {
            "number": 1,
            "head": "agent-sync/main",
            "base": "main",
            "state": existing_state,
            "isCrossRepository": from_fork,
        }

        github_pull_requests.write_text(json.dumps([existing]))

        persist_changes(racing_sync_checkout.workspace, "pull-request", "main")

        assert [
            pull_request["state"] for pull_request in json.loads(github_pull_requests.read_text())
        ] == expected_states

        assert remote_log(racing_sync_checkout, "%s", "agent-sync/main")[0] == SYNC_COMMIT_MESSAGE
