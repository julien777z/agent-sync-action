import os
import subprocess
from pathlib import Path

import pytest

from agent_sync.reconciliation import mirror_harnesses
from agent_sync.workspace import agents_dir
from test_utils.factories import RuleFrontMatterFactory
from test_utils.models.checkout import RacingSyncCheckout
from tests.utils.programs import install_executable
from tests.utils.repositories import commit_files
from tests.utils.sources import create_workspace, materialize_rule


@pytest.fixture
def racing_sync_checkout(
    tmp_path: Path, github_remotes: Path, monkeypatch: pytest.MonkeyPatch
) -> RacingSyncCheckout:
    """Create a synced checkout, with mirrored output to persist, whose GitHub remote another clone pushes to."""

    remote = github_remotes / f"{os.environ['GITHUB_REPOSITORY']}.git"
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
