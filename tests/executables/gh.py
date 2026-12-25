import argparse
import json
import os
from pathlib import Path

if __name__ == "__main__":
    pull_requests_path = Path(os.environ["FAKE_GH_PULL_REQUESTS"])
    pull_requests = json.loads(pull_requests_path.read_text())

    parser = argparse.ArgumentParser(prog="gh")
    commands = (
        parser.add_subparsers(required=True).add_parser("pr").add_subparsers(dest="command", required=True)
    )

    list_parser = commands.add_parser("list")
    list_parser.add_argument("--state", required=True)
    list_parser.add_argument("--json", required=True)

    create_parser = commands.add_parser("create")
    create_parser.add_argument("--title", required=True)
    create_parser.add_argument("--body", required=True)

    for command_parser in (list_parser, create_parser):
        command_parser.add_argument("--head", required=True)
        command_parser.add_argument("--base", required=True)

    arguments = parser.parse_args()

    if arguments.command == "list":
        matching = [
            {field: pull_request[field] for field in arguments.json.split(",")}
            for pull_request in pull_requests
            if (pull_request["head"], pull_request["base"], pull_request["state"])
            == (arguments.head, arguments.base, arguments.state)
        ]

        print(json.dumps(matching))
    else:
        pull_requests.append(
            {
                "number": len(pull_requests) + 1,
                "head": arguments.head,
                "base": arguments.base,
                "state": "open",
                "isCrossRepository": False,
            }
        )

        pull_requests_path.write_text(json.dumps(pull_requests))
