#!/usr/bin/env python3
"""What can be added: every voice of Kokoro and Piper, with its size, its page and its terms.

Piper publishes its catalogue: voices.json in its voice repository lists every voice with its language, quality and
files, each file with its size and MD5. It is fetched when it is asked for (`vc voice catalogue`, `vc voice add`), at
most once in FRESH seconds, and a copy is kept beside the engines with the time it was fetched and the revision of the
repository it came from (Hugging Face says it in a header). A voice's files are then downloaded from that revision
and checked against the catalogue's size and MD5; the voices this copy pins (piper-files.json) come from their pinned
revision, checked by SHA-256. When the network is away, the copy is used, however old, and the answer says how old it
is. Kokoro's voices are the engine's own list (engines.KOKORO_VOICES), pinned with its files (kokoro-files.json).

Each voice has a page, where its terms are: for Piper the MODEL_CARD beside its files, for Kokoro the model's card;
and each engine a page where its voices can be heard first (ENGINES[name]["samples"]).

Standard library only, like the module of the engines.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request

from voice_companion import engines
from voice_companion import state

PIPER_CATALOGUE = engines.PIPER_REPOSITORY + "raw/main/voices.json"
FRESH = 3600.0                  # seconds a copy is used without asking the network again
TIMEOUT = 20.0
MOST_BYTES = 8 * 1000 * 1000    # the catalogue is about 270 KB; anything far larger is not it
USER_AGENT = "voice-companion-setup"
_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.]*-[A-Za-z0-9_.]+-[A-Za-z0-9_]+$")
_PATH = re.compile(r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*$")
_REVISION = re.compile(r"^[0-9a-f]{40}$")
_MD5 = re.compile(r"^[0-9a-f]{32}$")
_LOADED = {}  # path -> (modification time, copy): one reading of the copy per change, in this process


class CatalogueError(Exception):
    """The catalogue cannot be had: neither from the network nor from a copy. The message says what to do."""


def copy_path():
    return os.path.join(engines.ENGINES_DIR, "piper-voices.json")


def _usable(voices):
    """The entries of a catalogue that can be offered, by key: a well-formed name, a language, a quality, and the
    model with its settings, each a path inside the repository with its size and MD5. Nothing else is trusted:
    the names of the files are the ones a voice's files are stored under."""
    found = {}
    if not isinstance(voices, dict):
        return found
    for key, entry in voices.items():
        if not (isinstance(key, str) and _KEY.match(key) and isinstance(entry, dict)):
            continue
        files = entry.get("files")
        language = entry.get("language")
        if not (isinstance(files, dict) and isinstance(language, dict) and isinstance(language.get("code"), str)):
            continue
        kept = {}
        for path, facts in files.items():
            if not (isinstance(path, str) and _PATH.match(path) and ".." not in path.split("/")
                    and isinstance(facts, dict)):
                continue
            size, md5 = facts.get("size_bytes"), facts.get("md5_digest")
            if isinstance(size, int) and not isinstance(size, bool) and size > 0 and isinstance(md5, str) \
                    and _MD5.match(md5):
                kept[path] = {"size_bytes": size, "md5_digest": md5}
        names = {path.rsplit("/", 1)[-1] for path in kept}
        if key + ".onnx" not in names or key + ".onnx.json" not in names:
            continue
        found[key] = {"key": key, "name": str(entry.get("name") or key.split("-")[1]),
                      "language": {"code": language["code"],
                                   "name_english": str(language.get("name_english") or "")},
                      "quality": str(entry.get("quality") or key.rsplit("-", 1)[1]),
                      "num_speakers": entry.get("num_speakers") if isinstance(entry.get("num_speakers"), int) else 1,
                      "files": kept}
    return found


def _download():
    """(the catalogue's entries, the revision it came from or None). Raises OSError or ValueError."""
    request = urllib.request.Request(PIPER_CATALOGUE, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        data = response.read(MOST_BYTES + 1)
        revision = (response.headers.get("X-Repo-Commit") or "").strip().lower()
    if len(data) > MOST_BYTES:
        raise ValueError("the list is larger than a list of voices can be")
    voices = _usable(json.loads(data.decode("utf-8")))
    if not voices:
        raise ValueError("the list names no voice")
    return voices, revision if _REVISION.match(revision) else None


def _read_copy():
    path = copy_path()
    try:
        stamp = os.stat(path).st_mtime_ns
    except OSError:
        return None
    cached = _LOADED.get(path)
    if cached and cached[0] == stamp:
        return cached[1]
    copy = state.read_json(path)
    if not (isinstance(copy.get("voices"), dict) and isinstance(copy.get("fetched"), (int, float))):
        copy = None
    else:
        copy["voices"] = _usable(copy["voices"])
    _LOADED[path] = (stamp, copy)
    return copy


def piper(ask=True, now=None):
    """Piper's catalogue: {"voices": {key: entry}, "fetched": when, "revision": its revision or None, "age": seconds
    since it was fetched, "offline": None, or why the network was not reached when it was asked}.

    With `ask`, the network is asked when the copy is older than FRESH; else only the copy is read. Raises
    CatalogueError when there is no copy and the network cannot be reached."""
    now = time.time() if now is None else now
    copy = _read_copy()
    offline = None
    if ask and (copy is None or not 0 <= now - copy["fetched"] < FRESH):
        try:
            voices, revision = _download()
        except (OSError, urllib.error.URLError, ValueError, UnicodeDecodeError) as error:
            offline = str(getattr(error, "reason", None) or error)
        else:
            copy = {"fetched": now, "revision": revision, "source": PIPER_CATALOGUE, "voices": voices}
            os.makedirs(engines.ENGINES_DIR, mode=0o700, exist_ok=True)
            state.write_json(copy_path(), copy)
    if copy is None:
        raise CatalogueError("Could not fetch Piper's list of voices from huggingface.co (%s). Try again when the "
                             "network is back." % (offline or "no copy of it is here"))
    return dict(copy, age=max(0.0, now - copy["fetched"]), offline=offline)


def piper_entry(voice_id):
    """The entry of a Piper voice in the copy of the catalogue, or None (the network is never asked)."""
    copy = _read_copy()
    return copy["voices"].get(voice_id) if copy else None


def piper_folder_of(voice_id):
    """The folder of a Piper voice's files as the copy of the catalogue lists them, or None."""
    entry = piper_entry(voice_id)
    if not entry:
        return None
    model = next((path for path in entry["files"] if path.rsplit("/", 1)[-1] == voice_id + ".onnx"), None)
    return model.rsplit("/", 1)[0] if model and "/" in model else None


def _speaks(row_language, wanted):
    """True when a voice of `row_language` ("en-GB") reads `wanted`: "en" any English, "en-GB" that one only."""
    if not wanted:
        return True
    have = row_language.replace("_", "-").lower()
    want = wanted.replace("_", "-").lower()
    return have == want if "-" in want else have.split("-")[0] == want


def _row(voice, size, here=None):
    """One voice of the catalogue as `vc voice catalogue --json` gives it. `here`: the ids of the voices the user
    has (engines.own), when the caller has them already."""
    row = engines.find(voice) or {}
    license, page = engines.voice_terms(voice)
    part = engines.voice_part(voice)
    name = engines.split(voice)[0]
    return {"id": voice, "engine": name, "name": row.get("name"), "language": row.get("language"),
            "quality": row.get("quality"), "label": engines.menu_label(row), "size_bytes": size, "page": page,
            "license": license, "terms": part["terms"], "line": part["line"],
            "here": voice in here if here is not None else engines.has(voice)}


def voices(name, language=None, ask=True):
    """The voices of an engine that can be added, as rows of _row, and Piper's catalogue as piper() gives it (None for
    Kokoro): Kokoro's list as its table has it, Piper's by language, then speaker and quality. Raises
    CatalogueError (Piper only)."""
    here = {row["id"] for row in engines.own(name)}
    if name == "kokoro":
        sizes = _kokoro_sizes()
        rows = [_row(row["id"], sizes.get(row["id"].split(":", 1)[1], 0), here) for row in engines.voices("kokoro")]
        return [row for row in rows if _speaks(row["language"], language)], None
    if name != "piper":
        return [], None
    found = piper(ask=ask)
    order = {quality: rank for rank, quality in enumerate(("x_low", "low", "medium", "high"))}
    rows = []
    for key, entry in sorted(found["voices"].items(),
                             key=lambda item: (item[1]["language"]["code"], item[1]["name"],
                                               order.get(item[1]["quality"], 9), item[0])):
        if not _speaks(entry["language"]["code"], language):
            continue
        size = sum(facts["size_bytes"] for path, facts in entry["files"].items()
                   if path.rsplit("/", 1)[-1] in (key + ".onnx", key + ".onnx.json"))
        rows.append(_row("piper:" + key, size, here))
    return rows, found


def _kokoro_sizes():
    from voice_companion.engines import install
    return {path[len("voices/"):-len(".bin")]: entry["size"] for path, entry in install.kokoro_files()["files"].items()
            if path.startswith("voices/")}


def lookup(voice, ask=True):
    """The row of one voice that can be added, by its id ("piper:en_GB-cori-high", "kokoro:af_heart") or, where one
    engine alone knows it, by the id without the engine's name. None when no catalogue knows it. Raises
    CatalogueError when Piper's catalogue is needed and cannot be had."""
    name, voice_id = engines.split(voice)
    if name is None:
        if voice in engines.KOKORO_VOICES:
            name, voice_id = "kokoro", voice
        elif _KEY.match(voice or ""):
            name, voice_id = "piper", voice
        else:
            return None
    if name == "kokoro":
        rows, _found = voices("kokoro")
        return next((row for row in rows if row["id"] == "kokoro:" + voice_id), None)
    if name != "piper":
        return None
    if voice_id not in engines.PIPER_NAMES:
        found = piper(ask=ask)
        if voice_id not in found["voices"]:
            return None
    entry = piper_entry(voice_id)
    if entry is None:  # a pinned voice, with no copy of the catalogue here: its pinned files say its size
        from voice_companion.engines import install
        size = sum(facts["size"] for path, facts in install.piper_files()["files"].items()
                   if path.rsplit("/", 1)[-1] in (voice_id + ".onnx", voice_id + ".onnx.json"))
    else:
        size = sum(facts["size_bytes"] for path, facts in entry["files"].items()
                   if path.rsplit("/", 1)[-1] in (voice_id + ".onnx", voice_id + ".onnx.json"))
    return _row("piper:" + voice_id, size)


def piper_files(voice_id):
    """What downloading a Piper voice takes: [(url, file name, size, sha256 or None, md5 or None)], the model and its
    settings. A pinned voice comes from its pinned revision, checked by SHA-256; any other from the revision the
    catalogue came from (main where it did not say), checked by size and MD5. Raises CatalogueError."""
    from voice_companion.engines import install
    pinned = install.piper_files()
    wanted = (voice_id + ".onnx", voice_id + ".onnx.json")
    if voice_id in engines.PIPER_NAMES:
        base = "https://huggingface.co/%s/resolve/%s/" % (pinned["repository"], pinned["revision"])
        files = [(base + path, path.rsplit("/", 1)[-1], facts["size"], facts["sha256"], None)
                 for path, facts in sorted(pinned["files"].items()) if path.rsplit("/", 1)[-1] in wanted]
        if len(files) != 2:
            raise CatalogueError("The files of the voice %s are missing from this copy of Voice Companion." % voice_id)
        return files
    found = piper()
    entry = found["voices"].get(voice_id)
    if entry is None:
        raise CatalogueError("Piper has no voice named %s." % voice_id)
    base = "https://huggingface.co/%s/resolve/%s/" % (pinned["repository"], found.get("revision") or "main")
    return [(base + path, path.rsplit("/", 1)[-1], facts["size_bytes"], None, facts["md5_digest"])
            for path, facts in sorted(entry["files"].items()) if path.rsplit("/", 1)[-1] in wanted]


def age_words(seconds):
    """How old a copy of the catalogue is, as a line says it: "fetched just now", "fetched 3 hours ago", "fetched 2
    days ago"."""
    if seconds < 120:
        return "fetched just now"
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds >= size:
            count = int(seconds // size)
            return "fetched %d %s%s ago" % (count, unit, "" if count == 1 else "s")
    return "fetched just now"
