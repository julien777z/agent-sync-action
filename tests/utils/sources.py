import json
from pathlib import Path

from agent_sync.document import render_front_matter
from agent_sync.models.document import RuleFrontMatter, SkillFrontMatter
from agent_sync.models.hooks import HooksConfig
from agent_sync.models.registry import ResourcesRegistry
from agent_sync.models.workspace import Workspace
from agent_sync.workspace import agents_dir
from test_utils.factories import (
    HooksConfigFactory,
    RuleFrontMatterFactory,
    SkillFrontMatterFactory,
    SkillScriptCommandFactory,
)


def create_workspace(root: Path, output_dirname: str = "") -> Workspace:
    """Create one synthetic consumer workspace with its canonical source directory."""

    resolved = Workspace(root=root, agents_dirname=".agents", output_dirname=output_dirname)
    agents_dir(resolved).mkdir()

    return resolved


def materialize_tree(base: Path, files: dict[str, str]) -> None:
    """Write a relative text-file mapping under one directory."""

    for relative, content in files.items():
        target = base / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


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


def materialize_script_skill(workspace: Workspace) -> Path:
    """Write a skill holding one script and return the script's canonical path."""

    entry = SkillScriptCommandFactory.build()
    skill = agents_dir(workspace) / "skills" / entry.skill
    materialize_skill(skill / "SKILL.md", SkillFrontMatterFactory.build())
    materialize_tree(skill, {entry.script: "print('collect')\n"})

    return skill / entry.script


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


def render_hook_registration(command: str) -> str:
    """Render the shared registration document that runs one command at session start."""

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


def materialize_permissions(workspace: Workspace, permissions: dict[str, list[object]]) -> None:
    """Write the canonical shared command permissions."""

    materialize_tree(agents_dir(workspace), {"permissions.json": json.dumps(permissions)})


def materialize_registry(path: Path, registry: ResourcesRegistry) -> None:
    """Write one external registry into canonical sources."""

    path.write_text(registry.model_dump_json(), encoding="utf-8")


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
