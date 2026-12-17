"""Module entrypoint for `python -m plk_monitor`."""

from __future__ import annotations

import sys

from plk_monitor.main import main

if __name__ == "__main__":
    sys.exit(main())
