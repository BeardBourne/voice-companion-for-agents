#!/usr/bin/env python3
"""Voice selection shared by the front-ends, the controller and the CLI.

`auto` means the best voice this Mac has for the language being read, chosen
by a ladder: a Siri voice for that language, then Premium, then Enhanced, then
the basic system voice. A voice cannot read a language it was not made for
(an English voice stays silent on Japanese), so every reading gets a voice of
its own language.

Siri voices are not available to the `say` command; AVFoundation speaks them
through speak.py. Every other voice goes through `say`, which starts faster.

A voice written as `<engine>:<name>`, for example `kokoro:bf_emma`, belongs to
an optional speech engine; see the engines package. It is chosen by the user,
never by the ladder, and it is used only while its engine is installed.
"""
import collections
import functools
import hashlib
import os
import re
import subprocess
import sys
import time

AUTO = "auto"
FALLBACK_VOICE = "Samantha (English (US))"  # ships with macOS
PREFERRED_SIRI_NAME = "Voice 3"
# The voice an ear chose for a language, ahead of the ladder's own ranking: a
# (name, quality) pair. The old Kyoko was chosen on 2026-12-12 morning for its English
# words; that evening the owner found it primitive and asked for the better voices
# instead (Siri Sakura Premium, Enhanced Kyoko), accepting their reading of English
# terms — so Japanese now follows the ladder's own ranking. Kokoro's Japanese, when
# its pronunciation data is installed, still wins (ENGINE_EAR).
EARS_CHOICE = {}
# A voice of an installed engine that is better than anything the Mac ranks: Kokoro's Japanese
# (jf_alpha) is natural speech, not the old Kyoko's; the owner heard Kyoko as primitive on
# 2026-12-12 (and the better Mac voices' English words are worse, see EARS_CHOICE).
ENGINE_EAR = {
    "ja": ("kokoro", "kokoro:jf_alpha"),
}
SAY = os.environ.get("VC_SAY") or ("say" if sys.platform == "win32" else "/usr/bin/say")
# A stand-in for `say`, as the tests use. Every system voice then goes to it,
# whatever voices this Mac has, so a test can never speak out loud.
STUBBED = bool(os.environ.get("VC_SAY"))
SPEAK_HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "speak.py")
QUALITY_WORDS = {3: "Premium", 2: "Enhanced", 1: "basic"}

Voice = collections.namedtuple("Voice", "identifier name language quality siri")

# Regions to prefer when a tag does not name one.
_REGIONS = {"zh": ("zh-CN",), "zh-hant": ("zh-TW", "zh-HK"), "zh-hans": ("zh-CN",)}
# Good basic voices, for a Mac without PyObjC where only `say` can be asked.
_BASIC = {
    "en": "Samantha", "ja": "Kyoko", "zh": "Tingting", "es": "Mónica", "fr": "Thomas",
    "de": "Anna", "it": "Alice", "pt": "Luciana", "ko": "Yuna", "ru": "Milena", "nl": "Xander",
}
# Character and effect voices that `say` lists next to the real ones.
_NOVELTY = {
    "albert", "bad news", "bahh", "bells", "boing", "bubbles", "cellos", "wobble",
    "good news", "jester", "organ", "superstar", "trinoids", "whisper", "zarvox",
    "eddy", "flo", "grandma", "grandpa", "reed", "rocko", "sandy", "shelley",
    "fred", "junior", "kathy", "ralph",
}
_SAY_LINE = re.compile(r"^(.*?)\s+([a-z]{2,3})[_-]([A-Za-z0-9]{2,4})\s+#")


_ENGINE_ID = re.compile(r"^[a-z][a-z0-9]*:[A-Za-z0-9_.-]+$")


def _base(language):
    return (language or "en").split("-")[0].lower()


def _engines(voice):
    """The engines module when `voice` is an engine voice, else None.

    The module is loaded only then: most readings use a system voice, and a
    front-end should not pay for what it does not use.
    """
    value = (voice or "").strip()
    if not _ENGINE_ID.match(value) or value.startswith("com.apple."):
        return None
    from voice_companion import engines
    return engines if engines.is_engine_voice(value) else None


def _is_siri(identifier, name):
    lowered = identifier.lower()
    return "siri" in lowered or "gryphon" in lowered or bool(re.fullmatch(r"Voice \d+", name))


def _is_novelty(identifier, name):
    lowered = identifier.lower()
    return (
        "eloquence" in lowered
        or "speech.synthesis" in lowered
        or name.split(" (")[0].strip().lower() in _NOVELTY
    )


# --- what is installed ---------------------------------------------------------

# A voice can be downloaded while a controller runs for hours, so the lists below are asked again once
# they are this old; within it a reading asks macOS nothing.
VOICE_LIST_SECONDS = 15
# Asking costs most of a second (`say -v ?` about 0.6 s, AVFoundation 0.2 s, seconds on a busy Mac), and every
# `vc` command, controller and voice menu that needs a voice used to ask again. So the lists are kept between starts,
# in the home (kept_path), and a process that starts takes them from there while they are still good (see _kept):
# nothing where macOS keeps its voices has changed since they were asked (_stamp), those places had been still for
# SETTLE_SECONDS when they were asked, so that no download was under way, and they are younger than KEPT_SECONDS.
# A list asked while something there had just changed is kept only VOICE_LIST_SECONDS, as one in memory is.
KEPT_SECONDS = 600
SETTLE_SECONDS = 120
KEPT_FORMAT = 1
# Where macOS keeps its voices. One downloaded in System Settings (Siri, Premium, Enhanced) is an asset in a folder
# of its own under AssetsV2, which appears when the download begins and goes when the voice is removed; older and
# third-party voices are in the Speech/Voices folders; an app can bring voices of its own; and the voice settings
# name the voice macOS picks for a language. The number is how deep a folder's folders are looked at.
_VOICE_PLACES = (("/System/Library/AssetsV2", 3), ("/Library/Speech/Voices", 1), ("~/Library/Speech/Voices", 1),
                 ("/System/Library/Speech/Voices", 1), ("/Applications", 0), ("~/Applications", 0),
                 ("~/Library/Preferences/com.apple.speech.voice.prefs.plist", 0))
# The languages whose system default is kept (_system_default), besides those of the installed voices.
_DEFAULT_LANGUAGES = ("en", "zh-CN", "zh-TW")


def _fresh_for(seconds):
    """functools.lru_cache for a few answers that go stale: an answer is asked again once `seconds` old."""
    def wrap(function):
        answers = {}

        @functools.wraps(function)
        def cached(*args):
            now = time.monotonic()
            held = answers.get(args)
            if held is None or now - held[0] >= seconds:
                held = answers[args] = (now, function(*args))
            return held[1]

        cached.cache_clear = answers.clear
        return cached
    return wrap


def kept_path():
    """The file the lists are kept in between starts: system-voices.json in the home, or VC_SYSTEM_VOICES, which the
    tests point at one file for the whole run, so that the processes of every test share what the first one asked."""
    from voice_companion import state
    return os.environ.get("VC_SYSTEM_VOICES") or os.path.join(state.VC_HOME, "system-voices.json")


@_fresh_for(VOICE_LIST_SECONDS)
def _windows_voices():
    """(rows, default name) from Windows's OneCore voices, or ([], None) off Windows or when PowerShell cannot ask.

    One PowerShell call lists them all (windows_voices.list_voices); the answer is held in memory for the same
    fifteen seconds as the Mac's lists.
    """
    if sys.platform != "win32":
        return [], None
    from voice_companion import windows_voices
    try:
        return windows_voices.list_voices()
    except (OSError, subprocess.SubprocessError, ValueError):
        return [], None


def _windows_stamp():
    """(a digest of the voice token keys under Windows's registry, the time the newest changed): adding or removing
    a voice changes the digest. Reading the registry takes a few milliseconds."""
    import platform
    digest = hashlib.sha1(platform.platform().encode("utf-8"))
    newest = 0.0
    try:
        import winreg
    except ImportError:
        return digest.hexdigest(), newest
    for path in (r"SOFTWARE\Microsoft\Speech\Voices\Tokens", r"SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens"):
        try:
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_READ)
        except OSError:
            digest.update(b"-" + path.encode("utf-8"))
            continue
        try:
            subkeys, _values, modified = winreg.QueryInfoKey(key)
            digest.update(("%s %d %d\n" % (path, subkeys, modified)).encode("utf-8"))
            newest = max(newest, modified / 1e7 - 11644473600.0)
            for index in range(subkeys):
                try:
                    name = winreg.EnumKey(key, index)
                    child = winreg.OpenKey(key, name, 0, winreg.KEY_READ)
                    try:
                        _sub, _values, child_modified = winreg.QueryInfoKey(child)
                    finally:
                        child.Close()
                except OSError:
                    continue
                digest.update(("%s\\%s %d\n" % (path, name, child_modified)).encode("utf-8", "replace"))
                newest = max(newest, child_modified / 1e7 - 11644473600.0)
        except OSError:
            pass
        finally:
            key.Close()
    return digest.hexdigest(), newest


def _stamp():
    """(a digest of the places where macOS keeps its voices, the time the newest of them changed): a voice added or
    removed changes the digest. Looking takes a few milliseconds; asking takes most of a second."""
    if sys.platform == "win32":
        return _windows_stamp()
    try:
        seed = os.uname().version
    except AttributeError:
        import platform
        seed = platform.platform()
    digest = hashlib.sha1(seed.encode("utf-8"))
    newest = 0.0

    def look(path, depth):
        nonlocal newest
        try:
            found = os.stat(path, follow_symlinks=False)
        except OSError:
            digest.update(b"-" + path.encode("utf-8", "replace"))
            return
        digest.update(b"%s %d\n" % (path.encode("utf-8", "replace"), found.st_mtime_ns))
        newest = max(newest, found.st_mtime)
        if depth <= 0:
            return
        try:
            with os.scandir(path) as entries:
                folders = sorted(entry.path for entry in entries if entry.is_dir(follow_symlinks=False))
        except OSError:
            return
        for folder in folders:
            look(folder, depth - 1)

    for place, depth in _VOICE_PLACES:
        look(os.path.expanduser(place), depth)
    return digest.hexdigest(), newest


def _has_avfoundation():
    """True when this Python could load AVFoundation (PyObjC), without loading it: the Siri voices need it."""
    import importlib.util
    try:
        return importlib.util.find_spec("AVFoundation") is not None
    except (ImportError, ValueError):
        return False


def _ask_installed():
    """Voices AVFoundation can speak, asked now, or an empty tuple without PyObjC; on Windows, the OneCore voices."""
    if sys.platform == "win32":
        rows, _default = _windows_voices()
        found, seen = [], set()
        for row in rows:
            name = str(row.get("name") or "")
            language = str(row.get("language") or "")
            if not name or not language or name in seen:
                continue
            seen.add(name)
            found.append(Voice(name, name, language, 1, False))
        return tuple(found)
    try:
        import AVFoundation
        voices = AVFoundation.AVSpeechSynthesisVoice.speechVoices()
    except Exception:
        return ()
    found = []
    for voice in voices:
        identifier = str(voice.identifier() or "")
        name = str(voice.name() or "")
        if not identifier or _is_novelty(identifier, name):
            continue
        found.append(
            Voice(identifier, name, str(voice.language() or ""), int(voice.quality()),
                  _is_siri(identifier, name))
        )
    return tuple(found)


def _ask_default(language):
    """The identifier macOS itself would pick for a language, or the name of Windows's default for it, if any."""
    if sys.platform == "win32":
        rows, default = _windows_voices()
        if not default:
            return None
        match = next((row for row in rows if row.get("name") == default), None)
        if match is None:
            return None
        spoken = str(match.get("language") or "").lower()
        wanted = (language or "").lower()
        return default if wanted == spoken or wanted == _base(spoken) else None
    try:
        import AVFoundation
        voice = AVFoundation.AVSpeechSynthesisVoice.voiceWithLanguage_(language)
    except Exception:
        return None
    return str(voice.identifier()) if voice is not None else None


def _ask_say():
    """Voices the system lists, asked now: `say -v ?` on macOS, the OneCore voices' names on Windows."""
    if sys.platform == "win32":
        rows, _default = _windows_voices()
        return {str(row["name"]).lower(): (str(row["name"]), str(row["language"]))
                for row in rows if row.get("name") and row.get("language")}
    try:
        out = subprocess.run(
            ["/usr/bin/say", "-v", "?"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    found = {}
    for line in out.splitlines():
        match = _SAY_LINE.match(line)
        if match:
            name = match.group(1).strip()
            found[name.lower()] = (name, "%s-%s" % (match.group(2), match.group(3)))
    return found


def _ask_defaults():
    """The identifier macOS would pick for each language ladder() asks about: a language without its region, or
    Chinese by region. Asked now; empty without AVFoundation voices."""
    voices = installed()
    if not voices:
        return {}
    languages = set(_DEFAULT_LANGUAGES)
    languages.update(_base(voice.language) for voice in voices)
    return {language: _ask_default(language) for language in sorted(languages)}


# Each list: the function that asks for it, how it is written to the file and read from it, and whether it needs
# AVFoundation.
_PARTS = {
    "installed": ("_ask_installed", lambda found: [list(voice) for voice in found],
                  lambda rows: tuple(Voice(*row) for row in rows), True),
    "say": ("_ask_say", lambda table: {key: list(row) for key, row in table.items()},
            lambda table: {key: tuple(row) for key, row in table.items()}, False),
    "defaults": ("_ask_defaults", dict, dict, True),
}


def _kept(name, stamp, avfoundation, now=None):
    """The list `name` kept in kept_path() when it is still good, else None.

    Good means: asked under the same stamp, by a Python that could load AVFoundation as this one can when the list
    needs it, less than KEPT_SECONDS ago, and less than VOICE_LIST_SECONDS ago when the places had changed less than
    SETTLE_SECONDS before it was asked (a voice that was being downloaded then may not have been listed)."""
    from voice_companion import state
    part = state.read_json(kept_path()).get(name)
    now = time.time() if now is None else now
    try:
        asked = float(part["asked"])
        if (part.get("format") != KEPT_FORMAT or part.get("stamp") != stamp[0]
                or (_PARTS[name][3] and part.get("avfoundation") != avfoundation)
                or not 0 <= now - asked < KEPT_SECONDS):
            return None
        if asked - float(part["changed"]) < SETTLE_SECONDS and now - asked >= VOICE_LIST_SECONDS:
            return None
        return _PARTS[name][2](part["value"])
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def _keep(name, value, stamp, avfoundation):
    """Add the list `name` to kept_path(), in a folder that is there already: keeping a list never makes the home."""
    from voice_companion import state
    path = kept_path()
    if not os.path.isdir(os.path.dirname(path) or "."):
        return
    kept = state.read_json(path)
    kept[name] = {"format": KEPT_FORMAT, "asked": time.time(), "stamp": stamp[0], "changed": stamp[1],
                  "avfoundation": avfoundation, "value": _PARTS[name][1](value)}
    try:
        state.write_json(path, kept)
    except OSError:
        pass  # asked again next time, as before there was a file


@_fresh_for(1.0)
def _looked():
    """(the stamp, whether AVFoundation can be loaded): looked at once for the lists a process asks for together."""
    return _stamp(), _has_avfoundation()


@_fresh_for(VOICE_LIST_SECONDS)
def _listed(name):
    """One of the system's lists, "installed", "say" or "defaults": as kept when it is still good, else asked now
    and kept. On Linux it is asked, which takes no time there (no `say`, no AVFoundation), and nothing is kept;
    Windows keeps its OneCore lists like macOS."""
    ask = globals()[_PARTS[name][0]]
    if sys.platform not in ("darwin", "win32"):
        return ask()
    stamp, avfoundation = _looked()
    found = _kept(name, stamp, avfoundation)
    if found is None:
        found = ask()
        if found or sys.platform != "win32":
            # Windows always has a voice: an empty list there is PowerShell that could not answer this time
            # (slow at the first start after a login, say), asked again next time rather than kept.
            _keep(name, found, stamp, avfoundation)
    return found


def installed():
    """Voices the system can speak: AVFoundation's on macOS (empty without PyObjC), Windows's OneCore voices on
    Windows."""
    return _listed("installed")


def _system_default(language):
    """The identifier macOS itself would pick for a language, if any. One that was not kept is asked now."""
    defaults = _listed("defaults")
    if language in defaults:
        return defaults[language]
    return _ask_default(language) if installed() else None  # no AVFoundation voice: no default either


def say_voices():
    """Voices `say` lists: {lower-cased name: (name, language tag)}."""
    return _listed("say")


def _forget():
    """Forget what this process holds in memory: the next call looks at the kept lists, or asks."""
    _listed.cache_clear()
    _looked.cache_clear()
    _windows_voices.cache_clear()


for _listing in (installed, _system_default, say_voices):
    _listing.cache_clear = _forget


def say_voice_names():
    """Voice names as `say -v ?` lists them, lower-cased."""
    return frozenset(say_voices())


def _say_name(voice):
    """The name `say` knows an installed voice by, or None."""
    suffix = {3: " (Premium)", 2: " (Enhanced)"}.get(voice.quality, "")
    wanted = (voice.name.split(" (")[0] + suffix).lower()
    table = say_voices()
    if wanted in table:
        return table[wanted][0]
    for lowered, (name, tag) in table.items():
        if lowered.startswith(wanted + " (") and _base(tag) == _base(voice.language):
            return name
    return None


# --- the ladder ------------------------------------------------------------------

def ladder(language):
    """Installed voices for a language, best first."""
    base = _base(language)
    regions = _REGIONS.get((language or "").lower(), ())
    pool = [voice for voice in installed() if _base(voice.language) == base]
    if regions and any(voice.language in regions for voice in pool):
        pool = [voice for voice in pool if voice.language in regions]
    default = _system_default(regions[0] if regions else base)

    def rank(voice):
        favourite = EARS_CHOICE.get(base)
        return (
            0 if favourite == (voice.name, voice.quality) else 1,
            0 if voice.siri else 1,
            0 if voice.siri and voice.name == PREFERRED_SIRI_NAME else 1,
            -voice.quality,
            0 if voice.identifier == default else 1,
            voice.language,
            voice.identifier,
        )

    return sorted(pool, key=rank)


def _target(voice):
    """What the speech command needs for a voice: a `say` name or an identifier."""
    if voice.siri:
        return voice.identifier
    return _say_name(voice) or voice.identifier


def _basic_say_voice(language):
    """A voice `say` has for a language, for a Mac where AVFoundation is not usable."""
    base = _base(language)
    rows = [(name, tag) for name, tag in say_voices().values()
            if _base(tag) == base and name.split(" (")[0].strip().lower() not in _NOVELTY]
    if not rows:
        return None
    regions = _REGIONS.get((language or "").lower(), ())
    if regions and any(tag in regions for _name, tag in rows):
        rows = [row for row in rows if row[1] in regions]

    def rank(row):
        name = row[0]
        return (
            0 if "(Premium)" in name else 1 if "(Enhanced)" in name else 2,
            0 if name.split(" (")[0] == _BASIC.get(base) else 1,
            name,
        )

    return sorted(rows, key=rank)[0][0]


def _engine_default(language):
    """The voice of the first installed engine that has one the user has for a language (engines.auto_voice), or None."""
    from voice_companion import engines
    for name in engines.AUTO_ENGINES:
        if engines.installed(name):
            chosen = engines.auto_voice(name, language)
            if chosen:
                return chosen
    return None


def _engine_fallback(language):
    """The voice named when no engine is installed.

    It is the plainest engine's voice for the language, so that the failure a
    front-end reports says which engine to install, instead of a missing `say`.
    """
    from voice_companion import engines
    return engines.default_voice("espeak", language) or "espeak:en-us"


def fallback_voice(language="en"):
    """The plainest voice that can read a language; used when a better one fails."""
    if sys.platform == "win32" and not STUBBED:
        for voice in ladder(language):
            if not voice.siri:
                return _target(voice)
        return _engine_default(language) or _engine_fallback(language)
    if sys.platform != "darwin" and not STUBBED:
        return _engine_default(language) or _engine_fallback(language)
    if _base(language) == "en":
        return FALLBACK_VOICE
    favourite = EARS_CHOICE.get(_base(language))
    for voice in ladder(language):
        # Not the voice that failed: a fallback is a different voice.
        if not voice.siri and (voice.name, voice.quality) != favourite:
            return _target(voice)
    return _basic_say_voice(language) or FALLBACK_VOICE


def _say_entry(value, base=None):
    """What `say` lists for a name the user wrote: (name, language), or None.

    `say` takes "Kyoko" for "Kyoko (Japanese (Japan))", and so do we. A name
    that exists for several languages is taken for `base` when given.
    """
    table = say_voices()
    wanted = value.strip().lower()
    entry = table.get(wanted)
    if entry:
        return entry
    short = [row for key, row in sorted(table.items()) if key.split(" (")[0].strip() == wanted]
    if not short and sys.platform == "win32" and wanted:
        # "David" for "Microsoft David", as `say` voice names leave their language in brackets.
        short = [row for key, row in sorted(table.items()) if key.endswith(" " + wanted)]
    if base:
        for row in short:
            if _base(row[1]) == base:
                return row
    return short[0] if short else None


def speaks(tag, language):
    """True when a voice whose language tag is `tag` reads `language`.

    "en" is any English voice, "en-GB" a British one only, and "zh-Hant" one of
    the regions that write Traditional Chinese (see _REGIONS).
    """
    tag, language = ((value or "").replace("_", "-").lower() for value in (tag, language))
    if not tag or not language:
        return False
    if language in _REGIONS and "-" in language:
        return tag == language or tag in (region.lower() for region in _REGIONS[language])
    return tag == language if "-" in language else _base(tag) == language


def language_of(voice, base=None):
    """The language tag of a voice the user named, or None when unknown."""
    value = (voice or "").strip()
    if not value or value == AUTO:
        return None
    engines = _engines(value)
    if engines:
        return engines.language_of(value)
    if value.startswith("com.apple."):
        for known in installed():
            if known.identifier == value:
                return known.language
        return None
    entry = _say_entry(value, base)
    return entry[1] if entry else None


def reading_language(config, language):
    """The language of the voice that reads a text, which is not always its own.

    With detection on, each text is read by a voice of its own language. With it
    off the configured voice reads every text, so that voice's language decides
    which voice gets the reading. An automatic, unknown or missing voice counts as
    English, the voice the English path gets.
    """
    if config.get("languages", True):
        return language
    spoken = language_of(config.get("voice"))
    return _base(spoken) if spoken else "en"


def reading_rate(config, language):
    """The speed a reading is said at: its language's own normal speed, or `rate`, times the multiple `speed`.

    `vc config rate.es 140` gives Spanish readings 140 words a minute while every
    other language keeps the setting; a language without one gets `rate`. Both are
    normal speeds: `vc speed 1.5x` and `vc faster` apply to either (see state.speech_rate). A
    reading a front end gives a speed of its own keeps it (see Controller.enqueue).
    """
    from voice_companion import state
    speeds = config.get("rates") or {}
    base = _base(language or "en")
    return state.speech_rate(config, speeds.get(base) or speeds.get(language or "") or config.get("rate"))


def _usable(voice):
    """False for an engine voice whose engine is gone; such a setting is skipped."""
    engines = _engines(voice)
    return engines.usable(voice) if engines else True


def _could_list(value):
    """True when a voice of this kind would have been found if it existed."""
    if STUBBED:
        return False
    if value.startswith("com.apple."):
        return bool(installed())
    return bool(say_voices())


def _named(value, base):
    """The voice to use for a name the user gave, or None when it cannot be used.

    A voice cannot read a language it was not made for: an English voice
    stays silent on Japanese. And `say` does not fail on a name it does not
    know; it quietly reads with the system voice. So a name is used only when
    it is known and of the right language. Where the voices cannot be listed
    at all, the name is trusted and a failure falls back to a plain voice.
    """
    if not value or value == AUTO or not _usable(value):
        return None
    spoken = language_of(value, base)
    if spoken is None:
        return None if _could_list(value) else value
    if _base(spoken) != base:
        return None
    if _engines(value) or value.startswith("com.apple."):
        return value
    entry = _say_entry(value, base)
    return entry[0] if entry else value  # the name in full, as `say` lists it


def resolve_voice(voice, language="en", overrides=None):
    """The voice to use for one reading: a `say` name or an AVFoundation identifier."""
    base = _base(language)
    if overrides:
        chosen = _named((overrides.get(language) or overrides.get(base) or "").strip(), base)
        if chosen:
            return chosen
    # A voice the user chose is used for its own language. It cannot read
    # the others, so those still get the ladder.
    chosen = _named((voice or "").strip(), base)
    if chosen:
        return chosen
    engine_ear = ENGINE_EAR.get(base)
    if engine_ear:
        try:
            from voice_companion import engines
            if engines.usable(engine_ear[1]):      # installed AND able to speak that language
                return engine_ear[1]
        except Exception:
            pass                                   # an engine that cannot be asked is no choice
    best = ladder(language)
    if best:
        return _target(best[0])
    if sys.platform != "darwin" and not STUBBED:
        # No `say` and no system voices: an engine voice reads every text.
        return _engine_default(language) or _engine_fallback(language)
    return _basic_say_voice(language) or FALLBACK_VOICE


_TAG_IN = re.compile(r"(?<![A-Za-z])([a-z]{2,3})[-_]([A-Z]{2}|Hant|Hans)(?![A-Za-z])")


def language_key(voice):
    """The key of a per-language setting (`voices`, `others_voices`) that a voice belongs under: its language without
    the region, "en" for an en-GB voice, and "zh-Hant" for one of Traditional Chinese (zh-TW, zh-HK), as the voice
    menus name the languages. Where the voice cannot be asked, its identifier says it ("com.apple.voice.compact.es-ES.
    Monica", "piper:en_GB-alba-medium"). None when its language is not known."""
    value = (voice or "").strip()
    tag = language_of(value)
    if not tag:
        found = _TAG_IN.search(value)
        tag = "%s-%s" % found.groups() if found else None
    if not tag:
        return None
    tag = tag.replace("_", "-")
    if speaks(tag, "zh-Hant") and _base(tag) == "zh" and tag.lower() != "zh-cn":
        return "zh-Hant"
    return _base(tag)


def others_entry(others, language):
    """The voice set for the other sessions' lines of a language (the setting `others_voices`, language -> voice): the
    entry of `language` ("es-MX", "zh-Hant") or of its language without the region; None where none is set."""
    if not isinstance(others, dict):
        return None
    language = language or "en"
    return others.get(language) or others.get(_base(language))


def for_others(overrides, others, language="en"):
    """The voices of one language for a line of another session: `overrides`, with the other sessions' voice for
    `language`.

    `others` is the other sessions' voice per language (the setting `others_voices`, language -> voice), or one voice
    alone. The voice set for a line's language reads it, whatever voice that language has otherwise, so the user
    hears that the line comes from elsewhere. Any voice will do: one `say` speaks, a Siri voice, or an engine's. A
    language with no entry, or whose voice is automatic, unknown, of an engine that is gone or of another language,
    keeps the voices it had: the main session's voice for that language. `language` is that of the voice that reads
    the line.
    """
    language = language or "en"
    if isinstance(others, dict):
        others = others_entry(others, language)
    chosen = _named((others or "").strip(), _base(language))
    if not chosen:
        return overrides
    found = dict(overrides or {})
    found[language] = chosen
    return found


def siri_available(language="en"):
    return any(voice.siri for voice in ladder(language))


def _windows_hint(language):
    """What would make a language's Windows voice sound better. The voices Settings adds are of the same kind,
    and Narrator's natural voices are not offered to programs; for English, Piper, until it is installed."""
    if _base(language) != "en":
        return ""
    try:
        from voice_companion import engines
        if engines.installed("piper"):
            return ""
    except Exception:
        return ""
    return "a Piper voice would sound better: vc setup piper"


def describe(language):
    """One line about the voice a language gets: (label, hint)."""
    if sys.platform not in ("darwin", "win32") and not STUBBED:
        chosen = _engine_default(language)
        if chosen:
            from voice_companion import engines
            return engines.label(chosen), ""
        return None, "no speech engine installed (vc setup piper, kokoro or espeak)"
    best = ladder(language)
    if not best:
        name = _basic_say_voice(language)
        if name:
            return name, "install PyObjC to use Siri voices" if sys.platform == "darwin" else ""
        if sys.platform == "win32" and not STUBBED:
            chosen = _engine_default(language)
            if chosen:
                from voice_companion import engines
                return engines.label(chosen), ""
            return None, "no Windows voice for this language (Settings, Time & Language, Speech)"
        return None, "no voice installed for this language"
    voice = best[0]
    if voice.siri:
        return "Siri %s (%s)" % (voice.name, voice.language), ""
    word = QUALITY_WORDS.get(voice.quality, "basic")
    label = "%s (%s, %s)" % (voice.name, word, voice.language)
    chosen = EARS_CHOICE.get(_base(language)) == (voice.name, voice.quality)
    if voice.quality >= 3 or chosen:
        hint = ""
    elif sys.platform == "win32":
        hint = _windows_hint(language)
    else:
        hint = "a Siri or Premium voice for this language would sound better"
    return label, hint


def label(voice, language="en"):
    value = (voice or "").strip()
    if not value or value == AUTO:
        described, _hint = describe(language)
        if not described and sys.platform != "darwin" and not STUBBED:
            return f"{AUTO} ({_engine_fallback(language)})"
        return f"{AUTO} ({described or FALLBACK_VOICE})"
    engines = _engines(value)
    if engines:
        return engines.label(value)
    for known in installed():
        if known.identifier == value:
            return ("Siri %s" % known.name) if known.siri else known.name
    return value


# --- speaking --------------------------------------------------------------------

def speech_command(voice, rate, language="en", overrides=None, volume=None):
    """The command that speaks whatever text arrives on its standard input.

    Text never goes on the command line: `say` would parse a leading dash as
    an option, and arguments are visible in the process list.

    `volume`, from 0 to 1, lowers the voice below its usual level, as a cue is
    said. An AVFoundation voice and an engine voice can do it; `say` cannot,
    and an embedded volume command is not an option: the renderer never lets
    one through, so nothing here adds one. A cue on `say` is only faster.
    """
    voice = resolve_voice(voice, language, overrides)
    engines = _engines(voice)
    if engines:
        return engines.command(voice, rate, language, volume)
    if voice.startswith("com.apple.") and not STUBBED:
        command = [sys.executable, SPEAK_HELPER, "--voice", voice, "--rate", str(rate)]
        if volume is not None:
            command += ["--volume", "%.2f" % volume]
        return command
    if STUBBED and SAY.lower().endswith(".py"):
        return [sys.executable, SAY, "-v", voice, "-r", str(rate)]  # a stand-in written in Python (Windows)
    if sys.platform == "win32" and not STUBBED:
        # Windows's own voices: a helper that synthesises through WinRT (PowerShell) and plays the WAV.
        from voice_companion import windows_voices
        command = [sys.executable, os.path.abspath(windows_voices.__file__), "--voice", voice, "--rate", str(rate)]
        if volume is not None:
            command += ["--volume", "%.2f" % volume]
        return command
    return [SAY, "-v", voice, "-r", str(rate)]


def takes_lookahead(command):
    """True for a speech command that can prepare the next sentence meanwhile."""
    if len(command) < 2 or not command[1].endswith(os.path.join("engines", "client.py")):
        return False
    from voice_companion import engines
    return engines.is_command(command)


def check_voice(voice, language=None):
    """Return (ok, message) for a voice the user wants to set.

    `say` does not fail on an unknown name; it quietly uses the system voice.
    So a name is checked against the lists instead. With `language`, the
    voice is also checked to be one that can read that language.
    """
    value = (voice or "").strip()
    if not value or value == AUTO:
        return True, ""
    ok, problem = _check_exists(value)
    if ok and language:
        spoken = language_of(value, _base(language))
        if spoken and _base(spoken) != _base(language):
            return False, "%s reads %s, not %s; it would stay silent." % (label(value), spoken, language)
    return ok, problem


def _check_exists(value):
    if _ENGINE_ID.match(value) and not value.startswith("com.apple."):
        from voice_companion import engines
        if engines.split(value)[0]:
            return engines.check(value)
    if value.startswith("com.apple."):
        try:
            import AVFoundation
        except Exception:
            return False, "Identifier voices such as Siri voices need PyObjC, which is not installed."
        if AVFoundation.AVSpeechSynthesisVoice.voiceWithIdentifier_(value) is None:
            return False, f"No installed voice has the identifier {value}."
        return True, ""
    if sys.platform not in ("darwin", "win32"):
        # There is no `say` whose list a name could be checked against: the
        # voices here are engine voices, written `<engine>:<voice>`.
        return False, ("No installed voice is named %s. On this machine voices are engine voices, "
                       "such as piper:en_GB-alba-medium or espeak:en-us." % value)
    names = say_voice_names()
    if not names:
        return True, ""  # cannot list voices here; do not block the setting
    if _say_entry(value):
        return True, ""
    import difflib
    # Compare with the short names too: "Samantah" is close to "Samantha",
    # not to "Samantha (English (US))".
    known = {name: name for name in names}
    known.update({name.split(" (")[0].strip(): name for name in sorted(names, reverse=True)})
    if sys.platform == "win32":
        known.update({name.split(" ", 1)[1]: name for name in sorted(names, reverse=True) if " " in name})
    close = difflib.get_close_matches(value.lower(), sorted(known), n=3, cutoff=0.6)
    found = []
    for name in close:
        if known[name] not in found:
            found.append(known[name])
    hint = " Did you mean: %s?" % ", ".join(say_voices()[name][0] for name in found) if found else ""
    return False, f"No installed voice is named {value}.{hint}"
