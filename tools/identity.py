#!/usr/bin/env python3
"""Run the repository's offline identity converter without installing the package."""
from pathlib import Path
import runpy


if __name__ == "__main__":
    runpy.run_path(
        str(Path(__file__).resolve().parents[1] / "src/meshcore_repeater/identity_cli.py"),
        run_name="__main__",
    )
