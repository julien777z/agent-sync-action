import subprocess
from pathlib import Path
from typing import Literal

import pytest

from agent_sync.config import ActionConfig
from agent_sync.document import parse_markdown
from agent_sync.external_resources import installer, skills
from agent_sync.external_resources.github import copy_legal_files, download_snapshot, resolve_revision
from agent_sync.external_resources.skills import normalize_skill_metadata, update_external_skill
from agent_sync.models.document import SkillFrontMatter
from agent_sync.models.registry import ExternalSkill
from agent_sync.models.workspace import Workspace
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import agents_dir
from tests.conftest import GitHubUpstream
from tests.factories import (
    VENDORED_SKILL,
    ExternalSkillFactory,
    SkillFrontMatterFactory,
    commit_files,
    materialize_skill,
    resolve_pinned_revision,
    stub_skill_upstream,
)


class TestExternalSkillBoundaries:
    """Test that immutable GitHub snapshots and installer behavior work."""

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

    @pytest.mark.parametrize("installed_license_kind", ["file", "link"])
    def test_skill_uses_repository_license_on_collision(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
        installed_license_kind: Literal["file", "link"],
    ) -> None:
        """A skill with its own license still installs the repository license."""

        stub_skill_upstream(
            monkeypatch,
            root_files={"LICENSE": "Repository license\n"},
            installed_license="Selected license\n",
            installed_license_kind=installed_license_kind,
            nested_skill=True,
        )

        assert update_external_skill(
            VENDORED_SKILL,
            agents_dir(workspace) / "skills",
            dry_run=False,
            config=ActionConfig(),
        )

        assert (agents_dir(workspace) / "skills/local-skill/LICENSE").read_text() == "Repository license\n"
        if installed_license_kind == "link":
            assert (
                agents_dir(workspace) / "skills/local-skill/asset.txt"
            ).read_text() == "Selected license\n"

    def test_skill_rejects_legal_directory_collision(
        self, monkeypatch: pytest.MonkeyPatch, workspace: Workspace
    ) -> None:
        """An installed skill directory cannot impersonate a legal file."""

        stub_skill_upstream(
            monkeypatch,
            root_files={"LICENSE": "Repository license\n"},
            installed_license="Selected license\n",
            installed_license_kind="directory",
            nested_skill=True,
        )

        with pytest.raises(AgentSyncError, match="Conflicting legal directory"):
            update_external_skill(
                VENDORED_SKILL,
                agents_dir(workspace) / "skills",
                dry_run=False,
                config=ActionConfig(),
            )

    @pytest.mark.parametrize(
        ("configured", "expected"),
        [("9.9.9", "9.9.9"), ("", ActionConfig.model_fields["skills_cli_version"].default)],
        ids=["override", "empty"],
    )
    def test_cli_version_setting(
        self, monkeypatch: pytest.MonkeyPatch, configured: str, expected: str
    ) -> None:
        """Test that the CLI version can be set without code changes and keeps its default when empty."""

        monkeypatch.setenv("AGENT_SYNC_SKILLS_CLI_VERSION", configured)

        assert ActionConfig().skills_cli_version == expected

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
        ) -> subprocess.CompletedProcess[str]:
            """Return an invalid revision lookup result."""

            environments.append(env)

            return subprocess.CompletedProcess(command, 0, "not-a-sha\tHEAD\n", "")

        monkeypatch.setattr(subprocess, "run", fake_run)

        with pytest.raises(AgentSyncError, match="git ls-remote"):
            resolve_revision("example/repository")

        assert [environment["GIT_TERMINAL_PROMPT"] for environment in environments] == ["0"]

    def test_snapshot_checks_out_pinned_revision(
        self, github_upstream: GitHubUpstream, tmp_path: Path
    ) -> None:
        """Test that a snapshot holds the pinned revision's files and no repository metadata."""

        source_root = download_snapshot(
            github_upstream.repository, github_upstream.revision, tmp_path / "source"
        )

        assert sorted(path.name for path in source_root.iterdir()) == ["LICENSE", "SKILL.md"]

    def test_snapshot_keeps_internal_links(self, github_upstream: GitHubUpstream, tmp_path: Path) -> None:
        """Test that a link to another file of the same repository is accepted."""

        (github_upstream.directory / "guide.md").symlink_to("SKILL.md")
        revision = commit_files(github_upstream.directory, {}, "link")

        source_root = download_snapshot(github_upstream.repository, revision, tmp_path / "source")

        assert (source_root / "guide.md").read_text() == (source_root / "SKILL.md").read_text()

    def test_snapshot_rejects_escaping_links(self, github_upstream: GitHubUpstream, tmp_path: Path) -> None:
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

    @pytest.mark.parametrize(
        "field",
        ["description", "short_description"],
        ids=["description", "short-description"],
    )
    def test_installer_uses_downloaded_snapshot(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        field: Literal["description", "short_description"],
    ) -> None:
        """Test that the installer receives the local immutable source directory."""

        source_root = tmp_path / "source"
        metadata = SkillFrontMatterFactory.build(description="Inspect artifacts: preserve evidence.")
        document = source_root / "skills" / metadata.name / "SKILL.md"
        materialize_skill(document, metadata)

        original = document.read_text()
        _, expected_body = parse_markdown(original, SkillFrontMatter, str(document))
        document.write_text(
            original.replace(
                f"description: '{metadata.description}'",
                f"description: {metadata.description}",
            )
            if field == "description"
            else original.replace("\n---\n", f"\nshort_description: {metadata.description}\n---\n")
        )

        captured: list[str] = []
        captured_documents: list[str] = []

        def fake_run(
            command: list[str],
            *,
            cwd: Path,
            capture_output: bool,
            text: bool,
            check: bool,
        ) -> subprocess.CompletedProcess[str]:
            """Capture one installer invocation."""

            captured.extend(command)
            captured_documents.append(document.read_text())

            return subprocess.CompletedProcess(command, 0, "", "")

        monkeypatch.setattr(installer.subprocess, "run", fake_run)

        config = ActionConfig(skills_cli_version="0.0.0")
        installer.install_skill(ExternalSkillFactory.build(), tmp_path, source_root, config=config)

        installed_metadata, installed_body = parse_markdown(
            captured_documents[0], SkillFrontMatter, str(document)
        )

        assert getattr(installed_metadata, field) == metadata.description
        assert installed_body == expected_body
        assert str(source_root) in captured
        assert "skills@0.0.0" in captured
        assert captured[captured.index("-a") + 1] == installer.SKILLS_CLI_AGENT

    @pytest.mark.parametrize(
        "content",
        [
            '---\nname: sample\ndescription: "Inspect: artifacts"\n---\n\nBody.\n',
            "---\nname: sample\ndescription: |\n  Inspect: artifacts\n---\n\nBody.\n",
            "---\nname: sample\ndescription: Inspect: artifacts\nmetadata: [\n---\n\nBody.\n",
            "---\nname: sample\ndescription: Inspect: artifacts\n",
            "---\nname: sample\ndescription: Inspect: caf\u00e9\n---\n",
        ],
        ids=[
            "quoted-scalar",
            "literal-block",
            "unrecoverable-yaml",
            "unterminated-front-matter",
            "undecodable",
        ],
    )
    def test_preserves_other_upstream_documents(self, tmp_path: Path, content: str) -> None:
        """Test that valid or unrecoverable metadata remains byte-for-byte unchanged."""

        document = tmp_path / "SKILL.md"
        original = content.encode("latin-1")
        document.write_bytes(original)

        installer.normalize_upstream_front_matter(tmp_path)

        assert document.read_bytes() == original

    def test_normalizes_end_of_file_front_matter(self, tmp_path: Path) -> None:
        """Test that malformed front matter closed at end of file is normalized."""

        document = tmp_path / "SKILL.md"
        document.write_text("---\nname: sample\ndescription: Inspect: artifacts\n---")

        installer.normalize_upstream_front_matter(tmp_path)

        metadata, body = parse_markdown(document.read_text(), SkillFrontMatter, str(document))

        assert metadata.description == "Inspect: artifacts"
        assert body == ""

    def test_preserves_crlf_document_bytes(self, tmp_path: Path) -> None:
        """Test that normalization keeps CRLF document content unchanged outside metadata."""

        document = tmp_path / "SKILL.md"
        document.write_bytes(
            b"---\r\nname: sample\r\ndescription: Inspect: artifacts\r\n---\r\n\r\nBody.\r\n"
        )

        installer.normalize_upstream_front_matter(tmp_path)

        assert document.read_bytes() == (
            b'---\r\nname: sample\r\ndescription: "Inspect: artifacts"\r\n---\r\n\r\nBody.\r\n'
        )

    def test_preserves_description_comment(self, tmp_path: Path) -> None:
        """Test that normalization preserves an inline YAML comment outside the description."""

        document = tmp_path / "SKILL.md"
        document.write_text("---\nname: sample\ndescription: Repair: parser # explanation\n---\n")

        installer.normalize_upstream_front_matter(tmp_path)

        content = document.read_text()
        metadata, _ = parse_markdown(content, SkillFrontMatter, str(document))

        assert metadata.description == "Repair: parser"
        assert 'description: "Repair: parser" # explanation' in content

    def test_skips_linked_upstream_documents(self, tmp_path: Path) -> None:
        """Test that description normalization never writes through upstream symlinks."""

        metadata = SkillFrontMatterFactory.build(description="Inspect artifacts: preserve evidence.")
        target = tmp_path / "target.md"
        materialize_skill(target, metadata)

        original = target.read_text().replace(
            f"description: '{metadata.description}'", f"description: {metadata.description}"
        )
        target.write_text(original)
        (tmp_path / "SKILL.md").symlink_to(target)

        installer.normalize_upstream_front_matter(tmp_path)

        assert target.read_text() == original

    def test_installed_skill_discovery_is_harness_neutral(self, tmp_path: Path) -> None:
        """Test that staging discovery does not depend on one harness directory."""

        source_root = tmp_path / "source/repository"
        source_root.mkdir(parents=True)
        (source_root / "SKILL.md").write_text(
            "---\nname: source\ndescription: Source skill.\n---\n\nSource.\n"
        )

        installed = tmp_path / ".staging/skills/sample"
        installed.mkdir(parents=True)
        (installed / "SKILL.md").write_text(
            "---\nname: sample\ndescription: Installed skill.\n---\n\nInstalled.\n"
        )

        assert installer.locate_skill_directory(tmp_path, "sample", excluded_root=source_root) == installed

    def test_source_discovery_prefers_canonical_skill_over_harness_copies(self, tmp_path: Path) -> None:
        """Test that source discovery selects the canonical copy over harness mirrors."""

        for prefix in (".agents", ".claude", ".cursor", "plugin"):
            directory = tmp_path / prefix / "skills/impeccable"
            directory.mkdir(parents=True)
            (directory / "SKILL.md").write_text(
                "---\nname: impeccable\ndescription: Design guidance.\n---\n\nContent.\n"
            )

        assert installer.locate_skill_directory(tmp_path, "impeccable") == (
            tmp_path / ".agents/skills/impeccable"
        )

    def test_source_skill_discovery_uses_metadata_for_a_root_skill(
        self,
        tmp_path: Path,
    ) -> None:
        """Test that root skills are found among sibling skill documents."""

        (tmp_path / "SKILL.md").write_text("---\nname: root-skill\ndescription: Root skill.\n---\n\nRoot.\n")
        nested = tmp_path / "skills/root-skill"
        nested.mkdir(parents=True)
        (nested / "SKILL.md").write_text(
            "---\nname: root-skill\ndescription: Nested skill.\n---\n\nNested.\n"
        )

        assert installer.locate_skill_directory(tmp_path, "root-skill") == tmp_path

    @pytest.mark.parametrize("linked", [False, True])
    def test_external_skill_selects_exact_source_path(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
        linked: bool,
    ) -> None:
        """Pass only the selected skill to the installer and reject linked sources."""

        skill = VENDORED_SKILL.model_copy(update={"source_path": "collection/sample"})

        def download(repository: str, revision: str, destination: Path) -> Path:
            """Serve the selected skill beside another one, or as a link to it."""

            root = destination / "repository"
            collection = root / "collection"
            other = root / "other/sample"
            collection.mkdir(parents=True)
            materialize_skill(other / "SKILL.md", SkillFrontMatterFactory.build(name=skill.upstream_skill))
            selected = collection / "sample"
            if linked:
                selected.symlink_to(other, target_is_directory=True)
            else:
                materialize_skill(
                    selected / "SKILL.md",
                    SkillFrontMatterFactory.build(name=skill.upstream_skill),
                    body="Selected source.",
                )

            return root

        def install(requested: ExternalSkill, work: Path, source: Path, config: ActionConfig) -> None:
            """Install the skill found at the selected source path."""

            assert source.relative_to(work) == Path("source/repository/collection/sample")
            target = work / "installed" / requested.upstream_skill / "SKILL.md"
            target.parent.mkdir(parents=True)
            target.write_text((source / "SKILL.md").read_text())

        monkeypatch.setattr(skills, "resolve_revision", resolve_pinned_revision)
        monkeypatch.setattr(skills, "download_snapshot", download)
        monkeypatch.setattr(skills, "install_skill", install)
        skills_dir = agents_dir(workspace) / "skills"

        if linked:
            with pytest.raises(AgentSyncError, match="contain no links"):
                update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())

            assert not skills_dir.exists()
        else:
            assert update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())
            assert "Selected source." in (skills_dir / skill.relative_path / "SKILL.md").read_text()

    def test_root_skill_keeps_repository_assets(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
    ) -> None:
        """Test that a skill at the repository root is vendored with its assets but no build files."""

        stub_skill_upstream(
            monkeypatch,
            root_files={"guide.md": "Guide.\n", "references/api.md": "API.\n", "package.json": "{}\n"},
        )

        skills_dir = agents_dir(workspace) / "skills"

        update_external_skill(VENDORED_SKILL, skills_dir, dry_run=False, config=ActionConfig())

        vendored = skills_dir / VENDORED_SKILL.local_name
        assert (vendored / "guide.md").read_text() == "Guide.\n"
        assert (vendored / "references/api.md").read_text() == "API.\n"
        assert not (vendored / "package.json").exists()

    def test_vendor_renames_upstream_metadata_for_the_local_directory(
        self,
        tmp_path: Path,
    ) -> None:
        """Test that a selected upstream slug becomes valid local canonical metadata."""

        installed = tmp_path / "react-best-practices"
        installed.mkdir()
        (installed / "SKILL.md").write_text(
            "---\n"
            "name: vercel-react-best-practices\n"
            "description: React guidance.\n"
            "metadata:\n"
            "  folder: frontend\n"
            "---\n\n"
            "# React\n"
        )

        skill = ExternalSkillFactory.build(
            name="react-best-practices",
            repo="vercel-labs/agent-skills",
            skill="vercel-react-best-practices",
        )

        normalize_skill_metadata(installed, skill, short_description=None)

        assert (installed / "SKILL.md").read_text() == (
            "---\n"
            "name: react-best-practices\n"
            "description: React guidance.\n"
            "metadata:\n"
            "  folder: frontend\n"
            "  source: https://github.com/vercel-labs/agent-skills\n"
            "---\n\n"
            "# React\n"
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

    def test_root_assets_do_not_restore_upstream_metadata(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
    ) -> None:
        """Test that root asset copying cannot undo the local metadata rewrite."""

        stub_skill_upstream(monkeypatch)

        assert update_external_skill(
            VENDORED_SKILL,
            agents_dir(workspace) / "skills",
            dry_run=False,
            config=ActionConfig(),
        )

        assert (agents_dir(workspace) / "skills/local-skill/SKILL.md").read_text() == (
            "---\n"
            "name: local-skill\n"
            "description: A skill.\n"
            "metadata:\n"
            "  source: https://github.com/example/repository\n"
            "---\n\n"
            "Content.\n"
        )

    def test_vendor_installs_a_new_skill_into_its_declared_category(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
    ) -> None:
        """Test that a first install lands in the folder the registry declares."""

        stub_skill_upstream(monkeypatch)
        skill = VENDORED_SKILL.model_copy(update={"category": "review/style"})

        assert update_external_skill(
            skill, agents_dir(workspace) / "skills", dry_run=False, config=ActionConfig()
        )

        assert "Content." in (agents_dir(workspace) / "skills/review/style/local-skill/SKILL.md").read_text()
        assert not (agents_dir(workspace) / "skills/local-skill").exists()

    def test_vendor_renames_an_existing_skill_with_an_override(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
    ) -> None:
        """Test that an override renames an existing managed skill."""

        stub_skill_upstream(monkeypatch)
        skills_dir = agents_dir(workspace) / "skills"
        previous = skills_dir / "review/local-skill"
        materialize_skill(
            previous / "SKILL.md",
            SkillFrontMatterFactory.build(
                name=VENDORED_SKILL.name,
                metadata={"source": f"https://github.com/{VENDORED_SKILL.repo}"},
            ),
            body="Old.",
        )

        skill = VENDORED_SKILL.model_copy(
            update={"category": "review", "skill_name_override": "renamed-skill"}
        )

        assert update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())
        renamed = skills_dir / "review/renamed-skill/SKILL.md"
        assert "name: renamed-skill\n" in renamed.read_text()
        assert not previous.exists()

    def test_vendor_updates_a_skill_in_its_declared_folder(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
    ) -> None:
        """Test that a skill already in its declared folder is refreshed where it is."""

        stub_skill_upstream(monkeypatch)
        skill = VENDORED_SKILL.model_copy(update={"category": "review"})
        grouped = agents_dir(workspace) / "skills/review/local-skill"
        materialize_skill(
            grouped / "SKILL.md",
            SkillFrontMatterFactory.build(
                name=VENDORED_SKILL.name,
                metadata={"source": f"https://github.com/{VENDORED_SKILL.repo}"},
            ),
            body="Old.",
        )

        assert update_external_skill(
            skill, agents_dir(workspace) / "skills", dry_run=False, config=ActionConfig()
        )

        assert "Content." in (grouped / "SKILL.md").read_text()
        assert not (agents_dir(workspace) / "skills/local-skill").exists()

    def test_vendor_keeps_local_short_description_on_refresh(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
    ) -> None:
        """An upstream refresh keeps the local README summary while updating the skill body."""

        stub_skill_upstream(monkeypatch)
        skill_document = agents_dir(workspace) / "skills/local-skill/SKILL.md"
        materialize_skill(
            skill_document,
            SkillFrontMatterFactory.build(
                name=VENDORED_SKILL.local_name,
                short_description="Find and fix a stuck job.",
                metadata={
                    "source": f"https://github.com/{VENDORED_SKILL.repo}",
                    "agent_sync_local_short_description": True,
                },
            ),
            body="Old content.",
        )

        assert update_external_skill(
            VENDORED_SKILL,
            agents_dir(workspace) / "skills",
            dry_run=False,
            config=ActionConfig(),
        )
        refreshed = skill_document.read_text()
        assert "short_description: Find and fix a stuck job.\n" in refreshed
        assert "Content." in refreshed
        assert "Old content." not in refreshed

        assert not update_external_skill(
            VENDORED_SKILL, agents_dir(workspace) / "skills", dry_run=True, config=ActionConfig()
        )

    def test_vendor_requires_origin_for_an_existing_unmarked_summary(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
    ) -> None:
        """An ambiguous existing summary requires classification before vendor refresh."""

        stub_skill_upstream(monkeypatch)
        skill_document = agents_dir(workspace) / "skills/local-skill/SKILL.md"
        materialize_skill(
            skill_document,
            SkillFrontMatterFactory.build(
                name=VENDORED_SKILL.local_name,
                short_description="Existing summary.",
                metadata={"source": f"https://github.com/{VENDORED_SKILL.repo}"},
            ),
        )
        original = skill_document.read_text()

        with pytest.raises(AgentSyncError, match="Skill summary origin is unknown"):
            update_external_skill(
                VENDORED_SKILL,
                agents_dir(workspace) / "skills",
                dry_run=False,
                config=ActionConfig(),
            )

        assert skill_document.read_text() == original

    @pytest.mark.parametrize(
        ("local_summary", "expected_summary"),
        [(None, "New upstream summary."), ("Local summary.", "Local summary.")],
    )
    def test_vendor_tracks_upstream_summary_without_overwriting_local_edits(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
        local_summary: str | None,
        expected_summary: str,
    ) -> None:
        """An upstream summary refreshes unless the installed value was edited locally."""

        def upstream_document(summary: str, body: str) -> str:
            """Write the upstream skill with one summary and body."""

            return (
                "---\nname: upstream-skill\ndescription: A skill.\n"
                f"short_description: {summary}\n---\n\n{body}\n"
            )

        skills_dir = agents_dir(workspace) / "skills"
        stub_skill_upstream(monkeypatch, upstream_document("Old upstream summary.", "Old content."))
        assert update_external_skill(VENDORED_SKILL, skills_dir, dry_run=False, config=ActionConfig())
        skill_document = skills_dir / "local-skill/SKILL.md"
        if local_summary is not None:
            skill_document.write_text(
                skill_document.read_text().replace(
                    "\nshort_description: Old upstream summary.\n",
                    f"\nshort_description: {local_summary}\n",
                )
            )

        stub_skill_upstream(monkeypatch, upstream_document("New upstream summary.", "New content."))
        assert update_external_skill(VENDORED_SKILL, skills_dir, dry_run=False, config=ActionConfig())
        refreshed = skill_document.read_text()
        assert f"\nshort_description: {expected_summary}\n" in refreshed
        assert "  agent_sync_upstream_short_description: New upstream summary.\n" in refreshed
        assert "New content." in refreshed
        if local_summary is not None:
            assert "  agent_sync_local_short_description: true\n" in refreshed
            for upstream_summary in (local_summary, "Later upstream summary."):
                stub_skill_upstream(monkeypatch, upstream_document(upstream_summary, "Later content."))
                assert update_external_skill(VENDORED_SKILL, skills_dir, dry_run=False, config=ActionConfig())
                assert f"\nshort_description: {local_summary}\n" in skill_document.read_text()
        else:
            assert "agent_sync_local_short_description" not in refreshed

        assert not update_external_skill(VENDORED_SKILL, skills_dir, dry_run=True, config=ActionConfig())

    def test_occupied_destination_preserves_existing_skill(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
    ) -> None:
        """Test that an occupied destination preserves both skill directories."""

        stub_skill_upstream(monkeypatch)
        skills_dir = agents_dir(workspace) / "skills"
        current = skills_dir / VENDORED_SKILL.local_name / "SKILL.md"
        materialize_skill(
            current,
            SkillFrontMatterFactory.build(
                name=VENDORED_SKILL.local_name,
                metadata={"source": f"https://github.com/{VENDORED_SKILL.repo}"},
            ),
        )
        original = current.read_text()
        destination = skills_dir / "review" / VENDORED_SKILL.local_name
        destination.mkdir(parents=True)
        marker = destination / "unrelated.txt"
        marker.write_text("keep\n")
        skill = VENDORED_SKILL.model_copy(update={"category": "review"})

        with pytest.raises(AgentSyncError, match="destination already exists"):
            update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())

        assert current.read_text() == original
        assert marker.read_text() == "keep\n"

    def test_unmanaged_same_name_preserves_existing_skill(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
    ) -> None:
        """Test that an unmanaged same-named skill survives a registry refresh."""

        stub_skill_upstream(monkeypatch)
        skills_dir = agents_dir(workspace) / "skills"
        current = skills_dir / VENDORED_SKILL.local_name / "SKILL.md"
        materialize_skill(current, SkillFrontMatterFactory.build(name=VENDORED_SKILL.local_name))
        original = current.read_text()
        skill = VENDORED_SKILL.model_copy(update={"category": "review"})

        with pytest.raises(AgentSyncError, match="not managed"):
            update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())

        assert current.read_text() == original
        assert not (skills_dir / "review" / VENDORED_SKILL.local_name).exists()

    def test_linked_same_name_preserves_existing_skill(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
    ) -> None:
        """Test that a linked skill cannot be claimed as a managed installation."""

        stub_skill_upstream(monkeypatch)
        skills_dir = agents_dir(workspace) / "skills"
        source = workspace.root / "linked-skill" / "SKILL.md"
        materialize_skill(
            source,
            SkillFrontMatterFactory.build(
                name=VENDORED_SKILL.local_name,
                metadata={"source": f"https://github.com/{VENDORED_SKILL.repo}"},
            ),
        )

        link = skills_dir / VENDORED_SKILL.local_name
        skills_dir.mkdir(parents=True, exist_ok=True)
        link.symlink_to(source.parent, target_is_directory=True)
        skill = VENDORED_SKILL.model_copy(update={"category": "review"})

        with pytest.raises(AgentSyncError, match="not a managed installation"):
            update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())

        assert link.is_symlink()
        assert source.exists()

    @pytest.mark.parametrize(
        ("current", "category", "expected"),
        [
            ("local-skill", "review", "review/local-skill"),
            ("review/local-skill", None, "local-skill"),
            ("review/local-skill", "authoring", "authoring/local-skill"),
        ],
    )
    def test_vendor_moves_a_skill_to_its_declared_folder(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
        current: str,
        category: str | None,
        expected: str,
    ) -> None:
        """Test that the registry's folder wins over wherever the skill currently sits."""

        stub_skill_upstream(monkeypatch)
        skill = VENDORED_SKILL.model_copy(update={"category": category})
        skills_dir = agents_dir(workspace) / "skills"
        stray = skills_dir / current
        stray.mkdir(parents=True)
        (stray / "SKILL.md").write_text(
            "---\nname: local-skill\ndescription: A skill.\nmetadata:\n"
            "  source: https://github.com/example/repository\n---\n\nContent.\n"
        )

        assert update_external_skill(skill, skills_dir, dry_run=False, config=ActionConfig())

        assert "Content." in (skills_dir / expected / "SKILL.md").read_text()
        assert list(skills_dir.rglob("SKILL.md")) == [skills_dir / expected / "SKILL.md"]
        assert all(any(path.iterdir()) for path in skills_dir.rglob("*") if path.is_dir())

    def test_moving_a_skill_keeps_a_folder_that_still_holds_others(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
    ) -> None:
        """Test that only folders the move emptied are removed."""

        stub_skill_upstream(monkeypatch)
        skills_dir = agents_dir(workspace) / "skills"
        for name in ("local-skill", "neighbour"):
            materialize_skill(
                skills_dir / "review" / name / "SKILL.md",
                SkillFrontMatterFactory.build(
                    name=name,
                    metadata=(
                        {"source": f"https://github.com/{VENDORED_SKILL.repo}"}
                        if name == VENDORED_SKILL.name
                        else None
                    ),
                ),
            )

        assert update_external_skill(VENDORED_SKILL, skills_dir, dry_run=False, config=ActionConfig())

        assert (skills_dir / "local-skill/SKILL.md").exists()
        assert not (skills_dir / "review/local-skill").exists()
        assert (skills_dir / "review/neighbour/SKILL.md").exists()

    def test_dry_run_reports_a_pending_move_without_moving(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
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

        skill = VENDORED_SKILL.model_copy(update={"category": "review"})

        assert update_external_skill(skill, skills_dir, dry_run=True, config=ActionConfig())

        assert (stray / "SKILL.md").exists()
        assert not (skills_dir / "review").exists()

    def test_vendor_preserves_root_legal_files_for_nested_skills(
        self,
        monkeypatch: pytest.MonkeyPatch,
        workspace: Workspace,
    ) -> None:
        """Test that nested external skills retain repository legal files."""

        stub_skill_upstream(monkeypatch, root_files={"LICENSE": "License text.\n"}, nested_skill=True)

        assert update_external_skill(
            VENDORED_SKILL,
            agents_dir(workspace) / "skills",
            dry_run=False,
            config=ActionConfig(),
        )

        assert (agents_dir(workspace) / "skills/local-skill/LICENSE").read_text() == "License text.\n"
