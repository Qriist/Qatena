"""Qatena entry point: `python -m qatena` (or the `qatena` console script).

The armory (directory) comes from env QATENA_ARMORY (optional override), else
the default %LOCALAPPDATA%\\Qatena (user ruling 2026-12-23; if LOCALAPPDATA is
absent -- non-Windows -- the legacy ./.qatena fallback applies). The armory
is auto-created. Each vambrace is one database file (<UUIDv7>.db) created by
the vambrace verb — there is no default
database; every call routes via its vambrace key. Serves MCP over stdio until
stdin EOF.
"""

import os
import sys


def _default_armory() -> str:
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return os.path.join(local, "Qatena")
    return os.path.join(".", ".qatena")


def main() -> int:
    from . import __version__, server

    armory_dir = os.environ.get("QATENA_ARMORY") or _default_armory()
    os.makedirs(armory_dir, exist_ok=True)
    print(f"qatena {__version__} ready (armory: {os.path.abspath(armory_dir)})", file=sys.stderr)
    return server.serve(armory_dir)


if __name__ == "__main__":
    sys.exit(main())
