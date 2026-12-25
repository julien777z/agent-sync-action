import json
import tomllib

import pytest

from agent_sync.generation.instructions import generate_instructions
from agent_sync.generation.sources import load_generation_context
from agent_sync.models.output import ArtifactKind, GeneratedFile
from agent_sync.models.settings import CodexSettings
from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.workspace import agents_dir, output_root, settings_dir


class TestInstructions:
    """Test that root guidance is generated and only generated files are replaced."""

    def test_root_document_orders_sources(self, workspace: Workspace) -> None:
        """Test that the root document orders its sources and points at scoped rules without their bodies."""

        (agents_dir(workspace) / "global.md").write_text("---\ndescription: global\n---\n\nGlobal text.\n")
        rules = agents_dir(workspace) / "rules"
        rules.mkdir()
        (rules / "always.md").write_text("---\nalwaysApply: true\n---\n\nAlways text.\n")
        (rules / "scoped.md").write_text(
            "---\ndescription: Work on Python.\npaths: '**/*.py'\nalwaysApply: false\n---\n\nScoped text.\n"
        )

        (rules / "topic.md").write_text(
            "---\ndescription: working on deployments\nalwaysApply: false\n---\n\nTopic text.\n"
        )

        (agents_dir(workspace) / "project.md").write_text("---\ndescription: project\n---\n\nProject text.\n")
        settings_dir(workspace).mkdir()
        settings_path = settings_dir(workspace) / "codex.json"
        settings_path.write_text(json.dumps(CodexSettings(model="gpt-5").model_dump(exclude_none=True)))
        (workspace.root / "CLAUDE.md").write_text("Claude Code instructions.\n")

        mirror_harnesses(workspace, dry_run=False)
        content = (workspace.root / "AGENTS.md").read_text()
        assert content.index("Global text.") < content.index("Always text.")
        assert content.index("Always text.") < content.index("Project text.")
        assert content.index("Project text.") < content.index("## Scoped rules")
        assert "Scoped text." not in content
        assert "Topic text." not in content
        assert "Read `.agents/rules/topic.md` when its topic is relevant: working on deployments" in content
        assert (output_root(workspace) / ".claude/rules/scoped.md").is_file()
        assert not (output_root(workspace) / ".claude/rules/scoped.md").is_symlink()
        assert (output_root(workspace) / ".cursor/rules/scoped.mdc").is_file()
        assert not (output_root(workspace) / ".cursor/rules/scoped.mdc").is_symlink()
        assert (output_root(workspace) / ".cursor/rules/topic.mdc").is_file()
        assert not (output_root(workspace) / ".claude/rules/always.md").exists()
        assert (workspace.root / "CLAUDE.md").read_text() == "Claude Code instructions.\n"
        config = tomllib.loads((output_root(workspace) / ".codex/config.toml").read_text())
        assert config["project_doc_max_bytes"] == len(content.encode("utf-8"))
        assert mirror_harnesses(workspace, dry_run=True) is False

    def test_relocated_trees_hold_shared_guidance(self, workspace: Workspace) -> None:
        """Test that relocated trees hold the global and always-on guidance instead of the root document."""

        workspace = workspace.model_copy(update={"output_dirname": ".generated"})
        rules = agents_dir(workspace) / "rules"
        rules.mkdir()
        (agents_dir(workspace) / "global.md").write_text("---\ndescription: global\n---\n\nGlobal text.\n")
        (rules / "always.md").write_text("---\nalwaysApply: true\n---\n\nAlways text.\n")
        (rules / "scoped.md").write_text("---\npaths: '**/*.py'\nalwaysApply: false\n---\n\nScoped text.\n")
        (agents_dir(workspace) / "project.md").write_text("Project text.\n")

        mirror_harnesses(workspace, dry_run=False)
        root = (workspace.root / "AGENTS.md").read_text()
        assert "Project text." in root
        assert "Read `.agents/rules/scoped.md`" in root
        assert "Global text." not in root
        assert "Always text." not in root

        codex = output_root(workspace) / ".codex/AGENTS.md"
        assert codex.read_text().index("Global text.") < codex.read_text().index("Always text.")
        assert "Project text." not in codex.read_text()

        for tree, extension in ((".claude", "md"), (".cursor", "mdc")):
            installed = output_root(workspace) / tree / "rules"
            assert "Global text." in (installed / f"global.{extension}").read_text()
            assert "Always text." in (installed / f"always.{extension}").read_text()
            assert "Scoped text." in (installed / f"scoped.{extension}").read_text()

        assert mirror_harnesses(workspace, dry_run=True) is False

        (agents_dir(workspace) / "global.md").unlink()
        (rules / "always.md").unlink()
        mirror_harnesses(workspace, dry_run=False)
        assert not codex.exists()

    @pytest.mark.parametrize("filename", ["global.md", "project.md"])
    def test_each_root_source_works_alone(self, workspace: Workspace, filename: str) -> None:
        """Test that either optional root source generates the root document by itself."""

        (agents_dir(workspace) / filename).write_text("---\ndescription: root\n---\n\nRoot text.\n")
        mirror_harnesses(workspace, dry_run=False)
        assert "Root text." in (workspace.root / "AGENTS.md").read_text()

    @pytest.mark.parametrize("always_apply", [True, False], ids=["always-on", "scoped"])
    def test_rules_generate_without_root_sources(self, workspace: Workspace, always_apply: bool) -> None:
        """Test that a rule of either scope generates the root document by itself."""

        rules = agents_dir(workspace) / "rules"
        rules.mkdir()
        (rules / "sample.md").write_text(
            f"---\ndescription: Sample topic.\nalwaysApply: {str(always_apply).lower()}\n---\n\nSample body.\n"
        )

        mirror_harnesses(workspace, dry_run=False)
        content = (workspace.root / "AGENTS.md").read_text()
        assert ("Sample body." in content) is always_apply
        assert ("Read `.agents/rules/sample.md`" in content) is not always_apply
        assert (workspace.root / ".claude/rules/sample.md").is_file() is not always_apply

    def test_missing_sources_remove_generated_document(self, workspace: Workspace) -> None:
        """Test that a stale generated document is removed and a user-owned one is kept."""

        instructions = workspace.root / "AGENTS.md"
        (agents_dir(workspace) / "project.md").write_text("Project text.\n")
        mirror_harnesses(workspace, dry_run=False)
        (agents_dir(workspace) / "project.md").unlink()
        assert mirror_harnesses(workspace, dry_run=True) is True
        assert instructions.exists()
        mirror_harnesses(workspace, dry_run=False)
        assert not instructions.exists()
        instructions.write_text("User guidance.\n")
        mirror_harnesses(workspace, dry_run=False)
        assert instructions.read_text() == "User guidance.\n"

    def test_explicit_codex_capacity_is_kept(self, workspace: Workspace) -> None:
        """Test that a configured Codex capacity is kept when no document is generated."""

        settings_dir(workspace).mkdir()
        (settings_dir(workspace) / "codex.json").write_text('{"project_doc_max_bytes":65536}')
        mirror_harnesses(workspace, dry_run=False)
        config = tomllib.loads((workspace.root / ".codex/config.toml").read_text())
        assert config["project_doc_max_bytes"] == 65536
        assert not (workspace.root / "AGENTS.md").exists()

    def test_codex_capacity_needs_no_settings(self, workspace: Workspace) -> None:
        """Test that Codex capacity is sized to the document without a settings source."""

        (agents_dir(workspace) / "project.md").write_text("Project text.\n")
        mirror_harnesses(workspace, dry_run=False)
        instructions = (workspace.root / "AGENTS.md").read_bytes()
        config = tomllib.loads((workspace.root / ".codex/config.toml").read_text())
        assert config["project_doc_max_bytes"] == len(instructions)
        assert mirror_harnesses(workspace, dry_run=True) is False

    def test_removed_sources_restore_codex_capacity(self, workspace: Workspace) -> None:
        """Test that the configured Codex capacity returns once the document is gone."""

        project = agents_dir(workspace) / "project.md"
        project.write_text("Project text.\n")
        settings_dir(workspace).mkdir()
        settings_path = settings_dir(workspace) / "codex.json"
        settings_path.write_text('{"project_doc_max_bytes":1234}')
        mirror_harnesses(workspace, dry_run=False)
        assert (
            tomllib.loads((workspace.root / ".codex/config.toml").read_text())["project_doc_max_bytes"]
            != 1234
        )

        project.unlink()
        mirror_harnesses(workspace, dry_run=False)
        assert (
            tomllib.loads((workspace.root / ".codex/config.toml").read_text())["project_doc_max_bytes"]
            == 1234
        )

        assert settings_path.read_text() == '{"project_doc_max_bytes":1234}'

    def test_pointers_use_configured_source_directory(self, workspace: Workspace) -> None:
        """Test that rule pointers name the configured source directory."""

        workspace = workspace.model_copy(update={"agents_dirname": "guidance"})
        rules = agents_dir(workspace) / "rules"
        rules.mkdir(parents=True)
        (rules / "sample.md").write_text(
            "---\ndescription: Sample topic.\nalwaysApply: false\n---\n\nSample body.\n"
        )

        mirror_harnesses(workspace, dry_run=False)
        content = (workspace.root / "AGENTS.md").read_text()
        assert "Canonical guidance lives in `guidance/`." in content
        assert "Read `guidance/rules/sample.md`" in content

    def test_omitted_scope_is_always_on(self, workspace: Workspace) -> None:
        """Test that a rule without front matter lands in the root document."""

        rules = agents_dir(workspace) / "rules"
        rules.mkdir()
        (rules / "sample.md").write_text("# Sample body\n")
        mirror_harnesses(workspace, dry_run=False)
        content = (workspace.root / "AGENTS.md").read_text()
        assert "# Sample body" in content
        assert "Read `.agents/rules/sample.md`" not in content
        assert not (workspace.root / ".claude/rules/sample.md").exists()

    def test_rule_paths_reach_root_pointers(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that canonical scope tells Codex when to read a rule."""

        source = agents_dir(workspace) / "rules/python.md"
        source.parent.mkdir(parents=True)
        source.write_text('---\npaths: ["**/*.py", "**/*.pyi"]\nalwaysApply: false\n---\n\n# Rule\n')

        context = load_generation_context(workspace)
        instructions = next(
            output
            for output in generate_instructions(context)
            if isinstance(output, GeneratedFile) and output.artifact is ArtifactKind.INSTRUCTIONS
        )

        assert (
            "Read `.agents/rules/python.md` for files matching `**/*.py`, `**/*.pyi`" in instructions.content
        )
