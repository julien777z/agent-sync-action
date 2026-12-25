import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
from datetime import timedelta
from pathlib import Path
from types import TracebackType
from typing import Final, Self

from pydantic import ValidationError

from agent_sync.models.codex import AppServerMessage, ConfigEdit, HookListing, ListedHook
from agent_sync.models.hooks import HooksConfig
from agent_sync.models.output import Harness
from agent_sync.models.workspace import Workspace
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import output_root

logger = logging.getLogger(__name__)

APP_SERVER_DEADLINE: Final[timedelta] = timedelta(seconds=30)


class CodexAppServer:
    """Run one Codex app server and exchange JSON-lines requests with it before a deadline."""

    def __init__(self, executable: str, codex_home: Path, root: Path) -> None:
        """Start the app server for a Codex home in a root, stopping it once the deadline passes."""

        self.stderr = tempfile.TemporaryFile("w+", encoding="utf-8")
        self.process = subprocess.Popen(
            [executable, "app-server"],
            cwd=root,
            env={**os.environ, "CODEX_HOME": str(codex_home)},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.stderr,
            text=True,
            encoding="utf-8",
        )

        self.expired = threading.Event()
        self.deadline = threading.Timer(APP_SERVER_DEADLINE.total_seconds(), self.expire)
        self.next_id = 0

        self.deadline.start()

    def __enter__(self) -> Self:
        """Return the running app server."""

        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Stop the app server and release its diagnostics file."""

        self.deadline.cancel()
        self.process.kill()

        with self.process:
            self.stderr.close()

    def expire(self) -> None:
        """Stop an app server that outlived its deadline."""

        self.expired.set()
        self.process.kill()

    def request(self, method: str, params: dict[str, object]) -> object:
        """Send one request and return its result, skipping notifications and other responses."""

        assert self.process.stdin is not None and self.process.stdout is not None

        self.next_id += 1
        request_id = self.next_id

        try:
            self.process.stdin.write(
                json.dumps({"id": request_id, "method": method, "params": params}) + "\n"
            )

            self.process.stdin.flush()
        except OSError as exc:
            raise self.failure(f"closed its input before {method}: {exc}") from exc

        for line in self.process.stdout:
            try:
                message = AppServerMessage.model_validate_json(line)
            except ValidationError as exc:
                raise self.failure(f"returned an invalid message during {method}: {exc}") from exc

            if message.id != request_id:
                continue

            if message.error is not None:
                raise self.failure(f"rejected {method}: {message.error}")

            if "result" not in message.model_fields_set:
                raise self.failure(f"returned no result for {method}")

            return message.result

        if self.expired.is_set():
            raise self.failure(
                f"did not finish within {APP_SERVER_DEADLINE.total_seconds():g} seconds, during {method}"
            )

        raise self.failure(f"exited during {method}")

    def failure(self, message: str) -> AgentSyncError:
        """Describe an app-server failure together with everything Codex reported."""

        self.stderr.seek(0)
        diagnostics = self.stderr.read().strip()

        return AgentSyncError(f"Codex app server {message}" + (f"\n{diagnostics}" if diagnostics else ""))

    def write_config(self, edit: ConfigEdit) -> None:
        """Merge one edit into the Codex user configuration and reload it."""

        self.request("config/batchWrite", {"edits": [edit.model_dump()], "reloadUserConfig": True})

    def list_hooks(self, root: Path, registration: Path) -> list[ListedHook]:
        """List the hooks Codex loads for a root from one registration."""

        try:
            listing = HookListing.model_validate(self.request("hooks/list", {"cwds": [str(root)]}))
        except ValidationError as exc:
            raise self.failure(f"returned an invalid hook listing: {exc}") from exc

        return [
            hook
            for entry in listing.data
            for hook in entry.hooks
            if hook.source_path.resolve() == registration
        ]

    def list_every_hook(self, root: Path, registration: Path, expected: int) -> list[ListedHook]:
        """List the hooks Codex loads for a root from one registration, requiring every registered one."""

        hooks = self.list_hooks(root, registration)

        if len(hooks) != expected:
            raise self.failure(
                f"loads {len(hooks)} of the {expected} hook(s) registered in {registration} for {root}"
            )

        return hooks


def approve_codex_hooks(workspace: Workspace, config: HooksConfig) -> None:
    """Trust the root as a Codex project and record approval of every hook generated for Codex."""

    executable = shutil.which("codex")

    if executable is None:
        logger.info("Codex is not installed; skipping its hook approval.")

        return

    root = workspace.root.resolve()
    registration = (Harness.CODEX.root(output_root(workspace)) / "hooks.json").resolve()
    expected = sum(len(group.hooks) for groups in config.hooks.values() for group in groups)

    # Codex refuses to start when its home directory does not exist yet.
    codex_home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    codex_home.mkdir(parents=True, exist_ok=True)

    with CodexAppServer(executable, codex_home, root) as server:
        server.request("initialize", {"clientInfo": {"name": "agent-sync", "version": "1"}})

        listed = server.list_hooks(root, registration)

        if len(listed) == expected and all(hook.trust_status == "trusted" for hook in listed):
            return

        # Codex lists a folder's project hooks only once the folder is a trusted project.
        if len(listed) != expected:
            server.write_config(ConfigEdit(keyPath="projects", value={str(root): {"trust_level": "trusted"}}))

        untrusted = {
            hook.key: hook.current_hash
            for hook in server.list_every_hook(root, registration, expected)
            if hook.trust_status != "trusted"
        }

        if untrusted:
            server.write_config(
                ConfigEdit(
                    keyPath="hooks.state",
                    value={key: {"trusted_hash": current_hash} for key, current_hash in untrusted.items()},
                )
            )

        if any(
            hook.trust_status != "trusted" for hook in server.list_every_hook(root, registration, expected)
        ):
            raise server.failure(f"did not keep the approval of every hook in {registration}")

        logger.info("Approved %d Codex hook(s) from %s.", len(untrusted), registration)
