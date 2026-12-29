import json
import re
from pathlib import Path
from typing import Final

import yaml

from agent_sync.config import ActionConfig
from agent_sync.document import read_skill_document
from agent_sync.models.registry import ExternalSkill
from agent_sync.utils import AgentSyncError, run_command

SKILLS_CLI_AGENT: Final[str] = "universal"
UNQUOTED_DESCRIPTION: Final[re.Pattern[str]] = re.compile(
    r"^(description|short_description):[ \t]+([^\s\"'|>{\[\]&*!#].*:[ \t].*?)(?=\r?$)",
    re.MULTILINE,
)


def install_skill(
    skill: ExternalSkill, working_directory: Path, source_root: Path, config: ActionConfig
) -> Path:
    """Install one skill from a downloaded repository snapshot and return its installed directory."""

    normalize_upstream_front_matter(source_root)

    if skill.source_path is not None:
        document = source_root / "SKILL.md"
        front_matter, _ = read_skill_document(document)

        if front_matter.name != skill.upstream_skill:
            raise AgentSyncError(f"{document} must declare the selected skill {skill.upstream_skill!r}")

    command = [
        "npx",
        "--yes",
        f"skills@{config.skills_cli_version}",
        "add",
        str(source_root),
        "--skill",
        skill.upstream_skill,
        "-a",
        SKILLS_CLI_AGENT,
        "-y",
        "--copy",
    ]

    result = run_command(command, directory=working_directory)

    if result.returncode != 0:
        raise AgentSyncError(
            f"`skills add {skill.repo} --skill {skill.upstream_skill}` failed "
            f"(exit {result.returncode}):\n{result.stdout}\n{result.stderr}"
        )

    installed = [document.parent for document in working_directory.glob(".agents/skills/*/SKILL.md")]

    if len(installed) != 1:
        raise AgentSyncError(
            f"`skills add {skill.repo} --skill {skill.upstream_skill}` installed {len(installed)} skills "
            f"instead of one:\n{result.stdout}\n{result.stderr}"
        )

    return installed[0]


def normalize_upstream_front_matter(source_root: Path) -> None:
    """Quote malformed plain-text descriptions before upstream skill discovery."""

    for document in source_root.rglob("SKILL.md"):
        if document.is_symlink():
            continue

        try:
            with document.open(encoding="utf-8", newline="") as source:
                content = source.read()
        except UnicodeDecodeError:
            continue

        opening_delimiter = re.match(r"---\r?\n", content)

        if opening_delimiter is None:
            continue

        front_matter = content[opening_delimiter.end() :]
        delimiter = re.search(r"(?:^|\r?\n)---(?:\r?\n|$)", front_matter)

        if delimiter is None:
            continue

        header = front_matter[: delimiter.start()]
        body = front_matter[delimiter.end() :]

        try:
            yaml.safe_load(header)
        except yaml.YAMLError:
            repaired = UNQUOTED_DESCRIPTION.sub(
                quote_malformed_description,
                header,
            )

            if repaired == header:
                continue

            normalized = f"{opening_delimiter.group()}{repaired}{delimiter.group()}{body}"

            try:
                yaml.safe_load(repaired)
            except yaml.YAMLError:
                continue

            with document.open("w", encoding="utf-8", newline="") as destination:
                destination.write(normalized)


def quote_malformed_description(match: re.Match[str]) -> str:
    """Quote one malformed description value without absorbing its YAML comment."""

    value, *comment = re.split(r"(?=[ \t]#)", match[2], maxsplit=1)

    return f"{match[1]}: {json.dumps(value, ensure_ascii=False)}{''.join(comment)}"
