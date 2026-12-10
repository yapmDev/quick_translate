import gi
import os
import shutil
import signal
import socket
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk, GLib
from pathlib import Path
from panel import TranslatorPanel
from tray import Tray

ICON_NAME = "quicktranslate-symbolic"
ICON_SOURCE = Path(__file__).parent / "assets" / f"{ICON_NAME}.svg"
ICON_THEME_ROOT = Path.home() / ".local/share/icons/hicolor"
ICON_INSTALL_DIR = ICON_THEME_ROOT / "scalable/status"


def _notify_ready():
    """Tell systemd the service is up (the unit is Type=notify).

    Sent once the SIGUSR1 handler is in, not at process start: SIGUSR1's
    default action is to terminate, so a trigger that starts the service and
    then signals it must not get there first. With Type=notify `systemctl
    start` blocks until this arrives. Outside systemd there's no NOTIFY_SOCKET
    and this does nothing.
    """
    addr = os.environ.pop("NOTIFY_SOCKET", None)
    if not addr:
        return
    if addr.startswith("@"):  # abstract namespace
        addr = "\0" + addr[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.connect(addr)
        sock.sendall(b"READY=1")


class TranslatorApp:
    def __init__(self):
        # libadwaita's stylesheet, as Lyra has it: the default GTK4 look on
        # GNOME — window frame, shadow, colours and dark mode — for every
        # window of the app. Nothing else of libadwaita is used.
        Adw.init()
        self._loop = GLib.MainLoop()
        self.panel = TranslatorPanel()
        self._build_tray()

    def _install_icon(self):
        # The shell only recolors a tray icon it can look up *by name* in an icon
        # theme, so the symbolic SVG has to be installed into hicolor — handing
        # it over by path yields a plain file icon that stays whatever color the
        # file happens to be.
        target = ICON_INSTALL_DIR / ICON_SOURCE.name
        if not (target.exists() and target.read_bytes() == ICON_SOURCE.read_bytes()):
            ICON_INSTALL_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ICON_SOURCE, target)
            # GTK trusts hicolor/icon-theme.cache over the directory whenever the
            # cache is newer than the theme root, and writing into a subdirectory
            # does not touch that root — so a stale cache would hide the icon.
            os.utime(ICON_THEME_ROOT)

    def _build_tray(self):
        self._install_icon()
        # Left and middle click open (or put away) the panel; right click is
        # the menu.
        self.tray = Tray(
            "quicktranslate", "Quick Translate", ICON_NAME,
            [("Open translator", self.panel.toggle),
             None,
             ("Stop service", self._quit)],
            on_activate=self.panel.toggle,
            on_secondary_activate=self.panel.toggle,
        )

    def _quit(self):
        self._loop.quit()

    def _setup_signals(self):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self._on_sigusr1)

    def _on_sigusr1(self):
        self.panel.toggle()
        return GLib.SOURCE_CONTINUE

    def run(self):
        self._setup_signals()
        _notify_ready()
        self._loop.run()
