import argparse
import logging
from pathlib import Path

from pydantic import ValidationError

from agent_sync.config import ActionConfig
from agent_sync.external_resources.sync import sync_external_resources
from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.utils import AgentSyncError

logger = logging.getLogger(__name__)


def add_workspace_arguments(parser: argparse.ArgumentParser) -> None:
    """Add common workspace and dry-run options to a command parser."""

    parser.add_argument(
        "--root",
        type=Path,
        default=Path("."),
        help="Repository root (default: the current directory).",
    )

    parser.add_argument(
        "--agents-dir",
        default=".agents",
        help="Canonical source directory (default: .agents).",
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report changes without writing.",
    )


def create_parser() -> argparse.ArgumentParser:
    """Create the Agent Sync command-line parser."""

    parser = argparse.ArgumentParser(
        prog="agent-sync",
        description="Mirror canonical agent sources and refresh registered external skills and resources.",
    )

    commands = parser.add_subparsers(dest="command", required=True)
    parser.set_defaults(output_dir="")

    mirror_parser = commands.add_parser(
        "mirror-harnesses",
        help="Mirror canonical sources into harness configuration paths.",
    )
    add_workspace_arguments(mirror_parser)

    mirror_parser.add_argument(
        "--output-dir",
        default="",
        help="Directory that holds generated harness trees, relative to the root (default: the root itself).",
    )

    resource_parser = commands.add_parser(
        "refresh-external-resources",
        help="Download registered external skills and reference directories into canonical sources.",
    )
    add_workspace_arguments(resource_parser)

    return parser


if __name__ == "__main__":
    parser = create_parser()
    parsed = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    try:
        workspace = Workspace(
            root=parsed.root.resolve(),
            agents_dirname=parsed.agents_dir,
            output_dirname=parsed.output_dir,
        )

        if parsed.command == "mirror-harnesses":
            differences_found = mirror_harnesses(workspace, parsed.dry_run)
        else:
            sync_external_resources(workspace, parsed.dry_run, ActionConfig())
            differences_found = False

        exit_code = 1 if differences_found else 0
    except (AgentSyncError, OSError, ValidationError) as exc:
        logger.error("%s", exc)
        exit_code = 2

    raise SystemExit(exit_code)
