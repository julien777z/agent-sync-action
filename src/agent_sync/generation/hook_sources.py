from pathlib import Path
from shlex import shlex

from agent_sync.models.generation import HookSource
from agent_sync.models.hooks import CommandHook, HooksConfig
from agent_sync.models.workspace import Workspace
from agent_sync.utils import AgentSyncError, load_json_model
from agent_sync.workspace import agents_dir, read_optional_text


def load_hook_files(hooks_dir: Path) -> list[HookSource]:
    """Read every hook script and resource beside the registration, rejecting links."""

    sources: list[HookSource] = []

    for path in sorted(hooks_dir.rglob("*")):
        if path.is_symlink():
            raise AgentSyncError(f"Hook sources must be regular files or directories, not symlinks: {path}")

        relative_path = path.relative_to(hooks_dir)

        if (
            path == hooks_dir / "hooks.json"
            or "__pycache__" in relative_path.parts
            or path.suffix in {".pyc", ".pyo"}
            or not path.is_file()
        ):
            continue

        content = read_optional_text(path)

        if content is not None:
            sources.append(
                HookSource(
                    path=path,
                    relative_path=relative_path,
                    content=content,
                    executable=bool(path.stat().st_mode & 0o111)
                    or path.suffix == ".sh"
                    or content.startswith("#!"),
                )
            )

    return sources


def command_tokens(command: str, registration: Path) -> set[str]:
    """Split a registered hook command into its shell words."""

    lexer = shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True

    try:
        return set(lexer)
    except ValueError as exc:
        raise AgentSyncError(f"Invalid hook command in {registration}: {exc}") from exc


def validate_hook_registration(
    workspace: Workspace, sources: list[HookSource], config: HooksConfig, registration: Path
) -> None:
    """Require every command to run a canonical hook and every hook to be run by a command."""

    references_by_hook: dict[str, set[str]] = {}

    for source in sources:
        canonical_path = source.path.relative_to(workspace.root).as_posix()

        references_by_hook.setdefault(source.relative_path.parts[0], set()).update(
            {
                canonical_path,
                f"./{canonical_path}",
                str(source.path),
                f"$(git rev-parse --show-toplevel)/{canonical_path}",
            }
        )

    registered: set[str] = set()

    for groups in config.hooks.values():
        for group in groups:
            for handler in group.hooks:
                if not isinstance(handler, CommandHook):
                    continue

                tokens = command_tokens(handler.command, registration)
                matched = {hook for hook, references in references_by_hook.items() if tokens & references}

                if not matched:
                    raise AgentSyncError(
                        f"Hook command in {registration} must reference an existing canonical hook file"
                    )

                registered.update(matched)

    missing = sorted(set(references_by_hook) - registered)

    if missing:
        raise AgentSyncError(
            f"Unregistered hooks in {registration}: {', '.join(missing)}. "
            "Register a command referencing an entrypoint in each canonical hook file or folder."
        )


def load_hooks(workspace: Workspace) -> tuple[list[HookSource], HooksConfig | None]:
    """Load hook files and their registration, requiring the two to cover each other."""

    hooks_dir = agents_dir(workspace) / "hooks"

    if hooks_dir.is_symlink():
        raise AgentSyncError(f"Hook sources must be regular files or directories, not symlinks: {hooks_dir}")

    if not hooks_dir.exists():
        return [], None

    if not hooks_dir.is_dir():
        raise AgentSyncError(f"Hook sources must be a directory when present: {hooks_dir}")

    sources = load_hook_files(hooks_dir)
    registration = hooks_dir / "hooks.json"
    config = load_json_model(registration, HooksConfig)

    if config is None:
        if sources:
            raise AgentSyncError(f"Hook sources require canonical event registration in {registration}")

        return sources, None

    validate_hook_registration(workspace, sources, config, registration)

    return sources, config
