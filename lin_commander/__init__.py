"""Lin Commander — a two-pane file manager for Linux.

A feature-for-feature port of MAC Commander (Swift/SwiftUI, macOS) to
Python 3 + GTK4/libadwaita. The Swift source it was ported from lives in
Workspace/Mac_Commander_orig_code/ and is referenced by file:line throughout,
since it is the behavioural spec.
"""

import gi

# Every module in the package assumes these versions are already pinned, so the
# pinning happens once, here, before anything can import the wrong one.
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")

__version__ = "1.0.0"
APP_ID = "uk.co.dazza.LinCommander"
