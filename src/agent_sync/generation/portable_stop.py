from json import dumps, load, loads
from os import environ
from subprocess import PIPE, run
from sys import argv, exit, stderr, stdin, stdout
from typing import cast


def run_cursor_stop(command: str) -> int:
    """Adapt Cursor's completed Stop event and continuation to the shared contract."""

    raw: object = load(stdin)
    if not isinstance(raw, dict):
        raise ValueError("Expected a Cursor Stop event object")

    payload = cast(dict[str, object], raw)
    if payload.get("status") != "completed":
        return 0

    count = payload.get("loop_count")
    if type(count) is not int or count < 0:
        raise ValueError("Expected a nonnegative Cursor Stop loop count")

    session = payload.get("conversation_id")
    if not isinstance(session, str) or not session.strip():
        raise ValueError("Expected a Cursor Stop session identifier")

    # Only the configured command goes to the shell. Event data stays on stdin.
    result = run(
        [environ.get("SHELL") or "/bin/sh", "-c", command],
        input=dumps(
            payload | {"hook_event_name": "Stop", "session_id": session, "stop_hook_active": count > 0}
        ),
        stdout=PIPE,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if result.returncode or not result.stdout.strip():
        return result.returncode

    raw_response: object = loads(result.stdout)
    if raw_response == {}:
        return 0
    if not isinstance(raw_response, dict):
        raise ValueError("Expected a portable Stop response object")

    response = cast(dict[str, object], raw_response)
    reason = response.get("reason")
    if response.keys() != {"decision", "reason"} or response.get("decision") != "block":
        raise ValueError("The portable Stop protocol accepts only a block decision")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("Expected a nonblank block reason")

    stdout.write(dumps({"followup_message": reason}) + "\n")
    return 0


if __name__ == "__main__":
    try:
        exit(run_cursor_stop(argv[1]))
    except (ValueError, OSError) as error:
        stderr.write(f"Portable Stop hook: {error}\n")
        exit(1)
