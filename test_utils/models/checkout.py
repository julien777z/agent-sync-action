from pathlib import Path

from pydantic import BaseModel, ConfigDict

from agent_sync.models.workspace import Workspace


class RacingSyncCheckout(BaseModel):
    """A checkout whose remote gains competing commits just before each of its next pushes."""

    model_config = ConfigDict(frozen=True)

    workspace: Workspace
    remote: Path
    racer: Path
    races: Path
