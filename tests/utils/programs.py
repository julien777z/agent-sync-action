import json
import os
import subprocess
import sys
from pathlib import Path
from shlex import quote
from typing import Final

EXECUTABLES_DIR: Final[Path] = Path(__file__).parents[1] / "executables"
SCRIPTS_DIR: Final[Path] = Path(__file__).parents[2] / ".github/scripts"


def install_executable(path: Path, double: str) -> None:
    """Install one of the checked-in program doubles, run by the interpreter running the tests."""

    script = EXECUTABLES_DIR / double
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/bin/sh\nexec {quote(sys.executable)} {quote(str(script))} "$@"\n')
    path.chmod(0o755)


def run_cli(arguments: list[str]) -> subprocess.CompletedProcess[str]:
    """Run the package script with its real command-line boundary."""

    return subprocess.run(
        [sys.executable, "-m", "agent_sync", *arguments],
        capture_output=True,
        text=True,
        check=False,
    )


def decide_refresh(root: Path, before: str, event: str = "push", force: str = "false") -> str:
    """Run the refresh decision script in a checkout and return the step output it writes."""

    output = root / "action-output"

    subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "refresh_external_resources.py"),
            "--force",
            force,
            "--event",
            event,
            "--before",
            before,
            "--agents-dir",
            "./.agents",
        ],
        cwd=root,
        env={**os.environ, "GITHUB_OUTPUT": str(output)},
        check=True,
    )

    return output.read_text()


def list_codex_hook_trust(root: Path) -> dict[str, str]:
    """Ask the Codex app server on PATH how it trusts each hook it loads for a root."""

    requests = [
        {"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "test", "version": "1"}}},
        {"id": 2, "method": "hooks/list", "params": {"cwds": [str(root)]}},
    ]

    completed = subprocess.run(
        ["codex", "app-server"],
        input="".join(json.dumps(request) + "\n" for request in requests),
        capture_output=True,
        text=True,
        check=True,
    )

    listing = next(
        message["result"]
        for message in map(json.loads, completed.stdout.splitlines())
        if message.get("id") == 2
    )

    return {hook["key"]: hook["trustStatus"] for entry in listing["data"] for hook in entry["hooks"]}
