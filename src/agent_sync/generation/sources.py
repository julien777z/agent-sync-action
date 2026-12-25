import logging
from pathlib import Path
from typing import Final

from pydantic import BaseModel

from agent_sync.document import parse_markdown, read_skill_document
from agent_sync.generation.hook_sources import load_hooks
from agent_sync.generation.instructions import render_instructions
from agent_sync.models.document import AgentFrontMatter, RuleFrontMatter
from agent_sync.models.generation import AgentSource, GenerationContext, RuleSource, SkillSource
from agent_sync.models.output import Harness, HarnessAdapter
from agent_sync.models.settings import (
    COMMAND_PERMISSIONS_FILENAME,
    AgentModelOverride,
    ClaudeSettings,
    CodexSettings,
    CommandPermissions,
    HarnessSettings,
    PlatformSettings,
    SkillScriptCommand,
    SourceConfig,
)
from agent_sync.models.workspace import Workspace
from agent_sync.skill_tree import discover_skill_directories, reached_through_link
from agent_sync.utils import (
    AgentSyncError,
    load_json_model,
    load_optional_json_model,
    read_source_text,
    validate_slug,
)
from agent_sync.workspace import SKILLS_DIRNAME, agents_dir, models_dir, settings_dir

logger = logging.getLogger(__name__)

HARNESS_SETTINGS_MODELS: Final[
    HarnessAdapter[type[ClaudeSettings] | type[CodexSettings] | type[PlatformSettings]]
] = HarnessAdapter(claude=ClaudeSettings, cursor=PlatformSettings, codex=CodexSettings)


def load_harness_settings(workspace: Workspace) -> dict[Harness, HarnessSettings]:
    """Load each harness's canonical settings file with that harness's settings model."""

    settings: dict[Harness, HarnessSettings] = {}

    if not settings_dir(workspace).exists():
        return settings

    for path in sorted(settings_dir(workspace).glob("*.json")):
        try:
            harness = Harness(path.stem)
        except ValueError as exc:
            raise AgentSyncError(f"Unsupported harness settings file: {path}") from exc

        settings[harness] = load_json_model(path, HARNESS_SETTINGS_MODELS.for_harness(harness))

    return settings


def load_model_overrides(workspace: Workspace) -> dict[str, AgentModelOverride]:
    """Load the per-agent model overrides, keyed by agent slug."""

    overrides: dict[str, AgentModelOverride] = {}

    if not models_dir(workspace).exists():
        return overrides

    for path in sorted(models_dir(workspace).glob("*.json")):
        overrides[validate_slug(path.stem, path)] = load_json_model(path, AgentModelOverride)

    return overrides


def load_source_config(workspace: Workspace) -> SourceConfig:
    """Load harness settings, agent model overrides and shared command permissions."""

    return SourceConfig(
        settings=load_harness_settings(workspace),
        model_overrides=load_model_overrides(workspace),
        permissions=load_optional_json_model(
            agents_dir(workspace) / COMMAND_PERMISSIONS_FILENAME, CommandPermissions
        ),
    )


def load_root_rule(workspace: Workspace, filename: str) -> RuleSource | None:
    """Read one optional root guidance file as a rule."""

    path = agents_dir(workspace) / filename

    if not path.exists(follow_symlinks=False):
        return None

    front_matter, body = parse_markdown(read_source_text(path), RuleFrontMatter, str(path))

    return RuleSource(slug=path.stem, path=path, front_matter=front_matter, body=body)


def load_skill(slug: str, directory: Path) -> SkillSource:
    """Validate one canonical skill directory and its SKILL.md."""

    forbidden_metadata = directory / "agents/openai.yaml"

    if forbidden_metadata.exists(follow_symlinks=False):
        raise AgentSyncError(f"Repository skills cannot contain {forbidden_metadata}")

    path = directory / "SKILL.md"
    front_matter, _ = read_skill_document(path)

    if front_matter.name != slug:
        raise AgentSyncError(
            f"Skill {path} must use directory name {slug!r} as its front matter name, not {front_matter.name!r}"
        )

    return SkillSource(slug=slug, directory=directory)


def load_skills(workspace: Workspace) -> list[SkillSource]:
    """Load every skill under the canonical skills tree, which may group them in folders."""

    skills_dir = agents_dir(workspace) / SKILLS_DIRNAME

    if not skills_dir.exists():
        return []

    directories_by_slug: dict[str, list[Path]] = {}

    for directory in discover_skill_directories(skills_dir):
        directories_by_slug.setdefault(validate_slug(directory.name, directory), []).append(directory)

    sources: list[SkillSource] = []

    for slug, directories in directories_by_slug.items():
        if len(directories) == 1:
            sources.append(load_skill(slug, directories[0]))

            continue

        listed = ", ".join(str(directory) for directory in directories)

        # One linked tree gaining a name another tree has must not stop every other skill mirroring.
        if not any(reached_through_link(skills_dir, directory) for directory in directories):
            raise AgentSyncError(
                f"Skill {slug!r} is defined twice, in {listed}; a grouping folder does not namespace a skill"
            )

        logger.warning("Skipping skill %r, defined more than once through linked folders: %s", slug, listed)

    return sources


def validate_skill_script(entry: SkillScriptCommand, skills: tuple[SkillSource, ...]) -> None:
    """Reject a skill-script entry naming no file inside a mirrored skill."""

    source = next((skill for skill in skills if skill.slug == entry.skill), None)

    if source is None:
        raise AgentSyncError(
            f"{COMMAND_PERMISSIONS_FILENAME} names skill {entry.skill!r}, which is not mirrored"
        )

    skill_directory = source.directory.resolve()
    script = (source.directory / entry.script).resolve()

    if skill_directory not in script.parents or not script.is_file():
        raise AgentSyncError(
            f"{COMMAND_PERMISSIONS_FILENAME} names {entry.script!r}, which is not a file in skill {entry.skill!r}"
        )

    if not entry.interpreter and not script.stat().st_mode & 0o111:
        raise AgentSyncError(
            f"{COMMAND_PERMISSIONS_FILENAME} runs {entry.script!r} of skill {entry.skill!r} directly, "
            "but it is not executable; name its interpreter"
        )


def load_markdown_sources[T: BaseModel](
    workspace: Workspace, directory_name: str, model: type[T]
) -> list[tuple[Path, str, T, str]]:
    """Load typed Markdown documents from one source directory, skipping its README."""

    directory = agents_dir(workspace) / directory_name

    if not directory.exists():
        return []

    sources: list[tuple[Path, str, T, str]] = []

    for path in sorted(directory.glob("*.md")):
        if path.name == "README.md":
            continue

        slug = validate_slug(path.stem, path)
        front_matter, body = parse_markdown(read_source_text(path), model, str(path))
        sources.append((path, slug, front_matter, body))

    return sources


def load_generation_context(workspace: Workspace) -> GenerationContext:
    """Read and validate every canonical source a generation run uses."""

    source_config = load_source_config(workspace)
    hooks, hook_config = load_hooks(workspace)
    skills = tuple(load_skills(workspace))

    if source_config.permissions is not None:
        for entry in source_config.permissions.skill_scripts:
            validate_skill_script(entry, skills)

    agents = [
        AgentSource(slug=slug, front_matter=front_matter, body=body)
        for _, slug, front_matter, body in load_markdown_sources(workspace, "agents", AgentFrontMatter)
    ]

    rules = [
        RuleSource(slug=slug, path=path, front_matter=front_matter, body=body)
        for path, slug, front_matter, body in load_markdown_sources(workspace, "rules", RuleFrontMatter)
    ]

    global_rule = load_root_rule(workspace, "global.md")
    project_rule = load_root_rule(workspace, "project.md")
    instructions = render_instructions(
        workspace, rules, global_rule, project_rule.body if project_rule else ""
    )

    return GenerationContext(
        workspace=workspace,
        source_config=source_config,
        skills=skills,
        agents=tuple(agents),
        rules=tuple(rules),
        global_rule=global_rule,
        hooks=tuple(hooks),
        hook_config=hook_config,
        instructions=instructions,
    )
