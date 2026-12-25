import argparse
import re
import shutil
import sys
from pathlib import Path


def declares_skill(document: Path, name: str) -> bool:
    """Report whether a skill document's front matter declares one name."""

    return re.search(rf"^name: {re.escape(name)}$", document.read_text(), re.MULTILINE) is not None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="npx")
    parser.add_argument("--yes", action="store_true", required=True)
    parser.add_argument("package")
    parser.add_argument("command", choices=["add"])
    parser.add_argument("source", type=Path)
    parser.add_argument("--skill", required=True)
    parser.add_argument("-a", dest="agent", choices=["universal"], required=True)
    parser.add_argument("-y", action="store_true", required=True)
    parser.add_argument("--copy", action="store_true", required=True)
    arguments = parser.parse_args()

    documents = sorted(arguments.source.rglob("SKILL.md"))
    selected = next((document for document in documents if declares_skill(document, arguments.skill)), None)

    if selected is None:
        sys.exit(f"No matching skills found for: {arguments.skill}")

    shutil.copytree(selected.parent, Path(".agents/skills") / arguments.skill)
