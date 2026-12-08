#!/usr/bin/env python3
import os
os.environ["GDK_BACKEND"] = "x11"
# Nothing here draws with OpenGL, but once GDK reaches for it the whole Mesa
# stack (libGL, GLX, gallium, LLVM) gets loaded and stays resident for the
# life of the process: ~11MB of a daemon that otherwise idles around 30MB.
os.environ["GDK_GL"] = "disable"

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

from app import TranslatorApp

if __name__ == "__main__":
    TranslatorApp().run()
