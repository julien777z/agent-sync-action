from pydantic_settings import BaseSettings, SettingsConfigDict


class ActionConfig(BaseSettings):
    """Load runtime settings from typed defaults or environment overrides."""

    model_config = SettingsConfigDict(
        env_prefix="AGENT_SYNC_",
        env_ignore_empty=True,
        extra="ignore",
        frozen=True,
    )

    skills_cli_version: str = "1.12.2"
