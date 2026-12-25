import subprocess
from pathlib import Path
from typing import Literal

import pytest

from agent_sync.config import ActionConfig
from agent_sync.document import parse_markdown
from agent_sync.external_resources.installer import (
    SKILLS_CLI_AGENT,
    install_skill,
    locate_skill_directory,
    normalize_upstream_front_matter,
    supplement_root_assets,
)
from agent_sync.models.document import SkillFrontMatter
from agent_sync.utils import AgentSyncError
from test_utils.factories import ExternalSkillFactory, SkillFrontMatterFactory
from tests.utils.sources import materialize_skill, materialize_tree


class TestInstaller:
    """Test that upstream documents are normalized, located and installed."""

    @pytest.mark.parametrize(
        "field",
        ["description", "short_description"],
        ids=["description", "short-description"],
    )
    def test_downloaded_snapshot_is_installed(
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

        monkeypatch.setattr("agent_sync.external_resources.installer.subprocess.run", fake_run)

        config = ActionConfig(skills_cli_version="0.0.0")
        install_skill(ExternalSkillFactory.build(), tmp_path, source_root, config=config)

        installed_metadata, installed_body = parse_markdown(
            captured_documents[0], SkillFrontMatter, str(document)
        )

        assert getattr(installed_metadata, field) == metadata.description
        assert installed_body == expected_body
        assert str(source_root) in captured
        assert "skills@0.0.0" in captured
        assert captured[captured.index("-a") + 1] == SKILLS_CLI_AGENT

    @pytest.mark.parametrize(
        "content",
        [
            '---\nname: sample\ndescription: "Inspect: artifacts"\n---\n\nBody.\n',
            "---\nname: sample\ndescription: |\n  Inspect: artifacts\n---\n\nBody.\n",
            "---\nname: sample\ndescription: Inspect: artifacts\nmetadata: [\n---\n\nBody.\n",
            "---\nname: sample\ndescription: Inspect: artifacts\n",
            "# Sample\n\ndescription: Inspect: artifacts\n",
            "---\nname: [\ndescription: A skill.\n---\n\nBody.\n",
            "---\nname: sample\ndescription: Inspect: caf\u00e9\n---\n",
        ],
        ids=[
            "quoted-scalar",
            "literal-block",
            "unrecoverable-yaml",
            "unterminated-front-matter",
            "no-front-matter",
            "nothing-to-quote",
            "undecodable",
        ],
    )
    def test_preserves_other_upstream_documents(self, tmp_path: Path, content: str) -> None:
        """Test that valid or unrecoverable metadata remains byte-for-byte unchanged."""

        document = tmp_path / "SKILL.md"
        original = content.encode("latin-1")
        document.write_bytes(original)

        normalize_upstream_front_matter(tmp_path)

        assert document.read_bytes() == original

    def test_normalizes_end_of_file_front_matter(self, tmp_path: Path) -> None:
        """Test that malformed front matter closed at end of file is normalized."""

        document = tmp_path / "SKILL.md"
        document.write_text("---\nname: sample\ndescription: Inspect: artifacts\n---")

        normalize_upstream_front_matter(tmp_path)

        metadata, body = parse_markdown(document.read_text(), SkillFrontMatter, str(document))

        assert metadata.description == "Inspect: artifacts"
        assert body == ""

    def test_preserves_crlf_document_bytes(self, tmp_path: Path) -> None:
        """Test that normalization keeps CRLF document content unchanged outside metadata."""

        document = tmp_path / "SKILL.md"
        document.write_bytes(
            b"---\r\nname: sample\r\ndescription: Inspect: artifacts\r\n---\r\n\r\nBody.\r\n"
        )

        normalize_upstream_front_matter(tmp_path)

        assert document.read_bytes() == (
            b'---\r\nname: sample\r\ndescription: "Inspect: artifacts"\r\n---\r\n\r\nBody.\r\n'
        )

    def test_preserves_description_comment(self, tmp_path: Path) -> None:
        """Test that normalization preserves an inline YAML comment outside the description."""

        document = tmp_path / "SKILL.md"
        document.write_text("---\nname: sample\ndescription: Repair: parser # explanation\n---\n")

        normalize_upstream_front_matter(tmp_path)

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

        normalize_upstream_front_matter(tmp_path)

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

        assert locate_skill_directory(tmp_path, "sample", excluded_root=source_root) == installed

    def test_source_discovery_prefers_canonical_skill_over_harness_copies(self, tmp_path: Path) -> None:
        """Test that source discovery selects the canonical copy over harness mirrors."""

        for prefix in (".agents", ".claude", ".cursor", "plugin"):
            directory = tmp_path / prefix / "skills/sample"
            directory.mkdir(parents=True)
            (directory / "SKILL.md").write_text("---\nname: sample\ndescription: A skill.\n---\n\nContent.\n")

        assert locate_skill_directory(tmp_path, "sample") == (tmp_path / ".agents/skills/sample")

    def test_root_skill_is_found_by_metadata(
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

        assert locate_skill_directory(tmp_path, "root-skill") == tmp_path

    def test_renamed_directory_is_found_by_metadata(self, tmp_path: Path) -> None:
        """Test that a skill whose directory has another name is found by the name it declares."""

        front_matter = SkillFrontMatterFactory.build()
        neighbor = SkillFrontMatterFactory.build(name="neighbor")
        materialize_skill(tmp_path / "renamed/SKILL.md", front_matter)
        materialize_skill(tmp_path / "neighbor/SKILL.md", neighbor)

        assert locate_skill_directory(tmp_path, front_matter.name) == tmp_path / "renamed"

    @pytest.mark.parametrize("directory", ["", "neighbor"], ids=["root", "neighbor"])
    @pytest.mark.parametrize(
        "content", [b"\xff", b"---\nname: [\n---\n"], ids=["undecodable", "invalid-yaml"]
    )
    def test_unreadable_neighbor_is_ignored(self, tmp_path: Path, directory: str, content: bytes) -> None:
        """Test that an unreadable document elsewhere in a repository does not hide the wanted skill."""

        front_matter = SkillFrontMatterFactory.build()
        materialize_skill(tmp_path / "renamed/SKILL.md", front_matter)

        unreadable = tmp_path / directory / "SKILL.md"
        unreadable.parent.mkdir(exist_ok=True)
        unreadable.write_bytes(content)

        assert locate_skill_directory(tmp_path, front_matter.name) == tmp_path / "renamed"

    def test_ambiguous_skill_fails(self, tmp_path: Path) -> None:
        """Test that two directories matching one skill fail instead of vendoring either."""

        front_matter = SkillFrontMatterFactory.build()

        for collection in ("first", "second"):
            materialize_skill(tmp_path / collection / front_matter.name / "SKILL.md", front_matter)

        with pytest.raises(AgentSyncError, match=f"Could not locate one skill '{front_matter.name}'"):
            locate_skill_directory(tmp_path, front_matter.name)

    def test_build_files_are_not_supplemented(self, tmp_path: Path) -> None:
        """Test that a repository root supplies its assets but none of its build or hidden files."""

        source_root = tmp_path / "source"
        destination = tmp_path / "installed"
        destination.mkdir()
        materialize_tree(
            source_root,
            {
                "guide.md": "Guide.\n",
                "references/api.md": "API.\n",
                "package.json": "{}\n",
                ".gitignore": "dist/\n",
            },
        )

        supplement_root_assets(destination, source_root)

        assert (destination / "guide.md").read_text() == "Guide.\n"
        assert (destination / "references/api.md").read_text() == "API.\n"
        assert {path.name for path in destination.iterdir()} == {"guide.md", "references"}
