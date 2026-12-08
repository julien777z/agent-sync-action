from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AppServerMessage(BaseModel):
    """Hold one JSON-lines message from the Codex app server: a response, request or notification."""

    model_config = ConfigDict(frozen=True)

    id: int | str | None = None
    result: object = None
    error: object = None


class ListedHook(BaseModel):
    """Hold one hook registration as the Codex app server lists it."""

    model_config = ConfigDict(frozen=True)

    key: str
    source_path: Path = Field(alias="sourcePath")
    current_hash: str = Field(alias="currentHash")
    trust_status: str = Field(alias="trustStatus")


class HookListingEntry(BaseModel):
    """Hold the hooks Codex loads for one working directory."""

    model_config = ConfigDict(frozen=True)

    hooks: list[ListedHook]


class HookListing(BaseModel):
    """Hold a Codex app-server hook listing."""

    model_config = ConfigDict(frozen=True)

    data: list[HookListingEntry]


class ConfigEdit(BaseModel):
    """Describe one Codex user-configuration edit."""

    model_config = ConfigDict(frozen=True, serialize_by_alias=True)

    key_path: str = Field(alias="keyPath")
    value: dict[str, dict[str, str]]
    merge_strategy: Literal["upsert"] = Field(default="upsert", alias="mergeStrategy")
