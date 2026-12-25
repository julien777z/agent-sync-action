import subprocess
from pathlib import Path

import pytest

from tests.utils.programs import decide_refresh
from tests.utils.repositories import commit_files


class TestRefreshDecision:
    """Test that a run vendors external resources only when it should."""

    @pytest.mark.parametrize(
        ("force", "event", "before", "updated", "enabled"),
        [
            ("false", "push", "HEAD~1", ".agents/external_resources.json", "true"),
            ("false", "push", "HEAD~1", "README.md", "false"),
            ("false", "push", "0" * 40, ".agents/external_resources.json", "true"),
            ("false", "push", "b" * 40, ".agents/external_resources.json", "true"),
            ("false", "push", "b" * 40, "README.md", "false"),
            ("true", "push", "HEAD~1", "README.md", "true"),
            ("false", "schedule", "HEAD~1", ".agents/external_resources.json", "false"),
        ],
        ids=[
            "changed",
            "unchanged",
            "new-branch",
            "unavailable-revision",
            "unavailable-without-registry",
            "forced",
            "scheduled",
        ],
    )
    def test_registry_changes_enable_vendoring(
        self, tmp_path: Path, force: str, event: str, before: str, updated: str, enabled: str
    ) -> None:
        """Test that a forced run, or a push whose registry changed or cannot be compared, refreshes resources."""

        subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
        commit_files(tmp_path, {"README.md": "Example\n"}, "initial")
        commit_files(tmp_path, {updated: '{"resources":[]}\n'}, "update")

        assert decide_refresh(tmp_path, before, event, force) == f"enabled={enabled}\n"

    def test_shallow_checkout_fetches_earlier_revision(self, tmp_path: Path) -> None:
        """Test that a checkout without the earlier commit fetches it and finds the registry unchanged."""

        origin = tmp_path / "origin"
        origin.mkdir()
        subprocess.run(["git", "init", "--quiet"], cwd=origin, check=True)
        before = commit_files(origin, {".agents/external_resources.json": '{"resources":[]}\n'}, "initial")
        commit_files(origin, {"README.md": "Example\n"}, "update")

        checkout = tmp_path / "checkout"
        subprocess.run(["git", "clone", "--quiet", "--depth=1", origin.as_uri(), str(checkout)], check=True)

        assert decide_refresh(checkout, before) == "enabled=false\n"
