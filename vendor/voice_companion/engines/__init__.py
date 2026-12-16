#!/usr/bin/env python3
"""Speech engines beside the voices macOS provides.

The voices that come with macOS need nothing installed, so they stay the
default. An engine is optional. It brings its own Python, packages and model,
lives entirely in VC_HOME/engines/<name>, and is used only when a voice of the
form `<engine>:<voice>` is chosen, for example `kokoro:bf_emma`.

An engine has two halves. A server holds the model in memory and plays what it
is asked to say; loading a model for every sentence would take seconds. A
small client per sentence asks the server and waits. Ending the client stops
the sound at once, which is how pause and interrupt already work.

This module is the part every other module may import: names, paths and the
voice table. It needs nothing but the standard library.
"""
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time

from voice_companion import protocol
from voice_companion import state

ENGINES_DIR = os.path.join(state.VC_HOME, "engines")
PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(PACKAGE_DIR, "server.py")
CLIENT = os.path.join(PACKAGE_DIR, "client.py")
START_TIMEOUT = 25.0
# A server of another version reads out what it has before it leaves.
HANDOVER_TIMEOUT = 30.0
# How long a server asked to shut down, for its engine to be removed, is given to leave (see stop).
STOP_PATIENCE = 5.0
_ID = re.compile(r"^([a-z][a-z0-9]*):([A-Za-z0-9_.-]+)$")

# --- Kokoro ------------------------------------------------------------------
# A voice id starts with its language and whether the voice is female or male.
KOKORO_LANGUAGES = {
    "a": "en-US", "b": "en-GB", "e": "es-ES", "f": "fr-FR", "h": "hi-IN",
    "i": "it-IT", "p": "pt-BR", "j": "ja-JP", "z": "zh-CN",
}
# Languages whose pronunciation data the installer brings. Japanese and
# Chinese need large extra dictionaries and are not offered yet.
KOKORO_SPOKEN = ("a", "b", "e", "f", "h", "i", "p")
KOKORO_VOICES = (
    "af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica", "af_kore", "af_nicole",
    "af_nova", "af_river", "af_sarah", "af_sky", "am_adam", "am_echo", "am_eric", "am_fenrir",
    "am_liam", "am_michael", "am_onyx", "am_puck", "am_santa", "bf_alice", "bf_emma",
    "bf_isabella", "bf_lily", "bm_daniel", "bm_fable", "bm_george", "bm_lewis", "ef_dora",
    "em_alex", "em_santa", "ff_siwis", "hf_alpha", "hf_beta", "hm_omega", "hm_psi", "if_sara",
    "im_nicola", "jf_alpha", "jf_gongitsune", "jf_nezumi", "jf_tebukuro", "jm_kumo", "pf_dora",
    "pm_alex", "pm_santa", "zf_xiaobei", "zf_xiaoni", "zf_xiaoxiao", "zf_xiaoyi", "zm_yunjian",
    "zm_yunxi", "zm_yunxia", "zm_yunyang",
)
# The voice a language gets when the engine is chosen without naming one.
KOKORO_DEFAULTS = {
    "en": "bf_emma", "es": "ef_dora", "fr": "ff_siwis", "hi": "hf_alpha",
    "it": "if_sara", "pt": "pf_dora",
}
# Words per minute at speed 1.0, measured; the `rate` setting is in words per minute.
KOKORO_WPM = 175.0

# --- Piper -------------------------------------------------------------------
# Every voice of Piper's catalogue can be added (engines/catalogue.py reads it). These three are pinned
# besides, with the SHA-256 of their files at one revision of the voice repository (piper-files.json):
# Alba is a Scottish speaker, Cori an English one (Cori Samuel, a LibriVox reader): two British voices
# that differ a little, for the voice of all and the voice of other sessions. Alba is the voice a setup
# of Piper downloads when none is picked, and reads an English text by default. Davefx (es-ES, CC0), a
# man's voice, reads a Spanish text where the user has added it.
PIPER_LANGUAGES = {
    "en_GB-alba-medium": "en-GB",
    "en_GB-cori-medium": "en-GB",
    "es_ES-davefx-medium": "es-ES",
}
PIPER_NAMES = {"en_GB-alba-medium": "Alba", "en_GB-cori-medium": "Cori", "es_ES-davefx-medium": "Davefx"}
PIPER_VOICES = ("en_GB-alba-medium", "en_GB-cori-medium", "es_ES-davefx-medium")
PIPER_DEFAULTS = {"en": "en_GB-alba-medium", "es": "es_ES-davefx-medium"}
PIPER_MALE = ("es_ES-davefx-medium",)  # the others are women's voices
# A Piper voice comes in up to four qualities; a line names the quality unless it is medium, the usual one.
PIPER_QUALITIES = {"x_low": "Extra Low", "low": "Low", "medium": "Medium", "high": "High"}
# Words per minute at length_scale 1.0; the `rate` setting is in words per minute.
PIPER_WPM = 200.0

# --- eSpeak NG ---------------------------------------------------------------
# The voice id is the language code eSpeak itself uses. eSpeak reads every
# language badly compared with a neural voice, but it needs no download, so it
# is the voice that is always there.
ESPEAK_VOICES = {
    "en-us": ("en-US", "English (US)"),
    "en-gb": ("en-GB", "English (UK)"),
    "es": ("es-ES", "Spanish"),
    "fr": ("fr-FR", "French"),
    "it": ("it-IT", "Italian"),
    "pt-br": ("pt-BR", "Portuguese (Brazil)"),
    "hi": ("hi-IN", "Hindi"),
    "ja": ("ja-JP", "Japanese"),
}
ESPEAK_DEFAULTS = {
    "en": "en-us", "es": "es", "fr": "fr", "it": "it", "pt": "pt-br", "hi": "hi", "ja": "ja",
}

# `samples` is the engine's page where its voices can be heard before one is downloaded.
ENGINES = {
    "kokoro": {
        "title": "Kokoro",
        "about": "an open neural voice that runs on this machine",
        "samples": "https://huggingface.co/spaces/hexgrad/Kokoro-TTS",
    },
    "piper": {
        "title": "Piper",
        "about": "an open neural voice that runs on this machine",
        "samples": "https://rhasspy.github.io/piper-samples/",
    },
    "espeak": {
        "title": "eSpeak NG",
        "about": "a small robotic voice that needs no model",
    },
}
# The engines `auto` tries on a system without `say`, best first: one that keeps
# up with the reading, then the best-sounding, then one that needs no download.
AUTO_ENGINES = ("piper", "kokoro", "espeak")
if os.environ.get("VC_FAKE_ENGINE"):
    # A stand-in for tests: it "speaks" silence and needs nothing installed.
    ENGINES["fake"] = {"title": "Fake", "about": "a silent engine for tests"}


# --- what a setup downloads, from where, under which licence --------------------
# Voice Companion ships no engine and no voice: `vc setup NAME` downloads an engine
# with one voice, `vc voice add ID` one voice more, at the user's request, and the
# user uses them under their own licences. Each part is (what, where it comes
# from, its licence, its page), read at the sources: the model cards on Hugging
# Face, the packages' metadata on PyPI, the projects on GitHub. A licence that the
# source does not state is None, and the line sends the reader to its page
# instead. docs/engines.md lists them all (LICENSES_URL).
LICENSES_URL = ("https://github.com/BeardBourne/voice-companion-engine/blob/main/docs/engines.md"
                "#licenses-of-what-is-installed")
_PYTHON_RUNTIME = ("A Python runtime (python-build-standalone)", "GitHub", None,
                   "https://github.com/astral-sh/python-build-standalone")
_PACKAGES = ("The other packages these need", "PyPI", None, "https://pypi.org")
ENGINE_TERMS = {
    "kokoro": (
        ("The Kokoro-82M model and its voices", "Hugging Face", "Apache-2.0",
         "https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX"),
        ("misaki, which turns words into sounds", "PyPI", "Apache-2.0", "https://pypi.org/project/misaki/"),
        ("phonemizer-fork, for the words misaki does not know", "PyPI", "GPL-3.0-or-later",
         "https://pypi.org/project/phonemizer-fork/"),
        ("espeakng-loader, which brings eSpeak NG", "PyPI", None, "https://pypi.org/project/espeakng-loader/"),
        ("ONNX Runtime, spaCy and its English data, and sounddevice", "PyPI and GitHub", "MIT", None),
        ("NumPy", "PyPI", "BSD-3-Clause, with parts under other open licences", "https://pypi.org/project/numpy/"),
        _PACKAGES,
        _PYTHON_RUNTIME,
    ),
    "piper": (
        ("Piper, the program piper-tts, with eSpeak NG inside", "PyPI", "GPL-3.0-or-later",
         "https://pypi.org/project/piper-tts/"),
        ("ONNX Runtime and sounddevice", "PyPI", "MIT", None),
        ("NumPy", "PyPI", "BSD-3-Clause, with parts under other open licences", "https://pypi.org/project/numpy/"),
        _PACKAGES,
        _PYTHON_RUNTIME,
    ),
}
# Each Piper voice has terms of its own, in the MODEL_CARD beside its files in the voice repository: its page
# (voice_page). The ones read at the source, as (the words a line says them in, their kind): "open", a licence
# under which anyone may use the voice; "restricted", one that limits who may use it; "unknown", terms that
# could not be traced. Lessac's recordings, the Blizzard 2013 corpus, are licensed for research only, and so is
# every quality made from them. Claude's model card names no dataset and no speaker. Every other voice's line
# is UNKNOWN_TERMS, with its page, and its terms count as unknown. A voice whose terms are not open is
# downloaded only after the user said yes to them, once (`vc voice add`, and the app's dialog).
PIPER_REPOSITORY = "https://huggingface.co/rhasspy/piper-voices/"
_LESSAC = ("for research use only (Blizzard 2013 licence)", "restricted")
PIPER_VOICE_TERMS = {
    "en_GB-alba-medium": ("CC BY 4.0", "open"),
    "en_GB-cori-medium": ("CC BY 4.0", "open"),
    "es_ES-davefx-medium": ("CC0", "open"),
    "en_US-lessac-low": _LESSAC,
    "en_US-lessac-medium": _LESSAC,
    "en_US-lessac-high": _LESSAC,
    "es_MX-claude-high": ("its origin and terms are unclear: read its page", "unknown"),
}
UNKNOWN_TERMS = "see its page"


def terms(name, voice=None):
    """What setting up an engine downloads, from where and under which licence, as parts:
    {"what", "from", "license" (None: see the page), "page", "line"}; `line` is the sentence that says it.
    `voice` is the one voice the setup brings (an id, with or without the engine's name); None is the voice a
    setup brings when none is picked (first_voice). Kokoro's first part names the model and its voices."""
    found = engine_parts(name)
    if name == "piper":
        found[1:1] = [voice_part(voice if voice and ":" in voice else "piper:" + (voice or PIPER_DEFAULTS["en"]))]
    return found


def engine_parts(name):
    """The parts of an engine's setup that are not a voice, as terms() gives them."""
    found = []
    for what, source, license, page in ENGINE_TERMS.get(name, ()):
        line = "%s, from %s: %s." % (what, source, license or "see " + page)
        found.append({"what": what, "from": source, "license": license, "page": page, "line": line})
    return found


def voice_part(voice):
    """The part of a download that is one engine voice, as terms() gives each part, with `terms`, the kind of its
    terms. The line names the voice, says where it comes from and its licence; where the licence is not open, it
    gives the page too: "The voice Lessac, from Hugging Face: for research use only (Blizzard 2013 licence), <page>."."""
    license, page = voice_terms(voice)
    kind = terms_kind(voice)
    what = "The voice " + display_name(described(voice))
    words = license if kind == "open" else "%s, %s" % (license, page)
    return {"what": what, "from": "Hugging Face", "license": license, "page": page, "terms": kind,
            "line": "%s, from Hugging Face: %s." % (what, words)}


def voice_terms(voice):
    """(licence, page) of an engine voice: the words that say what it is used under, and its page, where its terms are
    (for Piper, its MODEL_CARD); (None, None) for any other voice. A voice whose terms were not read at the source has
    UNKNOWN_TERMS ("see its page")."""
    name, voice_id = split(voice)
    if name == "kokoro":
        return ENGINE_TERMS["kokoro"][0][2], ENGINE_TERMS["kokoro"][0][3]
    if name == "piper":
        return PIPER_VOICE_TERMS.get(voice_id, (UNKNOWN_TERMS,))[0], voice_page(voice)
    return None, None


def terms_kind(voice):
    """"open", "restricted" or "unknown": whether anyone may use an engine voice under its terms (PIPER_VOICE_TERMS).
    Kokoro's voices are open (Apache-2.0, as its model card says). Any other voice is "unknown"."""
    name, voice_id = split(voice)
    if name == "kokoro":
        return "open"
    if name == "piper":
        return PIPER_VOICE_TERMS.get(voice_id, (None, "unknown"))[1]
    return "unknown"


def piper_folder(voice_id):
    """The folder of a Piper voice in the voice repository, as its catalogue lays them out: "en/en_GB/alba/medium"
    for en_GB-alba-medium (language family, language, speaker, quality)."""
    language, _dash, rest = voice_id.partition("-")
    speaker, _dash, quality = rest.rpartition("-")
    return "/".join((language.split("_")[0], language, speaker, quality))


def voice_page(voice):
    """The page of an engine voice, where its terms are: for Piper the voice's MODEL_CARD in the voice repository,
    in the folder of its files as the catalogue lists them (piper_folder where the catalogue is not at hand); for
    Kokoro the model's card. None for any other voice."""
    name, voice_id = split(voice)
    if name == "kokoro":
        return ENGINE_TERMS["kokoro"][0][3]
    if name != "piper":
        return None
    from voice_companion.engines import catalogue
    folder = catalogue.piper_folder_of(voice_id) or piper_folder(voice_id)
    return PIPER_REPOSITORY + "blob/main/" + folder + "/MODEL_CARD"


def display_name(row):
    """A voice's name as a line says it: "Alba", and for a Piper voice of another quality than medium the quality
    too, "Cori, High", so that two qualities of one speaker are told apart."""
    quality = row.get("quality")
    if quality and quality != "medium":
        return "%s, %s" % (row["name"], PIPER_QUALITIES.get(quality, quality))
    return row["name"]


def first_voice(name):
    """The voice a setup of the engine downloads when none is picked: the default for English (Piper Alba,
    Kokoro Emma). None for an engine that has no download."""
    chosen = {"piper": PIPER_DEFAULTS, "kokoro": KOKORO_DEFAULTS}.get(name, {}).get("en")
    return "%s:%s" % (name, chosen) if chosen else None


def _base(language):
    return (language or "en").split("-")[0].lower()


def split(voice):
    """("kokoro", "bf_emma") for an engine voice, (None, voice) for any other."""
    match = _ID.match((voice or "").strip())
    if match and match.group(1) in ENGINES:
        return match.group(1), match.group(2)
    return None, voice


def is_engine_voice(voice):
    return split(voice)[0] is not None


# --- where an engine lives ---------------------------------------------------

def home(name):
    return os.path.join(ENGINES_DIR, name)


def python(name):
    """The interpreter an engine's server runs with."""
    if name in ("fake", "espeak"):
        return sys.executable  # neither needs packages of its own
    return os.path.join(home(name), "venv", "bin", "python3")


def espeak_binary():
    """The eSpeak NG program, or None when this machine has neither name.

    VC_ESPEAK names a stand-in for the tests, which must never speak.
    """
    override = os.environ.get("VC_ESPEAK")
    if override:
        return override if os.access(override, os.X_OK) else None
    for program in ("espeak-ng", "espeak"):
        found = shutil.which(program)
        if found:
            return found
    return None


def manifest_path(name):
    return os.path.join(home(name), "installed.json")


def manifest(name):
    return state.read_json(manifest_path(name))


def installed(name):
    """True when an engine was installed completely and its Python still runs."""
    if name == "fake":
        return "fake" in ENGINES
    if name == "espeak":
        return "espeak" in ENGINES and bool(manifest(name)) and espeak_binary() is not None
    return name in ENGINES and bool(manifest(name)) and os.access(python(name), os.X_OK)


def socket_path(name):
    return state.socket_file(os.path.join(ENGINES_DIR, name + ".sock"))


def log_path(name):
    return os.path.join(ENGINES_DIR, name + ".log")


# --- voices --------------------------------------------------------------------

def _kokoro_voice(voice_id):
    code = voice_id[:1]
    return {
        "id": "kokoro:" + voice_id,
        "name": voice_id.split("_", 1)[1].capitalize(),
        "language": KOKORO_LANGUAGES[code],
        "gender": "female" if voice_id[1:2] == "f" else "male",
        "spoken": code in KOKORO_SPOKEN,
    }


def _piper_voice(voice_id, entry=None):
    """The row of a Piper voice: from the pinned table, else from its catalogue entry (`entry`, or the copy of the
    catalogue, engines/catalogue.py), else from its id alone ("en_US-lessac-medium": Lessac, en-US, medium), which
    is how its files are named. `quality` is its quality."""
    language, _dash, rest = voice_id.partition("-")
    speaker, _dash, quality = rest.rpartition("-")
    row = {"id": "piper:" + voice_id, "name": speaker.replace("_", " ").title(),
           "language": language.replace("_", "-"), "gender": None, "spoken": True, "quality": quality}
    if voice_id in PIPER_NAMES:
        row.update(name=PIPER_NAMES[voice_id], language=PIPER_LANGUAGES[voice_id],
                   gender="male" if voice_id in PIPER_MALE else "female")
        return row
    if entry is None:
        from voice_companion.engines import catalogue
        entry = catalogue.piper_entry(voice_id)
    if entry:
        row.update(name=str(entry.get("name") or speaker).replace("_", " ").title(),
                   language=str((entry.get("language") or {}).get("code") or language).replace("_", "-"),
                   quality=str(entry.get("quality") or quality))
    return row


def voices(name, language=None):
    """The voices of an engine's own table, as dictionaries: Kokoro's list (the voices it can speak), and the Piper
    voices this copy pins. What can be added is in engines/catalogue.py; what the user has is own()."""
    if name == "kokoro":
        rows = [_kokoro_voice(voice_id) for voice_id in KOKORO_VOICES]
        rows = [row for row in rows if row["spoken"]]
    elif name == "piper":
        rows = [_piper_voice(voice_id) for voice_id in PIPER_VOICES]
    elif name == "espeak":
        rows = [{"id": "espeak:" + voice_id, "name": label, "language": language,
                 "gender": "neutral", "spoken": True}
                for voice_id, (language, label) in ESPEAK_VOICES.items()]
    elif name == "fake" and name in ENGINES:
        rows = [{"id": "fake:en", "name": "Test", "language": "en-US", "gender": "female", "spoken": True},
                {"id": "fake:es", "name": "Prueba", "language": "es-ES", "gender": "female", "spoken": True}]
    else:
        rows = []
    if language:
        rows = [row for row in rows if _base(row["language"]) == _base(language)]
    return rows


def find(voice):
    """The row of an engine voice id, or None: Kokoro's list; for Piper the pinned table, the catalogue's copy, or
    the files of the voice where they are on this machine."""
    name, voice_id = split(voice)
    if not name:
        return None
    if name == "kokoro":
        return _kokoro_voice(voice_id) if voice_id in KOKORO_VOICES else None
    if name == "piper":
        from voice_companion.engines import catalogue
        if voice_id in PIPER_NAMES or catalogue.piper_entry(voice_id) or downloaded(voice):
            return _piper_voice(voice_id)
        return None
    for row in voices(name):
        if row["id"] == "%s:%s" % (name, voice_id):
            return row
    return None


def described(voice):
    """The row of an engine voice for a line that names it: find(), else for Piper what its id says."""
    name, voice_id = split(voice)
    row = find(voice)
    if row is None and name == "piper" and _ID.match(voice or ""):
        row = _piper_voice(voice_id, entry={})
    return row or {"id": voice, "name": voice_id, "language": "?"}


def language_of(voice):
    row = find(voice)
    return row["language"] if row else None


# --- the voices the user has -----------------------------------------------------
# A Piper voice is the user's when its files are in the engine's folder: a setup downloads one, `vc voice add`
# one more, `vc voice remove` deletes them. Kokoro's voice files are small, and an engine installed before voices
# were added one at a time has all of them on disk, so a file there is not enough: a Kokoro voice is the user's
# when its file is here and it is in the engine's record of the voices the user has (the `voices` of its
# installed.json, which setup writes with the voice it brought and `vc voice add` and `remove` keep), or a
# setting names it. An engine installed before that record has none; it keeps every voice it could read with:
# those a setting names and each language's default (KOKORO_DEFAULTS), which `auto` reads with where no Mac
# voice does.

def voice_file(voice):
    """Where the file of an engine voice is kept (Piper's model; its settings are beside it, `.json` added)."""
    name, voice_id = split(voice)
    if name == "piper":
        return os.path.join(home(name), "voices", voice_id + ".onnx")
    if name == "kokoro":
        return os.path.join(home(name), "model", "voices", voice_id + ".bin")
    return None


def kokoro_record():
    """The Kokoro voices the user has added, as ids without the engine's name; None for an engine installed before
    the record was kept."""
    record = manifest("kokoro").get("voices")
    return [str(voice_id) for voice_id in record] if isinstance(record, list) else None


def _named_by_settings(name):
    """The voice ids of an engine that a setting names: `voice`, `voices.LANG` and `others_voices.LANG`."""
    config = state.load_config()
    named = [config.get("voice")] + list((config.get("voices") or {}).values()) + list(
        (config.get("others_voices") or {}).values())
    return [split(voice)[1] for voice in named if isinstance(voice, str) and split(voice)[0] == name]


def own(name, language=None):
    """The voices of an engine the user has, as rows (see above), in the order of the engine's table, then by id.
    None of an engine that is not installed. eSpeak's voices and the stand-in's are all there when they are."""
    if name not in ("kokoro", "piper"):
        return voices(name, language) if installed(name) else []
    if not installed(name):
        return []
    if name == "piper":
        try:
            files = os.listdir(os.path.join(home(name), "voices"))
        except OSError:
            files = []
        found = [entry[:-len(".onnx")] for entry in files
                 if entry.endswith(".onnx") and _ID.match("piper:" + entry[:-len(".onnx")])]
        ids = [voice_id for voice_id in PIPER_VOICES if voice_id in found] + sorted(
            voice_id for voice_id in found if voice_id not in PIPER_VOICES)
        rows = [_piper_voice(voice_id) for voice_id in ids]
    else:
        record = kokoro_record()
        wanted = set(_named_by_settings(name)) | set(KOKORO_DEFAULTS.values() if record is None else record)
        rows = [_kokoro_voice(voice_id) for voice_id in KOKORO_VOICES
                if voice_id in wanted and downloaded("kokoro:" + voice_id)]
        rows = [row for row in rows if row["spoken"]]
    if language:
        rows = [row for row in rows if _base(row["language"]) == _base(language)]
    return rows


def has(voice):
    """True when the user has this engine voice: it is one of own()."""
    name, _voice_id = split(voice)
    return bool(name) and any(row["id"] == voice for row in own(name))


def auto_voice(name, language="en"):
    """The voice of an installed engine that `auto` reads a language with: the engine's default for it where the user
    has that voice, else the first voice the user has of the language; None when they have none."""
    chosen = default_voice(name, language)
    if chosen and usable(chosen):
        return chosen
    for row in own(name, language):
        if usable(row["id"]):
            return row["id"]
    return None


def default_voice(name, language="en"):
    """The engine's own choice for a language, or None when it cannot speak it."""
    if name == "kokoro":
        chosen = KOKORO_DEFAULTS.get(_base(language))
        return "kokoro:" + chosen if chosen else None
    if name == "piper":
        chosen = PIPER_DEFAULTS.get(_base(language))
        return "piper:" + chosen if chosen else None
    if name == "espeak":
        chosen = ESPEAK_DEFAULTS.get(_base(language))
        return "espeak:" + chosen if chosen else None
    rows = voices(name, language)
    return rows[0]["id"] if rows else None


def label(voice):
    row = find(voice)
    if not row:
        return voice
    return "%s %s (%s)" % (ENGINES[split(voice)[0]]["title"], display_name(row), row["language"])


def menu_label(row):
    """An engine voice's line in a menu, as `vc voice --json` gives it: "Piper Alba, en-GB", "Piper Cori, High, en-GB"
    (no parentheses)."""
    return "%s %s, %s" % (ENGINES[split(row["id"])[0]]["title"], display_name(row), row["language"])


def downloaded(voice):
    """True when the file of an engine voice is on this machine: Piper's model with its settings, a Kokoro voice's
    file (see own() for which of those are the user's). eSpeak's and the stand-in's voices need no file."""
    name, _voice_id = split(voice)
    if name not in ("piper", "kokoro"):
        return True
    path = voice_file(voice)
    return os.path.exists(path) and (name != "piper" or os.path.exists(path + ".json"))


def usable(voice):
    """True when this engine voice can speak right now."""
    name, _voice_id = split(voice)
    row = find(voice)
    return bool(name and row and row["spoken"] and installed(name) and downloaded(voice))


def check(voice):
    """(ok, message) for an engine voice the user wants to set."""
    name, voice_id = split(voice)
    if not name:
        return False, "%s is not an engine voice." % voice
    row = find(voice)
    if row is None:
        import difflib
        known = [entry["id"] for entry in voices(name)]
        close = difflib.get_close_matches("%s:%s" % (name, voice_id), known, n=3, cutoff=0.5)
        hint = " Did you mean: %s?" % ", ".join(close) if close else ""
        return False, "%s has no voice named %s.%s Run `vc voice %s` to list them." % (
            ENGINES[name]["title"], voice_id, hint, name)
    if not row["spoken"]:
        return False, "%s cannot speak %s yet; its pronunciation data is not part of the engine." % (
            ENGINES[name]["title"], row["language"])
    if not installed(name):
        return False, "The %s engine is not installed. Run `vc voice add %s:%s` to install it with this voice." % (
            ENGINES[name]["title"], name, voice_id)
    if not downloaded(voice):
        return False, "%s is not on this machine yet. Run `vc voice add %s:%s` to add it." % (label(voice), name, voice_id)
    return True, ""


def speed(name, rate):
    """Turn the words-per-minute setting into the engine's own speed value."""
    try:
        wpm = float(rate)
    except (TypeError, ValueError):
        wpm = float(state.DEFAULT_CONFIG["rate"])
    if name == "espeak":
        return int(max(80, min(450, round(wpm))))  # eSpeak takes words per minute
    if name == "piper":
        return round(max(0.5, min(2.0, PIPER_WPM / wpm)), 3)  # Piper's length_scale
    return round(max(0.6, min(1.8, wpm / KOKORO_WPM)), 3)


def command(voice, rate, language="en", volume=None):
    """The command that speaks the text on its standard input with an engine voice.

    The client is plain Python and runs with whatever interpreter runs us; only
    the server needs the engine's own environment. `volume`, from 0 to 1, is
    how much of its usual level the sound keeps.
    """
    name, voice_id = split(voice)
    argv = [sys.executable, CLIENT, "--engine", name, "--voice", voice_id,
            "--rate", str(rate), "--language", language or "en"]
    if volume is not None:
        argv += ["--volume", "%.2f" % volume]
    return argv


def is_command(argv):
    """True when a speech command is an engine client, which can look ahead."""
    return len(argv) > 1 and argv[1] == CLIENT


# --- talking to a server -------------------------------------------------------

def request(name, payload, timeout=5.0):
    """Send one request to an engine's server and return its answer."""
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    conn.settimeout(timeout)
    try:
        conn.connect(socket_path(name))
        conn.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        data = b""
        while not data.endswith(b"\n"):
            chunk = conn.recv(65536)
            if not chunk:
                break
            data += chunk
    finally:
        conn.close()
    answer = json.loads(data.decode("utf-8")) if data.strip() else {}
    return answer if isinstance(answer, dict) else {}


def ping(name, timeout=0.5):
    """What the server of an engine says to ping, or None when none answers."""
    if not os.path.exists(socket_path(name)):
        return None
    try:
        answer = request(name, {"cmd": "ping"}, timeout=timeout)
    except (OSError, ValueError):
        return None
    return answer if answer.get("ok") else None


def running(name):
    """True when a server of the engine answers, whichever version it is."""
    return ping(name) is not None


def ours(answer):
    """True when a server's answer to ping names our version of the conversation."""
    return bool(answer) and answer.get("protocol") == protocol.ENGINE_SERVER


def hand_over(name, timeout=HANDOVER_TIMEOUT):
    """Ask a server of another version to retire, and wait for it to leave.

    It reads out what it has first. Return True once none answers.
    """
    try:
        request(name, {"cmd": "retire"}, timeout=1.0)
    except (OSError, ValueError):
        pass
    deadline = time.time() + timeout
    while time.time() < deadline:
        if ping(name, timeout=0.3) is None:
            return True
        time.sleep(0.05)
    return False


_STARTED = []
_WHY = {}  # engine -> what its server said when the last start in this process gave up


def _log_size(name):
    try:
        return os.path.getsize(log_path(name))
    except OSError:
        return 0


def _failure_since(name, offset):
    """The line a server wrote to its log, after `offset`, to say that it could not start; None when it said none."""
    try:
        with open(log_path(name), "rb") as handle:
            handle.seek(offset)
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if " engine could not start: " in line:
            return line.strip()
    return None


def why_not_started(name):
    """Why the last `start_server` of this process failed, in the server's own words, or None."""
    return _WHY.get(name)


def _spawn(name, warm=False):
    """Start an engine's server and return at once: the process, or None."""
    try:
        os.makedirs(ENGINES_DIR, mode=0o700, exist_ok=True)
        errors = open(log_path(name), "ab")
    except OSError:
        errors = subprocess.DEVNULL
    try:
        child = subprocess.Popen(
            [python(name), SERVER, "--engine", name] + (["--warm"] if warm else []),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=errors,
            start_new_session=True,
        )
    except OSError:
        return None
    finally:
        if errors is not subprocess.DEVNULL:
            errors.close()
    _STARTED.append(child)  # it outlives us on purpose; nobody waits for it
    return child


def warm(voice):
    """Get an engine ready for a voice that is about to be used.

    A model takes a few seconds to load. Called when the user sends a prompt,
    this hides that time behind the wait for the reply. It never waits.
    """
    name, _voice_id = split(voice)
    if not name or not installed(name):
        return False
    if os.path.exists(socket_path(name)):
        answer = ping(name, timeout=0.3)
        if answer is not None and not ours(answer):
            # A server of another version: asked to leave. The first sentence
            # to be spoken waits for it and starts one of ours (start_server).
            try:
                request(name, {"cmd": "retire"}, timeout=0.3)
            except (OSError, ValueError):
                pass
            return False
        try:
            return bool(request(name, {"cmd": "warm"}, timeout=0.3).get("ok"))
        except (OSError, ValueError):
            pass  # a socket nobody answers: start a server
    return _spawn(name, warm=True) is not None


def start_server(name):
    """Start an engine's server if none of our version is running. Return True when it answers.

    A server of another version is not spoken to: it is asked to retire, and
    ours starts once it has gone.
    """
    answer = ping(name)
    if ours(answer):
        return True
    if not installed(name):
        return False
    if answer is not None and not hand_over(name):
        return False
    began = _log_size(name)
    child = _spawn(name)
    if child is None:
        return False
    deadline = time.time() + START_TIMEOUT
    while time.time() < deadline:
        if ours(ping(name)):
            return True
        if child.poll() not in (None, 0):
            # It gave up, and its log says why. Waiting longer changes nothing.
            # (Exit 0 means another server is starting; that one may answer yet.)
            _WHY[name] = _failure_since(name, began)
            return False
        time.sleep(0.05)
    return False


def live():
    """Names of engines whose server answers right now."""
    return [name for name in ENGINES if running(name)]


def stop(name, wait=STOP_PATIENCE):
    """Stop the server of this one engine, whichever copy of the code runs it; the servers of the others go on.

    It is found through its own socket and asked to shut down, which stops its sound at once. One that still
    answers after `wait` seconds is ended by the process id it gives in its own status. None when no server of
    the engine was running, True when it has gone, False when it is still there.
    """
    if ping(name) is None:
        return None
    try:
        pid = request(name, {"cmd": "status"}, timeout=1.0).get("pid")
    except (OSError, ValueError):
        pid = None
    try:
        request(name, {"cmd": "shutdown"}, timeout=1.0)
    except (OSError, ValueError):
        pass
    if _gone(name, wait):
        return True
    if isinstance(pid, int) and not isinstance(pid, bool) and pid > 1 and pid != os.getpid():
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        return _gone(name, wait)
    return False


def _gone(name, wait):
    """True once no server of the engine answers, waiting up to `wait` seconds."""
    deadline = time.time() + wait
    while True:
        if ping(name, timeout=0.3) is None:
            return True
        if time.time() >= deadline:
            return False
        time.sleep(0.05)


def stop_all(how="retire", only_root=None, wait=0.0):
    """Ask every engine server to leave: `retire` after its work, `shutdown` now.

    With `only_root`, servers that run another copy of the engine are left alone.
    With `wait`, wait up to that many seconds for the ones asked to be gone.
    """
    asked = []
    for name in live():
        if only_root is not None and not state.same_folder((ping(name) or {}).get("root"), only_root):
            continue
        try:
            request(name, {"cmd": how}, timeout=1.0)
            asked.append(name)
        except (OSError, ValueError):
            pass
    deadline = time.time() + wait
    while time.time() < deadline and any(running(name) for name in asked):
        time.sleep(0.05)
