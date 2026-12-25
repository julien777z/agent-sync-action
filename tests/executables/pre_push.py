import os
import subprocess
from pathlib import Path

if __name__ == "__main__":
    races = Path(os.environ["RACES_FILE"])
    racer = Path(os.environ["RACER_CLONE"])
    remaining = int(races.read_text())

    if remaining:
        races.write_text(str(remaining - 1))

        prepared = subprocess.run(
            ["git", "rev-list", "--count", "origin/main..HEAD"],
            cwd=racer,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

        if prepared == "0":
            (racer / "competing.txt").write_text(str(remaining))
            subprocess.run(["git", "add", "competing.txt"], cwd=racer, check=True)
            subprocess.run(["git", "commit", "--quiet", "-m", "compete"], cwd=racer, check=True)

        subprocess.run(["git", "push", "--quiet", "origin", "HEAD:main"], cwd=racer, check=True)
