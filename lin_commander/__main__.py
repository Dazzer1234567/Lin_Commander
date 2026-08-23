"""Entry point: `python3 -m lin_commander`."""

import sys

from . import APP_ID  # noqa: F401  — pins the Gtk/Adw versions before first use
from .app import main

if __name__ == "__main__":
    sys.exit(main())
