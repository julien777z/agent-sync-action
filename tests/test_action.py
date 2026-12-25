import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Final

import pytest
import yaml

from agent_sync.reconciliation import mirror_harnesses
from agent_sync.utils import AgentSyncError
from tests.conftest import RacingSyncCheckout
from tests.factories import commit_files

DRY_RUN_FLAG: Final[str] = "${{ inputs.dry-run == 'true' && '--dry-run' || '' }}"


def remote_log(racing_sync_checkout: RacingSyncCheckout, log_format: str, branch: str = "main") -> list[str]:
    """Return one remote branch's commits, newest first, in one log format."""

    return subprocess.run(
        ["git", "log", f"--format={log_format}", branch],
        cwd=racing_sync_checkout.remote,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()


class TestAction:
    """Test that the reusable action and repository workflow keep their contract."""

    def test_uses_unique_marketplace_name(self) -> None:
        """Test that the action publishes under its complete product name."""

        action = yaml.safe_load(Path("action.yml").read_text(encoding="utf-8"))

        assert action["name"] == "Agent Sync Action"

    def test_keeps_the_public_input_contract(self) -> None:
        """Test that action inputs and defaults keep their documented contract."""

        action = yaml.safe_load(Path("action.yml").read_text(encoding="utf-8"))

        assert action["inputs"] == {
            "github-token": {
                "description": "Token used to commit and push changes (or open a pull request).",
                "default": "${{ github.token }}",
            },
            "refresh-external-resources": {
                "description": "Force vendoring external skills and resources from the registry before mirroring.",
                "default": "false",
            },
            "skills-cli-version": {
                "description": (
                    "Version of the skills CLI used to update external skills; empty uses the version "
                    "tested with this release."
                ),
                "default": "",
            },
            "mode": {
                "description": "How to persist changes — commit (push to the branch) or pull-request.",
                "default": "commit",
            },
            "agents-dir": {
                "description": (
                    "Source-of-truth directory name; the external registry is read from this directory."
                ),
                "default": ".agents",
            },
            "output-dir": {
                "description": (
                    "Directory holding generated harness trees, relative to the repository "
                    "root; empty writes them at the root."
                ),
                "default": "",
            },
            "dry-run": {
                "description": (
                    "Report changes without writing; harness mirror drift fails while external updates "
                    "remain informational."
                ),
                "default": "false",
            },
        }

    def test_threads_the_output_directory_through_mirroring_and_staging(self) -> None:
        """Test that a configured output directory reaches every mirror run and the persistence script."""

        steps = yaml.safe_load(Path("action.yml").read_text(encoding="utf-8"))["runs"]["steps"]
        output_steps = {
            step["name"]: step
            for step in steps
            if "mirror-harnesses" in step.get("run", "") or "persist_changes.py" in step.get("run", "")
        }

        assert set(output_steps) == {"Run agent sync", "Persist changes", "Verify sync idempotence"}
        assert all('--output-dir "$OUTPUT_DIR"' in step["run"] for step in output_steps.values())
        assert all(step["env"]["OUTPUT_DIR"] == "${{ inputs.output-dir }}" for step in output_steps.values())

    def test_keeps_configurable_values_out_of_the_scripts(self) -> None:
        """Test that a consumer's value reaches bash as data rather than as script text."""

        steps = yaml.safe_load(Path("action.yml").read_text(encoding="utf-8"))["runs"]["steps"]
        scripts = [step["run"].replace(DRY_RUN_FLAG, "") for step in steps if "run" in step]

        assert scripts
        assert not [script for script in scripts if "${{" in script]

    def test_persistence_uses_the_checked_in_script(self) -> None:
        """Test that the action delegates persistence to its checked-in script."""

        action_text = Path("action.yml").read_text(encoding="utf-8")

        assert 'python "$GITHUB_ACTION_PATH/.github/scripts/persist_changes.py"' in action_text

    @pytest.mark.parametrize(
        ("before", "updated", "enabled"),
        [
            ("HEAD~1", ".agents/external_resources.json", "true"),
            ("HEAD~1", "README.md", "false"),
            ("0" * 40, ".agents/external_resources.json", "true"),
            ("b" * 40, ".agents/external_resources.json", "true"),
            ("b" * 40, "README.md", "false"),
        ],
        ids=["changed", "unchanged", "new-branch", "unavailable-revision", "unavailable-without-registry"],
    )
    def test_refresh_detects_registry_changes(
        self, tmp_path: Path, before: str, updated: str, enabled: str
    ) -> None:
        """Test that a push refreshes resources when its registry changed or cannot be compared."""

        subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
        commit_files(tmp_path, {"README.md": "Example\n"}, "initial")
        commit_files(tmp_path, {updated: '{"resources":[]}\n'}, "update")

        output = tmp_path / "action-output"

        subprocess.run(
            [
                sys.executable,
                str(Path(".github/scripts/refresh_external_resources.py").resolve()),
                "--force",
                "false",
                "--event",
                "push",
                "--before",
                before,
                "--agents-dir",
                "./.agents",
            ],
            cwd=tmp_path,
            env={**os.environ, "GITHUB_OUTPUT": str(output)},
            check=True,
        )

        assert output.read_text() == f"enabled={enabled}\n"

    def test_push_access_clears_included_token(
        self, persist_script: ModuleType, racing_sync_checkout: RacingSyncCheckout, tmp_path: Path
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

        persist_script.configure_push_access(root)

        headers = subprocess.check_output(["git", "config", "--get-all", header], cwd=root, text=True)
        assert headers == "AUTHORIZATION: basic example\n\n"

    def test_push_access_failure_hides_token(
        self, persist_script: ModuleType, racing_sync_checkout: RacingSyncCheckout
    ) -> None:
        """Test that a checkout without an origin fails without printing the token its URL holds."""

        root = racing_sync_checkout.workspace.root
        subprocess.run(["git", "remote", "remove", "origin"], cwd=root, check=True)

        with pytest.raises(AgentSyncError, match="`git remote` failed") as failure:
            persist_script.configure_push_access(root)

        assert os.environ["GH_TOKEN"] not in str(failure.value)

    def test_overtaken_push_is_retried(
        self,
        persist_script: ModuleType,
        racing_sync_checkout: RacingSyncCheckout,
    ) -> None:
        """Test that a sync push overtaken by a new commit on the branch is retried on top of it."""

        racing_sync_checkout.races.write_text("1")

        persist_script.persist_changes(racing_sync_checkout.workspace, "commit", "main")

        assert remote_log(racing_sync_checkout, "%s")[:3] == [
            persist_script.SYNC_COMMIT_MESSAGE,
            "compete",
            "initial",
        ]

    def test_push_overtaken_every_attempt_fails(
        self,
        persist_script: ModuleType,
        racing_sync_checkout: RacingSyncCheckout,
    ) -> None:
        """Test that a sync push overtaken on every attempt fails after the last one."""

        racing_sync_checkout.races.write_text("99")

        with pytest.raises(AgentSyncError, match="to main after 3 attempts"):
            persist_script.persist_changes(racing_sync_checkout.workspace, "commit", "main")

        assert racing_sync_checkout.races.read_text() == str(99 - persist_script.PUSH_ATTEMPTS)

    def test_rebase_conflict_names_the_file(
        self,
        persist_script: ModuleType,
        racing_sync_checkout: RacingSyncCheckout,
    ) -> None:
        """Test that a sync commit conflicting with a newer push fails with the conflicting path."""

        mirror = "generated/.claude/rules/sample.md"
        commit_files(racing_sync_checkout.racer, {mirror: "Competing.\n"}, "compete")
        subprocess.run(
            ["git", "push", "--quiet", "origin", "HEAD:main"], cwd=racing_sync_checkout.racer, check=True
        )

        with pytest.raises(AgentSyncError, match=f"CONFLICT.*{mirror}"):
            persist_script.persist_changes(racing_sync_checkout.workspace, "commit", "main")

    def test_dropped_sync_commit_is_recommitted(
        self,
        persist_script: ModuleType,
        racing_sync_checkout: RacingSyncCheckout,
    ) -> None:
        """Test that a sync commit the rebase drops is made again rather than amending the branch's tip."""

        racer = racing_sync_checkout.racer
        mirror_harnesses(racing_sync_checkout.workspace.model_copy(update={"root": racer}), dry_run=False)
        commit_files(racer, {}, persist_script.SYNC_COMMIT_MESSAGE)
        commit_files(racer, {".agents/rules/sample.md": "Changed.\n"}, "source change")
        racing_sync_checkout.races.write_text("1")

        persist_script.persist_changes(racing_sync_checkout.workspace, "commit", "main")

        assert remote_log(racing_sync_checkout, "%s by %an")[:2] == [
            f"{persist_script.SYNC_COMMIT_MESSAGE} by {persist_script.COMMIT_AUTHOR_NAME}",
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
    )
    def test_opens_pull_request_unless_one_is_open(
        self,
        persist_script: ModuleType,
        racing_sync_checkout: RacingSyncCheckout,
        fake_gh: Path,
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

        fake_gh.write_text(json.dumps([existing]))

        persist_script.persist_changes(racing_sync_checkout.workspace, "pull-request", "main")

        assert [pull_request["state"] for pull_request in json.loads(fake_gh.read_text())] == expected_states
        assert (
            remote_log(racing_sync_checkout, "%s", "agent-sync/main")[0] == persist_script.SYNC_COMMIT_MESSAGE
        )

    def test_uses_the_installed_unified_cli(self) -> None:
        """Test that every action operation uses the canonical package entrypoint."""

        action_text = Path("action.yml").read_text(encoding="utf-8")

        assert "python -m agent_sync mirror-harnesses" in action_text
        assert "python -m agent_sync refresh-external-resources" in action_text
        assert "AGENT_SYNC_SKILLS_CLI_VERSION: ${{ inputs.skills-cli-version }}" in action_text

    def test_repository_validates_the_current_checkout_action(self) -> None:
        """Test that pull-request CI invokes the action from the current checkout."""

        workflow_text = Path(".github/workflows/test.yml").read_text(encoding="utf-8")

        assert "uv run --locked python -m agent_sync mirror-harnesses" in workflow_text
        assert "uses: ./" in workflow_text
        assert 'refresh-external-resources: "true"' in workflow_text

    def test_sets_up_node_when_vendoring_may_run(self) -> None:
        """Test that Node setup covers initial and post-rebase vendoring."""

        steps = yaml.safe_load(Path("action.yml").read_text(encoding="utf-8"))["runs"]["steps"]
        node_steps = [step for step in steps if step.get("uses", "").startswith("actions/setup-node@")]

        assert [(step["if"], step["with"]) for step in node_steps] == [
            (
                "${{ steps.refresh.outputs.enabled == 'true' || inputs.mode == 'commit' }}",
                {"node-version-file": "${{ github.action_path }}/.nvmrc"},
            )
        ]

    def test_agent_sync_workflow_runs_on_feature_branches(self) -> None:
        """Test that repository mirroring is not restricted to the default branch."""

        workflow = yaml.safe_load(Path(".github/workflows/agent-sync.yml").read_text(encoding="utf-8"))

        # YAML 1.1 reads the bare key `on` as true.
        assert "branches" not in workflow[True]["push"]
        assert "./" in [step.get("uses") for step in workflow["jobs"]["sync"]["steps"]]
