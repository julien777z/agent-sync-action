from datetime import timedelta
from typing import Annotated, ClassVar, Final, Literal, Self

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


PROMPT_HOOK_EVENTS: Final[frozenset[HookEvent]] = frozenset(
    {"PreToolUse", "PostToolUse", "UserPromptSubmit", "SubagentStop", "Stop"}
)


class CommandHook(BaseModel):
    """Validate a portable command handler for the supported harnesses."""

    model_config = ConfigDict(extra="forbid", strict=True)

    runs_in: ClassVar[HarnessAdapter[bool]] = HarnessAdapter(claude=True, cursor=True, codex=True)

    type: Literal["command"]
    command: str = Field(min_length=1)
    timeout: int | None = Field(default=None, gt=0, le=2**64 - 1)
    protocol: Literal["shared"] | None = None


class PromptHook(BaseModel):
    """Validate a handler whose prompt a harness's own model evaluates, for the harnesses that run one."""

    model_config = ConfigDict(extra="forbid", strict=True)

    runs_in: ClassVar[HarnessAdapter[bool]] = HarnessAdapter(claude=True, cursor=False, codex=False)

    type: Literal["prompt"]
    prompt: str = Field(min_length=1)
    model: str | None = Field(default=None, min_length=1)
    timeout: int | None = Field(default=None, gt=0, le=2**64 - 1)


type HookHandler = Annotated[CommandHook | PromptHook, Field(discriminator="type")]


class HookMatcher(BaseModel):
    """Validate an event's matcher group and command handlers."""

    model_config = ConfigDict(extra="forbid", strict=True)

    matcher: str | None = None
    hooks: list[HookHandler] = Field(min_length=1)


class HooksConfig(BaseModel):
    """Validate shared lifecycle registration for Claude Code, Cursor and Codex."""

    model_config = ConfigDict(extra="forbid", strict=True)

    description: str | None = None
    approved: bool = False
    hooks: dict[HookEvent, list[HookMatcher]]

    @model_validator(mode="after")
    def validate_prompt_events(self) -> Self:
        """Register prompt handlers only on events whose harnesses evaluate prompts."""

        misplaced = sorted(
            event
            for event, groups in self.hooks.items()
            if event not in PROMPT_HOOK_EVENTS
            for group in groups
            if any(isinstance(handler, PromptHook) for handler in group.hooks)
        )

        if misplaced:
            raise ValueError(f"Prompt hooks cannot handle {', '.join(misplaced)}")

        return self

    def for_harness(self, harness: Harness) -> Self:
        """Return a copy of the registration one harness runs, without handlers it cannot run or groups left empty."""

        copy = self.model_copy(deep=True)
        groups = {
            event: [
                group.model_copy(update={"hooks": handlers})
                for group in event_groups
                if (handlers := [handler for handler in group.hooks if handler.runs_in.for_harness(harness)])
            ]
            for event, event_groups in copy.hooks.items()
        }

        return copy.model_copy(update={"hooks": {event: kept for event, kept in groups.items() if kept}})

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
