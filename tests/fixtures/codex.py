import os
from pathlib import Path

import pytest

from tests.utils.programs import install_executable


@pytest.fixture
def codex_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Install a Codex app-server double on PATH, with a Codex home that does not exist yet."""

    bin_dir = tmp_path / "codex-bin"
    install_executable(bin_dir / "codex", "codex.py")

    home = tmp_path / "codex-home"

    monkeypatch.setenv("PATH", str(bin_dir), prepend=os.pathsep)
    monkeypatch.setenv("CODEX_HOME", str(home))

    return home
