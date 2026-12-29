import shutil
import subprocess
from pathlib import Path
from typing import Literal

import pytest

from agent_sync.config import ActionConfig
from agent_sync.document import parse_markdown
from agent_sync.external_resources.installer import (
    SKILLS_CLI_AGENT,
    install_skill,
    normalize_upstream_front_matter,
)
from agent_sync.models.document import SkillFrontMatter
from agent_sync.utils import AgentSyncError
from test_utils.factories import ExternalSkillFactory, SkillFrontMatterFactory
from tests.utils.sources import materialize_skill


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

        def fake_run(command: list[str], *, directory: Path) -> subprocess.CompletedProcess[str]:
            """Capture one installer invocation and install the document it was given."""

            captured.extend(command)
            shutil.copytree(document.parent, directory / ".agents/skills/installed")

            return subprocess.CompletedProcess(command, 0, "", "")

        monkeypatch.setattr("agent_sync.external_resources.installer.run_command", fake_run)

        config = ActionConfig(skills_cli_version="0.0.0")
        installed = install_skill(ExternalSkillFactory.build(), tmp_path, source_root, config=config)
        installed_document = installed / "SKILL.md"

        installed_metadata, installed_body = parse_markdown(
            installed_document.read_text(), SkillFrontMatter, str(installed_document)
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

    @pytest.mark.parametrize("names", [[], ["first", "second"]], ids=["none", "several"])
    def test_unexpected_install_count_fails(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, names: list[str]
    ) -> None:
        """Test that an installer succeeding without leaving exactly one skill fails the update."""

        def fake_run(command: list[str], *, directory: Path) -> subprocess.CompletedProcess[str]:
            """Install a skill under each name and report success."""

            for name in names:
                document = directory / ".agents/skills" / name / "SKILL.md"
                materialize_skill(document, SkillFrontMatterFactory.build(name=name))

            return subprocess.CompletedProcess(command, 0, "", "")

        monkeypatch.setattr("agent_sync.external_resources.installer.run_command", fake_run)

        with pytest.raises(AgentSyncError, match=f"installed {len(names)} skills instead of one"):
            install_skill(ExternalSkillFactory.build(), tmp_path, tmp_path / "source", ActionConfig())
