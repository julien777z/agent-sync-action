import argparse
import logging
import os
from pathlib import Path

from pydantic import ValidationError

from agent_sync.external_resources.sync import registry_changed
from agent_sync.models.workspace import Workspace
from agent_sync.utils import AgentSyncError

logger = logging.getLogger(__name__)

if __name__ == "__main__":
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        description="Decide whether external resources need refreshing."
    )

    parser.add_argument("--agents-dir", required=True)
    parser.add_argument("--before", required=True)
    parser.add_argument("--event", required=True)
    parser.add_argument("--force", required=True)
    arguments: argparse.Namespace = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    try:
        workspace = Workspace(root=Path.cwd(), agents_dirname=arguments.agents_dir, output_dirname="")
        enabled = arguments.force == "true" or (
            arguments.event == "push" and registry_changed(workspace, arguments.before)
        )
    except (AgentSyncError, OSError, ValidationError) as exc:
        logger.error("%s", exc)

        raise SystemExit(2) from exc

    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.write(f"enabled={str(enabled).lower()}\n")
