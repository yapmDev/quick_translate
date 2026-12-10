#!/usr/bin/env python3
import ctypes
# The process name top, ps and System Monitor show (/proc/<pid>/comm) — "python3"
# otherwise. PR_SET_NAME is 15; the kernel keeps at most 15 bytes. The command
# line is left alone.
ctypes.CDLL(None).prctl(15, b"quick-translate", 0, 0, 0)

import os
# Nothing here needs the GPU: GTK4 renders with Vulkan or GL by default, which
# loads the whole Mesa stack and keeps it resident for the life of the
# process — tens of MB on a daemon that otherwise idles far below that. The
# cairo renderer draws a panel this size without anyone noticing.
os.environ.setdefault("GSK_RENDERER", "cairo")
os.environ.setdefault("GDK_DISABLE", "gl,vulkan")

# The Wayland app_id GDK gives every window comes from the program name, which
# is "main.py" otherwise — so GNOME can't tell this app from any other main.py
# and shows it as an unknown "Main.py". This name is also the .desktop file's
# (dev.yapm.*.desktop), which is how the Shell gives the window its entry, icon
# and dock slot. Set before any window exists.
from gi.repository import GLib
GLib.set_prgname("dev.yapm.QuickTranslate")

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

from app import TranslatorApp

if __name__ == "__main__":
    TranslatorApp().run()
