"""Google's unofficial translation endpoint. No GTK.

The only state kept here is what protects the endpoint from this app: a cache
of answers already received and the cooldown a 429 arms.
"""
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

ENDPOINT = "https://translate.googleapis.com/translate_a/single"
# Google answers 429 to `client=gtx` from any IP that has used it a few times
# ("your computer or network may be sending automated queries") — the block is
# on the client id, not on us: the same host, path and dt=t answer 200 for
# dict-chrome-ex, with the same payload shape.
CLIENT = "dict-chrome-ex"
TIMEOUT = 10
# The endpoint takes the text as a query parameter, so the whole request has to
# fit in a URL — past ~5k characters Google answers 413 instead of translating.
MAX_CHARS = 5000

# A 429 arms a local cooldown and nothing goes out until it expires. Retrying
# into a block is useless at best, and the abuse system plausibly counts those
# retries too — either way the panel debounces typing, so without this every
# pause would fire another request at an endpoint already refusing them. Note
# that the block travels with CLIENT, not with our IP (see above), so if this
# ever starts firing again the fix is another client id, not a wait or a VPN.
COOLDOWN_S = 120

# Translating the same text twice is free. The swap button, reopening the panel
# on a clipboard that has not changed, and backspacing back to a word already
# typed all ask for an answer that has arrived before. Bounded because nothing
# ever clears it: the process is long-lived.
CACHE_MAX = 128

AUTO = "auto"

# What is asked of each request besides the translation (dt=t). It all comes in
# the one answer, so it costs size, not requests — see _extras for where each
# lands in the payload: at alternatives, bd dictionary, md definitions, ss
# synonyms, ex examples, rm transliteration, qca spelling. ("rw", see-also, was
# tried and never came back with anything.)
DATA_TYPES = ("t", "at", "bd", "md", "ss", "ex", "rm", "qca")

# Dictionary scores are a share of usage: "banco" for "bank" is ~0.4, "orilla"
# ~0.03, "montón" ~5e-7. Three bands, as the official site shows them.
FREQ_COMMON = 0.05
FREQ_UNCOMMON = 0.002

# English words come with dozens of synonyms per sense ("bank" as a slope has
# 30); past a handful they are a wall, not a hint.
MAX_SYNONYMS = 8

# Every language the endpoint takes, as (code, English name), already in the
# order the selectors show them (alphabetical) — a list this long is read, not
# searched, so the order is part of the data rather than something computed at
# build time. Codes are Google's, not ISO: "iw" for Hebrew, "jw" for Javanese
# and "zh-CN"/"zh-TW" for Chinese are what the endpoint answers to.
LANGUAGES = (
    ("af", "Afrikaans"),
    ("sq", "Albanian"),
    ("am", "Amharic"),
    ("ar", "Arabic"),
    ("hy", "Armenian"),
    ("az", "Azerbaijani"),
    ("eu", "Basque"),
    ("be", "Belarusian"),
    ("bn", "Bengali"),
    ("bs", "Bosnian"),
    ("bg", "Bulgarian"),
    ("my", "Burmese"),
    ("ca", "Catalan"),
    ("ceb", "Cebuano"),
    ("ny", "Chichewa"),
    ("zh-CN", "Chinese (Simplified)"),
    ("zh-TW", "Chinese (Traditional)"),
    ("co", "Corsican"),
    ("hr", "Croatian"),
    ("cs", "Czech"),
    ("da", "Danish"),
    ("nl", "Dutch"),
    ("en", "English"),
    ("eo", "Esperanto"),
    ("et", "Estonian"),
    ("fi", "Finnish"),
    ("fr", "French"),
    ("fy", "Frisian"),
    ("gl", "Galician"),
    ("ka", "Georgian"),
    ("de", "German"),
    ("el", "Greek"),
    ("gu", "Gujarati"),
    ("ht", "Haitian Creole"),
    ("ha", "Hausa"),
    ("haw", "Hawaiian"),
    ("iw", "Hebrew"),
    ("hi", "Hindi"),
    ("hmn", "Hmong"),
    ("hu", "Hungarian"),
    ("is", "Icelandic"),
    ("ig", "Igbo"),
    ("id", "Indonesian"),
    ("ga", "Irish"),
    ("it", "Italian"),
    ("ja", "Japanese"),
    ("jw", "Javanese"),
    ("kn", "Kannada"),
    ("kk", "Kazakh"),
    ("km", "Khmer"),
    ("ko", "Korean"),
    ("ku", "Kurdish"),
    ("ky", "Kyrgyz"),
    ("lo", "Lao"),
    ("la", "Latin"),
    ("lv", "Latvian"),
    ("lt", "Lithuanian"),
    ("lb", "Luxembourgish"),
    ("mk", "Macedonian"),
    ("mg", "Malagasy"),
    ("ms", "Malay"),
    ("ml", "Malayalam"),
    ("mt", "Maltese"),
    ("mi", "Maori"),
    ("mr", "Marathi"),
    ("mn", "Mongolian"),
    ("ne", "Nepali"),
    ("no", "Norwegian"),
    ("or", "Oriya"),
    ("ps", "Pashto"),
    ("fa", "Persian"),
    ("pl", "Polish"),
    ("pt", "Portuguese"),
    ("pa", "Punjabi"),
    ("ro", "Romanian"),
    ("ru", "Russian"),
    ("sm", "Samoan"),
    ("gd", "Scottish Gaelic"),
    ("sr", "Serbian"),
    ("st", "Sesotho"),
    ("sn", "Shona"),
    ("sd", "Sindhi"),
    ("si", "Sinhala"),
    ("sk", "Slovak"),
    ("sl", "Slovenian"),
    ("so", "Somali"),
    ("es", "Spanish"),
    ("sw", "Swahili"),
    ("sv", "Swedish"),
    ("tl", "Tagalog"),
    ("tg", "Tajik"),
    ("ta", "Tamil"),
    ("tt", "Tatar"),
    ("te", "Telugu"),
    ("th", "Thai"),
    ("tr", "Turkish"),
    ("tk", "Turkmen"),
    ("uk", "Ukrainian"),
    ("ur", "Urdu"),
    ("ug", "Uyghur"),
    ("uz", "Uzbek"),
    ("vi", "Vietnamese"),
    ("cy", "Welsh"),
    ("xh", "Xhosa"),
    ("yi", "Yiddish"),
    ("yo", "Yoruba"),
    ("zu", "Zulu"),
)
LANGUAGE_NAMES = dict(LANGUAGES)

# Where the panel starts: the source is always detected, the text goes into
# Spanish. ALTERNATE_TARGET is where it goes instead when detection comes back
# as the target itself — translating Spanish into Spanish is a no-op, and
# "auto" means "get me out of whatever this is" (see TranslateView._on_success,
# which owns that decision so that the selector always shows the direction
# actually used).
DEFAULT_TARGET = "es"
ALTERNATE_TARGET = "en"


def language_name(code: str) -> str:
    """Display name for a language code — the raw code if Google sent one we
    don't list (its detector answers with codes the translator doesn't offer)."""
    return LANGUAGE_NAMES.get(code, code.upper())


def _fold(text: str) -> str:
    """Lowercased and stripped of accents, so a query typed without them still
    matches — the names are English, but the codes and the user are not bound
    to be."""
    decomposed = unicodedata.normalize("NFD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def language_matches(code: str, query: str) -> bool:
    """Does this language answer to `query`? Matches the name or the code, and
    an empty query matches everything — it is a filter, not a search."""
    query = _fold(query.strip())
    if not query:
        return True
    return query in _fold(LANGUAGE_NAMES.get(code, "")) or query in code.casefold()


# Touched from the worker threads in widgets.py, never under a lock: a dict
# insert and a float assignment are each atomic, and the worst a race can do is
# cache the same answer twice or push the cooldown out by a few milliseconds.
_cache: dict[tuple[str, str, str], dict] = {}
_blocked_until = 0.0


class TranslationError(Exception):
    pass


def cooldown_left() -> int:
    """Seconds until Google may be asked again — 0 when it is free."""
    return max(0, round(_blocked_until - time.monotonic()))


def note_rate_limit() -> int:
    """Arm the cooldown after a 429 and answer how long it lasts.

    Public because the window is not this endpoint's: the block travels with
    CLIENT and tts.py sends the same id, so both arm and respect this one.
    """
    global _blocked_until
    _blocked_until = time.monotonic() + COOLDOWN_S
    return COOLDOWN_S


def rate_limit_message(seconds: int) -> str:
    return f"Google rate-limited us — retry in {seconds} s"


def _listed_code(code: str) -> str:
    """The detected language as a code from LANGUAGES, where there is one.

    The detector answers with regional variants the translator doesn't list —
    "pt-PT" for European Portuguese — and those are the same language as far
    as this app is concerned. Left as they come they read as a raw code in the
    header, and worse, never equal the target: Portuguese text with Portuguese
    as the target would not trigger the auto pivot and would come back
    untranslated. The variants that are listed ("zh-CN", "zh-TW") are kept.
    """
    if code in LANGUAGE_NAMES:
        return code
    base = code.split("-")[0]
    return base if base in LANGUAGE_NAMES else code


def _request(text: str, source: str, target: str) -> dict:
    waiting = cooldown_left()
    if waiting:
        raise TranslationError(rate_limit_message(waiting))

    params = {
        "client": CLIENT,
        "sl": source,
        "tl": target,
        "dt": DATA_TYPES,
        "q": text,
    }
    request = urllib.request.Request(
        f"{ENDPOINT}?{urllib.parse.urlencode(params, doseq=True)}",
        headers={"User-Agent": "Mozilla/5.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise TranslationError(rate_limit_message(note_rate_limit())) from exc
        raise TranslationError(f"Google answered {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise TranslationError("No connection to Google") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise TranslationError("Unexpected answer from Google") from exc

    try:
        # payload[0] is a list of [translated_chunk, original_chunk, ...] pieces
        # — Google splits long input into sentences and they must be rejoined.
        # The transliteration rides along as one more piece whose first field is
        # null, which this skips. payload[2] is the detected source language.
        chunks = [chunk[0] for chunk in payload[0] if chunk and chunk[0]]
        detected = _listed_code(payload[2] or source)
    except (IndexError, TypeError) as exc:
        raise TranslationError("Unexpected answer from Google") from exc

    translated = "".join(chunks)
    result = {"text": translated, "source": detected, "target": target}
    result.update(_extras(payload, text, translated))
    return result


# ---- what comes with the translation ------------------------------------
#
# Everything below is read from the same answer, asked for with DATA_TYPES —
# one request, whatever it carries. None of it is documented: it is positional
# arrays, and an index that moves or a field that turns into something else
# must cost the extra, never the translation. So each reader is fenced off
# (_safely) and a payload it can't make sense of just means "nothing extra".

def _at(seq, *path):
    """seq[path[0]][path[1]]... — or None as soon as a step isn't there."""
    for index in path:
        if not isinstance(seq, list) or not -len(seq) <= index < len(seq):
            return None
        seq = seq[index]
    return seq


def _strings(items) -> tuple[str, ...]:
    """The non-empty strings in `items`, in order and each once."""
    seen = []
    for item in items or ():
        if isinstance(item, str) and item.strip() and item not in seen:
            seen.append(item)
    return tuple(seen)


def _frequency(score) -> int:
    """How common a dictionary translation is, as 1 (rare) to 3 (common).
    Google's score is a share of usage, spread over orders of magnitude."""
    if not isinstance(score, (int, float)):
        return 1
    if score >= FREQ_COMMON:
        return 3
    if score >= FREQ_UNCOMMON:
        return 2
    return 1


def _transliterations(payload) -> tuple[str, str]:
    """(source, target) romanizations — the null-headed piece of payload[0]:
    [None, None, target, source]. Either can be missing."""
    for chunk in payload[0] or ():
        if isinstance(chunk, list) and chunk and chunk[0] is None:
            target = _at(chunk, 2)
            source = _at(chunk, 3)
            return (source if isinstance(source, str) else "",
                    target if isinstance(target, str) else "")
    return "", ""


def _alternatives(payload, translated: str) -> tuple[str, ...]:
    """Other ways to say the whole text, best first, the one shown left out.

    payload[5] holds alternatives per segment (sentence); only with a single
    segment are they alternatives for the text as a whole — past that, picking
    one would mean stitching sentences back together."""
    segments = _at(payload, 5)
    if not isinstance(segments, list) or len(segments) != 1:
        return ()
    main = _words(translated)
    kept, seen = [], {main}
    for option in _strings(_at(option, 0) for option in _at(segments, 0, 2) or ()):
        words = _words(option)
        if not words or words in seen or _extends(words, main):
            continue
        seen.add(words)
        kept.append(option)
    return tuple(kept)


def _words(text: str) -> tuple[str, ...]:
    """What an alternative says, case and punctuation aside. For a sentence,
    Google offers the translation again capitalized and with a full stop
    ("she does what I tell her" / "She does what I tell her.") — the same
    answer, not another one."""
    return tuple(re.findall(r"\w+", text.casefold()))


def _extends(words: tuple[str, ...], main: tuple[str, ...]) -> bool:
    """Is `words` the translation with stray words stuck on at either end
    ("she does what I tell her is the")? Shorter options are kept: "gracias"
    for "thank you very much" is a real choice, the reverse is noise."""
    n = len(main)
    return 0 < n < len(words) and (words[:n] == main or words[-n:] == main)


def _correction(payload, text: str) -> tuple[str, str]:
    """(plain, marked up) spelling suggestion for the source, or ("", "").
    The marked-up form is HTML with the corrected words in <b><i>."""
    marked, plain = _at(payload, 7, 0), _at(payload, 7, 1)
    if not isinstance(plain, str) or not plain.strip() or plain.strip() == text.strip():
        return "", ""
    return plain, marked if isinstance(marked, str) else ""


def _dictionary(payload) -> tuple:
    """payload[1]: translations of a word or expression by part of speech —
    ((pos, ((word, (reverse translations), frequency), ...)), ...)."""
    groups = []
    for group in _at(payload, 1) or ():
        entries = []
        for entry in _at(group, 2) or ():
            word = _at(entry, 0)
            if isinstance(word, str) and word.strip():
                entries.append(
                    (word, _strings(_at(entry, 1)), _frequency(_at(entry, 3))))
        if entries:
            groups.append((_at(group, 0) or "", tuple(entries)))
    return tuple(groups)


def _definitions(payload) -> tuple:
    """payload[12] (definitions) with payload[11] (synonyms) folded in —
    ((pos, ((gloss, example, (synonyms)), ...), (synonyms of no gloss)), ...).

    The two are matched by the sense id both carry. Synonyms whose id matches
    no gloss (or that have none, as for most languages but English) stay with
    their part of speech, on their own."""
    synonyms: dict[tuple[str, str], list[str]] = {}
    for group in _at(payload, 11) or ():
        pos = _at(group, 0) or ""
        # Unlabelled groups first: a group tagged "literary" or "rare" is the
        # less likely word, whatever order Google sent them in.
        sets = sorted(_at(group, 1) or (), key=lambda s: bool(_at(s, 2)))
        for synonym_set in sets:
            key = (pos, _at(synonym_set, 1) or "")
            bucket = synonyms.setdefault(key, [])
            bucket.extend(w for w in _strings(_at(synonym_set, 0)) if w not in bucket)

    groups = []
    used = set()
    for group in _at(payload, 12) or ():
        pos = _at(group, 0) or ""
        senses = []
        for sense in _at(group, 1) or ():
            gloss = _at(sense, 0)
            if not isinstance(gloss, str) or not gloss.strip():
                continue
            sense_id = _at(sense, 1) or ""
            example = _at(sense, 2)
            words = synonyms.get((pos, sense_id), []) if sense_id else []
            if sense_id:
                used.add((pos, sense_id))
            senses.append((gloss, example if isinstance(example, str) else "",
                           tuple(words[:MAX_SYNONYMS])))
        if senses:
            groups.append([pos, tuple(senses), ()])

    # What is left: synonyms with no gloss to hang off. They join their part of
    # speech when it has glosses, or make one of their own.
    for (pos, sense_id), words in synonyms.items():
        if (pos, sense_id) in used or not words:
            continue
        group = next((g for g in groups if g[0] == pos), None)
        if group is None:
            group = [pos, (), ()]
            groups.append(group)
        group[2] += (tuple(words[:MAX_SYNONYMS]),)
    return tuple(tuple(g) for g in groups)


def _examples(payload) -> tuple[str, ...]:
    """payload[13]: sentences using the word, as HTML with it in <b>."""
    return _strings(_at(example, 0) for example in _at(payload, 13, 0) or ())


def _safely(reader, *args, default=()):
    try:
        return reader(*args)
    except (IndexError, TypeError, KeyError, AttributeError, ValueError):
        return default


def _extras(payload, text: str, translated: str) -> dict:
    source_translit, target_translit = _safely(
        _transliterations, payload, default=("", ""))
    correction, correction_markup = _safely(
        _correction, payload, text, default=("", ""))
    return {
        "alternatives": _safely(_alternatives, payload, translated),
        "source_translit": source_translit,
        "target_translit": target_translit,
        "correction": correction,
        "correction_markup": correction_markup,
        "dictionary": _safely(_dictionary, payload),
        "definitions": _safely(_definitions, payload),
        "examples": _safely(_examples, payload),
    }


def _remember(key: tuple[str, str, str], result: dict) -> dict:
    _cache[key] = result
    if len(_cache) > CACHE_MAX:
        # Plain FIFO rather than LRU: dicts keep insertion order, and the whole
        # point is to bound the thing, not to model the access pattern.
        del _cache[next(iter(_cache))]
    return dict(result)


def translate(text: str, source: str = AUTO, target: str = DEFAULT_TARGET) -> dict:
    """Translate `text` from `source` (a language code or "auto") into `target`.

    Returns {"text", "source", "target"} where "source" is the language Google
    actually detected — with "auto" that is the only way to know what was sent —
    plus what the same answer carries besides (see _extras; every one of them
    may be empty, and for anything longer than a word or two most are):
      "alternatives"      other translations of the whole text, best first
      "source_translit"   romanization of the source, and
      "target_translit"   of the translation
      "correction"        spelling suggestion for the source ("" if none), and
      "correction_markup" the same as HTML, the corrected words in <b><i>
      "dictionary"        ((pos, ((word, (reverse translations), 1-3), ...)), ...)
      "definitions"       ((pos, ((gloss, example, (synonyms)), ...), (synonyms)), ...)
      "examples"          sentences using the word, as HTML with it in <b>
    All of it is tuples, so the cache can hand out shallow copies safely.
    Answers are cached, so asking twice costs one request.
    """
    if not text.strip():
        result = {"text": "", "source": source, "target": target}
        result.update(_extras([[]], text, ""))
        return result
    if len(text) > MAX_CHARS:
        raise TranslationError(f"Text too long (max. {MAX_CHARS} characters)")

    key = (text, source, target)
    cached = _cache.get(key)
    if cached is not None:
        # A copy: the caller owns what it gets and must not be able to edit the
        # cache by editing its result.
        return dict(cached)

    return _remember(key, _request(text, source, target))
