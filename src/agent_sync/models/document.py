from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    RootModel,
    field_validator,
    model_validator,
)


class FrontMatterValues(RootModel[dict[str, JsonValue]]):
    """Validate recursive YAML values supported by front matter."""


class SkillFrontMatter(BaseModel):
    """Validate required canonical skill metadata."""

    model_config = ConfigDict(extra="allow", strict=True)

    name: str
    description: str
    disable_model_invocation: bool = Field(
        default=False,
        alias="disable-model-invocation",
        exclude_if=lambda value: not value,
    )
    metadata: dict[str, JsonValue] | None = None
    short_description: str | None = None

    @field_validator("name", "description")
    @classmethod
    def validate_nonempty_metadata(cls, value: str) -> str:
        """Reject canonical skill metadata containing only whitespace."""

        if not value.strip():
            raise ValueError("Skill metadata must not be empty")

        return value


class AgentFrontMatter(BaseModel):
    """Validate recognized canonical agent metadata."""

    model_config = ConfigDict(extra="allow", strict=True)

    name: str | None = None
    description: str | None = None
    tools: str | None = None
    model: str | None = None


class RuleFrontMatter(BaseModel):
    """Validate recognized canonical rule metadata."""

    model_config = ConfigDict(extra="allow", strict=True)

    description: str | None = None
    paths: str | list[str] | None = None
    always_apply: bool = Field(default=True, alias="alwaysApply")
    starlark: str | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_native_scope_key(cls, values: dict[str, JsonValue]) -> dict[str, JsonValue]:
        """Reject Cursor's scope key, which would otherwise leave the rule unscoped."""

        if "globs" in values:
            raise ValueError("Scope a rule with 'paths', not 'globs'")

        return values

    @property
    def scope_patterns(self) -> list[str]:
        """Return the file patterns this rule is scoped to."""

        if self.paths is None:
            return []

        return [self.paths] if isinstance(self.paths, str) else self.paths
