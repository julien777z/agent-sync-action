import sys
from datetime import timedelta
from pathlib import Path
from typing import Literal

import pytest

from agent_sync import utils
from agent_sync.utils import AgentSyncError, replace_tree, run_command, trees_differ
from tests.utils.sources import materialize_tree


class TestUtils:
    """Test that shared file and command helpers work."""

    def test_detects_changes(
        self,
        tmp_path: Path,
    ) -> None:
        """Test that file content changes alter a directory snapshot."""

        source = tmp_path / "source"
        destination = tmp_path / "destination"
        materialize_tree(source, {"SKILL.md": "new\n"})
        materialize_tree(destination, {"SKILL.md": "old\n"})

        assert trees_differ(source, destination)

    @pytest.mark.parametrize(
        "extra_kind",
        ["dangling-link", "directory-link", "empty-directory"],
        ids=["dangling-link", "directory-link", "empty-directory"],
    )
    def test_detects_extra_entry(
        self,
        tmp_path: Path,
        extra_kind: Literal["dangling-link", "directory-link", "empty-directory"],
    ) -> None:
        """Test that links and empty directories count as tree differences."""

        source = tmp_path / "source"
        destination = tmp_path / "destination"
        materialize_tree(source, {"guide.md": "same"})
        materialize_tree(destination, {"guide.md": "same"})
        extra = destination / "extra"
        if extra_kind == "empty-directory":
            extra.mkdir()
        elif extra_kind == "directory-link":
            target = tmp_path / "target"
            target.mkdir()
            extra.symlink_to(target, target_is_directory=True)
        else:
            extra.symlink_to("missing")

        assert trees_differ(source, destination)

    def test_failed_replacement_restores_original(self, tmp_path: Path) -> None:
        """Test that a tree that cannot take its destination leaves the current one in place."""

        source, current, destination = (tmp_path / name for name in ("source", "current", "occupied"))
        materialize_tree(source, {"guide.md": "new\n"})
        materialize_tree(current, {"guide.md": "old\n"})
        materialize_tree(destination, {"notes.md": "unrelated\n"})

        with pytest.raises(OSError, match="not empty"):
            replace_tree(source, destination, current)

        assert (current / "guide.md").read_text() == "old\n"
        assert [path.name for path in destination.iterdir()] == ["notes.md"]

    def test_stalled_command_fails(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        """Test that a command outlasting the time limit is stopped and reported without its later arguments."""

        monkeypatch.setattr(utils, "COMMAND_TIMEOUT", timedelta(milliseconds=100))

        with pytest.raises(AgentSyncError, match="timed out after 0:00:00.1") as failure:
            run_command([sys.executable, "-c", "import time; time.sleep(60)"], directory=tmp_path)

        assert "time.sleep" not in str(failure.value)
