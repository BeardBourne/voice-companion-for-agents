#!/usr/bin/env python3
"""The add-on's Python command-line entry, beside its vendored engine.

The engine's shared `vc` command runs this file with the chosen Python on Windows when the root
has it. It gives the add-on's CLI the same arguments as `bin/vc` on macOS and Linux; the engine
keeps no knowledge of this front-end.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for folder in (os.path.join(ROOT, "vendor"), ROOT):
    if folder not in sys.path:
        sys.path.insert(0, folder)

from vc_agents import cli  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(cli.main())
