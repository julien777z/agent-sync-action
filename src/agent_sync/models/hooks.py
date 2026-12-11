from datetime import timedelta
from typing import Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent_sync.models.output import Harness, HarnessAdapter

type HookEvent = Literal[
    "SessionStart",
    "SessionEnd",
    "PreToolUse",
    "PostToolUse",
    "PreCompact",
    "UserPromptSubmit",
    "SubagentStop",
    "Stop",
]

LONGEST_SESSION_END_TIMEOUTS: Final[HarnessAdapter[timedelta | None]] = HarnessAdapter(
    claude=None, cursor=None, codex=timedelta(seconds=3)
)


class CommandHook(BaseModel):
    """Validate a portable command handler for the supported harnesses."""

    model_config = ConfigDict(extra="forbid", strict=True)

    type: Literal["command"]
    command: str = Field(min_length=1)
    timeout: int | None = Field(default=None, gt=0, le=2**64 - 1)
    protocol: Literal["shared"] | None = None


class HookMatcher(BaseModel):
    """Validate an event's matcher group and command handlers."""

    model_config = ConfigDict(extra="forbid", strict=True)

    matcher: str | None = None
    hooks: list[CommandHook] = Field(min_length=1)


class HooksConfig(BaseModel):
    """Validate shared lifecycle registration for Claude Code, Cursor and Codex."""

    model_config = ConfigDict(extra="forbid", strict=True)

    description: str | None = None
    approved: bool = False
    hooks: dict[HookEvent, list[HookMatcher]]

    @model_validator(mode="after")
    def validate_session_end_timeout(self) -> Self:
        """Keep SessionEnd handlers within the shortest timeout any harness supports."""

        longest = min(
            (
                longest
                for harness in Harness
                if (longest := LONGEST_SESSION_END_TIMEOUTS.for_harness(harness)) is not None
            ),
            default=None,
        )

        if longest is None:
            return self

        for group in self.hooks.get("SessionEnd", []):
            for handler in group.hooks:
                if handler.timeout is not None and timedelta(seconds=handler.timeout) > longest:
                    raise ValueError(
                        f"SessionEnd hook timeouts cannot exceed {longest.total_seconds():g} seconds"
                    )

        return self
