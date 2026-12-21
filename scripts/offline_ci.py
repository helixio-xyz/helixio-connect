"""Local CI entry point for a checkout with development dependencies installed."""

import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    env = {
        **os.environ,
        "HELIXIO_CONNECT_LIVE": "0",
        "PIP_NO_INDEX": "1",
        "UV_OFFLINE": "1",
    }
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--tb=short", "-m", "not live"],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
