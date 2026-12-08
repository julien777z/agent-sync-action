import os

import pytest

from agent_sync.generation.registry import generate_manifest, owned_harness_directories
from agent_sync.models.output import (
    ArtifactKind,
    GeneratedFile,
    GeneratedLink,
    Manifest,
    Harness,
)
from agent_sync.reconciliation import apply_plan, build_plan, mirror_harnesses
from agent_sync.source import load_source_config
from agent_sync.models.settings import Workspace
from agent_sync.workspace import agents_dir
from tests.factories import (
    RuleFrontMatterFactory,
    SkillFrontMatterFactory,
    materialize_skill,
    materialize_tree,
    materialize_every_source_kind,
    materialize_rule,
)


class TestReconciliation:
    """Test that managed output comparison and mutation behavior."""

    def test_replaces_files_and_directories_with_relative_links(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that link outputs replace either legacy target shape safely."""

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
                    source_path=source,
                    harness=Harness.CLAUDE_CODE,
                ),
                GeneratedLink(
                    target_path=directory_target,
                    link_target=source.parent,
                    artifact=ArtifactKind.SKILL,
                    source_path=source,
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
            source_path=agents_dir(workspace) / "settings/claude.json",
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
            generate_manifest(workspace, load_source_config(workspace)),
        )

        assert stale_rule in plan.stale_paths
        assert stale_directory in plan.stale_paths
        assert duplicate_rule in plan.stale_paths
        assert stale_codex_rule in plan.stale_paths

    def test_relocated_output_reclaims_an_obsolete_skill_directory(
        self,
        relocated_workspace: Workspace,
    ) -> None:
        """Test that an obsolete harness skill directory is reclaimed without touching other files."""

        materialize_every_source_kind(relocated_workspace, explicit_invocation=True)

        abandoned = relocated_workspace.root / ".codex/skills/sample/agents/openai.yaml"
        abandoned.parent.mkdir(parents=True)
        abandoned.write_text("left behind\n")

        foreign = relocated_workspace.root / ".codex/notes.txt"
        foreign.write_text("Written by a person.\n")

        plan = build_plan(
            relocated_workspace,
            generate_manifest(relocated_workspace, load_source_config(relocated_workspace)),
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
        relocated_workspace: Workspace,
        relative_path: str,
    ) -> None:
        """Test that an output this run writes elsewhere is reclaimed wherever the root still holds it."""

        materialize_every_source_kind(relocated_workspace)

        abandoned = relocated_workspace.root / relative_path
        abandoned.parent.mkdir(parents=True, exist_ok=True)
        abandoned.write_text("left behind\n")

        neighbour = abandoned.with_name("mine.txt")
        neighbour.write_text("Written by a person.\n")

        plan = build_plan(
            relocated_workspace,
            generate_manifest(relocated_workspace, load_source_config(relocated_workspace)),
        )

        assert abandoned in plan.stale_paths
        assert neighbour not in plan.stale_paths
        assert not any(stale_path in neighbour.parents for stale_path in plan.stale_paths)

    def test_relocated_output_keeps_what_it_does_not_write(
        self,
        relocated_workspace: Workspace,
    ) -> None:
        """Test that a file the run writes nowhere survives at the repository root."""

        materialize_every_source_kind(relocated_workspace)

        hand_authored = relocated_workspace.root / ".claude/rules/mine.md"
        hand_authored.parent.mkdir(parents=True)
        hand_authored.write_text("Written by a person.\n")

        plan = build_plan(
            relocated_workspace,
            generate_manifest(relocated_workspace, load_source_config(relocated_workspace)),
        )

        assert hand_authored not in plan.stale_paths
        assert not any(stale_path in hand_authored.parents for stale_path in plan.stale_paths)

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
            generate_manifest(workspace, load_source_config(workspace)),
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
            RuleFrontMatterFactory.build(name="removed", always_apply=False),
        )
        directory = workspace.root / ".claude/rules"
        directory.parent.mkdir(parents=True)

        if target_kind == "file":
            directory.write_text("blocker\n")
        else:
            external = workspace.root / "external"
            external.mkdir()
            directory.symlink_to(external, target_is_directory=True)

        assert mirror_harnesses(workspace, dry_run=False) is False
        assert directory.is_dir()
        assert not directory.is_symlink()
        assert (directory / "sample.md").is_file()

    def test_harness_root_symlinks_are_replaced_without_touching_their_target(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that harness-root symlinks cannot redirect generated output externally."""

        materialize_rule(
            agents_dir(workspace) / "rules/sample.md",
            RuleFrontMatterFactory.build(name="removed", always_apply=False),
        )
        external = workspace.root / "external"
        external.mkdir()
        sentinel = external / "sentinel"
        sentinel.write_text("preserve\n")

        harness_root = workspace.root / ".claude"
        harness_root.symlink_to(external, target_is_directory=True)

        assert mirror_harnesses(workspace, dry_run=False) is False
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
            RuleFrontMatterFactory.build(name="removed", always_apply=False),
        )
        external = workspace.root / "external"
        external_rules = external / "rules"
        external_rules.mkdir(parents=True)
        (external_rules / "sample.md").symlink_to("../../.agents/rules/sample.md")
        harness_root = workspace.root / ".claude"
        harness_root.symlink_to(external, target_is_directory=True)

        assert mirror_harnesses(workspace, dry_run=False) is False
        assert (harness_root / "rules/sample.md").is_file()
        assert not (harness_root / "rules/sample.md").is_symlink()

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
            generate_manifest(workspace, load_source_config(workspace)),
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

        assert mirror_harnesses(workspace, dry_run=False) is False
        assert (workspace.root / ".claude/rules/sample.md").is_file()

        source.unlink()

        assert mirror_harnesses(workspace, dry_run=False) is False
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
            source_path=agents_dir(workspace) / "hooks/script",
        )

        plan = build_plan(workspace, Manifest(outputs=[output]))

        assert plan.changes

        apply_plan(workspace, plan)

        assert target.stat().st_mode & 0o111

    def test_skill_mirror_switches_form_both_ways_when_an_exclude_appears(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that a skill mirror moves between a whole link and per-entry links, each rerun clean."""

        skill = agents_dir(workspace) / "skills/sample"
        materialize_skill(skill / "SKILL.md", SkillFrontMatterFactory.build(name="sample"))
        materialize_tree(skill, {"references/guide.md": "guide\n"})
        excluding = Workspace(root=workspace.root, skill_excludes=("tests",))
        mirrors = [harness.root(workspace.root) / "skills/sample" for harness in Harness]

        assert mirror_harnesses(excluding, dry_run=False) is False
        assert all(os.readlink(mirror) == "../../.agents/skills/sample" for mirror in mirrors)

        materialize_tree(skill, {"tests/case.md": "answer\n"})

        assert mirror_harnesses(excluding, dry_run=True) is True
        assert mirror_harnesses(excluding, dry_run=False) is False
        assert mirror_harnesses(excluding, dry_run=True) is False

        for mirror in mirrors:
            assert mirror.is_dir() and not mirror.is_symlink()
            assert sorted(path.name for path in mirror.iterdir()) == ["SKILL.md", "references"]
            assert not (mirror / "SKILL.md").is_symlink()
            assert os.readlink(mirror / "references") == "../../../.agents/skills/sample/references"

        assert mirror_harnesses(workspace, dry_run=True) is True
        assert mirror_harnesses(workspace, dry_run=False) is False
        assert mirror_harnesses(workspace, dry_run=True) is False
        assert all(os.readlink(mirror) == "../../.agents/skills/sample" for mirror in mirrors)

    def test_skill_md_copy_drift_is_detected(self, workspace: Workspace) -> None:
        """Test that a dry run reports a SKILL.md copy that no longer matches its source."""

        skill = agents_dir(workspace) / "skills/sample"
        materialize_skill(skill / "SKILL.md", SkillFrontMatterFactory.build(name="sample"))
        materialize_tree(skill, {"tests/case.md": "answer\n"})
        excluding = Workspace(root=workspace.root, skill_excludes=("tests",))

        assert mirror_harnesses(excluding, dry_run=False) is False

        materialize_skill(skill / "SKILL.md", SkillFrontMatterFactory.build(name="sample"), body="Changed.")

        assert mirror_harnesses(excluding, dry_run=True) is True
        assert mirror_harnesses(excluding, dry_run=False) is False
        assert (workspace.root / ".codex/skills/sample/SKILL.md").read_text() == (
            skill / "SKILL.md"
        ).read_text()
