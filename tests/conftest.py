import importlib.util
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
from pydantic import BaseModel, ConfigDict

from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.workspace import agents_dir
from tests.factories import (
    RuleFrontMatterFactory,
    commit_files,
    install_executable,
    materialize_rule,
)


@pytest.fixture(scope="session", autouse=True)
def git_identity(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Replace the developer's git configuration with one synthetic commit identity."""

    config = tmp_path_factory.mktemp("git") / "config"
    config.write_text("[user]\n\tname = Upstream\n\temail = upstream@example.invalid\n")

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

        yield


def create_workspace(root: Path, output_dirname: str = "") -> Workspace:
    """Create one synthetic consumer workspace with its canonical source directory."""

    resolved = Workspace(root=root, agents_dirname=".agents", output_dirname=output_dirname)
    agents_dir(resolved).mkdir()

    return resolved


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    """Create an isolated synthetic consumer workspace."""

    return create_workspace(tmp_path)


@pytest.fixture
def repository(workspace: Workspace) -> Workspace:
    """Make the synthetic consumer workspace a git repository."""

    subprocess.run(["git", "init", "--quiet"], cwd=workspace.root, check=True)

    return workspace


@pytest.fixture
def relocated_workspace(tmp_path: Path) -> Workspace:
    """Create a workspace whose generated harness trees live under a nested directory."""

    return create_workspace(tmp_path, ".agents/.auto_generated")


@pytest.fixture
def fake_codex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Install a Codex app-server double on PATH, with a Codex home that does not exist yet."""

    bin_dir = tmp_path / "bin"
    install_executable(bin_dir / "codex", "codex.py")

    codex_home = tmp_path / "codex-home"

    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    return codex_home


@pytest.fixture
def fake_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Install a GitHub CLI double on PATH whose pull requests live in the returned JSON file."""

    pull_requests = tmp_path / "pull-requests.json"
    pull_requests.write_text("[]")

    bin_dir = tmp_path / "gh-bin"
    install_executable(bin_dir / "gh", "gh.py")

    monkeypatch.setenv("FAKE_GH_PULL_REQUESTS", str(pull_requests))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    return pull_requests


@pytest.fixture
def served_github(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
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


class GitHubUpstream(BaseModel):
    """A local repository served in place of one GitHub repository, pinned at one commit."""

    model_config = ConfigDict(frozen=True)

    repository: str
    revision: str
    directory: Path


@pytest.fixture
def github_upstream(served_github: Path) -> GitHubUpstream:
    """Serve a committed local repository in place of one GitHub repository."""

    upstream = served_github / "example" / "skills.git"
    upstream.mkdir(parents=True)
    subprocess.run(["git", "init", "--quiet"], cwd=upstream, check=True)

    revision = commit_files(
        upstream, {"SKILL.md": "---\nname: example\n---\n", "LICENSE": "Example license\n"}, "init"
    )

    return GitHubUpstream(repository="example/skills", revision=revision, directory=upstream)


class RacingSyncCheckout(BaseModel):
    """A checkout whose remote gains competing commits just before each of its next pushes."""

    model_config = ConfigDict(frozen=True)

    workspace: Workspace
    remote: Path
    racer: Path
    races: Path


@pytest.fixture
def persist_script() -> ModuleType:
    """Load the checked-in persistence script as a module."""

    script = Path(".github/scripts/persist_changes.py").resolve()
    spec = importlib.util.spec_from_file_location("persist_changes", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    return module


@pytest.fixture
def racing_sync_checkout(
    tmp_path: Path, served_github: Path, monkeypatch: pytest.MonkeyPatch
) -> RacingSyncCheckout:
    """Create a synced checkout, with mirrored output to persist, whose GitHub remote another clone pushes to."""

    remote = served_github / f"{os.environ['GITHUB_REPOSITORY']}.git"
    remote.mkdir(parents=True)
    subprocess.run(["git", "init", "--quiet", "--bare", "--initial-branch=main"], cwd=remote, check=True)

    checkout = tmp_path / "checkout"
    subprocess.run(["git", "clone", "--quiet", str(remote), str(checkout)], check=True)

    workspace = create_workspace(checkout, "generated")
    materialize_rule(
        agents_dir(workspace) / "rules/sample.md", RuleFrontMatterFactory.build(always_apply=False)
    )

    commit_files(checkout, {}, "initial")
    subprocess.run(["git", "push", "--quiet", "origin", "HEAD:main"], cwd=checkout, check=True)

    racer = tmp_path / "racer"
    identity = ("-c", "user.name=Racer", "-c", "user.email=racer@example.invalid")
    subprocess.run(["git", "clone", "--quiet", *identity, str(remote), str(racer)], check=True)

    races = tmp_path / "races"
    races.write_text("0")

    install_executable(checkout / ".git/hooks/pre-push", "pre_push.py")
    monkeypatch.setenv("RACES_FILE", str(races))
    monkeypatch.setenv("RACER_CLONE", str(racer))

    mirror_harnesses(workspace, dry_run=False)

    return RacingSyncCheckout(workspace=workspace, remote=remote, racer=racer, races=races)
