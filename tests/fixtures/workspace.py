import subprocess
from pathlib import Path

import pytest

from agent_sync.models.workspace import Workspace
from tests.utils.sources import create_workspace


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    """Create an isolated synthetic consumer workspace."""

    return create_workspace(tmp_path)


@pytest.fixture
def git_workspace(workspace: Workspace) -> Workspace:
    """Make the synthetic consumer workspace a git repository."""

    subprocess.run(["git", "init", "--quiet"], cwd=workspace.root, check=True)

    return workspace
