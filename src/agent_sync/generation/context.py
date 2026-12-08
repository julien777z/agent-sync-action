import logging
from pathlib import Path
from shlex import shlex

from pydantic import BaseModel

from agent_sync.document import parse_markdown
from agent_sync.generation.instructions import render_instructions
from agent_sync.models.document import (
    AgentFrontMatter,
    RuleFrontMatter,
    SkillFrontMatter,
)
from agent_sync.models.generation import (
    AgentSource,
    GenerationContext,
    HookSource,
    RuleSource,
    SkillSource,
)
from agent_sync.models.settings import SourceConfig, Workspace
from agent_sync.models.hooks import HooksConfig
from agent_sync.skills import discover_skill_directories, reached_through_link
from agent_sync.utils import AgentSyncError, load_json_model, validate_slug
from agent_sync.workspace import agents_dir, read_optional_text

logger: logging.Logger = logging.getLogger(__name__)


def load_generation_context(
    workspace: Workspace,
    source_config: SourceConfig,
) -> GenerationContext:
    """Read and validate every generation source once."""

    hooks, hook_config = load_hooks(workspace)
    rules = load_rules(workspace)
    instructions = render_instructions(
        workspace,
        rules,
        load_root_instructions(workspace, "global.md"),
        load_root_instructions(workspace, "project.md"),
    )

    return GenerationContext(
        workspace=workspace,
        source_config=source_config,
        skills=tuple(load_skills(workspace)),
        agents=tuple(load_agents(workspace)),
        rules=tuple(rules),
        hooks=tuple(hooks),
        hook_config=hook_config,
        instructions=instructions,
    )


def load_root_instructions(workspace: Workspace, filename: str) -> str:
    """Read optional root guidance without its front matter."""

    path = agents_dir(workspace) / filename
    content = read_optional_text(path)

    if content is None:
        return ""

    _, body = parse_markdown(content, AgentFrontMatter, str(path))

    return body


def load_skills(workspace: Workspace) -> list[SkillSource]:
    """Load validated skill directories, which may be grouped in folders."""

    skills_dir = agents_dir(workspace) / "skills"

    if not skills_dir.exists():
        return []

    sources: list[SkillSource] = []
    directories_by_slug: dict[str, list[Path]] = {}

    for directory in discover_skill_directories(skills_dir):
        directories_by_slug.setdefault(validate_slug(directory.name, directory), []).append(directory)

    for slug, directories in directories_by_slug.items():
        if len(directories) > 1:
            listed = ", ".join(str(directory) for directory in directories)

            # One linked tree gaining a name another tree has must not stop every other skill mirroring.
            if any(reached_through_link(skills_dir, directory) for directory in directories):
                logger.warning(
                    "Skipping skill %r, defined more than once through linked folders: %s", slug, listed
                )

                continue

            raise AgentSyncError(
                f"Skill {slug!r} is defined twice, in {listed}; a grouping folder does not namespace a skill"
            )

        directory = directories[0]
        forbidden_metadata = directory / "agents/openai.yaml"

        if forbidden_metadata.exists() or forbidden_metadata.is_symlink():
            raise AgentSyncError(f"Repository skills cannot contain {forbidden_metadata}")

        path = directory / "SKILL.md"
        content = path.read_text(encoding="utf-8")
        front_matter, _ = parse_markdown(content, SkillFrontMatter, str(path))

        if front_matter.name != slug:
            raise AgentSyncError(
                f"Skill {path} must use directory name {slug!r} "
                f"as its front matter name, not {front_matter.name!r}"
            )

        sources.append(
            SkillSource(
                slug=slug,
                path=path,
                directory=directory,
                front_matter=front_matter,
            )
        )

    return sources


def load_agents(workspace: Workspace) -> list[AgentSource]:
    """Load parsed agent documents."""

    return [
        AgentSource(slug=slug, path=path, front_matter=front_matter, body=body)
        for path, slug, front_matter, body in load_markdown_sources(
            workspace,
            "agents",
            AgentFrontMatter,
        )
    ]


def load_rules(workspace: Workspace) -> list[RuleSource]:
    """Load parsed rule documents."""

    return [
        RuleSource(slug=slug, path=path, front_matter=front_matter, body=body)
        for path, slug, front_matter, body in load_markdown_sources(
            workspace,
            "rules",
            RuleFrontMatter,
        )
    ]


def load_hooks(workspace: Workspace) -> tuple[list[HookSource], HooksConfig | None]:
    """Load hook files and require canonical registration for every hook."""

    hooks_dir = agents_dir(workspace) / "hooks"

    if hooks_dir.is_symlink():
        raise AgentSyncError(f"Hook sources must be regular files or directories, not symlinks: {hooks_dir}")

    if not hooks_dir.exists():
        return [], None

    if not hooks_dir.is_dir():
        raise AgentSyncError(f"Hook sources must be a directory when present: {hooks_dir}")

    sources: list[HookSource] = []

    for path in sorted(hooks_dir.rglob("*")):
        if path.is_symlink():
            raise AgentSyncError(f"Hook sources must be regular files or directories, not symlinks: {path}")

        if path == hooks_dir / "hooks.json":
            continue

        relative_path = path.relative_to(hooks_dir)

        if "__pycache__" in relative_path.parts or path.suffix in {".pyc", ".pyo"}:
            continue

        if not path.is_file():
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

    registration = hooks_dir / "hooks.json"
    config = load_json_model(registration, HooksConfig)

    if sources and config is None:
        raise AgentSyncError(f"Hook sources require canonical event registration in {registration}")

    if config is not None:
        sources_by_hook: dict[str, set[str]] = {}

        for source in sources:
            canonical_path = source.path.relative_to(workspace.root).as_posix()
            hook_name = source.relative_path.parts[0]

            sources_by_hook.setdefault(hook_name, set()).update(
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
                    lexer = shlex(handler.command, posix=True, punctuation_chars=True)
                    lexer.whitespace_split = True

                    try:
                        tokens = set(lexer)
                    except ValueError as exc:
                        raise AgentSyncError(f"Invalid hook command in {registration}: {exc}") from exc

                    matched_hooks = {
                        hook_name for hook_name, references in sources_by_hook.items() if tokens & references
                    }

                    if not matched_hooks:
                        raise AgentSyncError(
                            f"Hook command in {registration} must reference an existing canonical hook file"
                        )

                    registered.update(matched_hooks)

        missing = sorted(set(sources_by_hook) - registered)

        if missing:
            raise AgentSyncError(
                f"Unregistered hooks in {registration}: {', '.join(missing)}. "
                "Register a command referencing an entrypoint in each canonical hook file or folder."
            )

    return sources, config


def load_markdown_sources[T: BaseModel](
    workspace: Workspace,
    directory_name: str,
    model: type[T],
) -> list[tuple[Path, str, T, str]]:
    """Load typed Markdown documents from one source directory."""

    directory = agents_dir(workspace) / directory_name

    if not directory.exists():
        return []

    sources: list[tuple[Path, str, T, str]] = []

    for path in sorted(directory.glob("*.md")):
        if path.name == "README.md":
            continue

        slug = validate_slug(path.stem, path)
        content = read_optional_text(path)

        if content is not None:
            front_matter, body = parse_markdown(content, model, str(path))
            sources.append((path, slug, front_matter, body))

    return sources
