import os
from collections import Counter
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Harness(StrEnum):
    """Identify a generated harness layout."""

    CLAUDE_CODE = "claude"
    CURSOR = "cursor"
    CODEX = "codex"

    @property
    def directory(self) -> str:
        """Return this harness's output directory."""

        return f".{self.value}"

    def root(self, output_root: Path) -> Path:
        """Return this harness's configuration root."""

        return output_root / self.directory


class HarnessAdapter[T](BaseModel):
    """Hold what one item does in each harness, None where the harness cannot express it."""

    model_config = ConfigDict(frozen=True)

    claude: T
    cursor: T
    codex: T

    def for_harness(self, harness: Harness) -> T:
        """Return the value this item declares for one harness."""

        value: T = getattr(self, harness.value)

        return value


class ArtifactKind(StrEnum):
    """Identify the canonical artifact represented by a generated output."""

    SKILL = "skill"
    AGENT = "agent"
    RULE = "rule"
    HOOK = "hook"
    SETTING = "setting"
    INSTRUCTIONS = "instructions"


class GeneratedFile(BaseModel):
    """Describe one generated text file."""

    model_config = ConfigDict(frozen=True)

    output_type: Literal["file"] = "file"
    target_path: Path
    content: str
    artifact: ArtifactKind
    source_path: Path
    harness: Harness | None = None
    executable: bool = False


class GeneratedLink(BaseModel):
    """Describe one generated relative symlink."""

    model_config = ConfigDict(frozen=True)

    output_type: Literal["link"] = "link"
    target_path: Path
    link_target: Path
    artifact: ArtifactKind
    source_path: Path
    harness: Harness

    @property
    def relative_target(self) -> str:
        """Return the link's target relative to the directory holding the link."""

        return os.path.relpath(self.link_target, self.target_path.parent)


GeneratedOutput = Annotated[GeneratedFile | GeneratedLink, Field(discriminator="output_type")]


class Manifest(BaseModel):
    """Hold the complete validated set of desired generated outputs."""

    model_config = ConfigDict(frozen=True)

    outputs: list[GeneratedOutput]

    @model_validator(mode="after")
    def validate_unique_targets(self) -> Self:
        """Reject manifests containing more than one owner for a target path."""

        target_counts = Counter(output.target_path for output in self.outputs)
        duplicates = sorted((target for target, count in target_counts.items() if count > 1), key=str)

        if duplicates:
            raise ValueError(f"Duplicate generated targets: {duplicates}")

        return self


class Change(BaseModel):
    """Pair a generated output with the current on-disk representation."""

    model_config = ConfigDict(frozen=True)

    output: GeneratedOutput
    existing: str | None


class ReconciliationPlan(BaseModel):
    """Describe generated changes and stale managed paths."""

    model_config = ConfigDict(frozen=True)

    changes: list[Change]
    stale_paths: list[Path]

    @property
    def is_clean(self) -> bool:
        """Report whether reconciliation would leave the workspace unchanged."""

        return not self.changes and not self.stale_paths
