import difflib
import logging
from enum import Enum, auto
from pathlib import Path
from typing import Final

from agent_sync.generation.notice import has_generated_notice
from agent_sync.generation.registry import (
    ARTIFACT_REGISTRY,
    generate_manifest,
    owned_harness_directories,
)
from agent_sync.generation.sources import load_generation_context
from agent_sync.hook_approval.registry import approve_hooks
from agent_sync.models.output import (
    Change,
    GeneratedFile,
    GeneratedLink,
    GeneratedOutput,
    Harness,
    Manifest,
    ReconciliationPlan,
)
from agent_sync.models.workspace import Workspace
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import (
    agents_dir,
    delete_path,
    find_parent_blockers,
    is_relocated,
    output_root,
    read_link,
    read_optional_text,
    replace_link,
    replace_text,
)

logger = logging.getLogger(__name__)

MAX_DIFF_LINES: Final[int] = 20


class ReconciliationStatus(Enum):
    """Name one reported reconciliation outcome."""

    CREATED = auto()
    UPDATED = auto()
    MISSING = auto()
    CHANGED = auto()


def mirror_harnesses(workspace: Workspace, dry_run: bool) -> bool:
    """Mirror agent sources and report whether a dry run found differences."""

    if not agents_dir(workspace).exists():
        raise AgentSyncError(f"Missing agents directory: {agents_dir(workspace)}")

    context = load_generation_context(workspace)
    manifest = generate_manifest(context)
    plan = build_plan(workspace, manifest)

    if plan.is_clean:
        logger.info("No differences found.")
    elif dry_run:
        report_plan(plan)

        return True
    else:
        apply_plan(workspace, plan)

        logger.info(
            "Mirroring complete. %d output(s) written, %d stale path(s) deleted.",
            len(plan.changes),
            len(plan.stale_paths),
        )

    if not dry_run:
        approve_hooks(workspace, context.hook_config)

    return False


def build_plan(workspace: Workspace, manifest: Manifest) -> ReconciliationPlan:
    """Compare a generated manifest with managed workspace state."""

    stale_paths = find_stale_paths(workspace, manifest)
    changes: list[Change] = []

    for output in manifest.outputs:
        change = compare_output(workspace, output)

        if change is not None:
            changes.append(change)
        elif any(stale_path in output.target_path.parents for stale_path in stale_paths):
            changes.append(Change(output=output, existing=None))

    return ReconciliationPlan(changes=changes, stale_paths=stale_paths)


def compare_output(
    workspace: Workspace,
    output: GeneratedOutput,
) -> Change | None:
    """Return a change when one generated output differs from disk."""

    if isinstance(output, GeneratedLink):
        existing = read_link(output.target_path)

        return None if existing == output.relative_target else Change(output=output, existing=existing)

    if output.target_path.is_symlink() or output.target_path.is_dir():
        return Change(output=output, existing=None)

    existing = read_optional_text(output.target_path)
    executable_matches = (
        not output.target_path.exists()
        or bool(output.target_path.stat().st_mode & 0o111) == output.executable
    )

    if existing == output.content and executable_matches:
        return None

    return Change(output=output, existing=existing)


def holds_only(path: Path, paths: set[Path]) -> bool:
    """Report whether every entry a directory holds belongs to a known set of paths."""

    if path.is_symlink() or not path.is_dir():
        return path in paths

    return all(holds_only(child, paths) for child in path.iterdir())


def find_abandoned_outputs(workspace: Workspace, manifest: Manifest) -> set[Path]:
    """Find where this run's own outputs sit at the repository root, left by a relocated output."""

    if not is_relocated(workspace):
        return set()

    relocated = {
        workspace.root / output.target_path.relative_to(output_root(workspace))
        for output in manifest.outputs
        if output.target_path.is_relative_to(output_root(workspace))
    }

    abandoned = {
        path
        for path in relocated
        if not find_parent_blockers(workspace, path) and (path.is_symlink() or path.exists())
    }

    for harness in {output.harness for output in manifest.outputs if output.harness is not None}:
        harness_root = harness.root(workspace.root)

        if harness_root.is_dir() and not harness_root.is_symlink() and holds_only(harness_root, relocated):
            abandoned.add(harness_root)

    return abandoned


def find_stale_instructions(workspace: Workspace, expected: set[Path]) -> set[Path]:
    """Find a generated AGENTS.md this run no longer writes, leaving a hand-written one alone."""

    instructions = workspace.root / "AGENTS.md"

    if instructions in expected or instructions.is_symlink():
        return set()

    content = read_optional_text(instructions)

    return {instructions} if content and has_generated_notice(content) else set()


def find_unexpected_entries(directory: Path, expected: set[Path]) -> set[Path]:
    """Find every entry of a fully owned directory that no expected output accounts for."""

    if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
        return {directory}

    if not directory.is_dir():
        return set()

    expected_descendants = {
        path
        for target in expected
        if directory in target.parents
        for path in (target, *target.parents)
        if directory in path.parents
    }

    unexpected: set[Path] = set()
    directories = [directory]

    while directories:
        current = directories.pop()

        for path in current.iterdir():
            if path not in expected_descendants:
                unexpected.add(path)
            elif path.is_dir() and not path.is_symlink() and path not in expected:
                directories.append(path)

    return unexpected


def find_stale_owned_files(workspace: Workspace, expected: set[Path]) -> set[Path]:
    """Find registry-owned harness files, such as settings, that this run no longer writes."""

    return {
        path
        for registration in ARTIFACT_REGISTRY.values()
        for harness in Harness
        for filename in registration.owned_files.for_harness(harness)
        if ((path := harness.root(output_root(workspace)) / filename).exists() or path.is_symlink())
        and path not in expected
    }


def find_stale_paths(workspace: Workspace, manifest: Manifest) -> list[Path]:
    """Find paths owned by Agent Sync but absent from the generated manifest."""

    expected = {output.target_path for output in manifest.outputs}
    blockers = {
        blocker
        for output in manifest.outputs
        for blocker in find_parent_blockers(workspace, output.target_path)
    }

    owned_entries = {
        path
        for harness, directory_name in owned_harness_directories()
        for path in find_unexpected_entries(harness.root(output_root(workspace)) / directory_name, expected)
    }

    stale = (
        find_abandoned_outputs(workspace, manifest)
        | find_stale_instructions(workspace, expected)
        | blockers
        | owned_entries
        | find_stale_owned_files(workspace, expected)
    )

    return sorted(stale, key=str)


def apply_plan(workspace: Workspace, plan: ReconciliationPlan) -> None:
    """Apply one validated reconciliation plan to disk."""

    for stale_path in plan.stale_paths:
        delete_path(workspace, stale_path)

        logger.info("deleted: %s", stale_path)

    for change in plan.changes:
        output = change.output

        if isinstance(output, GeneratedFile):
            replace_text(workspace, output.target_path, output.content, output.executable)

            status = ReconciliationStatus.CREATED if change.existing is None else ReconciliationStatus.UPDATED
            logger.info("%s: %s", status.name.lower(), output.target_path)
        else:
            replace_link(workspace, output.target_path, output.link_target)

            logger.info("linked: %s -> %s", output.target_path, output.relative_target)


def report_plan(plan: ReconciliationPlan) -> None:
    """Log every generated difference and stale managed path."""

    logger.info("Differences detected:")

    for change in plan.changes:
        status = ReconciliationStatus.MISSING if change.existing is None else ReconciliationStatus.CHANGED
        logger.info(
            "  [%s] %s (%s)",
            status.name.lower(),
            change.output.target_path,
            change.output.artifact,
        )

    for stale_path in plan.stale_paths:
        logger.info("  [stale] %s", stale_path)

    for change in plan.changes:
        logger.info("--- %s ---\n%s", change.output.target_path, summarize_change(change))

    for stale_path in plan.stale_paths:
        logger.info("--- %s ---\nwill be deleted", stale_path)


def summarize_change(change: Change) -> str:
    """Render a concise unified diff or symlink target change."""

    if isinstance(change.output, GeneratedLink):
        return f"symlink -> {change.output.relative_target}"

    existing = change.existing or ""
    expected = change.output.content
    lines = list(
        difflib.unified_diff(
            existing.splitlines(),
            expected.splitlines(),
            fromfile="current",
            tofile="expected",
            lineterm="",
        )
    )

    if not lines:
        return "(trailing newline or executable-mode difference)"

    return "\n".join(lines[:MAX_DIFF_LINES])
