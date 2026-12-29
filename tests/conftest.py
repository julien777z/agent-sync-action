from collections.abc import Iterator

import pytest

pytest_plugins = [
    "tests.fixtures.codex",
    "tests.fixtures.github",
    "tests.fixtures.skills_cli",
    "tests.fixtures.sync_checkout",
    "tests.fixtures.workspace",
]


@pytest.fixture(scope="session", autouse=True)
def git_identity(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Replace the developer's git configuration with one synthetic commit identity."""

    config = tmp_path_factory.mktemp("git") / "config"
    config.write_text("[user]\n\tname = Upstream\n\temail = upstream@example.invalid\n")

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))

        yield
