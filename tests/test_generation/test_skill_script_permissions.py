import json
import re
import shlex
from pathlib import Path

import pytest

from agent_sync.generation.sources import load_generation_context
from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import agents_dir
from tests.factories import SkillFrontMatterFactory, materialize_skill

SCRIPT_ENTRY = {"skill": "sample-skill", "script": "scripts/collect.py", "interpreter": ["python3"]}
CLAUDE_SCRIPT = ".claude/skills/sample-skill/scripts/collect.py"
CODEX_SCRIPT = ".codex/skills/sample-skill/scripts/collect.py"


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


def codex_patterns(workspace: Workspace) -> list[list[str]]:
    """Return each allow pattern of the generated Codex rules file."""

    rules = (workspace.root / ".codex/rules/agent-sync-permissions.rules").read_text()

    return [
        json.loads(pattern)
        for pattern in re.findall(r'prefix_rule\(pattern=(\[.*?\]), decision="allow"\)', rules)
    ]


def claude_approves(rules: list[str], command: str) -> bool:
    """Match a command the way Claude Code matches a `Bash(prefix:*)` rule: the prefix, then a space or the end."""

    prefixes = [rule.removeprefix("Bash(").removesuffix(":*)") for rule in rules]

    return any(command == prefix or command.startswith(f"{prefix} ") for prefix in prefixes)


def codex_approves(patterns: list[list[str]], command: str) -> bool:
    """Match a command the way Codex matches a prefix rule: its leading argv tokens."""

    argv = shlex.split(command)

    return any(argv[: len(pattern)] == pattern for pattern in patterns)


class TestSkillScriptPermissions:
    """Test that a permissions entry naming a skill's script becomes an exact rule for its installed path."""

    def test_rules_name_each_installed_path(self, workspace: Workspace) -> None:
        """Test that each harness gets the interpreter, then the installed path, then fixed arguments."""

        materialize_script_skill(workspace)
        write_permissions(workspace, [["npm", "test"], {**SCRIPT_ENTRY, "arguments": ["open"]}])
        mirror_harnesses(workspace, dry_run=False)

        assert claude_rules(workspace) == ["Bash(npm test:*)", f"Bash(python3 {CLAUDE_SCRIPT} open:*)"]
        assert codex_patterns(workspace) == [["npm", "test"], ["python3", CODEX_SCRIPT, "open"]]
        assert not (workspace.root / ".cursor/settings.json").exists()
        assert mirror_harnesses(workspace, dry_run=True) is False

    @pytest.mark.parametrize(
        ("command", "approved"),
        [
            ("python3 {script} open https://example.com", True),
            ("python3 {script}", True),
            ("python3 -c 'import os; os.system(\"id\")' {script}", False),
            ("python3 /tmp/elsewhere/{script}", False),
            ("python3 {script}.evil", False),
            ("python3 -I {script}", False),
        ],
        ids=["arguments", "bare", "inline-code", "same-tail", "longer-name", "interpreter-option"],
    )
    def test_rules_approve_only_the_installed_script(
        self, workspace: Workspace, command: str, approved: bool
    ) -> None:
        """Test that neither harness's rule approves inline code or another script with the same tail."""

        materialize_script_skill(workspace)
        write_permissions(workspace, [SCRIPT_ENTRY])
        mirror_harnesses(workspace, dry_run=False)

        assert claude_approves(claude_rules(workspace), command.format(script=CLAUDE_SCRIPT)) is approved
        assert codex_approves(codex_patterns(workspace), command.format(script=CODEX_SCRIPT)) is approved

    def test_rules_follow_the_output_directory(self, relocated_workspace: Workspace) -> None:
        """Test that a relocated output directory moves the installed path the rules name."""

        materialize_script_skill(relocated_workspace)
        write_permissions(relocated_workspace, [SCRIPT_ENTRY])
        mirror_harnesses(relocated_workspace, dry_run=False)

        settings = relocated_workspace.root / relocated_workspace.output_dirname / ".claude/settings.json"
        script = f"{relocated_workspace.output_dirname}/{CLAUDE_SCRIPT}"

        assert json.loads(settings.read_text())["permissions"]["allow"] == [f"Bash(python3 {script}:*)"]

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

    def test_ask_and_deny_take_skill_scripts(self, workspace: Workspace) -> None:
        """Test that every decision renders a skill script with its native decision."""

        materialize_script_skill(workspace)
        (agents_dir(workspace) / "permissions.json").write_text(
            json.dumps({"ask": [SCRIPT_ENTRY], "deny": [{**SCRIPT_ENTRY, "arguments": ["--delete"]}]})
        )

        mirror_harnesses(workspace, dry_run=False)

        claude = json.loads((workspace.root / ".claude/settings.json").read_text())["permissions"]
        codex = (workspace.root / ".codex/rules/agent-sync-permissions.rules").read_text()

        assert claude == {
            "ask": [f"Bash(python3 {CLAUDE_SCRIPT}:*)"],
            "deny": [f"Bash(python3 {CLAUDE_SCRIPT} --delete:*)"],
        }

        assert codex.splitlines()[1:] == [
            f'prefix_rule(pattern=["python3", "{CODEX_SCRIPT}"], decision="prompt")',
            f'prefix_rule(pattern=["python3", "{CODEX_SCRIPT}", "--delete"], decision="forbidden")',
        ]
