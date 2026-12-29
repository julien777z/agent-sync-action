import subprocess
from pathlib import Path

import pytest

from agent_sync.external_resources.github import copy_legal_files, download_snapshot, resolve_revision
from agent_sync.utils import AgentSyncError
from test_utils.models.upstream import GitHubUpstream
from tests.utils.repositories import commit_files
from tests.utils.sources import materialize_tree


class TestGitHubSnapshots:
    """Test that upstream repositories are fetched at one pinned revision."""

    def test_preserves_selected_legal_file_on_root_collision(self, tmp_path: Path) -> None:
        """Test that root legal files cannot overwrite selected upstream content."""

        source_root = tmp_path / "source"
        selected = tmp_path / "selected"
        source_root.mkdir()
        selected.mkdir()
        (source_root / "LICENSE").write_text("Repository license\n")
        (selected / "LICENSE").write_text("Selected license\n")

        with pytest.raises(AgentSyncError, match="Conflicting legal file"):
            copy_legal_files(selected, source_root)

        assert (selected / "LICENSE").read_text() == "Selected license\n"

    def test_overwriting_replaces_legal_link(self, tmp_path: Path) -> None:
        """Test that a repository legal file replaces a link without writing through it."""

        source_root = tmp_path / "source"
        selected = tmp_path / "selected"
        materialize_tree(source_root, {"LICENSE": "Repository license\n"})
        materialize_tree(selected, {"asset.txt": "Selected license\n"})
        (selected / "LICENSE").symlink_to("asset.txt")

        copy_legal_files(selected, source_root, overwrite_existing=True)

        assert (selected / "LICENSE").read_text() == "Repository license\n"
        assert (selected / "asset.txt").read_text() == "Selected license\n"

    def test_revision_resolution_returns_exact_head(self, github_upstream: GitHubUpstream) -> None:
        """Test that repository HEAD resolution returns the exact SHA."""

        assert resolve_revision(github_upstream.repository) == github_upstream.revision

    def test_invalid_revision_output_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that unusable remote output fails, after a lookup that cannot prompt for credentials."""

        environments: list[dict[str, str]] = []

        def fake_run(
            command: list[str],
            *,
            cwd: Path,
            capture_output: bool,
            text: bool,
            check: bool,
            env: dict[str, str],
            timeout: float,
        ) -> subprocess.CompletedProcess[str]:
            """Return an invalid revision lookup result."""

            environments.append(env)

            return subprocess.CompletedProcess(command, 0, "not-a-sha\tHEAD\n", "")

        monkeypatch.setattr(subprocess, "run", fake_run)

        with pytest.raises(AgentSyncError, match="git ls-remote"):
            resolve_revision("example/repository")

        assert [environment["GIT_TERMINAL_PROMPT"] for environment in environments] == ["0"]

    def test_download_holds_pinned_revision(self, github_upstream: GitHubUpstream, tmp_path: Path) -> None:
        """Test that a snapshot holds the pinned revision's files and no repository metadata."""

        source_root = download_snapshot(
            github_upstream.repository, github_upstream.revision, tmp_path / "source"
        )

        assert sorted(path.name for path in source_root.iterdir()) == ["LICENSE", "SKILL.md"]

    def test_internal_links_are_kept(self, github_upstream: GitHubUpstream, tmp_path: Path) -> None:
        """Test that a link to another file of the same repository is accepted."""

        (github_upstream.directory / "guide.md").symlink_to("SKILL.md")
        revision = commit_files(github_upstream.directory, {}, "link")

        source_root = download_snapshot(github_upstream.repository, revision, tmp_path / "source")

        assert (source_root / "guide.md").read_text() == (source_root / "SKILL.md").read_text()

    def test_escaping_links_are_rejected(self, github_upstream: GitHubUpstream, tmp_path: Path) -> None:
        """Test that a link leaving the repository cannot bring the runner's own files into a snapshot."""

        (github_upstream.directory / "references").mkdir()
        (github_upstream.directory / "references/secrets").symlink_to("../../secrets")
        revision = commit_files(github_upstream.directory, {}, "link")

        with pytest.raises(AgentSyncError, match="link that leaves the repository: references/secrets"):
            download_snapshot(github_upstream.repository, revision, tmp_path / "source")

    def test_unknown_revision_fails(self, github_upstream: GitHubUpstream, tmp_path: Path) -> None:
        """Test that a revision the upstream does not hold fails instead of yielding an empty snapshot."""

        with pytest.raises(AgentSyncError, match="fetch"):
            download_snapshot(github_upstream.repository, "b" * 40, tmp_path / "source")
