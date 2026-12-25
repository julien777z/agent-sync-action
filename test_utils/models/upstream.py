from pathlib import Path

from pydantic import BaseModel, ConfigDict


class GitHubUpstream(BaseModel):
    """A local repository served in place of one GitHub repository, pinned at one commit."""

    model_config = ConfigDict(frozen=True)

    repository: str
    revision: str
    directory: Path
