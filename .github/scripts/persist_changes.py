import argparse
import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Final

from pydantic import ValidationError

from agent_sync.config import ActionConfig
from agent_sync.external_resources.sync import registry_changed, sync_external_resources
from agent_sync.git import run_git
from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.staging import stage_outputs
from agent_sync.utils import AgentSyncError

logger = logging.getLogger(__name__)

PUSH_ATTEMPTS: Final[int] = 3
SYNC_COMMIT_MESSAGE: Final[str] = "chore: run agent sync"
COMMIT_AUTHOR_NAME: Final[str] = "github-actions[bot]"
COMMIT_AUTHOR_EMAIL: Final[str] = "github-actions[bot]@users.noreply.github.com"


def has_staged_changes(root: Path) -> bool:
    """Report whether the index differs from HEAD."""

    return run_git("diff", "--cached", "--quiet", directory=root, expected=(0, 1)).returncode == 1


def configure_push_access(root: Path) -> None:
    """Commit as the Agent Sync bot and push to origin with the workflow token."""

    run_git("config", "user.name", COMMIT_AUTHOR_NAME, directory=root)
    run_git("config", "user.email", COMMIT_AUTHOR_EMAIL, directory=root)

    # An empty value clears the token header actions/checkout sets, even from a file it includes.
    run_git("config", "--local", "--replace-all", "http.https://github.com/.extraheader", "", directory=root)

    remote = (
        f"https://x-access-token:{os.environ['GH_TOKEN']}@github.com/{os.environ['GITHUB_REPOSITORY']}.git"
    )

    run_git("remote", "set-url", "origin", remote, directory=root)


def open_sync_pull_request(root: Path, ref: str) -> None:
    """Push the sync commit to its own branch and open a pull request for it unless one is open."""

    branch = f"agent-sync/{ref}"
    run_git("push", "--force", "origin", f"HEAD:{branch}", directory=root)

    # `gh pr list --head` also matches pull requests from forks' branches with the same name.
    open_pull_requests = subprocess.check_output(
        [
            "gh",
            "pr",
            "list",
            "--head",
            branch,
            "--base",
            ref,
            "--state",
            "open",
            "--json",
            "isCrossRepository",
        ],
        cwd=root,
        text=True,
    )

    if any(not pull_request["isCrossRepository"] for pull_request in json.loads(open_pull_requests)):
        return

    subprocess.run(
        [
            "gh",
            "pr",
            "create",
            "--base",
            ref,
            "--head",
            branch,
            "--title",
            "chore: agent sync",
            "--body",
            "Automated harness mirroring and resource vendoring update.",
        ],
        cwd=root,
        check=True,
    )


def push_with_rebase(workspace: Workspace, ref: str) -> None:
    """Rebase onto the remote, regenerate and push, retrying when another push lands first."""

    root = workspace.root

    for attempt in range(1, PUSH_ATTEMPTS + 1):
        previous_head = run_git("rev-parse", "HEAD", directory=root).stdout.strip()
        run_git("pull", "--rebase", "origin", ref, directory=root)

        if registry_changed(workspace, previous_head):
            sync_external_resources(workspace, dry_run=False, config=ActionConfig())

        mirror_harnesses(workspace, dry_run=False)

        stage_outputs(workspace)

        if has_staged_changes(root):
            head_in_upstream = run_git(
                "merge-base", "--is-ancestor", "HEAD", "FETCH_HEAD", directory=root, expected=(0, 1)
            )

            # A rebase that dropped the sync commit leaves HEAD upstream; amend only our own commit.
            if head_in_upstream.returncode == 0:
                run_git("commit", "-m", SYNC_COMMIT_MESSAGE, directory=root)
            else:
                run_git("commit", "--amend", "--no-edit", directory=root)

        pushed = run_git("push", "origin", f"HEAD:{ref}", directory=root, expected=(0, 1, 128))

        if pushed.returncode == 0:
            logger.info("Pushed generated changes to %s.", ref)

            return

        logger.warning(
            "Push to %s was rejected on attempt %d of %d:\n%s", ref, attempt, PUSH_ATTEMPTS, pushed.stderr
        )

    raise AgentSyncError(f"Unable to push generated changes to {ref} after {PUSH_ATTEMPTS} attempts")


def persist_changes(workspace: Workspace, mode: str, ref: str) -> None:
    """Commit and push generated changes in the selected mode."""

    configure_push_access(workspace.root)

    stage_outputs(workspace)

    if not has_staged_changes(workspace.root):
        logger.info("No changes to commit.")

        return

    run_git("commit", "-m", SYNC_COMMIT_MESSAGE, directory=workspace.root)

    if mode == "pull-request":
        open_sync_pull_request(workspace.root, ref)
    else:
        push_with_rebase(workspace, ref)


if __name__ == "__main__":
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description="Persist Agent Sync-owned output.")
    parser.add_argument("--agents-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--mode", choices=("commit", "pull-request"), required=True)
    parser.add_argument("--ref", required=True)
    arguments: argparse.Namespace = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    try:
        persist_changes(
            Workspace(
                root=Path.cwd(), agents_dirname=arguments.agents_dir, output_dirname=arguments.output_dir
            ),
            arguments.mode,
            arguments.ref,
        )
    except (AgentSyncError, OSError, subprocess.CalledProcessError, ValidationError) as exc:
        logger.error("%s", exc)

        raise SystemExit(2) from exc
