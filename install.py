"""Open Forge's local installation wizard with ordinary Python."""

from __future__ import annotations

import argparse
from forge.ui.wizard import serve_wizard


def main() -> int:
    parser = argparse.ArgumentParser(description="Install Forge for the current user")
    parser.add_argument("--no-browser", action="store_true")
    return serve_wizard("install", open_browser=not parser.parse_args().no_browser)


if __name__ == "__main__":
    raise SystemExit(main())
