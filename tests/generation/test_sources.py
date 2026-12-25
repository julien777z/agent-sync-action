import json
import re
from pathlib import Path

import pytest

from agent_sync.generation.sources import load_generation_context, load_source_config
from agent_sync.models.output import Harness
from agent_sync.models.workspace import Workspace
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import agents_dir, models_dir, settings_dir
from test_utils.factories import RuleFrontMatterFactory, SkillFrontMatterFactory, SkillScriptCommandFactory
from tests.utils.sources import (
    materialize_permissions,
    materialize_rule,
    materialize_script_skill,
    materialize_skill,
    materialize_tree,
)


class TestCanonicalSources:
    """Test that canonical configuration is strict and typed."""

    def test_missing_optional_directories_produce_empty_configuration(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that absent optional configuration is represented explicitly."""

        source_config = load_source_config(workspace)

        assert source_config.settings == {}
        assert source_config.model_overrides == {}

    @pytest.mark.parametrize(
        "source", ["rules/sample.md", "permissions.json", "rules", "agents", "settings", "models", "skills"]
    )
    def test_dangling_links_fail(self, workspace: Workspace, source: str) -> None:
        """Test that a source linked to a missing target fails instead of leaving its guidance out."""

        link = agents_dir(workspace) / source
        link.parent.mkdir(exist_ok=True)
        link.symlink_to("missing")

        with pytest.raises(FileNotFoundError, match=str(link)):
            load_generation_context(workspace)

    def test_rules_ignore_directory_readme(self, workspace: Workspace) -> None:
        """Test that a README.md in the rules directory is not loaded as a rule."""

        folder = agents_dir(workspace) / "rules"
        folder.mkdir()
        (folder / "README.md").write_text("# Rules\n")
        materialize_rule(folder / "python.md", RuleFrontMatterFactory.build())

        assert [rule.slug for rule in load_generation_context(workspace).rules] == ["python"]

    @pytest.mark.parametrize(
        ("document", "error"),
        [
            ("---\nglobs: '**/*.py'\n---\n\n# Rule\n", "Scope a rule with 'paths'"),
            ("---\ndescription: A rule.\n\n# Rule\n", "Unterminated front matter"),
            ("---\ndescription: [\n---\n\n# Rule\n", "Invalid YAML front matter"),
        ],
        ids=["native-scope", "unterminated", "invalid-yaml"],
    )
    def test_invalid_rule_front_matter_fails(self, workspace: Workspace, document: str, error: str) -> None:
        """Test that a rule with unreadable front matter or Cursor's scope key fails naming the problem."""

        materialize_tree(agents_dir(workspace), {"rules/sample.md": document})

        with pytest.raises(AgentSyncError, match=error):
            load_generation_context(workspace)

    def test_duplicate_skill_slug_fails(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that the same slug in two grouping folders is rejected rather than silently shadowed."""

        front_matter = SkillFrontMatterFactory.build()
        skills_dir = agents_dir(workspace) / "skills"
        materialize_skill(skills_dir / "doctors" / front_matter.name / "SKILL.md", front_matter)
        materialize_skill(skills_dir / "git" / front_matter.name / "SKILL.md", front_matter)

        with pytest.raises(AgentSyncError, match="defined twice"):
            load_generation_context(workspace)

    @pytest.mark.parametrize(
        "second_copy", ["member-b/skills", ".agents/skills/local"], ids=["linked", "local"]
    )
    def test_linked_duplicate_skill_is_skipped(
        self,
        workspace: Workspace,
        caplog: pytest.LogCaptureFixture,
        second_copy: str,
    ) -> None:
        """Test that every copy of a name a linked tree shares is left out while other skills mirror."""

        shared = SkillFrontMatterFactory.build()
        other = SkillFrontMatterFactory.build(name="other-skill")
        skills_dir = agents_dir(workspace) / "skills"
        linked_copy = workspace.root / "member-a" / "skills" / shared.name / "SKILL.md"
        second = workspace.root / second_copy / shared.name / "SKILL.md"
        materialize_skill(linked_copy, shared)
        materialize_skill(second, shared)
        materialize_skill(workspace.root / "member-a" / "skills" / other.name / "SKILL.md", other)
        skills_dir.mkdir(exist_ok=True)

        for tree in {linked_copy.parent.parent, second.parent.parent} - {skills_dir / "local"}:
            (skills_dir / tree.parent.name).symlink_to(tree, target_is_directory=True)

        assert [source.slug for source in load_generation_context(workspace).skills] == [other.name]
        assert f"Skipping skill {shared.name!r}" in caplog.text
        assert str(skills_dir / "member-a" / shared.name) in caplog.text

    @pytest.mark.parametrize("as_symlink", [False, True], ids=["file", "symlink"])
    def test_harness_metadata_in_skill_fails(self, workspace: Workspace, as_symlink: bool) -> None:
        """Test that metadata only one harness reads cannot live in a canonical skill."""

        front_matter = SkillFrontMatterFactory.build()
        source = agents_dir(workspace) / "skills" / front_matter.name / "SKILL.md"
        materialize_skill(source, front_matter)
        metadata = source.parent / "agents/openai.yaml"
        metadata.parent.mkdir()
        if as_symlink:
            metadata.symlink_to("missing-openai.yaml")
        else:
            metadata.write_text("policy: {}\n")

        with pytest.raises(AgentSyncError, match="Repository skills cannot contain"):
            load_generation_context(workspace)

    @pytest.mark.parametrize(
        ("front_matter", "error"),
        [
            ("description: Does a thing.", "name\n  Field required"),
            ("name: sample-skill", "description\n  Field required"),
            ("name: another-skill\ndescription: Does a thing.", "must use directory name 'sample-skill'"),
            ("name: sample-skill\ndescription: '   '", "description\n.*must not be empty"),
        ],
        ids=["missing-name", "missing-description", "mismatched-name", "blank-description"],
    )
    def test_invalid_skill_metadata_fails(
        self,
        workspace: Workspace,
        front_matter: str,
        error: str,
    ) -> None:
        """Test that incomplete or misaligned skill metadata fails generation."""

        skill_dir = agents_dir(workspace) / "skills/sample-skill"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            f"---\n{front_matter}\n---\n\n# Sample Skill\n",
            encoding="utf-8",
        )

        with pytest.raises(AgentSyncError, match=error):
            load_generation_context(workspace)

    @pytest.mark.parametrize(
        ("overrides", "error"),
        [
            ([{"skill": "missing-skill"}], "which is not mirrored"),
            ([{"script": "scripts/missing.py"}], "not a file in skill"),
            ([{"script": "scripts/escape.py"}], "not a file in skill"),
            ([{"script": "scripts/../SKILL.md"}], "'.' or '..' segments"),
            ([{"script": "scripts/./collect.py"}], "'.' or '..' segments"),
            ([{"interpreter": list[str]()}], "not executable"),
            ([{"script": "scripts/collect.py"}] * 2, "must be unique per decision"),
        ],
        ids=[
            "missing-skill",
            "missing-file",
            "linked-outside",
            "parent-segment",
            "current-segment",
            "not-executable",
            "duplicate",
        ],
    )
    def test_invalid_skill_script_fails(
        self, workspace: Workspace, tmp_path: Path, overrides: list[dict[str, object]], error: str
    ) -> None:
        """Test that a repeated entry, or one naming no script file inside a mirrored skill, fails every run."""

        script = materialize_script_skill(workspace)
        outside = tmp_path / "outside.py"
        outside.write_text("print('outside')\n")
        (script.parent / "escape.py").symlink_to(outside)
        entry = SkillScriptCommandFactory.build().model_dump()
        materialize_permissions(workspace, {"allow": [{**entry, **override} for override in overrides]})

        with pytest.raises(AgentSyncError, match=re.escape(error)):
            load_generation_context(workspace)

    @pytest.mark.parametrize("decision", ["ask", "deny"])
    def test_only_allow_takes_skill_scripts(self, workspace: Workspace, decision: str) -> None:
        """Test that a skill script under ask or deny fails validation instead of rendering a rule that can be bypassed."""

        materialize_script_skill(workspace)
        materialize_permissions(workspace, {decision: [SkillScriptCommandFactory.build().model_dump()]})

        with pytest.raises(AgentSyncError, match=rf"{decision}\.0\n  Input should be a valid list"):
            load_generation_context(workspace)

    def test_unknown_cursor_setting_fails(self, workspace: Workspace) -> None:
        """Test that a Cursor setting nothing mirrors fails instead of being dropped."""

        settings_dir(workspace).mkdir()
        (settings_dir(workspace) / "cursor.json").write_text('{"theme":"dark"}')

        with pytest.raises(AgentSyncError, match=r"cursor\.json(?s:.)*theme\n.*Extra inputs"):
            load_source_config(workspace)

    def test_unknown_harness_settings_fail(self, workspace: Workspace) -> None:
        """Test that settings for an unsupported harness are rejected."""

        settings_dir(workspace).mkdir()
        (settings_dir(workspace) / "unknown.json").write_text("{}")

        with pytest.raises(AgentSyncError, match="Unsupported harness"):
            load_source_config(workspace)

    def test_harness_settings_are_typed(self, workspace: Workspace) -> None:
        """Test that supported harness files are indexed by harness enum."""

        settings_dir(workspace).mkdir()
        (settings_dir(workspace) / "cursor.json").write_text('{"model":"cursor-model"}')

        source_config = load_source_config(workspace)

        assert source_config.settings[Harness.CURSOR].model == "cursor-model"

    @pytest.mark.parametrize(
        ("permissions", "field"),
        [
            ([], "permissions"),
            ({"allow": [True]}, "permissions.allow.0"),
            ({"deny": "Read"}, "permissions.deny"),
        ],
        ids=["not-an-object", "invalid-entry", "not-a-list"],
    )
    def test_invalid_native_permissions_fail(
        self,
        workspace: Workspace,
        permissions: object,
        field: str,
    ) -> None:
        """Test that malformed native permissions fail on load, naming the file and field."""

        settings_dir(workspace).mkdir()
        path = settings_dir(workspace) / "claude.json"
        path.write_text(json.dumps({"permissions": permissions}))

        with pytest.raises(AgentSyncError) as error:
            load_source_config(workspace)

        assert str(path) in str(error.value)
        assert field in str(error.value)

    @pytest.mark.parametrize("slug", ["Bad Name", "UPPER", "-leading"])
    def test_invalid_model_slug_fails(self, workspace: Workspace, slug: str) -> None:
        """Test that unsafe model override filenames are rejected."""

        models_dir(workspace).mkdir(exist_ok=True)
        (models_dir(workspace) / f"{slug}.json").write_text("{}")

        with pytest.raises(ValueError, match="Invalid slug"):
            load_source_config(workspace)
