"""Lin Commander - a two-pane file manager for Linux.

A port of DAZ Commander (C#/WPF, Windows) to Python 3 + GTK4, with the same
interface and the same features. The Windows source it was ported from is the
behavioural spec: github.com/Dazzer1234567/DAZ_Commander.
"""

import gi

# Every module in the package assumes these versions are already pinned, so the
# pinning happens once, here, before anything can import the wrong one.
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")

__version__ = "2.0.0"
APP_ID = "uk.co.dazza.LinCommander"
