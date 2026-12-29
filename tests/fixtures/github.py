import os
import subprocess
from pathlib import Path

import pytest

from agent_sync.models.registry import ExternalSkill
from test_utils.factories import ExternalSkillFactory
from test_utils.models.upstream import GitHubUpstream
from tests.utils.programs import install_executable
from tests.utils.repositories import commit_files


@pytest.fixture
def vendored_skill() -> ExternalSkill:
    """Register an upstream skill under a different local name."""

    return ExternalSkillFactory.build(name="local-skill", skill="upstream-skill")


@pytest.fixture
def github_pull_requests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Install a GitHub CLI double on PATH whose pull requests live in the returned JSON file."""

    pull_requests = tmp_path / "pull-requests.json"
    pull_requests.write_text("[]")

    bin_dir = tmp_path / "gh-bin"
    install_executable(bin_dir / "gh", "gh.py")

    monkeypatch.setenv("FAKE_GH_PULL_REQUESTS", str(pull_requests))
    monkeypatch.setenv("PATH", str(bin_dir), prepend=os.pathsep)

    return pull_requests


@pytest.fixture
def github_remotes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Serve local repositories wherever git is asked for a GitHub URL, with or without credentials."""

    served_root = tmp_path / "served"
    served_root.mkdir()
    served_url = f"url.{served_root.as_uri()}/.insteadOf"

    monkeypatch.setenv("GIT_CONFIG_COUNT", "3")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", served_url)
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "https://github.com/")
    monkeypatch.setenv("GIT_CONFIG_KEY_1", served_url)
    monkeypatch.setenv("GIT_CONFIG_VALUE_1", f"https://x-access-token:{os.environ['GH_TOKEN']}@github.com/")
    monkeypatch.setenv("GIT_CONFIG_KEY_2", "protocol.file.allow")
    monkeypatch.setenv("GIT_CONFIG_VALUE_2", "always")

    return served_root


@pytest.fixture
def github_upstream(github_remotes: Path) -> GitHubUpstream:
    """Serve a committed local repository in place of one GitHub repository."""

    upstream = github_remotes / "example" / "skills.git"
    upstream.mkdir(parents=True)
    subprocess.run(["git", "init", "--quiet"], cwd=upstream, check=True)

    revision = commit_files(
        upstream, {"SKILL.md": "---\nname: example\n---\n", "LICENSE": "Example license\n"}, "init"
    )

    return GitHubUpstream(repository="example/skills", revision=revision, directory=upstream)
