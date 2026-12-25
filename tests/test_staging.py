import re

import pytest

from agent_sync.generation.notice import GENERATED_FILE_NOTICE
from agent_sync.models.registry import ResourcesRegistry
from agent_sync.models.workspace import Workspace
from agent_sync.staging import stage_outputs
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import agents_dir
from test_utils.factories import ExternalDirectoryFactory, ExternalSkillFactory
from tests.utils.repositories import commit_files, staged_paths
from tests.utils.sources import materialize_registry, materialize_tree


class TestStageOutputs:
    """Test that staging covers exactly the files Agent Sync owns."""

    @pytest.mark.parametrize("output_dirname", ["", ".", ".generated"], ids=["root", "dot", "nested"])
    @pytest.mark.parametrize(
        ("instructions", "linked", "owned"),
        [
            (GENERATED_FILE_NOTICE, False, True),
            ("Authored instructions.", False, False),
            (GENERATED_FILE_NOTICE, True, False),
        ],
        ids=["generated", "authored", "linked"],
    )
    def test_leaves_authored_files(
        self, git_workspace: Workspace, output_dirname: str, instructions: str, linked: bool, owned: bool
    ) -> None:
        """Test that owned outputs are staged without the authored files beside them."""

        workspace = git_workspace.model_copy(update={"output_dirname": output_dirname})
        output = git_workspace.root / output_dirname

        materialize_tree(output, {".codex/config.toml": "", ".claude/commands/mine.md": "Authored.\n"})
        materialize_tree(
            git_workspace.root,
            {"guide.md" if linked else "AGENTS.md": instructions, "CLAUDE.md": "Authored.\n"},
        )

        if linked:
            (git_workspace.root / "AGENTS.md").symlink_to("guide.md")

        stage_outputs(workspace)

        expected = {(output / ".codex/config.toml").relative_to(git_workspace.root).as_posix()}
        assert staged_paths(workspace) == (expected | {"AGENTS.md"} if owned else expected)

    @pytest.mark.parametrize(
        ("instructions", "expected"),
        [(GENERATED_FILE_NOTICE, {"AGENTS.md"}), ("Authored instructions.", set[str]())],
        ids=["generated", "authored"],
    )
    def test_instruction_deletion(
        self, git_workspace: Workspace, instructions: str, expected: set[str]
    ) -> None:
        """Test that a deleted root document is staged only when Agent Sync generated it."""

        commit_files(git_workspace.root, {"AGENTS.md": instructions}, "initial")
        (git_workspace.root / "AGENTS.md").unlink()

        stage_outputs(git_workspace)

        assert staged_paths(git_workspace) == expected

    def test_relocation_deletes_owned_root_paths(self, git_workspace: Workspace) -> None:
        """Test that a relocated output stages the root outputs it deleted and no other harness file."""

        owned, authored, untracked = ".codex/config.toml", ".codex/repository.toml", ".codex/local.toml"
        commit_files(git_workspace.root, {owned: "", authored: ""}, "initial")
        (git_workspace.root / owned).unlink()
        (git_workspace.root / authored).unlink()
        materialize_tree(git_workspace.root, {untracked: "", f".generated/{owned}": ""})

        stage_outputs(git_workspace.model_copy(update={"output_dirname": ".generated"}))

        assert staged_paths(git_workspace) == {owned, f".generated/{owned}"}

    @pytest.mark.parametrize(
        "ignored",
        [
            ".claude/hooks/dist/check.py",
            f".agents/skills/{ExternalSkillFactory.name}/dist/check.py",
            f".agents/resources/{ExternalDirectoryFactory.name}/dist/guide.md",
        ],
        ids=["generated", "vendored-skill", "vendored-directory"],
    )
    def test_git_ignored_file_fails(self, git_workspace: Workspace, ignored: str) -> None:
        """Test that a file git would silently leave out of the commit fails by name."""

        materialize_registry(
            agents_dir(git_workspace) / "external_resources.json",
            ResourcesRegistry(resources=[ExternalSkillFactory.build(), ExternalDirectoryFactory.build()]),
        )

        materialize_tree(git_workspace.root, {".gitignore": "dist/\n", ignored: ""})

        with pytest.raises(AgentSyncError, match=f"Git ignores files.*: {re.escape(ignored)}$"):
            stage_outputs(git_workspace)
