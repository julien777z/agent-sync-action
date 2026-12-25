import re
import subprocess

import pytest

from agent_sync.generation.notice import GENERATED_FILE_NOTICE
from agent_sync.models.registry import ResourcesRegistry
from agent_sync.models.workspace import Workspace
from agent_sync.staging import stage_outputs
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import agents_dir
from tests.factories import (
    VENDORED_SKILL,
    ExternalDirectoryFactory,
    commit_files,
    materialize_registry,
    materialize_tree,
)


def staged_paths(workspace: Workspace) -> set[str]:
    """Return every path whose staged content differs from HEAD."""

    return set(
        subprocess.check_output(
            ["git", "diff", "--cached", "--name-only", "--no-renames"], cwd=workspace.root, text=True
        ).splitlines()
    )


class TestStageOutputs:
    """Test that staging covers exactly the files Agent Sync owns."""

    @pytest.mark.parametrize("output_dirname", ["", ".", ".generated"], ids=["root", "dot", "nested"])
    @pytest.mark.parametrize(
        ("instructions", "owned"),
        [(GENERATED_FILE_NOTICE, True), ("Authored instructions.", False)],
        ids=["generated", "authored"],
    )
    def test_leaves_authored_files(
        self, repository: Workspace, output_dirname: str, instructions: str, owned: bool
    ) -> None:
        """Test that owned outputs are staged without the authored files beside them."""

        workspace = repository.model_copy(update={"output_dirname": output_dirname})
        output = repository.root / output_dirname

        materialize_tree(output, {".codex/config.toml": "", ".claude/commands/mine.md": "Authored.\n"})
        materialize_tree(repository.root, {"AGENTS.md": instructions, "CLAUDE.md": "Authored.\n"})

        stage_outputs(workspace)

        expected = {(output / ".codex/config.toml").relative_to(repository.root).as_posix()}
        assert staged_paths(workspace) == (expected | {"AGENTS.md"} if owned else expected)

    @pytest.mark.parametrize(
        ("instructions", "expected"),
        [(GENERATED_FILE_NOTICE, {"AGENTS.md"}), ("Authored instructions.", set[str]())],
        ids=["generated", "authored"],
    )
    def test_instruction_deletion(self, repository: Workspace, instructions: str, expected: set[str]) -> None:
        """Test that a deleted root document is staged only when Agent Sync generated it."""

        commit_files(repository.root, {"AGENTS.md": instructions}, "initial")
        (repository.root / "AGENTS.md").unlink()

        stage_outputs(repository)

        assert staged_paths(repository) == expected

    def test_relocation_deletes_owned_root_paths(self, repository: Workspace) -> None:
        """Test that a relocated output stages the root outputs it deleted and no other harness file."""

        owned, authored, untracked = ".codex/config.toml", ".codex/repository.toml", ".codex/local.toml"
        commit_files(repository.root, {owned: "", authored: ""}, "initial")
        (repository.root / owned).unlink()
        (repository.root / authored).unlink()
        materialize_tree(repository.root, {untracked: "", f".generated/{owned}": ""})

        stage_outputs(repository.model_copy(update={"output_dirname": ".generated"}))

        assert staged_paths(repository) == {owned, f".generated/{owned}"}

    @pytest.mark.parametrize(
        "ignored",
        [
            ".claude/hooks/dist/check.py",
            f".agents/skills/{VENDORED_SKILL.local_name}/dist/check.py",
            f".agents/resources/{ExternalDirectoryFactory.name}/dist/guide.md",
        ],
        ids=["generated", "vendored-skill", "vendored-directory"],
    )
    def test_ignored_output_fails(self, repository: Workspace, ignored: str) -> None:
        """Test that a file git would silently leave out of the commit fails by name."""

        materialize_registry(
            agents_dir(repository) / "external_resources.json",
            ResourcesRegistry(resources=[VENDORED_SKILL, ExternalDirectoryFactory.build()]),
        )

        materialize_tree(repository.root, {".gitignore": "dist/\n", ignored: ""})

        with pytest.raises(AgentSyncError, match=f"Git ignores files.*: {re.escape(ignored)}$"):
            stage_outputs(repository)
