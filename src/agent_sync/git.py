import os
import subprocess
from collections.abc import Collection, Mapping
from pathlib import Path

from agent_sync.utils import AgentSyncError


def run_git(
    *arguments: str,
    directory: Path,
    expected: Collection[int] = (0,),
    environment: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run one git command in a directory, raising with its diagnostics on an unexpected exit code."""

    result = subprocess.run(
        ["git", *arguments],
        cwd=directory,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(environment or {})},
    )

    # An argument can be a remote URL holding a token, so the error names the subcommand alone.
    if result.returncode not in expected:
        raise AgentSyncError(
            f"`git {arguments[0]}` failed (exit {result.returncode}):\n{result.stdout}\n{result.stderr}"
        )

    return result
