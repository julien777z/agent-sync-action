import logging

import pytest

from agent_sync.config import ActionConfig
from agent_sync.external_resources.sync import sync_external_resources
from agent_sync.models.registry import ExternalSkill, ResourcesRegistry
from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.workspace import agents_dir, output_root
from test_utils.factories import ExternalDirectoryFactory, ExternalSkillFactory
from tests.utils.sources import materialize_registry
from tests.utils.upstreams import stub_external_directory_upstream, stub_skill_upstream


@pytest.mark.usefixtures("skills_cli")
class TestExternalResourceSync:
    """Test that a registry's resources are vendored and reported."""

    def test_vendored_skill_reaches_harness_mirrors(
        self, workspace: Workspace, monkeypatch: pytest.MonkeyPatch, vendored_skill: ExternalSkill
    ) -> None:
        """Test that an installed external skill reaches every supported harness."""

        stub_skill_upstream(monkeypatch)
        materialize_registry(
            agents_dir(workspace) / "external_resources.json",
            ResourcesRegistry(resources=[vendored_skill]),
        )

        sync_external_resources(workspace, dry_run=False, config=ActionConfig())

        mirror_harnesses(workspace, dry_run=False)

        for harness in (".claude", ".cursor", ".codex"):
            document = output_root(workspace) / harness / "skills/local-skill/SKILL.md"
            assert document.is_file()
            assert "name: local-skill" in document.read_text()

    def test_dry_run_reports_changes(
        self,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
        vendored_skill: ExternalSkill,
    ) -> None:
        """Test that a dry run reports each kind of external resource it would change and writes neither."""

        caplog.set_level(logging.INFO)

        directory = ExternalDirectoryFactory.build()
        stub_skill_upstream(monkeypatch)
        stub_external_directory_upstream(monkeypatch, directory, {"guide.md": "# Guide\n"})
        materialize_registry(
            agents_dir(workspace) / "external_resources.json",
            ResourcesRegistry(resources=[vendored_skill, directory]),
        )

        sync_external_resources(workspace, dry_run=True, config=ActionConfig())

        assert f"{vendored_skill.local_name} ({vendored_skill.repo}): would update" in caplog.text
        assert f"{directory.name} ({directory.repo}): would update" in caplog.text
        assert "2 of 2 external resource(s) would change." in caplog.text
        assert not (agents_dir(workspace) / "skills").exists()
        assert not (agents_dir(workspace) / "resources").exists()

    def test_disabled_update_skips_vendoring(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
    ) -> None:
        """Test that disabled entries leave existing local skills untouched."""

        stub_skill_upstream(monkeypatch)
        materialize_registry(
            agents_dir(workspace) / "external_resources.json",
            ResourcesRegistry(resources=[ExternalSkillFactory.build(update_on_sync=False)]),
        )

        local_skill = agents_dir(workspace) / "skills/sample/SKILL.md"
        local_skill.parent.mkdir(parents=True)
        local_skill.write_text("local\n")

        sync_external_resources(workspace, dry_run=False, config=ActionConfig())

        assert local_skill.read_text() == "local\n"
