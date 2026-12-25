import subprocess
from pathlib import Path

from agent_sync.models.workspace import Workspace
from test_utils.models.checkout import RacingSyncCheckout
from tests.utils.sources import materialize_tree


def commit_files(repository: Path, files: dict[str, str], message: str) -> str:
    """Write files into a repository, commit its whole tree and return the revision."""

    materialize_tree(repository, files)
    subprocess.run(["git", "add", "--all"], cwd=repository, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", message], cwd=repository, check=True)

    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repository, text=True).strip()


def staged_paths(workspace: Workspace) -> set[str]:
    """Return every path whose staged content differs from HEAD."""

    return set(
        subprocess.check_output(
            ["git", "diff", "--cached", "--name-only", "--no-renames"], cwd=workspace.root, text=True
        ).splitlines()
    )


def remote_log(racing_sync_checkout: RacingSyncCheckout, log_format: str, branch: str = "main") -> list[str]:
    """Return one remote branch's commits, newest first, in one log format."""

    return subprocess.run(
        ["git", "log", f"--format={log_format}", branch],
        cwd=racing_sync_checkout.remote,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
