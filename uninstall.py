"""Open Forge's local uninstaller and data-retention wizard."""

from __future__ import annotations

import argparse
from pathlib import Path
from forge.ui.wizard import serve_wizard


def main() -> int:
    parser = argparse.ArgumentParser(description="Uninstall a managed Forge installation")
    parser.add_argument("--install-dir", type=Path)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    own_dir = Path(__file__).resolve().parent
    location = args.install_dir or (own_dir if (own_dir / ".forge-install.json").is_file() else None)
    return serve_wizard("uninstall", location=location, open_browser=not args.no_browser)


if __name__ == "__main__":
    raise SystemExit(main())
