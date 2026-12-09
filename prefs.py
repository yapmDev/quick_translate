"""What the panel remembers about languages: the target last used and the
short list its selectors offer before "Show all…". No GTK. There is no source
to remember: it is "auto" unless corrected by hand, and a correction is about
one text, not a setting — so a "source" left in the file by an older version is
ignored.

A missing or corrupt file means "no memory yet", and
a write failure is swallowed: forgetting a language choice is never a reason to
fail the translation that changed it.
"""
import json
from pathlib import Path

import translate as translate_mod

STATE_DIR = Path.home() / ".config" / "quick_translate"
STATE_PATH = STATE_DIR / "languages.json"

# The short list on a machine that has never run this: the pair the panel starts
# on. Everything else lands there by being picked (see TranslateView).
DEFAULT_FAVORITES = (translate_mod.DEFAULT_TARGET, translate_mod.ALTERNATE_TARGET)


def _is_language(code) -> bool:
    return isinstance(code, str) and code in translate_mod.LANGUAGE_NAMES


def load() -> tuple[str, list[str]]:
    """(target, favorites), with defaults for whatever is unusable.

    Codes that are not in LANGUAGES are dropped rather than carried around —
    they would show up as blank rows in the selector.
    """
    data = None
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass
    if not isinstance(data, dict):
        data = {}

    target = data.get("target")
    if not _is_language(target):
        target = translate_mod.DEFAULT_TARGET

    raw = data.get("favorites")
    raw = raw if isinstance(raw, list) else []
    favorites = list(dict.fromkeys(code for code in raw if _is_language(code)))

    # An empty short list would leave the selector with nothing but "Show
    # all…", so the defaults come back instead of being remembered as empty.
    return target, favorites or list(DEFAULT_FAVORITES)


def save(target: str, favorites) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(
            json.dumps(
                {
                    "target": target,
                    "favorites": list(dict.fromkeys(favorites)),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    except OSError:
        pass
