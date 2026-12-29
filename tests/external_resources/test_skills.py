from pathlib import Path

import pytest

from agent_sync.config import ActionConfig
from agent_sync.external_resources.skills import normalize_skill_metadata, update_external_skill
from agent_sync.models.registry import ExternalSkill
from agent_sync.models.workspace import Workspace
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import agents_dir
from test_utils.factories import ExternalSkillFactory, SkillFrontMatterFactory
from tests.utils.sources import materialize_skill
from tests.utils.upstreams import stub_skill_upstream


@pytest.mark.usefixtures("skills_cli")
class TestExternalSkills:
    """Test that vendored skills are installed, refreshed and moved."""

    @pytest.mark.parametrize(
        "own_files", [{"upstream-skill/LICENSE": "Selected license\n"}, {}], ids=["own-license", "no-license"]
    )
    def test_repository_license_wins_collision(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
        vendored_skill: ExternalSkill,
        own_files: dict[str, str],
    ) -> None:
        """Test that a nested skill installs the repository license, with or without its own."""

        stub_skill_upstream(
            monkeypatch,
            files={"LICENSE": "Repository license\n", **own_files},
            source_directory="upstream-skill",
        )

        assert update_external_skill(
            vendored_skill,
            agents_dir(workspace) / "skills",
            dry_run=False,
            config=ActionConfig(),
        )

        assert (agents_dir(workspace) / "skills/local-skill/LICENSE").read_text() == "Repository license\n"

    def test_legal_directory_collision_fails(
        self, monkeypatch: pytest.MonkeyPatch, workspace: Workspace, vendored_skill: ExternalSkill
    ) -> None:
        """Test that an installed directory cannot take the place of a legal file."""

        stub_skill_upstream(
            monkeypatch,
            files={"LICENSE": "Repository license\n", "upstream-skill/LICENSE/notes.txt": "Notes.\n"},
            source_directory="upstream-skill",
        )

        with pytest.raises(AgentSyncError, match="Conflicting legal directory"):
            update_external_skill(
                vendored_skill,
                agents_dir(workspace) / "skills",
                dry_run=False,
                config=ActionConfig(),
            )

    @pytest.mark.parametrize("linked", [False, True], ids=["directory", "link"])
    def test_source_path_selects_one_directory(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
        vendored_skill: ExternalSkill,
        linked: bool,
    ) -> None:
        """Test that only the selected source directory is installed and a linked one is refused."""

        skill = vendored_skill.model_copy(update={"source_path": "collection/sample"})
        document = "---\nname: upstream-skill\ndescription: A skill.\n---\n\n{body}\n"

        if linked:
            stub_skill_upstream(
                monkeypatch,
                source_directory="archive/sample",
                links={"collection/sample": "../archive/sample"},
            )
        else:
            stub_skill_upstream(
                monkeypatch,
                document.format(body="Selected source."),
                files={"archive/sample/SKILL.md": document.format(body="Archived source.")},
                source_directory="collection/sample",
            )

        skills_dir = agents_dir(workspace) / "skills"

        if linked:
            with pytest.raises(AgentSyncError, match="contain no links"):
                update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())

            assert not skills_dir.exists()
        else:
            assert update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())
            assert "Selected source." in (skills_dir / skill.relative_path / "SKILL.md").read_text()

    @pytest.mark.parametrize(
        ("source_path", "error"),
        [
            (None, r"`skills add example/repository --skill upstream-skill` failed \(exit 1\)"),
            ("collection/sample", "must declare the selected skill 'upstream-skill'"),
        ],
        ids=["failed-installer", "mismatched-name"],
    )
    def test_undeclared_upstream_name_fails(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
        vendored_skill: ExternalSkill,
        source_path: str | None,
        error: str,
    ) -> None:
        """Test that a repository declaring only another skill fails before anything is vendored."""

        stub_skill_upstream(
            monkeypatch,
            "---\nname: another-skill\ndescription: A skill.\n---\n\nContent.\n",
            source_directory=source_path or "",
        )

        skill = vendored_skill.model_copy(update={"source_path": source_path})
        skills_dir = agents_dir(workspace) / "skills"

        with pytest.raises(AgentSyncError, match=error):
            update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())

        assert not skills_dir.exists()

    def test_repository_root_assets_are_kept(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
        vendored_skill: ExternalSkill,
    ) -> None:
        """Test that a skill at the repository root is vendored with its assets."""

        stub_skill_upstream(
            monkeypatch,
            files={"guide.md": "Guide.\n", "references/api.md": "API.\n"},
        )

        skills_dir = agents_dir(workspace) / "skills"

        update_external_skill(vendored_skill, skills_dir, dry_run=False, config=ActionConfig())

        vendored = skills_dir / vendored_skill.local_name
        assert (vendored / "guide.md").read_text() == "Guide.\n"
        assert (vendored / "references/api.md").read_text() == "API.\n"

    def test_harness_copy_does_not_block_vendoring(
        self, monkeypatch: pytest.MonkeyPatch, workspace: Workspace, vendored_skill: ExternalSkill
    ) -> None:
        """Test that a repository also holding a harness's copy of the skill still vendors it."""

        document = "---\nname: upstream-skill\ndescription: A skill.\n---\n\nContent.\n"
        stub_skill_upstream(
            monkeypatch,
            document,
            files={".cursor/skills/upstream-skill/SKILL.md": document},
            source_directory="skills/upstream-skill",
        )

        skills_dir = agents_dir(workspace) / "skills"

        assert update_external_skill(vendored_skill, skills_dir, dry_run=False, config=ActionConfig())
        assert "Content." in (skills_dir / vendored_skill.local_name / "SKILL.md").read_text()

    def test_vendor_renames_upstream_metadata_for_the_local_directory(
        self, tmp_path: Path, vendored_skill: ExternalSkill
    ) -> None:
        """Test that a selected upstream slug becomes valid local canonical metadata."""

        installed = tmp_path / vendored_skill.local_name
        installed.mkdir()
        (installed / "SKILL.md").write_text(
            "---\n"
            "name: upstream-skill\n"
            "description: A skill.\n"
            "metadata:\n"
            "  folder: frontend\n"
            "---\n\n"
            "# Skill\n"
        )

        normalize_skill_metadata(installed, vendored_skill, short_description=None)

        assert (installed / "SKILL.md").read_text() == (
            "---\n"
            "name: local-skill\n"
            "description: A skill.\n"
            "metadata:\n"
            "  folder: frontend\n"
            "  source: https://github.com/example/repository\n"
            "---\n\n"
            "# Skill\n"
        )

    def test_vendor_drops_harness_ui_metadata(self, tmp_path: Path) -> None:
        """Test that OpenAI metadata is removed without discarding other skill assets."""

        installed = tmp_path / "renamed-skill"
        installed.mkdir()
        (installed / "SKILL.md").write_text("---\nname: original\ndescription: A skill.\n---\n")
        harness_file = installed / "agents/openai.yaml"
        harness_file.parent.mkdir()
        harness_file.write_text('display_name: "/original"\n')
        other_asset = harness_file.parent / "guide.md"
        other_asset.write_text("Skill reference.\n")
        skill = ExternalSkillFactory.build(name="original", skill_name_override="renamed-skill")

        normalize_skill_metadata(installed, skill, short_description=None)

        assert "name: renamed-skill\n" in (installed / "SKILL.md").read_text()
        assert not harness_file.exists()
        assert other_asset.read_text() == "Skill reference.\n"

    def test_first_install_uses_declared_category(
        self, monkeypatch: pytest.MonkeyPatch, workspace: Workspace, vendored_skill: ExternalSkill
    ) -> None:
        """Test that a first install lands in the folder the registry declares."""

        stub_skill_upstream(monkeypatch)
        skill = vendored_skill.model_copy(update={"category": "review/style"})

        assert update_external_skill(
            skill, agents_dir(workspace) / "skills", dry_run=False, config=ActionConfig()
        )

        assert "Content." in (agents_dir(workspace) / "skills/review/style/local-skill/SKILL.md").read_text()
        assert not (agents_dir(workspace) / "skills/local-skill").exists()

    def test_override_renames_existing_install(
        self, monkeypatch: pytest.MonkeyPatch, workspace: Workspace, vendored_skill: ExternalSkill
    ) -> None:
        """Test that an override renames an existing managed skill."""

        stub_skill_upstream(monkeypatch)
        skills_dir = agents_dir(workspace) / "skills"
        previous = skills_dir / "review/local-skill"
        materialize_skill(
            previous / "SKILL.md",
            SkillFrontMatterFactory.build(
                name=vendored_skill.name,
                metadata={"source": f"https://github.com/{vendored_skill.repo}"},
            ),
            body="Old.",
        )

        skill = vendored_skill.model_copy(
            update={"category": "review", "skill_name_override": "renamed-skill"}
        )

        assert update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())
        renamed = skills_dir / "review/renamed-skill/SKILL.md"
        assert "name: renamed-skill\n" in renamed.read_text()
        assert not previous.exists()

    def test_rename_onto_existing_install_fails(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
        vendored_skill: ExternalSkill,
    ) -> None:
        """Test that a rename fails while both the old and the new name are installed."""

        stub_skill_upstream(monkeypatch)
        skill = vendored_skill.model_copy(update={"skill_name_override": "renamed-skill"})
        skills_dir = agents_dir(workspace) / "skills"
        documents = [skills_dir / name / "SKILL.md" for name in (skill.name, skill.local_name)]

        for document in documents:
            materialize_skill(document, SkillFrontMatterFactory.build(name=document.parent.name))

        with pytest.raises(AgentSyncError, match="Both 'local-skill' and 'renamed-skill' exist"):
            update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())

        assert all(document.exists() for document in documents)

    def test_refresh_keeps_local_short_description(
        self, monkeypatch: pytest.MonkeyPatch, workspace: Workspace, vendored_skill: ExternalSkill
    ) -> None:
        """Test that an upstream refresh keeps the local summary while updating the body."""

        stub_skill_upstream(monkeypatch)
        skill_document = agents_dir(workspace) / "skills/local-skill/SKILL.md"
        materialize_skill(
            skill_document,
            SkillFrontMatterFactory.build(
                name=vendored_skill.local_name,
                short_description="Find and fix a stuck job.",
                metadata={
                    "source": f"https://github.com/{vendored_skill.repo}",
                    "agent_sync_local_short_description": True,
                },
            ),
            body="Old content.",
        )

        assert update_external_skill(
            vendored_skill,
            agents_dir(workspace) / "skills",
            dry_run=False,
            config=ActionConfig(),
        )

        refreshed = skill_document.read_text()
        assert "short_description: Find and fix a stuck job.\n" in refreshed
        assert "Content." in refreshed
        assert "Old content." not in refreshed

        assert not update_external_skill(
            vendored_skill, agents_dir(workspace) / "skills", dry_run=True, config=ActionConfig()
        )

    def test_unmarked_summary_requires_origin(
        self, monkeypatch: pytest.MonkeyPatch, workspace: Workspace, vendored_skill: ExternalSkill
    ) -> None:
        """Test that a summary of unknown origin stops the refresh until it is classified."""

        stub_skill_upstream(monkeypatch)
        skill_document = agents_dir(workspace) / "skills/local-skill/SKILL.md"
        materialize_skill(
            skill_document,
            SkillFrontMatterFactory.build(
                name=vendored_skill.local_name,
                short_description="Existing summary.",
                metadata={"source": f"https://github.com/{vendored_skill.repo}"},
            ),
        )

        original = skill_document.read_text()

        with pytest.raises(AgentSyncError, match="Skill summary origin is unknown"):
            update_external_skill(
                vendored_skill,
                agents_dir(workspace) / "skills",
                dry_run=False,
                config=ActionConfig(),
            )

        assert skill_document.read_text() == original

    @pytest.mark.parametrize(
        ("local_summary", "expected_summary"),
        [(None, "New upstream summary."), ("Local summary.", "Local summary.")],
        ids=["untouched", "edited"],
    )
    def test_summary_refresh_respects_local_edits(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
        local_summary: str | None,
        expected_summary: str,
        vendored_skill: ExternalSkill,
    ) -> None:
        """Test that an upstream summary refreshes unless the installed value was edited locally."""

        def upstream_document(summary: str, body: str) -> str:
            """Write the upstream skill with one summary and body."""

            return (
                "---\nname: upstream-skill\ndescription: A skill.\n"
                f"short_description: {summary}\n---\n\n{body}\n"
            )

        skills_dir = agents_dir(workspace) / "skills"
        stub_skill_upstream(monkeypatch, upstream_document("Old upstream summary.", "Old content."))
        assert update_external_skill(vendored_skill, skills_dir, dry_run=False, config=ActionConfig())
        skill_document = skills_dir / "local-skill/SKILL.md"
        if local_summary is not None:
            skill_document.write_text(
                skill_document.read_text().replace(
                    "\nshort_description: Old upstream summary.\n",
                    f"\nshort_description: {local_summary}\n",
                )
            )

        stub_skill_upstream(monkeypatch, upstream_document("New upstream summary.", "New content."))
        assert update_external_skill(vendored_skill, skills_dir, dry_run=False, config=ActionConfig())
        refreshed = skill_document.read_text()
        assert f"\nshort_description: {expected_summary}\n" in refreshed
        assert "  agent_sync_upstream_short_description: New upstream summary.\n" in refreshed
        assert "New content." in refreshed
        if local_summary is not None:
            assert "  agent_sync_local_short_description: true\n" in refreshed
            for upstream_summary in (local_summary, "Later upstream summary."):
                stub_skill_upstream(monkeypatch, upstream_document(upstream_summary, "Later content."))
                assert update_external_skill(vendored_skill, skills_dir, dry_run=False, config=ActionConfig())
                assert f"\nshort_description: {local_summary}\n" in skill_document.read_text()
        else:
            assert "agent_sync_local_short_description" not in refreshed

        assert not update_external_skill(vendored_skill, skills_dir, dry_run=True, config=ActionConfig())

    def test_occupied_destination_fails(
        self, monkeypatch: pytest.MonkeyPatch, workspace: Workspace, vendored_skill: ExternalSkill
    ) -> None:
        """Test that an occupied destination preserves both skill directories."""

        stub_skill_upstream(monkeypatch)
        skills_dir = agents_dir(workspace) / "skills"
        current = skills_dir / vendored_skill.local_name / "SKILL.md"
        materialize_skill(
            current,
            SkillFrontMatterFactory.build(
                name=vendored_skill.local_name,
                metadata={"source": f"https://github.com/{vendored_skill.repo}"},
            ),
        )

        original = current.read_text()
        destination = skills_dir / "review" / vendored_skill.local_name
        destination.mkdir(parents=True)
        marker = destination / "unrelated.txt"
        marker.write_text("keep\n")
        skill = vendored_skill.model_copy(update={"category": "review"})

        with pytest.raises(AgentSyncError, match="destination already exists"):
            update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())

        assert current.read_text() == original
        assert marker.read_text() == "keep\n"

    def test_unmanaged_same_name_is_preserved(
        self, monkeypatch: pytest.MonkeyPatch, workspace: Workspace, vendored_skill: ExternalSkill
    ) -> None:
        """Test that an unmanaged same-named skill survives a registry refresh."""

        stub_skill_upstream(monkeypatch)
        skills_dir = agents_dir(workspace) / "skills"
        current = skills_dir / vendored_skill.local_name / "SKILL.md"
        materialize_skill(current, SkillFrontMatterFactory.build(name=vendored_skill.local_name))
        original = current.read_text()
        skill = vendored_skill.model_copy(update={"category": "review"})

        with pytest.raises(AgentSyncError, match="not managed"):
            update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())

        assert current.read_text() == original
        assert not (skills_dir / "review" / vendored_skill.local_name).exists()

    def test_linked_same_name_is_preserved(
        self, monkeypatch: pytest.MonkeyPatch, workspace: Workspace, vendored_skill: ExternalSkill
    ) -> None:
        """Test that a linked skill cannot be claimed as a managed installation."""

        stub_skill_upstream(monkeypatch)
        skills_dir = agents_dir(workspace) / "skills"
        source = workspace.root / "linked-skill" / "SKILL.md"
        materialize_skill(
            source,
            SkillFrontMatterFactory.build(
                name=vendored_skill.local_name,
                metadata={"source": f"https://github.com/{vendored_skill.repo}"},
            ),
        )

        link = skills_dir / vendored_skill.local_name
        skills_dir.mkdir(parents=True, exist_ok=True)
        link.symlink_to(source.parent, target_is_directory=True)
        skill = vendored_skill.model_copy(update={"category": "review"})

        with pytest.raises(AgentSyncError, match="not a managed installation"):
            update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())

        assert link.is_symlink()
        assert source.exists()

    def test_category_holding_document_fails(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
        vendored_skill: ExternalSkill,
    ) -> None:
        """Test that a category folder that is itself a skill receives no other skill."""

        stub_skill_upstream(monkeypatch)
        skills_dir = agents_dir(workspace) / "skills"
        occupant = skills_dir / "review"
        materialize_skill(occupant / "SKILL.md", SkillFrontMatterFactory.build(name=occupant.name))
        skill = vendored_skill.model_copy(update={"category": occupant.name})

        with pytest.raises(AgentSyncError, match="category is occupied by a skill"):
            update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())

        assert [path.name for path in occupant.iterdir()] == ["SKILL.md"]

    @pytest.mark.parametrize(
        ("current", "category", "expected"),
        [
            ("local-skill", "review", "review/local-skill"),
            ("review/local-skill", None, "local-skill"),
            ("review/local-skill", "authoring", "authoring/local-skill"),
            ("review/local-skill", "review", "review/local-skill"),
        ],
        ids=["into-category", "out-of-category", "between-categories", "unmoved"],
    )
    def test_category_change_moves_install(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
        current: str,
        category: str | None,
        expected: str,
        vendored_skill: ExternalSkill,
    ) -> None:
        """Test that the registry's folder wins over wherever the skill currently sits."""

        stub_skill_upstream(monkeypatch)
        skill = vendored_skill.model_copy(update={"category": category})
        skills_dir = agents_dir(workspace) / "skills"
        stray = skills_dir / current
        stray.mkdir(parents=True)
        (stray / "SKILL.md").write_text(
            "---\nname: local-skill\ndescription: A skill.\nmetadata:\n"
            "  source: https://github.com/example/repository\n---\n\nOld.\n"
        )

        assert update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())

        assert "Content." in (skills_dir / expected / "SKILL.md").read_text()
        assert list(skills_dir.rglob("SKILL.md")) == [skills_dir / expected / "SKILL.md"]
        assert all(any(path.iterdir()) for path in skills_dir.rglob("*") if path.is_dir())

    def test_move_keeps_occupied_folder(
        self, monkeypatch: pytest.MonkeyPatch, workspace: Workspace, vendored_skill: ExternalSkill
    ) -> None:
        """Test that a move removes only the folders it emptied."""

        stub_skill_upstream(monkeypatch)
        skills_dir = agents_dir(workspace) / "skills"
        for name in ("local-skill", "neighbor"):
            materialize_skill(
                skills_dir / "review" / name / "SKILL.md",
                SkillFrontMatterFactory.build(
                    name=name,
                    metadata=(
                        {"source": f"https://github.com/{vendored_skill.repo}"}
                        if name == vendored_skill.name
                        else None
                    ),
                ),
            )

        assert update_external_skill(vendored_skill, skills_dir, dry_run=False, config=ActionConfig())

        assert (skills_dir / "local-skill/SKILL.md").exists()
        assert not (skills_dir / "review/local-skill").exists()
        assert (skills_dir / "review/neighbor/SKILL.md").exists()

    def test_dry_run_reports_a_pending_move_without_moving(
        self, monkeypatch: pytest.MonkeyPatch, workspace: Workspace, vendored_skill: ExternalSkill
    ) -> None:
        """Test that a dry run reports an identical skill in the wrong folder as a change."""

        stub_skill_upstream(monkeypatch)
        skills_dir = agents_dir(workspace) / "skills"
        stray = skills_dir / "local-skill"
        stray.mkdir(parents=True)
        (stray / "SKILL.md").write_text(
            "---\nname: local-skill\ndescription: A skill.\nmetadata:\n"
            "  source: https://github.com/example/repository\n---\n\nContent.\n"
        )

        skill = vendored_skill.model_copy(update={"category": "review"})

        assert update_external_skill(skill, skills_dir, dry_run=True, config=ActionConfig())

        assert (stray / "SKILL.md").exists()
        assert not (skills_dir / "review").exists()
