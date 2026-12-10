import json
import re
import shlex
from pathlib import Path

import pytest

from agent_sync.generation.settings import render_command_rules
from agent_sync.generation.sources import load_generation_context
from agent_sync.models.output import Harness
from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import agents_dir
from tests.factories import SkillFrontMatterFactory, materialize_skill

SCRIPT_ENTRY = {"skill": "sample-skill", "script": "scripts/collect.py", "interpreter": ["python3"]}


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


def install_profile(workspace: Workspace, tmp_path: Path, home: str = "home") -> Path:
    """Link a user profile's skills to the generated Claude skills, behind a second linked profile."""

    mirror_harnesses(workspace, dry_run=False)
    installed = tmp_path / home / ".claude/skills"
    installed.mkdir(parents=True)
    (installed / "sample-skill").symlink_to(workspace.root / ".claude/skills/sample-skill")
    shown = tmp_path / home / "linked-profile/skills"
    shown.parent.mkdir()
    shown.symlink_to(installed)

    return shown


def claude_rules(workspace: Workspace, skills_root: Path) -> list[str]:
    """Render Claude Code's settings for a skills root and return its allow rules."""

    settings = json.loads(render_command_rules(workspace, Harness.CLAUDE_CODE, skills_root))

    return settings["permissions"]["allow"]


def codex_patterns(workspace: Workspace, skills_root: Path) -> list[list[str]]:
    """Render Codex's rules file for a skills root and return each allow pattern."""

    rules = render_command_rules(workspace, Harness.CODEX, skills_root)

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

    def test_renders_the_installed_path_after_the_interpreter(
        self, workspace: Workspace, tmp_path: Path
    ) -> None:
        """Test that each harness gets the interpreter, then the path the harness shows, then fixed arguments."""

        materialize_script_skill(workspace)
        write_permissions(workspace, [["npm", "test"], {**SCRIPT_ENTRY, "arguments": ["open"]}])
        root = install_profile(workspace, tmp_path)
        script = f"{root}/sample-skill/scripts/collect.py"

        assert claude_rules(workspace, root) == ["Bash(npm test:*)", f"Bash(python3 {script} open:*)"]
        assert codex_patterns(workspace, root) == [["npm", "test"], ["python3", script, "open"]]

    @pytest.mark.parametrize(
        ("command", "approved"),
        [
            ("python3 {script} open https://example.com", True),
            ("python3 {script}", True),
            ("python3 -c 'import os; os.system(\"id\")' {script}", False),
            ("python3 {elsewhere}", False),
            ("python3 {script}.evil", False),
            ("python3 -I {script}", False),
        ],
        ids=["arguments", "bare", "inline-code", "same-tail", "longer-name", "interpreter-option"],
    )
    def test_rules_approve_only_the_installed_script(
        self, workspace: Workspace, tmp_path: Path, command: str, approved: bool
    ) -> None:
        """Test that neither harness's rule approves inline code or another script with the same tail."""

        materialize_script_skill(workspace)
        write_permissions(workspace, [SCRIPT_ENTRY])
        root = install_profile(workspace, tmp_path)
        concrete = command.format(
            script=f"{root}/sample-skill/scripts/collect.py",
            elsewhere=f"{tmp_path}/other/sample-skill/scripts/collect.py",
        )

        assert claude_approves(claude_rules(workspace, root), concrete) is approved
        assert codex_approves(codex_patterns(workspace, root), concrete) is approved

    def test_committed_outputs_omit_skill_scripts(self, workspace: Workspace) -> None:
        """Test that the committed outputs hold no machine path and stay clean on a dry run."""

        materialize_script_skill(workspace)
        write_permissions(workspace, [["npm", "test"], SCRIPT_ENTRY])
        mirror_harnesses(workspace, dry_run=False)

        claude = json.loads((workspace.root / ".claude/settings.json").read_text())
        codex = (workspace.root / ".codex/rules/agent-sync-permissions.rules").read_text()

        assert claude["permissions"] == {"allow": ["Bash(npm test:*)"]}
        assert codex.splitlines()[1:] == ['prefix_rule(pattern=["npm", "test"], decision="allow")']
        assert mirror_harnesses(workspace, dry_run=True) is False

    def test_codex_rules_file_is_skipped_without_rules(self, workspace: Workspace) -> None:
        """Test that permissions holding only skill scripts write no empty Codex rules file."""

        materialize_script_skill(workspace)
        write_permissions(workspace, [SCRIPT_ENTRY])
        mirror_harnesses(workspace, dry_run=False)

        assert not (workspace.root / ".codex/rules/agent-sync-permissions.rules").exists()

    @pytest.mark.parametrize(
        ("entry", "error"),
        [
            ({**SCRIPT_ENTRY, "skill": "missing-skill"}, "which is not mirrored"),
            ({**SCRIPT_ENTRY, "script": "scripts/missing.py"}, "not a file in skill"),
            ({**SCRIPT_ENTRY, "script": "scripts/escape.py"}, "not a file in skill"),
            ({**SCRIPT_ENTRY, "script": "scripts/../SKILL.md"}, "'..' segments"),
            ({**SCRIPT_ENTRY, "interpreter": []}, "not executable"),
        ],
        ids=[
            "missing-skill",
            "missing-file",
            "linked-outside",
            "parent-segment",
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
    def test_skill_scripts_are_allow_only(self, workspace: Workspace, decision: str) -> None:
        """Test that ask and deny reject skill scripts, which committed outputs would silently drop."""

        materialize_script_skill(workspace)
        (agents_dir(workspace) / "permissions.json").write_text(json.dumps({decision: [SCRIPT_ENTRY]}))

        with pytest.raises(AgentSyncError, match="Invalid source"):
            load_generation_context(workspace)

    @pytest.mark.parametrize(
        ("root", "error"),
        [
            ("relative/skills", "absolute path"),
            ("{tmp}/elsewhere", "is not the canonical scripts/collect.py of skill"),
        ],
        ids=["relative", "not-installed"],
    )
    def test_skills_root_must_hold_the_canonical_skill(
        self, workspace: Workspace, tmp_path: Path, root: str, error: str
    ) -> None:
        """Test that rules render only for a root whose script is the canonical one."""

        materialize_script_skill(workspace)
        write_permissions(workspace, [SCRIPT_ENTRY])

        with pytest.raises(AgentSyncError, match=re.escape(error)):
            render_command_rules(workspace, Harness.CODEX, Path(root.format(tmp=tmp_path)))

    def test_skills_root_must_be_matchable_exactly(self, workspace: Workspace, tmp_path: Path) -> None:
        """Test that a root a command rule would have to quote fails instead of rendering a loose rule."""

        materialize_script_skill(workspace)
        write_permissions(workspace, [SCRIPT_ENTRY])
        root = install_profile(workspace, tmp_path, home="user home")

        with pytest.raises(AgentSyncError, match="cannot match exactly"):
            render_command_rules(workspace, Harness.CLAUDE_CODE, root)
