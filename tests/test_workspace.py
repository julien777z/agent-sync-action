from pathlib import Path

import pytest

from agent_sync.utils import AgentSyncError
from agent_sync.workspace import delete_path
from tests.utils.sources import create_workspace


class TestWorkspace:
    """Test that workspace paths are changed only inside the repository."""

    def test_refuses_to_delete_through_a_linked_ancestor(self, tmp_path: Path) -> None:
        """Test that a link in an output path cannot reach a deletion outside the repository."""

        root = tmp_path / "repo"
        root.mkdir()
        outside = tmp_path / "outside"
        (outside / "keep").mkdir(parents=True)
        (root / "linked").symlink_to(outside, target_is_directory=True)

        with pytest.raises(AgentSyncError, match="outside the repository"):
            delete_path(create_workspace(root), root / "linked/keep")

        assert (outside / "keep").is_dir()
