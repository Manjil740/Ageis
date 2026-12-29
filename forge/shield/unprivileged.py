"""Child-process privilege guard. Executed by absolute path in isolated Python."""

from __future__ import annotations

import ctypes
import os
import sys


def main() -> int:
    if len(sys.argv) < 3 or sys.argv[1] != "--":
        return 126
    if os.geteuid() == 0:
        print("Forge refuses to run an elevated child process.", file=sys.stderr)
        return 126
    libc = ctypes.CDLL(None, use_errno=True)
    # PR_SET_NO_NEW_PRIVS is irreversible for this process and its descendants.
    if libc.prctl(38, 1, 0, 0, 0) != 0:
        print("Could not apply the non-elevation process boundary.", file=sys.stderr)
        return 126
    try:
        os.execvp(sys.argv[2], sys.argv[2:])
    except OSError as exc:
        print(str(exc), file=sys.stderr)
        return 127


if __name__ == "__main__":
    raise SystemExit(main())
