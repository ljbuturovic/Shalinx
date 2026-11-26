#!/usr/bin/env python3
"""Command-line entry point for Shalinx."""

import argparse
from importlib.metadata import version


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="shalinx")
    parser.add_argument("--version", action="store_true", help="print the installed version and exit")
    args, _unused = parser.parse_known_args(argv)
    if args.version:
        print(f"shalinx {version('shalinx')}")
        return 0

    from .gui import run

    return run()


if __name__ == "__main__":
    raise SystemExit(main())
