import pytest

from agent_sync.document import parse_markdown
from agent_sync.generation.instructions import generate_instructions
from agent_sync.generation.notice import GENERATED_FILE_NOTICE
from agent_sync.generation.rules import generate_codex_rules, generate_rule_mirrors
from agent_sync.generation.sources import load_generation_context
from agent_sync.models.document import FrontMatterValues
from agent_sync.models.output import GeneratedFile, Harness
from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.workspace import agents_dir
from test_utils.factories import RuleFrontMatterFactory
from tests.utils.sources import materialize_rule


class TestRuleGeneration:
    """Test that rules are translated into each harness's format."""

    def test_mirrors_keep_only_portable_metadata(self, workspace: Workspace) -> None:
        """Test that a rule's mirrors keep its text without its name or the rule only Codex reads."""

        source = agents_dir(workspace) / "rules/python.md"
        front_matter = RuleFrontMatterFactory.build(
            name="python", always_apply=False, starlark="allow_rule()"
        )

        materialize_rule(source, front_matter)
        original = source.read_text()
        context = load_generation_context(workspace)
        mirrors = [
            output
            for harness in Harness
            for output in generate_rule_mirrors(context, harness)
            if isinstance(output, GeneratedFile)
        ]

        assert source.read_text() == original
        assert [mirror.target_path.suffix for mirror in mirrors] == [".md", ".mdc"]

        for mirror in mirrors:
            metadata, body = parse_markdown(mirror.content, FrontMatterValues, str(mirror.target_path))

            assert metadata.root == {"description": front_matter.description, "alwaysApply": False}
            assert body.endswith(original.split("---", 2)[2].strip())

    def test_codex_starlark_needs_no_body(
        self,
        workspace: Workspace,
    ) -> None:
        """Test that a Starlark-only rule still generates its Codex output."""

        rules_dir = agents_dir(workspace) / "rules"
        rules_dir.mkdir()
        source = rules_dir / "git.md"
        source.write_text('---\nstarlark: |\n  allow_rule(prefix_rule = ["git", "status"])\n' "---\n")

        context = load_generation_context(workspace)
        outputs = generate_codex_rules(context, Harness.CODEX)

        assert len(outputs) == 1
        assert isinstance(outputs[0], GeneratedFile)
        assert outputs[0].target_path == workspace.root / ".codex/rules/git.rules"

        assert outputs[0].content.startswith(
            f"# {GENERATED_FILE_NOTICE}\n" "# Source: .agents/rules/git.md\n"
        )

        assert 'allow_rule(prefix_rule = ["git", "status"])' in outputs[0].content
        shared_outputs = generate_instructions(context)

        assert not shared_outputs
        assert not generate_rule_mirrors(context, Harness.CLAUDE_CODE)
        assert not generate_rule_mirrors(context, Harness.CURSOR)

    @pytest.mark.parametrize(
        ("scope", "patterns"),
        [
            ('paths: "**/*.py"', ["**/*.py"]),
            ('paths: ["**/*.py"]', ["**/*.py"]),
            ("paths: null", []),
        ],
        ids=["string", "list", "null"],
    )
    def test_scope_inputs_render_native_metadata(
        self, workspace: Workspace, scope: str, patterns: list[str]
    ) -> None:
        """Test that accepted scope inputs produce consistent native metadata."""

        source = agents_dir(workspace) / "rules/python.md"
        source.parent.mkdir()
        source.write_text(f"---\n{scope}\nalwaysApply: false\n---\n\n# Rule\n")
        original = source.read_bytes()
        context = load_generation_context(workspace)

        for harness, scope_key, other_key in (
            (Harness.CLAUDE_CODE, "paths", "globs"),
            (Harness.CURSOR, "globs", "paths"),
        ):
            outputs = generate_rule_mirrors(context, harness)

            assert len(outputs) == 1
            assert isinstance(outputs[0], GeneratedFile)
            metadata, body = parse_markdown(
                outputs[0].content, FrontMatterValues, str(outputs[0].target_path)
            )

            assert metadata.root.get(scope_key, []) == patterns
            assert other_key not in metadata.root
            assert metadata.root["alwaysApply"] is False
            assert body.endswith("# Rule")

        assert source.read_bytes() == original

    def test_scope_changes_update_mirrors(self, workspace: Workspace) -> None:
        """Test that both mirrors track pattern changes and scope removal."""

        source = agents_dir(workspace) / "rules/python.md"
        source.parent.mkdir()
        source.write_text('---\npaths: "**/*.py"\nalwaysApply: false\n---\n\n# Rule\n')
        mirror_harnesses(workspace, dry_run=False)
        cursor = workspace.root / ".cursor/rules/python.mdc"
        assert cursor.is_file() and not cursor.is_symlink()

        source.write_text('---\npaths: "**/*.ts"\nalwaysApply: false\n---\n\n# Rule\n')
        assert mirror_harnesses(workspace, dry_run=True) is True
        mirror_harnesses(workspace, dry_run=False)
        assert "globs:\n- '**/*.ts'" in cursor.read_text()
        assert "**/*.py" not in cursor.read_text()

        source.write_text("---\nalwaysApply: false\n---\n\n# Rule\n")
        original = source.read_bytes()

        mirror_harnesses(workspace, dry_run=False)
        claude_code = workspace.root / ".claude/rules/python.md"
        assert "paths:" not in claude_code.read_text()
        assert "globs:" not in cursor.read_text()
        assert source.read_bytes() == original
        assert mirror_harnesses(workspace, dry_run=True) is False
