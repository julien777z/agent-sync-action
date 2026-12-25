import os

import pytest

from agent_sync.generation.registry import generate_manifest, owned_harness_directories
from agent_sync.generation.sources import load_generation_context
from agent_sync.models.output import ArtifactKind, GeneratedFile, GeneratedLink, Harness, Manifest
from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import apply_plan, build_plan, mirror_harnesses
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import agents_dir, output_root, settings_dir
from test_utils.factories import HooksConfigFactory, RuleFrontMatterFactory, SkillFrontMatterFactory
from tests.utils.sources import (
    materialize_every_source_kind,
    materialize_hooks,
    materialize_rule,
    materialize_skill,
)


class TestReconciliation:
    """Test that complete mirroring converges on harness outputs."""

    def test_fresh_mirror_is_idempotent(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that mirroring writes rules and skill links, then reaches a clean dry run."""

        materialize_rule(
            agents_dir(workspace) / "rules/python.md",
            RuleFrontMatterFactory.build(always_apply=False),
        )

        skill_front_matter = SkillFrontMatterFactory.build(name="review")
        materialize_skill(
            agents_dir(workspace) / "skills/review/SKILL.md",
            skill_front_matter,
        )

        mirror_harnesses(workspace, dry_run=False)

        assert (workspace.root / ".claude/rules/python.md").is_file()
        assert not (workspace.root / ".claude/rules/python.md").is_symlink()
        assert (workspace.root / ".cursor/rules/python.mdc").is_file()
        assert not (workspace.root / ".cursor/rules/python.mdc").is_symlink()
        assert os.readlink(workspace.root / ".codex/skills/review") == ("../../.agents/skills/review")
        assert mirror_harnesses(workspace, dry_run=True) is False

    def test_output_directory_holds_every_harness_tree(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that a configured output directory receives every harness artifact."""

        workspace = workspace.model_copy(update={"output_dirname": ".agents/.auto_generated"})

        materialize_skill(
            agents_dir(workspace) / "skills/review/SKILL.md",
            SkillFrontMatterFactory.build(name="review"),
        )

        materialize_rule(
            agents_dir(workspace) / "rules/python.md",
            RuleFrontMatterFactory.build(always_apply=False),
        )

        materialize_rule(
            agents_dir(workspace) / "rules/typescript.md",
            RuleFrontMatterFactory.build(starlark="allow_rule()"),
        )

        agent_sources = agents_dir(workspace) / "agents"
        agent_sources.mkdir()
        (agent_sources / "review.md").write_text("---\nname: review\n---\n\nReview.\n")

        materialize_hooks(workspace, HooksConfigFactory.build())

        settings_dir(workspace).mkdir()
        (settings_dir(workspace) / "claude.json").write_text('{"model":"default"}')
        (settings_dir(workspace) / "codex.json").write_text('{"model":"gpt-5","project_doc_max_bytes":1}')

        mirror_harnesses(workspace, dry_run=False)

        generated_root = output_root(workspace)

        assert (generated_root / ".claude/skills/review").is_symlink()
        assert (generated_root / ".claude/rules/python.md").is_file()
        assert not (generated_root / ".claude/rules/python.md").is_symlink()
        assert (generated_root / ".cursor/rules/python.mdc").is_file()
        assert not (generated_root / ".cursor/rules/python.mdc").is_symlink()
        assert (generated_root / ".codex/rules/typescript.rules").is_file()
        assert (generated_root / ".claude/agents/review.md").is_file()
        assert (generated_root / ".claude/hooks/session/start.py").is_file()
        assert (generated_root / ".claude/settings.json").is_file()
        assert (generated_root / ".codex/config.toml").is_file()
        assert (workspace.root / "AGENTS.md").is_file()
        assert not (workspace.root / ".claude").exists()
        assert mirror_harnesses(workspace, dry_run=True) is False

    def test_missing_agents_directory_preserves_outputs(self, workspace: Workspace) -> None:
        """Test that a mistyped source directory fails instead of pruning every mirror."""

        materialize_every_source_kind(workspace)
        mirror_harnesses(workspace, dry_run=False)
        mistyped = workspace.model_copy(update={"agents_dirname": ".agent"})

        with pytest.raises(AgentSyncError, match="Missing agents directory"):
            mirror_harnesses(mistyped, dry_run=False)

        assert mirror_harnesses(workspace, dry_run=True) is False

    def test_replaces_files_and_directories_with_relative_links(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that link outputs replace a file or a directory safely."""

        source = agents_dir(workspace) / "rules/sample.md"
        source.parent.mkdir()
        source.write_text("source\n")

        file_target = workspace.root / ".claude/rules/sample.md"
        file_target.parent.mkdir(parents=True)
        file_target.write_text("copy\n")

        directory_target = workspace.root / ".cursor/skills/sample"
        directory_target.mkdir(parents=True)
        (directory_target / "SKILL.md").write_text("copy\n")

        manifest = Manifest(
            outputs=[
                GeneratedLink(
                    target_path=file_target,
                    link_target=source,
                    artifact=ArtifactKind.RULE,
                    harness=Harness.CLAUDE_CODE,
                ),
                GeneratedLink(
                    target_path=directory_target,
                    link_target=source.parent,
                    artifact=ArtifactKind.SKILL,
                    harness=Harness.CURSOR,
                ),
            ]
        )

        apply_plan(workspace, build_plan(workspace, manifest))

        assert os.readlink(file_target) == "../../.agents/rules/sample.md"
        assert os.readlink(directory_target) == "../../.agents/rules"
        assert source.read_text() == "source\n"

    @pytest.mark.parametrize("target_kind", ["directory", "symlink"])
    def test_file_outputs_replace_non_file_targets(
        self,
        workspace: Workspace,
        target_kind: str,
    ) -> None:
        """Test that generated files replace directories and external symlinks."""

        target = workspace.root / ".claude/settings.json"
        target.parent.mkdir()

        if target_kind == "directory":
            target.mkdir()
        else:
            external = workspace.root / "external-settings.json"
            external.write_text("generated\n")
            target.symlink_to(external)

        output = GeneratedFile(
            target_path=target,
            content="generated\n",
            artifact=ArtifactKind.SETTING,
            harness=Harness.CLAUDE_CODE,
        )

        plan = build_plan(workspace, Manifest(outputs=[output]))

        assert plan.changes

        apply_plan(workspace, plan)

        assert target.is_file()
        assert not target.is_symlink()
        assert target.read_text() == "generated\n"

    def test_stale_harness_paths_are_removed(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that stale detection makes harness directories match the manifest."""

        claude_code_rules = workspace.root / ".claude/rules"
        claude_code_rules.mkdir(parents=True)
        stale_rule = claude_code_rules / "orphan.md"
        stale_rule.write_text("stale\n")

        stale_directory = claude_code_rules / "custom"
        stale_directory.mkdir()
        (stale_directory / "rule.md").write_text("stale\n")

        duplicate_rule = claude_code_rules / "orphan 2.md"
        duplicate_rule.write_text("duplicate\n")

        codex_rules = workspace.root / ".codex/rules"
        codex_rules.mkdir(parents=True)
        stale_codex_rule = codex_rules / "custom.rules"
        stale_codex_rule.write_text("allow_rule()\n")

        plan = build_plan(
            workspace,
            generate_manifest(load_generation_context(workspace)),
        )

        assert stale_rule in plan.stale_paths
        assert stale_directory in plan.stale_paths
        assert duplicate_rule in plan.stale_paths
        assert stale_codex_rule in plan.stale_paths

    def test_relocated_output_reclaims_an_obsolete_skill_directory(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that an obsolete harness skill directory is reclaimed without touching other files."""

        workspace = workspace.model_copy(update={"output_dirname": ".agents/.auto_generated"})

        materialize_every_source_kind(workspace)

        abandoned = workspace.root / ".codex/skills/sample/agents/openai.yaml"
        abandoned.parent.mkdir(parents=True)
        abandoned.write_text("left behind\n")

        foreign = workspace.root / ".codex/notes.txt"
        foreign.write_text("Written by a person.\n")

        plan = build_plan(
            workspace,
            generate_manifest(load_generation_context(workspace)),
        )

        assert abandoned.parent.parent in plan.stale_paths
        assert foreign not in plan.stale_paths
        assert not any(stale_path in foreign.parents for stale_path in plan.stale_paths)

    @pytest.mark.parametrize(
        "relative_path",
        [".claude/rules/sample.md", ".claude/hooks/session/start.py"],
        ids=["rule", "hook"],
    )
    def test_relocated_output_reclaims_every_kind_it_writes(
        self,
        workspace: Workspace,
        relative_path: str,
    ) -> None:
        """Test that an output this run writes elsewhere is reclaimed wherever the root still holds it."""

        workspace = workspace.model_copy(update={"output_dirname": ".agents/.auto_generated"})

        materialize_every_source_kind(workspace)

        abandoned = workspace.root / relative_path
        abandoned.parent.mkdir(parents=True, exist_ok=True)
        abandoned.write_text("left behind\n")

        neighbour = abandoned.with_name("mine.txt")
        neighbour.write_text("Written by a person.\n")

        plan = build_plan(
            workspace,
            generate_manifest(load_generation_context(workspace)),
        )

        assert abandoned in plan.stale_paths
        assert neighbour not in plan.stale_paths
        assert not any(stale_path in neighbour.parents for stale_path in plan.stale_paths)

    def test_relocation_removes_emptied_harness_roots(self, workspace: Workspace) -> None:
        """Test that harness roots holding only relocated outputs do not stay behind."""

        materialize_every_source_kind(workspace)
        mirror_harnesses(workspace, dry_run=False)

        mirror_harnesses(workspace.model_copy(update={"output_dirname": ".generated"}), dry_run=False)

        assert not [harness for harness in Harness if harness.root(workspace.root).exists()]

    def test_relocation_preserves_linked_harness_files(self, workspace: Workspace) -> None:
        """Test that relocating outputs preserves the files behind a linked harness root."""

        materialize_every_source_kind(workspace)
        shared = workspace.root / "shared-claude"
        shared.mkdir()
        settings = shared / "settings.json"
        settings.write_text("shared settings")
        (workspace.root / ".claude").symlink_to(shared, target_is_directory=True)
        relocated = workspace.model_copy(update={"output_dirname": ".agents/.auto_generated"})

        mirror_harnesses(relocated, dry_run=False)

        assert settings.read_text() == "shared settings"
        assert (workspace.root / ".claude").is_symlink()

    @pytest.mark.parametrize(
        ("harness", "directory_name"),
        owned_harness_directories(),
    )
    def test_registry_directories_are_fully_owned(
        self,
        workspace: Workspace,
        harness: Harness,
        directory_name: str,
    ) -> None:
        """Test that every registry-owned directory removes unknown entries."""

        directory = harness.root(workspace.root) / directory_name
        directory.mkdir(parents=True)
        stale_path = directory / "unregistered"
        stale_path.write_text("stale\n")

        plan = build_plan(
            workspace,
            generate_manifest(load_generation_context(workspace)),
        )

        assert stale_path in plan.stale_paths

    @pytest.mark.parametrize(
        "target_kind",
        ["file", "symlink"],
    )
    def test_owned_directory_blockers_are_replaced(
        self,
        workspace: Workspace,
        target_kind: str,
    ) -> None:
        """Test that a non-directory owned path cannot block reconciliation."""

        materialize_rule(
            agents_dir(workspace) / "rules/sample.md",
            RuleFrontMatterFactory.build(always_apply=False),
        )

        directory = workspace.root / ".claude/rules"
        directory.parent.mkdir(parents=True)

        if target_kind == "file":
            directory.write_text("blocker\n")
        else:
            external = workspace.root / "external"
            external.mkdir()
            directory.symlink_to(external, target_is_directory=True)

        mirror_harnesses(workspace, dry_run=False)
        assert directory.is_dir()
        assert not directory.is_symlink()
        assert (directory / "sample.md").is_file()

    def test_harness_root_symlink_is_replaced(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that a linked harness root is replaced and the directory it points at is untouched."""

        materialize_rule(
            agents_dir(workspace) / "rules/sample.md",
            RuleFrontMatterFactory.build(always_apply=False),
        )

        external = workspace.root / "external"
        external.mkdir()
        sentinel = external / "sentinel"
        sentinel.write_text("preserve\n")

        harness_root = workspace.root / ".claude"
        harness_root.symlink_to(external, target_is_directory=True)

        mirror_harnesses(workspace, dry_run=False)
        assert harness_root.is_dir()
        assert not harness_root.is_symlink()
        assert (harness_root / "rules/sample.md").is_file()
        assert sentinel.read_text() == "preserve\n"

    def test_parent_blocker_recreates_a_rule_mirror(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that deleting a blocked harness root still recreates its rule files."""

        materialize_rule(
            agents_dir(workspace) / "rules/sample.md",
            RuleFrontMatterFactory.build(always_apply=False),
        )

        mirror_harnesses(workspace, dry_run=False)
        harness_root = workspace.root / ".claude"
        external = harness_root.rename(workspace.root / "external")
        harness_root.symlink_to(external, target_is_directory=True)

        mirror_harnesses(workspace, dry_run=False)

        assert not harness_root.is_symlink()
        assert (harness_root / "rules/sample.md").is_file()

    def test_settings_without_sources_are_removed(self, workspace: Workspace) -> None:
        """Test that harness settings cannot outlive their source configuration."""

        stale_settings = [
            workspace.root / ".claude/settings.json",
            workspace.root / ".codex/config.toml",
        ]

        for path in stale_settings:
            path.parent.mkdir(exist_ok=True)
            path.write_text("stale\n")

        plan = build_plan(
            workspace,
            generate_manifest(load_generation_context(workspace)),
        )

        assert set(stale_settings) <= set(plan.stale_paths)

    def test_removed_sources_prune_harness_mirrors(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that a removed canonical source prunes its generated files."""

        rules_dir = agents_dir(workspace) / "rules"
        rules_dir.mkdir()
        source = rules_dir / "sample.md"
        source.write_text("---\nalwaysApply: false\n---\n\n# Sample\n")

        mirror_harnesses(workspace, dry_run=False)
        assert (workspace.root / ".claude/rules/sample.md").is_file()

        source.unlink()

        mirror_harnesses(workspace, dry_run=False)
        assert not (workspace.root / ".claude/rules/sample.md").exists()
        assert not (workspace.root / ".cursor/rules/sample.mdc").exists()

    def test_executable_mode_is_reconciled(self, workspace: Workspace) -> None:
        """Test that generated executable intent participates in comparison."""

        target = workspace.root / "script"
        target.write_text("#!/bin/sh\n")
        target.chmod(0o644)

        output = GeneratedFile(
            target_path=target,
            content="#!/bin/sh\n",
            executable=True,
            artifact=ArtifactKind.HOOK,
        )

        plan = build_plan(workspace, Manifest(outputs=[output]))

        assert plan.changes

        apply_plan(workspace, plan)

        assert target.stat().st_mode & 0o111
