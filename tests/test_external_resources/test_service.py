import logging
import re
from pathlib import Path

import pytest

from agent_sync.config import ActionConfig
from agent_sync.external_resources import sync
from agent_sync.models.registry import ExternalSkill
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.models.workspace import Workspace
from agent_sync.workspace import agents_dir, output_root
from tests.factories import (
    ExternalSkillFactory,
    ResourcesRegistryFactory,
    ROOT_LEVEL_SKILL,
    materialize_registry,
    stub_skill_upstream,
)


class TestExternalSkillService:
    """Test that registry orchestration and dry-run change reporting work."""

    def test_missing_registry_is_clean(self, workspace: Workspace) -> None:
        """Test that an absent optional registry is a successful no-op."""

        assert sync.sync_external_resources(workspace, dry_run=True, config=ActionConfig()) is None

    def test_vendored_skill_reaches_harness_mirrors(
        self, workspace: Workspace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test that an installed external skill reaches every supported harness."""

        stub_skill_upstream(monkeypatch)
        materialize_registry(
            agents_dir(workspace) / "external_resources.json",
            ResourcesRegistryFactory.build(resources=[ROOT_LEVEL_SKILL]),
        )
        sync.sync_external_resources(workspace, dry_run=False, config=ActionConfig())

        assert mirror_harnesses(workspace, dry_run=False) is False

        for harness in (".claude", ".cursor", ".codex"):
            document = output_root(workspace) / harness / "skills/local-skill/SKILL.md"
            assert document.is_file()
            assert "name: local-skill" in document.read_text()

    def test_dry_run_reports_changes(
        self,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
    ) -> None:
        """Test that changed external skills are reported by a dry run."""

        caplog.set_level(logging.INFO)

        materialize_registry(
            agents_dir(workspace) / "external_resources.json",
            ResourcesRegistryFactory.build(resources=[ExternalSkillFactory.build()]),
        )

        def fake_update_external_skill(
            skill: ExternalSkill,
            skills_dir: Path,
            dry_run: bool,
            config: ActionConfig,
        ) -> bool:
            """Report one synthetic vendoring change."""

            return True

        monkeypatch.setattr(
            sync,
            "update_external_skill",
            fake_update_external_skill,
        )

        assert sync.sync_external_resources(workspace, dry_run=True, config=ActionConfig()) is None

        assert "sample (example/repository): would update" in caplog.text
        assert "1 of 1 external resource(s) would change." in caplog.text

    def test_disabled_update_on_sync_skips_vendoring(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
    ) -> None:
        """Test that disabled entries leave existing local skills untouched."""

        materialize_registry(
            agents_dir(workspace) / "external_resources.json",
            ResourcesRegistryFactory.build(resources=[ExternalSkillFactory.build(update_on_sync=False)]),
        )

        local_skill = agents_dir(workspace) / "skills/sample/SKILL.md"
        local_skill.parent.mkdir(parents=True)
        local_skill.write_text("local\n")

        def fail_update(
            resolved_workspace: Workspace,
            skill: ExternalSkill,
            skills_dir: Path,
            dry_run: bool,
            config: ActionConfig,
        ) -> bool:
            """Fail if a disabled skill reaches vendoring."""

            raise AssertionError("disabled skill must not be vendored")

        monkeypatch.setattr(sync, "update_external_skill", fail_update)

        assert sync.sync_external_resources(workspace, dry_run=False, config=ActionConfig()) is None

        assert local_skill.read_text() == "local\n"

    @pytest.mark.parametrize(
        "error",
        [
            RuntimeError("unreachable"),
            OSError("disk full"),
            UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
        ],
        ids=["fetch", "filesystem", "encoding"],
    )
    def test_failed_resource_leaves_the_others_updating(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
        error: Exception,
    ) -> None:
        """Test that resources after a failed one still update before the failure is raised."""

        failing = ExternalSkillFactory.build()
        materialize_registry(
            agents_dir(workspace) / "external_resources.json",
            ResourcesRegistryFactory.build(resources=[failing, ROOT_LEVEL_SKILL]),
        )

        stub_skill_upstream(monkeypatch)
        update_skill = sync.update_external_skill

        def fail_first_skill(
            skill: ExternalSkill, skills_dir: Path, dry_run: bool, config: ActionConfig
        ) -> bool:
            """Fail the first registered skill and update the rest."""

            if skill == failing:
                raise error

            return update_skill(skill, skills_dir, dry_run, config)

        monkeypatch.setattr(sync, "update_external_skill", fail_first_skill)

        with pytest.raises(RuntimeError, match=re.escape(f"{failing.name}: {error}")):
            sync.sync_external_resources(workspace, dry_run=False, config=ActionConfig())

        assert (agents_dir(workspace) / "skills" / ROOT_LEVEL_SKILL.local_name / "SKILL.md").is_file()
