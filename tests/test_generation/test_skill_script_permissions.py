import json
import re
from pathlib import Path

import pytest

from agent_sync.generation.sources import load_generation_context
from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import agents_dir
from tests.factories import SkillFrontMatterFactory, materialize_skill

SCRIPT_ENTRY = {"skill": "sample-skill", "script": "scripts/collect.py", "interpreter": ["python3"]}
CLAUDE_SCRIPT = "*/skills/sample-skill/scripts/collect.py"


def write_permissions(workspace: Workspace, allow: list[object]) -> None:
    """Write the canonical permissions file with the given allow entries."""

    (agents_dir(workspace) / "permissions.json").write_text(json.dumps({"allow": allow}))


def materialize_script_skill(workspace: Workspace) -> Path:
    """Write a skill holding one script and return the script's canonical path."""

    skill = agents_dir(workspace) / "skills/sample-skill"
    materialize_skill(skill / "SKILL.md", SkillFrontMatterFactory.build())
    script = skill / "scripts/collect.py"
    script.parent.mkdir()
    script.write_text("print('collect')\n")

    return script


def claude_rules(workspace: Workspace) -> list[str]:
    """Return the allow rules of the generated Claude Code settings."""

    return json.loads((workspace.root / ".claude/settings.json").read_text())["permissions"]["allow"]


class TestSkillScriptPermissions:
    """Test that a permissions entry naming a skill's script becomes a rule wherever the skill is installed."""

    def test_claude_rules_name_the_script_after_a_wildcard(self, workspace: Workspace) -> None:
        """Test that Claude Code gets the bare and argument forms, and Codex, which has no wildcards, gets none."""

        materialize_script_skill(workspace)
        write_permissions(workspace, [["npm", "test"], SCRIPT_ENTRY, {**SCRIPT_ENTRY, "arguments": ["open"]}])
        mirror_harnesses(workspace, dry_run=False)

        codex = (workspace.root / ".codex/rules/agent-sync-permissions.rules").read_text()

        assert claude_rules(workspace) == [
            "Bash(npm test:*)",
            f"Bash(python3 {CLAUDE_SCRIPT})",
            f"Bash(python3 {CLAUDE_SCRIPT} *)",
            f"Bash(python3 {CLAUDE_SCRIPT} open)",
            f"Bash(python3 {CLAUDE_SCRIPT} open *)",
        ]

        assert codex.splitlines()[1:] == ['prefix_rule(pattern=["npm", "test"], decision="allow")']
        assert mirror_harnesses(workspace, dry_run=True) is False

    def test_a_script_run_directly_puts_the_wildcard_first(self, workspace: Workspace) -> None:
        """Test that without an interpreter the wildcard stands in for the program too."""

        materialize_script_skill(workspace).chmod(0o755)
        write_permissions(workspace, [{**SCRIPT_ENTRY, "interpreter": []}])
        mirror_harnesses(workspace, dry_run=False)

        assert claude_rules(workspace) == [f"Bash({CLAUDE_SCRIPT})", f"Bash({CLAUDE_SCRIPT} *)"]

    @pytest.mark.parametrize(
        ("entry", "error"),
        [
            ({**SCRIPT_ENTRY, "skill": "missing-skill"}, "which is not mirrored"),
            ({**SCRIPT_ENTRY, "script": "scripts/missing.py"}, "not a file in skill"),
            ({**SCRIPT_ENTRY, "script": "scripts/escape.py"}, "not a file in skill"),
            ({**SCRIPT_ENTRY, "script": "scripts/../SKILL.md"}, "'.' or '..' segments"),
            ({**SCRIPT_ENTRY, "script": "scripts/./collect.py"}, "'.' or '..' segments"),
            ({**SCRIPT_ENTRY, "interpreter": []}, "not executable"),
        ],
        ids=[
            "missing-skill",
            "missing-file",
            "linked-outside",
            "parent-segment",
            "current-segment",
            "not-executable",
        ],
    )
    def test_invalid_entries_fail_validation(
        self, workspace: Workspace, tmp_path: Path, entry: dict[str, object], error: str
    ) -> None:
        """Test that an entry naming no script file inside a mirrored skill fails every generation run."""

        script = materialize_script_skill(workspace)
        outside = tmp_path / "outside.py"
        outside.write_text("print('outside')\n")
        (script.parent / "escape.py").symlink_to(outside)
        write_permissions(workspace, [entry])

        with pytest.raises(AgentSyncError, match=re.escape(error)):
            load_generation_context(workspace)

    @pytest.mark.parametrize("decision", ["ask", "deny"])
    def test_only_allow_takes_skill_scripts(self, workspace: Workspace, decision: str) -> None:
        """Test that a skill script under ask or deny fails validation instead of rendering a rule that can be bypassed."""

        materialize_script_skill(workspace)

        (agents_dir(workspace) / "permissions.json").write_text(json.dumps({decision: [SCRIPT_ENTRY]}))

        with pytest.raises(AgentSyncError, match=rf"{decision}\.0\n  Input should be a valid list"):
            load_generation_context(workspace)
