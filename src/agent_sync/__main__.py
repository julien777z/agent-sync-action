import argparse
import logging
from pathlib import Path

from pydantic import ValidationError

from agent_sync.config import ActionConfig
from agent_sync.external_resources.sync import sync_external_resources
from agent_sync.generation.settings import COMMAND_RULE_FORMATS, render_command_rules
from agent_sync.models.output import Harness
from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.utils import AgentSyncError

logger = logging.getLogger(__name__)


def add_source_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the repository and canonical source options to a command parser."""

    parser.add_argument(
        "--root",
        default=None,
        help="Repository root (default: $AGENT_SYNC_ROOT or cwd).",
    )

    parser.add_argument(
        "--agents-dir",
        default=None,
        help="Canonical source directory (default: $AGENT_SYNC_AGENTS_DIR or .agents).",
    )


def add_workspace_arguments(parser: argparse.ArgumentParser) -> None:
    """Add common workspace and dry-run options to a command parser."""

    add_source_arguments(parser)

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
    parser.set_defaults(output_dir=None)

    mirror_parser = commands.add_parser(
        "mirror-harnesses",
        help="Mirror canonical sources into harness configuration paths.",
    )
    add_workspace_arguments(mirror_parser)

    mirror_parser.add_argument(
        "--output-dir",
        default=None,
        help=(
            "Directory that holds generated harness trees, relative to the root "
            "(default: $AGENT_SYNC_OUTPUT_DIR or the root itself)."
        ),
    )

    resource_parser = commands.add_parser(
        "refresh-external-resources",
        help="Download registered external skills and reference directories into canonical sources.",
    )
    add_workspace_arguments(resource_parser)

    rules_parser = commands.add_parser(
        "render-command-rules",
        help="Print one harness's shared command rules for skills installed at an absolute skills root.",
    )
    add_source_arguments(rules_parser)

    rules_parser.add_argument(
        "--harness",
        required=True,
        choices=[
            harness.value for harness in Harness if COMMAND_RULE_FORMATS.for_harness(harness) is not None
        ],
        help="Harness whose generated file holding its command rules to print.",
    )

    rules_parser.add_argument(
        "--skills-root",
        required=True,
        type=Path,
        help="Absolute skills directory as the harness shows it to the agent, without resolving links.",
    )

    return parser


if __name__ == "__main__":
    parser = create_parser()
    parsed = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    try:
        config = ActionConfig()
        workspace = Workspace(
            root=Path(parsed.root or config.root or Path.cwd()).resolve(),
            agents_dirname=parsed.agents_dir or config.agents_dir,
            output_dirname=parsed.output_dir or config.output_dir,
        )

        if parsed.command == "mirror-harnesses":
            differences_found = mirror_harnesses(workspace, parsed.dry_run)
        elif parsed.command == "render-command-rules":
            print(render_command_rules(workspace, Harness(parsed.harness), parsed.skills_root), end="")
            differences_found = False
        else:
            sync_external_resources(workspace, parsed.dry_run, config)
            differences_found = False

        exit_code = 1 if differences_found else 0
    except (AgentSyncError, OSError, RuntimeError, ValidationError) as exc:
        logger.error("%s", exc)
        exit_code = 2

    raise SystemExit(exit_code)
