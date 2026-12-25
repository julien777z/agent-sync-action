import json
import subprocess

import pytest

from agent_sync.models.output import Harness
from agent_sync.models.workspace import Workspace
from agent_sync.reconciliation import mirror_harnesses
from agent_sync.utils import AgentSyncError
from agent_sync.workspace import agents_dir
from test_utils.factories import HooksConfigFactory
from tests.utils.sources import materialize_hooks, materialize_tree, render_hook_registration


class TestHookSources:
    """Test that canonical hooks and their registration cover each other."""

    @pytest.mark.parametrize(
        ("changed_files", "error"),
        [
            ({"hooks.json": None}, "require canonical event registration"),
            ({"hooks.json": '{"hooks":{}}'}, "Unregistered hooks in .*: session\\."),
            ({"unregistered.py": "print()\n"}, "Unregistered hooks in .*: unregistered.py\\."),
            ({"unregistered/main.py": "print()\n"}, "Unregistered hooks in .*: unregistered\\."),
            (
                {"hooks.json": render_hook_registration("echo # python3 .agents/hooks/session/start.py")},
                "must reference an existing canonical hook file",
            ),
            (
                {"hooks.json": render_hook_registration("python3 .agents/hooks/session/start.py.extra")},
                "must reference an existing canonical hook file",
            ),
            (
                {"hooks.json": render_hook_registration("python3 .agents/hooks/session/missing.py")},
                "must reference an existing canonical hook file",
            ),
            (
                {"hooks.json": render_hook_registration("python3 /elsewhere/.agents/hooks/session/start.py")},
                "must reference an existing canonical hook file",
            ),
            ({"hooks.json": render_hook_registration("python3 '")}, "Invalid hook command"),
        ],
        ids=[
            "missing-file",
            "empty-map",
            "unregistered-file",
            "unregistered-folder",
            "comment-only",
            "path-prefix",
            "missing-entrypoint",
            "foreign-root",
            "malformed-command",
        ],
    )
    def test_incomplete_registration_preserves_outputs(
        self, workspace: Workspace, changed_files: dict[str, str | None], error: str
    ) -> None:
        """Test that incomplete registration fails before replacing any generated file."""

        materialize_hooks(workspace, HooksConfigFactory.build())
        mirror_harnesses(workspace, dry_run=False)
        hooks_dir = agents_dir(workspace) / "hooks"
        targets = [
            *(harness.root(workspace.root) / "hooks/session/start.py" for harness in Harness),
            workspace.root / ".codex/hooks.json",
            workspace.root / ".claude/settings.json",
        ]

        original = {target: target.read_bytes() for target in targets}

        for relative_path, content in changed_files.items():
            if content is None:
                (hooks_dir / relative_path).unlink()
            else:
                materialize_tree(hooks_dir, {relative_path: content})

        (hooks_dir / "session/start.py").write_text("print('changed')\n")

        for dry_run in (True, False):
            with pytest.raises(AgentSyncError, match=error):
                mirror_harnesses(workspace, dry_run=dry_run)

            assert {target: target.read_bytes() for target in targets} == original
            assert all(
                not (harness.root(workspace.root) / "hooks/unregistered").exists() for harness in Harness
            )

    @pytest.mark.parametrize("filename", ["check.py", "hook folder/main.py"])
    @pytest.mark.parametrize("path_form", ["relative", "absolute", "git-root"])
    def test_registered_entrypoint_paths(
        self, git_workspace: Workspace, filename: str, path_form: str
    ) -> None:
        """Test that scripts and folder entrypoints register from a custom source directory by any path form."""

        workspace = git_workspace.model_copy(update={"agents_dirname": ".config/agent settings"})
        source = agents_dir(workspace) / "hooks" / filename
        source.parent.mkdir(parents=True)
        source.write_text("print('registered')\n")
        relative = source.relative_to(workspace.root).as_posix()
        reference = (
            str(source)
            if path_form == "absolute"
            else f"$(git rev-parse --show-toplevel)/{relative}" if path_form == "git-root" else relative
        )

        config = HooksConfigFactory.build()
        command = f'python3 "{reference}"'
        config.hooks["SessionStart"][0].hooks[0].command = command
        (agents_dir(workspace) / "hooks/hooks.json").write_text(config.model_dump_json(exclude_none=True))

        mirror_harnesses(workspace, dry_run=False)

        registered = json.loads((workspace.root / ".codex/hooks.json").read_text())
        assert registered["hooks"]["SessionStart"][0]["hooks"][0]["command"] == command
        execution = subprocess.run(
            command, shell=True, cwd=workspace.root, check=True, text=True, capture_output=True
        )

        assert execution.stdout.strip() == "registered"
        assert mirror_harnesses(workspace, dry_run=True) is False

    @pytest.mark.parametrize(
        ("field", "value", "error"),
        [
            ("malformed", None, "Invalid JSON"),
            ("event", "UnknownEvent", r"hooks\.UnknownEvent"),
            ("event", "PermissionRequest", r"hooks\.PermissionRequest"),
            ("event", "PostCompact", r"hooks\.PostCompact"),
            ("event", "SubagentStart", r"hooks\.SubagentStart"),
            ("type", "prompt", r"hooks\.0\.type"),
            ("command", None, r"hooks\.0\.command"),
            ("timeout", 0, r"hooks\.0\.timeout"),
            ("timeout", 1.5, r"hooks\.0\.timeout"),
            ("timeout", 2**64, r"hooks\.0\.timeout"),
            ("extra", True, r"hooks\.0\.extra"),
            ("async", True, r"hooks\.0\.async"),
            ("statusMessage", "Loading", r"hooks\.0\.statusMessage"),
            ("hooks", None, r"SessionStart\.0\.hooks\n.*at least 1 item"),
        ],
        ids=[
            "malformed",
            "unknown-event",
            "permission-request",
            "post-compact",
            "subagent-start",
            "unsupported-handler",
            "missing-command",
            "timeout",
            "fractional-timeout",
            "timeout-overflow",
            "extra",
            "async",
            "status-message",
            "empty",
        ],
    )
    def test_invalid_registration_preserves_outputs(
        self, workspace: Workspace, field: str, value: str | int | float | bool | None, error: str
    ) -> None:
        """Test that invalid shared definitions fail before changing existing generated outputs."""

        config = HooksConfigFactory.build()
        materialize_hooks(workspace, config)
        mirror_harnesses(workspace, dry_run=False)
        target = workspace.root / ".codex/hooks.json"
        original = target.read_bytes()
        canonical = agents_dir(workspace) / "hooks/hooks.json"
        document = config.model_dump(by_alias=True, exclude_none=True)
        group = document["hooks"]["SessionStart"][0]
        handler = group["hooks"][0]

        if field == "event":
            assert isinstance(value, str)

            document["hooks"] = {value: [group]}
        elif field == "command":
            del handler["command"]
        elif field == "hooks":
            group["hooks"] = []
        else:
            handler[field] = value

        canonical.write_text("{invalid" if field == "malformed" else json.dumps(document))

        with pytest.raises(AgentSyncError, match=error):
            mirror_harnesses(workspace, dry_run=False)

        assert target.read_bytes() == original

    @pytest.mark.parametrize("dry_run", [True, False], ids=["dry-run", "write"])
    def test_non_directory_preserves_outputs(self, workspace: Workspace, dry_run: bool) -> None:
        """Test that a non-directory hook source cannot remove generated hooks."""

        materialize_hooks(workspace, HooksConfigFactory.build())
        mirror_harnesses(workspace, dry_run=False)
        source = agents_dir(workspace) / "hooks"
        source.rename(source.with_name("hook-sources"))
        source.write_text("not a directory\n")
        target = workspace.root / ".codex/hooks/session/start.py"
        original = target.read_bytes()

        with pytest.raises(AgentSyncError, match="must be a directory"):
            mirror_harnesses(workspace, dry_run=dry_run)

        assert target.read_bytes() == original

    @pytest.mark.parametrize("kind", ["file", "directory", "registration", "root"])
    def test_symlinks_fail(self, workspace: Workspace, kind: str) -> None:
        """Test that hook source links cannot read or traverse other trees."""

        materialize_hooks(workspace, HooksConfigFactory.build())
        hooks = agents_dir(workspace) / "hooks"

        if kind == "root":
            target = hooks.with_name("hook-sources")
            hooks.rename(target)
            hooks.symlink_to(target, target_is_directory=True)
        elif kind == "registration":
            target = hooks / "registration.json"
            (hooks / "hooks.json").rename(target)
            (hooks / "hooks.json").symlink_to(target)
        else:
            target = hooks / ("session" if kind == "directory" else "session/start.py")
            (hooks / "linked").symlink_to(target, target_is_directory=kind == "directory")

        with pytest.raises(AgentSyncError, match="not symlinks"):
            mirror_harnesses(workspace, dry_run=False)

        assert not (workspace.root / ".codex").exists()
