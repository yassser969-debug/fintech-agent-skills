#!/usr/bin/env python3
"""Locate the SettleTrail engine and run its command-line interface.

Search order:
  1. SETTLETRAIL_SRC environment variable (path to a folder containing the `settletrail` package)
  2. an installed `settletrail` package
  3. a repository checkout: the nearest parent folder containing src/settletrail/
The financial logic lives only in the engine; this wrapper adds none.
"""
import os
import sys
from pathlib import Path

INSTALL_HINT = (
    "SettleTrail engine not found. Install it with:\n"
    '  python -m pip install "git+https://github.com/yassser969-debug/fintech-agent-skills@v0.1.0"\n'
    "or set SETTLETRAIL_SRC to the repository's src/ folder."
)


def locate():
    env = os.environ.get("SETTLETRAIL_SRC")
    if env and (Path(env) / "settletrail" / "__init__.py").is_file():
        sys.path.insert(0, str(Path(env).resolve()))
        return "SETTLETRAIL_SRC"
    try:
        import settletrail  # noqa: F401
        return "installed package"
    except ImportError:
        pass
    for parent in Path(__file__).resolve().parents:
        cand = parent / "src"
        if (cand / "settletrail" / "__init__.py").is_file():
            sys.path.insert(0, str(cand))
            return f"repository checkout ({cand})"
    return None


def main():
    if sys.version_info < (3, 11):
        print(f"Python 3.11 or newer is required (found {sys.version.split()[0]}).", file=sys.stderr)
        return 1
    where = locate()
    if where is None:
        print(INSTALL_HINT, file=sys.stderr)
        return 1
    if os.environ.get("SETTLETRAIL_DEBUG"):
        print(f"[settletrail_run] engine from {where}", file=sys.stderr)
    from settletrail.cli import main as cli_main
    return cli_main(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
