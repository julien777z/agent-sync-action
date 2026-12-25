from pathlib import Path

from agent_sync.external_resources.sync import vendored_directories
from agent_sync.generation.notice import has_generated_notice
from agent_sync.generation.registry import owned_harness_directories, owned_harness_files
from agent_sync.git import run_git
from agent_sync.models.workspace import Workspace
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import agents_dir, is_relocated, output_root, read_output_text


def owned_output_paths(root: Path) -> list[Path]:
    """Return every harness directory and file the registry owns under one output root."""

    return [
        harness.root(root) / name for harness, name in (*owned_harness_directories(), *owned_harness_files())
    ]


def owns_root_instructions(workspace: Workspace) -> bool:
    """Report whether the root AGENTS.md, or the committed one a run deleted, is generated."""

    instructions = workspace.root / "AGENTS.md"

    if instructions.is_symlink():
        return False

    content = read_output_text(instructions)

    if content is None:
        content = run_git("show", "HEAD:AGENTS.md", directory=workspace.root, expected=(0, 128)).stdout

    return has_generated_notice(content)


def reject_ignored_outputs(workspace: Workspace, paths: list[Path]) -> None:
    """Fail when git ignores a generated or vendored file, which the commit would leave out."""

    listed = run_git(
        "ls-files",
        "--others",
        "--ignored",
        "--exclude-standard",
        "-z",
        "--",
        *map(str, paths),
        directory=workspace.root,
    )

    ignored = [path for path in listed.stdout.split("\0") if path]

    if ignored:
        raise AgentSyncError(
            "Git ignores files Agent Sync must commit; exclude them from .gitignore: " + ", ".join(ignored)
        )


def stage_outputs(workspace: Workspace) -> None:
    """Stage the agent sources and every owned output, including owned deletions."""

    root = workspace.root
    outputs = owned_output_paths(output_root(workspace))

    if owns_root_instructions(workspace):
        outputs.append(root / "AGENTS.md")

    reject_ignored_outputs(workspace, [*outputs, *vendored_directories(workspace)])

    for path in (agents_dir(workspace), *outputs):
        tracked = run_git("ls-files", "--", str(path), directory=root).stdout

        if tracked or path.exists(follow_symlinks=False):
            run_git("add", "-A", "--", str(path), directory=root)

    if is_relocated(workspace):
        abandoned = run_git(
            "ls-files", "--deleted", "-z", "--", *map(str, owned_output_paths(root)), directory=root
        )

        for path in filter(None, abandoned.stdout.split("\0")):
            run_git("add", "-u", "--", path, directory=root)
