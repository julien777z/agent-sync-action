import json
import subprocess
import sys
from pathlib import Path
from shlex import quote
from typing import Final, Literal

import pytest
from polyfactory.factories.pydantic_factory import ModelFactory

from agent_sync.config import ActionConfig
from agent_sync.document import render_front_matter
from agent_sync.external_resources import directories, skills
from agent_sync.models.hooks import CommandHook, HookMatcher, HooksConfig
from agent_sync.models.document import RuleFrontMatter, SkillFrontMatter
from agent_sync.models.registry import ExternalDirectory, ExternalSkill, ResourcesRegistry
from agent_sync.models.workspace import Workspace
from agent_sync.workspace import agents_dir

VENDORED_SKILL: Final[ExternalSkill] = ExternalSkill(
    kind="skill",
    name="local-skill",
    repo="example/repository",
    skill="upstream-skill",
    update_on_sync=True,
)

PINNED_REVISION: Final[str] = "a" * 40


def install_executable(path: Path, double: str) -> None:
    """Install one of the checked-in program doubles, run by the interpreter running the tests."""

    script = Path(__file__).parent / "executables" / double
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/bin/sh\nexec {quote(sys.executable)} {quote(str(script))} "$@"\n')
    path.chmod(0o755)


def commit_files(repository: Path, files: dict[str, str], message: str) -> str:
    """Write files into a repository, commit its whole tree and return the revision."""

    materialize_tree(repository, files)
    subprocess.run(["git", "add", "--all"], cwd=repository, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", message], cwd=repository, check=True)

    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repository, text=True).strip()


def resolve_pinned_revision(repository: str) -> str:
    """Return the one revision the synthetic upstreams serve."""

    return PINNED_REVISION


def stub_skill_upstream(
    monkeypatch: pytest.MonkeyPatch,
    upstream_document: str | None = None,
    root_files: dict[str, str] | None = None,
    installed_license: str | None = None,
    installed_license_kind: Literal["file", "link", "directory"] = "file",
    nested_skill: bool = False,
) -> None:
    """Serve a synthetic upstream repository containing the requested skill."""

    if upstream_document is None:
        upstream_document = "---\nname: upstream-skill\ndescription: A skill.\n---\n\nContent.\n"

    def fake_download(repository: str, revision: str, destination: Path) -> Path:
        """Create an upstream skill document at the selected source location."""

        assert revision == PINNED_REVISION

        source_root = destination / "repository"
        source_skill = source_root / "upstream-skill" if nested_skill else source_root
        source_skill.mkdir(parents=True)
        (source_skill / "SKILL.md").write_text(upstream_document)
        materialize_tree(source_root, root_files or {})

        return source_root

    def fake_install(
        installed_skill: ExternalSkill,
        working_directory: Path,
        source_root: Path,
        config: ActionConfig,
    ) -> None:
        """Create the installed skill in the staging directory."""

        installed = working_directory / ".staging/skills" / installed_skill.name
        installed.mkdir(parents=True)
        (installed / "SKILL.md").write_text(upstream_document)

        if installed_license is not None:
            if installed_license_kind == "link":
                (installed / "asset.txt").write_text(installed_license)
                (installed / "LICENSE").symlink_to("asset.txt")
            elif installed_license_kind == "directory":
                (installed / "LICENSE").mkdir()
            else:
                (installed / "LICENSE").write_text(installed_license)

    monkeypatch.setattr(skills, "resolve_revision", resolve_pinned_revision)
    monkeypatch.setattr(skills, "download_snapshot", fake_download)
    monkeypatch.setattr(skills, "install_skill", fake_install)


def stub_external_directory_upstream(
    monkeypatch: pytest.MonkeyPatch,
    resource: ExternalDirectory,
    files: dict[str, str],
    root_license: str | None = None,
    snapshot_path: str | None = None,
    links: dict[str, str] | None = None,
) -> None:
    """Serve a synthetic upstream reference directory from an immutable snapshot."""

    def fake_download(repository: str, revision: str, destination: Path) -> Path:
        """Materialize the selected directory in a synthetic snapshot."""

        assert revision == PINNED_REVISION

        root = destination / "repository"
        materialize_tree(root / (snapshot_path or resource.source_path), files)

        for link, target in (links or {}).items():
            link_path = root / link
            link_path.parent.mkdir(parents=True, exist_ok=True)
            link_path.symlink_to(target, target_is_directory=True)

        if root_license is not None:
            (root / "LICENSE").write_text(root_license, encoding="utf-8")

        return root

    monkeypatch.setattr(directories, "resolve_revision", resolve_pinned_revision)
    monkeypatch.setattr(directories, "download_snapshot", fake_download)


class SkillFrontMatterFactory(ModelFactory[SkillFrontMatter]):
    """Build valid canonical skill metadata."""

    __model__ = SkillFrontMatter
    __by_name__ = True

    name = "sample-skill"
    description = "Does a thing."
    disable_model_invocation = False
    metadata = None
    short_description = None


class RuleFrontMatterFactory(ModelFactory[RuleFrontMatter]):
    """Build canonical rule metadata with deterministic defaults."""

    __model__ = RuleFrontMatter
    __by_name__ = True

    description = "A rule."
    paths = None
    always_apply = True
    starlark = None


class HooksConfigFactory(ModelFactory[HooksConfig]):
    """Build shared lifecycle registration with deterministic matcher groups."""

    __model__ = HooksConfig

    description = "Workspace initialization"
    approved = False

    @classmethod
    def hooks(cls) -> dict[str, list[HookMatcher]]:
        """Register one command for session startup and resume."""

        return {
            "SessionStart": [
                HookMatcher(
                    hooks=[
                        CommandHook(
                            type="command",
                            command='python3 "$(git rev-parse --show-toplevel)/.agents/hooks/session/start.py"',
                            timeout=3,
                        )
                    ]
                )
            ]
        }


def create_hook_registration(command: str) -> str:
    """Write the shared registration document that runs one command at session start."""

    config = HooksConfigFactory.build()
    config.hooks["SessionStart"][0].hooks[0].command = command

    return config.model_dump_json(exclude_none=True)


def materialize_hooks(workspace: Workspace, config: HooksConfig) -> None:
    """Write shared lifecycle registration and its nested script resources."""

    materialize_tree(
        agents_dir(workspace) / "hooks",
        {
            "hooks.json": config.model_dump_json(by_alias=True, exclude_none=True),
            "session/start.py": "#!/usr/bin/env python3\nfrom helpers import context\nprint(context())\n",
            "session/helpers.py": (
                "from pathlib import Path\n\ndef context():\n"
                "    return (Path(__file__).parent / 'resources/context.md').read_text().strip()\n"
            ),
            "session/resources/context.md": "Workspace context.\n",
        },
    )


class ExternalSkillFactory(ModelFactory[ExternalSkill]):
    """Build valid external-skill registrations."""

    __model__ = ExternalSkill

    kind = "skill"
    name = "sample"
    repo = "example/repository"
    skill = None
    source_path = None
    category = None
    skill_name_override = None
    update_on_sync = True


class ExternalDirectoryFactory(ModelFactory[ExternalDirectory]):
    """Build valid external-reference registrations."""

    __model__ = ExternalDirectory

    kind = "directory"
    name = "sample-reference"
    repo = "example/reference"
    source_path = "guides"
    update_on_sync = True


def materialize_skill(
    path: Path,
    front_matter: SkillFrontMatter,
    body: str = "Body text.",
) -> None:
    """Write one generated canonical skill document."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_front_matter(front_matter, f"# {front_matter.name}\n\n{body}"),
        encoding="utf-8",
    )


def materialize_rule(
    path: Path,
    front_matter: RuleFrontMatter,
    body: str = "# Rule\n\nAlways be ruling.",
) -> None:
    """Write one generated canonical rule document."""

    raw_front_matter = front_matter.model_dump(
        by_alias=True,
        exclude_defaults=True,
        exclude_none=True,
    )

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_front_matter(raw_front_matter, body), encoding="utf-8")


def materialize_registry(path: Path, registry: ResourcesRegistry) -> None:
    """Write one external registry into canonical sources."""

    path.write_text(registry.model_dump_json(), encoding="utf-8")


def run_cli(arguments: list[str]) -> subprocess.CompletedProcess[str]:
    """Run the package script with its real command-line boundary."""

    return subprocess.run(
        [sys.executable, "-m", "agent_sync", *arguments],
        capture_output=True,
        text=True,
        check=False,
    )


def list_codex_hook_trust(root: Path) -> dict[str, str]:
    """Ask the Codex app server on PATH how it trusts each hook it loads for a root."""

    requests = [
        {"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "test", "version": "1"}}},
        {"id": 2, "method": "hooks/list", "params": {"cwds": [str(root)]}},
    ]

    completed = subprocess.run(
        ["codex", "app-server"],
        input="".join(json.dumps(request) + "\n" for request in requests),
        capture_output=True,
        text=True,
        check=True,
    )

    listing = next(
        message["result"]
        for message in map(json.loads, completed.stdout.splitlines())
        if message.get("id") == 2
    )

    return {hook["key"]: hook["trustStatus"] for entry in listing["data"] for hook in entry["hooks"]}


def materialize_tree(base: Path, files: dict[str, str]) -> None:
    """Write a relative text-file mapping under one directory."""

    for relative, content in files.items():
        target = base / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def materialize_every_source_kind(workspace: Workspace) -> None:
    """Write one canonical source of every kind a harness tree mirrors."""

    materialize_rule(
        agents_dir(workspace) / "rules/sample.md",
        RuleFrontMatterFactory.build(always_apply=False),
    )

    materialize_hooks(workspace, HooksConfigFactory.build())

    materialize_skill(
        agents_dir(workspace) / "skills/sample/SKILL.md",
        SkillFrontMatterFactory.build(name="sample"),
    )
