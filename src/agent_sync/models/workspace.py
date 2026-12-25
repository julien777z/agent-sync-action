from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from agent_sync.models.settings import COMMAND_PERMISSIONS_FILENAME
from agent_sync.utils import escapes_base_directory


class Workspace(BaseModel):
    """Describe one repository and its canonical agent source directory."""

    model_config = ConfigDict(frozen=True)

    root: Path
    agents_dirname: str = Field(min_length=1)
    output_dirname: str

    @field_validator("agents_dirname", "output_dirname")
    @classmethod
    def validate_inside_repository(cls, value: str) -> str:
        """Require the source and output directories to stay inside the repository."""

        if escapes_base_directory(Path(value)):
            raise ValueError("Directory must be a relative path inside the repository")

        return value

    @model_validator(mode="after")
    def validate_output_avoids_read_sources(self) -> Self:
        """Require generated harness trees to sit outside every directory the run reads."""

        if not self.output_dirname:
            return self

        output = Path(self.output_dirname)
        enclosing = {output, *output.parents}
        source_names = (
            "skills",
            "agents",
            "rules",
            "hooks",
            "settings",
            "models",
            "resources",
            COMMAND_PERMISSIONS_FILENAME,
        )

        if enclosing & {Path(self.agents_dirname) / name for name in source_names}:
            raise ValueError("Generated output directory must sit outside the directories a run reads")

        return self
