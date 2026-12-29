import pytest

from agent_sync.models.registry import ResourcesRegistry
from agent_sync.models.workspace import Workspace
from agent_sync.workspace import agents_dir, settings_dir
from test_utils.factories import ExternalDirectoryFactory
from test_utils.models.upstream import GitHubUpstream
from tests.utils.programs import run_cli
from tests.utils.sources import materialize_registry


class TestCommandLine:
    """Test that each command reports its outcome through its exit code."""

    def test_output_directory_receives_generated_trees(self, workspace: Workspace) -> None:
        """Test that generated trees land in the selected output directory, by default the root."""

        settings_dir(workspace).mkdir()
        (settings_dir(workspace) / "codex.json").write_text('{"model":"example"}')
        command = ["mirror-harnesses", "--root", str(workspace.root)]

        assert run_cli(command).returncode == 0
        assert (workspace.root / ".codex/config.toml").exists()

        assert run_cli([*command, "--output-dir", "chosen"]).returncode == 0
        assert (workspace.root / "chosen/.codex/config.toml").exists()

    def test_vendoring_accepts_absent_registry(self, workspace: Workspace) -> None:
        """Test that the vendor command treats an absent registry as a clean no-op."""

        result = run_cli(["refresh-external-resources", "--root", str(workspace.root), "--dry-run"])

        assert result.returncode == 0

    def test_pending_vendor_updates_exit_zero(
        self, workspace: Workspace, github_upstream: GitHubUpstream
    ) -> None:
        """Test that pending external updates are reported without failing a dry run or being written."""

        resource = ExternalDirectoryFactory.build(repo=github_upstream.repository, source_path=".")
        materialize_registry(
            agents_dir(workspace) / "external_resources.json", ResourcesRegistry(resources=[resource])
        )

        result = run_cli(["refresh-external-resources", "--root", str(workspace.root), "--dry-run"])

        assert result.returncode == 0
        assert "would update" in result.stderr
        assert not (agents_dir(workspace) / "resources").exists()

    def test_dry_run_reports_differences_until_mirrored(self, workspace: Workspace) -> None:
        """Test that a dry run exits one while outputs differ and zero once they are mirrored."""

        (agents_dir(workspace) / "project.md").write_text("# Project\n")
        command = ["mirror-harnesses", "--root", str(workspace.root)]

        pending = run_cli([*command, "--dry-run"])

        assert pending.returncode == 1
        assert f"[missing] {workspace.root.resolve() / 'AGENTS.md'}" in pending.stderr
        assert run_cli(command).returncode == 0
        assert run_cli([*command, "--dry-run"]).returncode == 0

    def test_escaping_output_directory_exits_two(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that a rejected output directory is reported with exit code two."""

        result = run_cli(["mirror-harnesses", "--root", str(workspace.root), "--output-dir", "../escape"])

        assert result.returncode == 2

    def test_vendoring_rejects_output_directory(self, workspace: Workspace) -> None:
        """Test that the command writing no harness trees does not accept their location."""

        result = run_cli(
            ["refresh-external-resources", "--root", str(workspace.root), "--output-dir", "generated"]
        )

        assert result.returncode == 2

    @pytest.mark.parametrize("content", [b"{invalid", b"\xff"], ids=["malformed", "undecodable"])
    def test_invalid_source_exits_two(self, workspace: Workspace, content: bytes) -> None:
        """Test that invalid canonical input is reported by path with exit code two."""

        settings_dir(workspace).mkdir()
        source = settings_dir(workspace) / "claude.json"
        source.write_bytes(content)

        result = run_cli(["mirror-harnesses", "--root", str(workspace.root)])

        assert result.returncode == 2
        assert str(source) in result.stderr
