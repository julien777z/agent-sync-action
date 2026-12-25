import pytest

from agent_sync.config import ActionConfig


class TestActionConfig:
    """Test that action settings read their environment."""

    @pytest.mark.parametrize(
        ("configured", "expected"),
        [("9.9.9", "9.9.9"), ("", ActionConfig.model_fields["skills_cli_version"].default)],
        ids=["override", "empty"],
    )
    def test_cli_version_setting(
        self, monkeypatch: pytest.MonkeyPatch, configured: str, expected: str
    ) -> None:
        """Test that the CLI version can be set without code changes and keeps its default when empty."""

        monkeypatch.setenv("AGENT_SYNC_SKILLS_CLI_VERSION", configured)

        assert ActionConfig().skills_cli_version == expected
