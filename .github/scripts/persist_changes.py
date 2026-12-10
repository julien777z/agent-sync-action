import argparse
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
from typing import Final

from agent_sync.config import ActionConfig

logger = logging.getLogger(__name__)

PUSH_ATTEMPTS: Final[int] = 3
SYNC_COMMIT_MESSAGE: Final[str] = "chore: run agent sync"


def run_git(*arguments: str) -> None:
    """Run one required Git operation."""

    subprocess.run(["git", *arguments], check=True)


def stage_generated_paths(action_path: Path, agents_dir: str, output_dir: str) -> None:
    """Stage only files owned by Agent Sync."""

    script = action_path / ".github/scripts/stage_generated_paths.py"
    subprocess.run(
        [sys.executable, str(script), "--agents-dir", agents_dir, "--output-dir", output_dir],
        check=True,
    )


def mirror_harnesses(agents_dir: str, output_dir: str) -> None:
    """Regenerate harness files after incorporating remote commits."""

    subprocess.run(
        [
            sys.executable,
            "-m",
            "agent_sync",
            "mirror-harnesses",
            "--root",
            ".",
            "--agents-dir",
            agents_dir,
            "--output-dir",
            output_dir,
        ],
        check=True,
    )


def has_staged_changes() -> bool:
    """Report whether the index differs from HEAD."""

    return subprocess.run(["git", "diff", "--cached", "--quiet"], check=False).returncode != 0


def configure_push_access() -> None:
    """Commit as the Agent Sync bot and push to origin with the workflow token."""

    run_git("config", "user.name", ActionConfig.COMMIT_AUTHOR_NAME)
    run_git("config", "user.email", ActionConfig.COMMIT_AUTHOR_EMAIL)
    subprocess.run(
        ["git", "config", "--local", "--unset-all", "http.https://github.com/.extraheader"],
        check=False,
    )

    remote = (
        f"https://x-access-token:{os.environ['GH_TOKEN']}@github.com/{os.environ['GITHUB_REPOSITORY']}.git"
    )

    configured = subprocess.run(
        ["git", "remote", "set-url", "origin", remote], capture_output=True, check=False
    )

    if configured.returncode != 0:
        raise RuntimeError("Unable to configure the authenticated origin")


def open_sync_pull_request(ref: str) -> None:
    """Push the sync commit to its own branch and open a pull request for it unless one is open."""

    branch = f"agent-sync/{ref}"
    run_git("push", "--force", "origin", f"HEAD:{branch}")

    # Only an open pull request from this repository's own branch carries the push, never a fork's.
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
        check=True,
    )


def refresh_if_registry_changed(agents_dir: str, previous_head: str) -> None:
    """Refresh external resources when the rebase brought in a changed resource registry."""

    registry = str(Path(agents_dir) / "external_resources.json")
    changed = subprocess.run(["git", "diff", "--quiet", previous_head, "HEAD", "--", registry], check=False)

    if changed.returncode == 0:
        return

    if changed.returncode != 1:
        raise RuntimeError("Unable to compare external-resource registry revisions")

    subprocess.run(
        [
            sys.executable,
            "-m",
            "agent_sync",
            "refresh-external-resources",
            "--root",
            ".",
            "--agents-dir",
            agents_dir,
        ],
        check=True,
    )


def push_with_rebase(action_path: Path, agents_dir: str, output_dir: str, ref: str) -> None:
    """Rebase onto the remote, regenerate and push, retrying when another push lands first."""

    for attempt in range(1, PUSH_ATTEMPTS + 1):
        previous_head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        run_git("pull", "--rebase", "origin", ref)

        refresh_if_registry_changed(agents_dir, previous_head)
        mirror_harnesses(agents_dir, output_dir)
        stage_generated_paths(action_path, agents_dir, output_dir)

        if has_staged_changes():
            head_in_upstream = subprocess.run(
                ["git", "merge-base", "--is-ancestor", "HEAD", "FETCH_HEAD"], check=False
            )

            # A rebase that dropped the sync commit leaves HEAD upstream; amend only our own commit.
            if head_in_upstream.returncode == 0:
                run_git("commit", "-m", SYNC_COMMIT_MESSAGE)
            else:
                run_git("commit", "--amend", "--no-edit")

        if subprocess.run(["git", "push", "origin", f"HEAD:{ref}"], check=False).returncode == 0:
            return

        logger.warning("Push to %s was rejected on attempt %d of %d", ref, attempt, PUSH_ATTEMPTS)

    raise RuntimeError(f"Unable to push generated changes to {ref} after {PUSH_ATTEMPTS} attempts")


def persist_changes(action_path: Path, agents_dir: str, output_dir: str, mode: str, ref: str) -> None:
    """Commit and push generated changes in the selected mode."""

    configure_push_access()
    stage_generated_paths(action_path, agents_dir, output_dir)

    if not has_staged_changes():
        logger.info("No changes to commit.")

        return

    run_git("commit", "-m", SYNC_COMMIT_MESSAGE)

    if mode == "pull-request":
        open_sync_pull_request(ref)
    else:
        push_with_rebase(action_path, agents_dir, output_dir, ref)


if __name__ == "__main__":
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description="Persist Agent Sync-owned output.")
    parser.add_argument("--action-path", type=Path, required=True)
    parser.add_argument("--agents-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--mode", choices=("commit", "pull-request"), required=True)
    parser.add_argument("--ref", required=True)
    arguments: argparse.Namespace = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    persist_changes(
        arguments.action_path,
        arguments.agents_dir,
        arguments.output_dir,
        arguments.mode,
        arguments.ref,
    )
