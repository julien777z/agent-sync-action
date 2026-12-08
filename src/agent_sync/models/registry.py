from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

from agent_sync.utils import SAFE_SLUG_PATTERN, escapes_base_directory


def validate_source_path(value: str) -> str:
    """Keep the selected directory inside the upstream repository."""

    if not value or escapes_base_directory(Path(value)):
        raise ValueError("Resource source_path must be a relative repository path")

    return value


type SourcePath = Annotated[str, AfterValidator(validate_source_path)]


class ExternalSkill(BaseModel):
    """A skills.sh skill to vendor into .agents/skills/[<category>/]<local_name>/."""

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["skill"]
    name: str
    repo: str
    skill: str | None = None
    source_path: SourcePath | None = None
    category: str | None = None
    skill_name_override: str | None = None
    update_on_sync: bool

    @field_validator("name", "skill_name_override")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        """Reject names that would not be a safe skill directory slug."""

        if value is not None and not SAFE_SLUG_PATTERN.fullmatch(value):
            raise ValueError(f"Invalid skill name '{value}' (must match {SAFE_SLUG_PATTERN.pattern})")

        return value

    @field_validator("skill")
    @classmethod
    def validate_skill(cls, value: str | None) -> str | None:
        """Reject upstream skill selectors that are not safe slugs."""

        if value is not None and not SAFE_SLUG_PATTERN.fullmatch(value):
            raise ValueError(f"Invalid upstream skill '{value}' (must match {SAFE_SLUG_PATTERN.pattern})")

        return value

    @field_validator("category")
    @classmethod
    def validate_category(cls, value: str | None) -> str | None:
        """Reject category paths whose segments are not safe slugs."""

        if value is not None and not all(
            SAFE_SLUG_PATTERN.fullmatch(segment) for segment in value.split("/")
        ):
            raise ValueError(
                f"Invalid category '{value}' (each '/'-separated segment must match {SAFE_SLUG_PATTERN.pattern})"
            )

        return value

    @property
    def relative_path(self) -> Path:
        """Return the skill's directory relative to the skills directory."""

        if self.category is None:
            return Path(self.local_name)

        return Path(*self.category.split("/"), self.local_name)

    @property
    def local_name(self) -> str:
        """Return the canonical name used in the vendored skill and harness mirrors."""

        return self.skill_name_override or self.name

    @property
    def upstream_skill(self) -> str:
        """Return the source skill slug, defaulting to the registry name."""

        return self.skill or self.name


class ExternalDirectory(BaseModel):
    """Represent a reference directory to vendor without treating it as a skill."""

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["directory"]
    name: str
    repo: str
    source_path: SourcePath
    update_on_sync: bool

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        """Require a safe local directory name."""

        if not SAFE_SLUG_PATTERN.fullmatch(value):
            raise ValueError(f"Invalid resource name '{value}'")

        return value


class DirectorySourceMarker(BaseModel):
    """Identify the upstream directory that owns one vendored reference collection."""

    model_config = ConfigDict(frozen=True)

    repo: str
    source_path: str


class ResourcesRegistry(BaseModel):
    """Represent the external resource registry."""

    model_config = ConfigDict(extra="forbid", strict=True)

    version: int = 1
    resources: list[ExternalSkill | ExternalDirectory] = Field(
        default_factory=list[ExternalSkill | ExternalDirectory]
    )

    @model_validator(mode="after")
    def validate_unique_names(self) -> Self:
        """Reject duplicate entry names and skill destinations."""

        names = [resource.name for resource in self.resources]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        skill_names = [
            resource.local_name for resource in self.resources if isinstance(resource, ExternalSkill)
        ]
        duplicate_skills = sorted({name for name in skill_names if skill_names.count(name) > 1})

        if duplicate_skills:
            raise ValueError(f"External skill names must be unique: {', '.join(duplicate_skills)}")

        if duplicates:
            raise ValueError(f"External resource names must be unique: {', '.join(duplicates)}")

        skill_paths = [
            resource.relative_path for resource in self.resources if isinstance(resource, ExternalSkill)
        ]

        for index, path in enumerate(skill_paths):
            for other in skill_paths[:index]:
                if path == other or path in other.parents or other in path.parents:
                    raise ValueError(f"External skill destinations overlap: {other} and {path}")

        return self
