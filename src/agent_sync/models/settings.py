import json
import tomllib
from typing import Annotated, Final, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from agent_sync.models.output import Harness, HarnessAdapter
from agent_sync.utils import (
    SAFE_SLUG_PATTERN,
    AgentSyncError,
    ensure_trailing_newline,
)

COMMAND_PERMISSIONS_FILENAME: Final[str] = "permissions.json"


class PlatformSettings(BaseModel):
    """Validate harness settings whose extra keys are mirrored unchanged."""

    model_config = ConfigDict(extra="allow", strict=True)

    model: str | None = None


class ClaudePermissions(BaseModel):
    """Validate native Claude rule lists while preserving other permission settings."""

    model_config = ConfigDict(extra="allow", strict=True)

    allow: list[str] = Field(default_factory=list)
    ask: list[str] = Field(default_factory=list)
    deny: list[str] = Field(default_factory=list)


class ClaudeSettings(PlatformSettings):
    """Validate Claude Code settings consumed by the generator."""

    permissions: ClaudePermissions = Field(default_factory=ClaudePermissions)


class CodexSettings(BaseModel):
    """Validate source settings for generated Codex project configuration."""

    model_config = ConfigDict(extra="forbid", strict=True)

    model: str | None = None
    project_doc_max_bytes: int | None = None
    features: dict[str, bool] = Field(default_factory=dict)

    def render_toml(self, notice: str) -> str:
        """Render validated Codex settings with the supplied generated-file notice."""

        lines = [f"# {notice}"]

        if self.model:
            lines.append(f"model = {json.dumps(self.model, ensure_ascii=False)}")

        if self.project_doc_max_bytes is not None:
            lines.append(f"project_doc_max_bytes = {self.project_doc_max_bytes}")

        if self.features:
            lines.append("")
            lines.append("[features]")
            lines.extend(
                f"{json.dumps(name, ensure_ascii=False)} = {json.dumps(enabled)}"
                for name, enabled in self.features.items()
            )

        rendered = ensure_trailing_newline("\n".join(lines))

        try:
            tomllib.loads(rendered)
        except tomllib.TOMLDecodeError as exc:
            raise AgentSyncError(f"Generated .codex/config.toml is invalid TOML: {exc}") from exc

        return rendered


class AgentModelOverride(HarnessAdapter[str | None]):
    """Validate one agent's per-harness model overrides, each optional."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    claude: str | None = None
    cursor: str | None = None
    codex: str | None = None


COMMAND_TOKEN_PATTERN: Final[str] = r"^[a-zA-Z0-9_.:/-]+$"

type CommandToken = Annotated[str, StringConstraints(pattern=COMMAND_TOKEN_PATTERN)]
type CommandPrefix = Annotated[list[CommandToken], Field(min_length=1)]
type CommandDecision = Literal["allow", "ask", "deny"]

NATIVE_COMMAND_DECISIONS: Final[dict[CommandDecision, HarnessAdapter[str | None]]] = {
    "allow": HarnessAdapter(claude="allow", cursor=None, codex="allow"),
    "ask": HarnessAdapter(claude="ask", cursor=None, codex="prompt"),
    "deny": HarnessAdapter(claude="deny", cursor=None, codex="forbidden"),
}


class SkillScriptCommand(BaseModel):
    """Validate a command that runs one script from a mirrored skill, by its path inside the skill."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    skill: Annotated[str, StringConstraints(pattern=SAFE_SLUG_PATTERN.pattern)]
    script: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_.-]+(/[a-zA-Z0-9_.-]+)*$")]
    interpreter: list[CommandToken] = Field(default_factory=list[CommandToken])
    arguments: list[CommandToken] = Field(default_factory=list[CommandToken])

    @field_validator("script")
    @classmethod
    def reject_dot_segments(cls, script: str) -> str:
        """Require the script path to be written without '.' or '..' segments."""

        if {".", ".."} & set(script.split("/")):
            raise ValueError("A skill script path cannot contain '.' or '..' segments")

        return script

    def command(self, installed_script: str) -> list[str]:
        """Return the argument prefix that runs this script from its installed path."""

        return [*self.interpreter, installed_script, *self.arguments]


type CommandEntry = CommandPrefix | SkillScriptCommand


class CommandPermissions(BaseModel):
    """Validate portable shell command rules."""

    model_config = ConfigDict(extra="forbid", strict=True)

    allow: list[CommandEntry] = Field(default_factory=list[CommandEntry])
    ask: list[CommandPrefix] = Field(default_factory=list[CommandPrefix])
    deny: list[CommandPrefix] = Field(default_factory=list[CommandPrefix])

    @field_validator("ask", "deny", mode="before")
    @classmethod
    def reject_skill_scripts(cls, entries: object) -> object:
        """Reject skill-script entries outside allow, where no harness can enforce them."""

        if not isinstance(entries, list):
            return entries

        items = cast("list[object]", entries)

        if any(isinstance(item, dict) for item in items):
            raise ValueError("Skill-script entries belong in allow; ask and deny take command prefixes only")

        return items

    @field_validator("allow", "ask", "deny")
    @classmethod
    def validate_unique_prefixes(cls, entries: list[CommandEntry]) -> list[CommandEntry]:
        """Reject duplicate entries within one decision."""

        keys = {tuple(entry) if isinstance(entry, list) else entry.model_dump_json() for entry in entries}

        if len(keys) != len(entries):
            raise ValueError("Command entries must be unique per decision")

        return entries

    def entries(self, decision: CommandDecision) -> list[CommandEntry]:
        """Return one decision's entries."""

        entries: list[CommandEntry] = getattr(self, decision)

        return entries

    @property
    def skill_scripts(self) -> list[SkillScriptCommand]:
        """Return every allowed entry that names a skill's script."""

        return [entry for entry in self.allow if isinstance(entry, SkillScriptCommand)]


class SourceConfig(BaseModel):
    """Hold all validated source settings and model overrides."""

    model_config = ConfigDict(frozen=True)

    settings: dict[Harness, ClaudeSettings | CodexSettings | PlatformSettings]
    model_overrides: dict[str, AgentModelOverride]
    permissions: CommandPermissions | None = None
