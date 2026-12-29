import os
from pathlib import Path

import pytest

from tests.utils.programs import install_executable


@pytest.fixture
def skills_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Install an npx double on PATH that runs the skills CLI's local installation."""

    bin_dir = tmp_path / "npx-bin"
    install_executable(bin_dir / "npx", "npx.py")

    monkeypatch.setenv("PATH", str(bin_dir), prepend=os.pathsep)
