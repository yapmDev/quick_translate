# quick-translate

A lightweight translation panel for Linux/GNOME, backed by Google's
unofficial translation endpoint (the same one Crow Translate and Dialect use).
Nothing is stored but what you set by hand: no history, no cache, no settings
file — only the panel's geometry and your language choices.

## Features

- Tray icon — open or close the panel
- Quick translate via hotkey (`SIGUSR1`) — opens the panel (or closes it, if
  it is already in front), pre-filled with
  the clipboard and translated on the spot whenever the copy is recent (under
  30 s); otherwise it opens untouched
- Translates as you type (debounced), detecting the source language
- Every language the endpoint supports, picked in the toolbar: source selector,
  swap button, target selector. The source selector also shows what was
  detected (`Automatic · English`)
- The selectors only list the languages you actually use. "Show all…"
  opens the full list, with a search box and a star on every row; picking a
  language from there keeps it in the selector
- Remembers the language pair and that short list between runs
  (`~/.config/quick_translate/languages.json`)
- Swap button: the languages trade places and the translation becomes the text
  to translate
- Listen to the translation — click the speaker to hear it read out in the
  target language (the button turns into a stop while it plays). Not every
  language has a voice; the button goes dim for the ones that don't
- Sized for the monitor it opens on — mutter centers it on the monitor under
  the pointer (needs the Focus Monitor GNOME Shell extension; without it, the
  size is a share of the first monitor)
- Follows the system theme (GTK4)
- systemd user service friendly

## Requirements

- Linux / GNOME, X11 or XWayland
- Python 3.12+, PyGObject (`gi`), GTK 3, `gir1.2-ayatanaappindicator3-0.1`
- To listen to translations: GStreamer — `gir1.2-gstreamer-1.0` and
  `gstreamer1.0-plugins-good`
- An internet connection (no API key needed)
- Optional, to size the panel for the monitor it opens on: the Focus Monitor
  GNOME Shell extension (see below)

## Run

```bash
python3 main.py
```

## Monitor size (optional)

Where the panel opens is mutter's call: it centers it on the monitor under the
pointer. The size has to be decided before that, and a Wayland client can't
ask which monitor that is, so the app asks the Focus Monitor GNOME Shell
extension (`focus-monitor@yapmdev`, `~/Projects/gnome-focus-monitor`,
`GetGeometry`) over D-Bus. Install it from its repo with `make link`,
log out and back in (Wayland only picks up new or changed extensions at
login), then `make enable`. Without it the size is a share of the first
monitor GDK lists.

## Autostart (systemd user service)

`~/.config/systemd/user/quicktranslate.service`:

```ini
[Unit]
Description=quicktranslate
After=graphical-session.target
PartOf=graphical-session.target

[Service]
# main.py reports ready once it can take SIGUSR1; the trigger relies on it.
Type=notify
TimeoutStartSec=20
ExecStart=/usr/bin/python3 %h/Projects/quick_translate/main.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=graphical-session.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now quicktranslate.service
```

## Hotkey

Bind `quick_translate_trigger.sh` to a GNOME custom shortcut (Settings →
Keyboard → Custom Shortcuts). It sends `SIGUSR1` to the service above through
`systemctl --user kill`, which brings up the panel on the clipboard, or puts it
away if it is already in front, like the tray icon — starting
the service first if it was stopped. The process shows up as `quick-translate`
in top, ps and System Monitor.

## App launcher

To have Quick Translate in Activities, the app search and the dock:

```bash
cp dev.yapm.QuickTranslate.desktop ~/.local/share/applications/
```

It runs the same trigger as the hotkey (edit `Exec` if the project lives
elsewhere than `~/Projects/quick_translate`).

## License

MIT
