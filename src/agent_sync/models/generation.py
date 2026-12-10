from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from agent_sync.models.document import AgentFrontMatter, RuleFrontMatter, SkillFrontMatter
from agent_sync.models.hooks import HooksConfig
from agent_sync.models.output import GeneratedOutput, Harness, PerHarness
from agent_sync.models.settings import SourceConfig
from agent_sync.models.workspace import Workspace


class SkillSource(BaseModel):
    """Hold one validated skill source."""

    model_config = ConfigDict(frozen=True)

    slug: str
    path: Path
    directory: Path
    front_matter: SkillFrontMatter


class AgentSource(BaseModel):
    """Hold one parsed agent source."""

    model_config = ConfigDict(frozen=True)

    slug: str
    path: Path
    front_matter: AgentFrontMatter
    body: str


class RuleSource(BaseModel):
    """Hold one parsed rule source."""

    model_config = ConfigDict(frozen=True)

    slug: str
    path: Path
    front_matter: RuleFrontMatter
    body: str


class HookSource(BaseModel):
    """Hold one hook source and its executable intent."""

    model_config = ConfigDict(frozen=True)

    path: Path
    relative_path: Path
    content: str
    executable: bool


class RuleMirrorFormat(BaseModel):
    """Describe how one harness names and scopes its native rule files."""

    model_config = ConfigDict(frozen=True)

    extension: str
    scope_key: str


class GenerationContext(BaseModel):
    """Hold all immutable inputs for one generation run."""

    model_config = ConfigDict(frozen=True)

    workspace: Workspace
    source_config: SourceConfig
    skills: tuple[SkillSource, ...]
    agents: tuple[AgentSource, ...]
    rules: tuple[RuleSource, ...]
    hooks: tuple[HookSource, ...]
    hook_config: HooksConfig | None = None
    instructions: str
    # Skill scripts render only for one installation whose absolute skills root is known.
    installed_skills_root: Path | None = None


type GenerationHandler = Callable[[GenerationContext, Harness], list[GeneratedOutput]]


class CommandRuleFormat(BaseModel):
    """Describe how one harness writes the shared command rules and which output holds them."""

    model_config = ConfigDict(frozen=True)

    rule: Callable[[list[str], str], str]
    generate: GenerationHandler


class ArtifactRegistration(BaseModel):
    """Describe generation and ownership for one artifact kind."""

    model_config = ConfigDict(frozen=True)

    owned_directory: str | None
    owned_files: PerHarness[tuple[str, ...]]
    handlers: PerHarness[GenerationHandler | None]
