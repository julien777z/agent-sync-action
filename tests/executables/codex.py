import hashlib
import json
import os
import sys
import time
from pathlib import Path

from pydantic import BaseModel


class CodexState(BaseModel):
    """Trust recorded in a Codex home, by project folder and by hook key."""

    projects: dict[str, dict[str, str]] = {}
    hooks: dict[str, dict[str, str]] = {}


def list_hooks(state: CodexState, cwd: str) -> list[dict[str, str]]:
    """List the hooks a trusted project registers, with the trust recorded for each."""

    registration = Path(cwd) / ".codex/hooks.json"

    if state.projects.get(cwd) != {"trust_level": "trusted"} or not registration.exists():
        return []

    hooks: list[dict[str, str]] = []

    for event, groups in json.loads(registration.read_text())["hooks"].items():
        for group_index, group in enumerate(groups):
            for handler_index, handler in enumerate(group["hooks"]):
                key = f"{registration}:{event}:{group_index}:{handler_index}"
                current_hash = "sha256:" + hashlib.sha256(json.dumps([event, handler]).encode()).hexdigest()
                trusted = state.hooks.get(key) == {"trusted_hash": current_hash}

                hooks.append(
                    {
                        "key": key,
                        "eventName": event,
                        "sourcePath": str(registration),
                        "currentHash": current_hash,
                        "trustStatus": "trusted" if trusted else "untrusted",
                    }
                )

    return hooks


if __name__ == "__main__":
    home = Path(os.environ["CODEX_HOME"])

    if not home.is_dir():
        sys.exit(f"CODEX_HOME points to {home}, but that path does not exist")

    behavior = os.environ.get("FAKE_CODEX_BEHAVIOR", "complete")
    state_path = home / "state.json"
    state = CodexState.model_validate_json(state_path.read_text()) if state_path.exists() else CodexState()

    for line in sys.stdin:
        request = json.loads(line)
        result: dict[str, object] = {}
        print(json.dumps({"method": "configWarning", "params": {}}), flush=True)

        match behavior:
            case "unresponsive":
                time.sleep(60)
            case "exits":
                sys.exit("Codex stopped")
            case "rejects":
                print(json.dumps({"id": request["id"], "error": {"message": "Unsupported"}}), flush=True)
                continue
            case _:
                pass

        if request["method"] == "hooks/list":
            result["data"] = [
                {"cwd": cwd, "hooks": list_hooks(state, cwd)} for cwd in request["params"]["cwds"]
            ]
        elif request["method"] == "config/batchWrite":
            for edit in request["params"]["edits"]:
                with (home / "writes.log").open("a") as writes:
                    writes.write(f"{edit['keyPath']}\n")

                match edit["keyPath"]:
                    case "projects":
                        state.projects.update(edit["value"])
                    case "hooks.state" if behavior != "forgets-approval":
                        state.hooks.update(edit["value"])
                    case _:
                        pass

            state_path.write_text(state.model_dump_json())
            result["status"] = "ok"

        print(json.dumps({"id": request["id"], "result": result}), flush=True)
