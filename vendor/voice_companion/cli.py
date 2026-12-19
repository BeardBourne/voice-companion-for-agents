#!/usr/bin/env python3
"""Command-line control for Voice Companion."""
import argparse
import ast
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time

STARTED = time.time()  # as close as this program gets to the moment a key was pressed

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from voice_companion import __version__  # noqa: E402
from voice_companion import client  # noqa: E402
from voice_companion import ownership  # noqa: E402
from voice_companion import platforms  # noqa: E402
from voice_companion import prepare  # noqa: E402
from voice_companion import protocol  # noqa: E402
from voice_companion import sounding  # noqa: E402
from voice_companion import state as vc_state  # noqa: E402
from voice_companion import voices  # noqa: E402
from voice_companion import words  # noqa: E402

ON_WORDS = {"on", "1", "true", "yes"}
OFF_WORDS = {"off", "0", "false", "no"}
BOOL_SETTINGS = {
    "languages": "each text is read by a voice of its own language",
    "media_keys": "the media keys control playback",
    "now_playing_title": "macOS Now Playing shows the first sentence being read",
}
VOICE_LANGUAGES = ("en", "ja", "zh", "zh-Hant", "ko", "es", "fr", "de", "pt", "it")
# `vc voice others NAME` chooses the voice of other sessions for that voice's language, kept per language in the
# setting OTHERS_VOICES; `vc config others_voice.LANG ID` names the language itself, as `voice.LANG` does.
OTHERS = "others"
OTHERS_VOICE = "others_voice"
OTHERS_VOICES = "others_voices"
# How a command is written where its words are read: `vc` in a terminal. A front end that runs a command inside
# an agent's session, where the user types `/vc`, sets this first, so that the help and every line that names a
# command say what to type there.
TYPED = "vc"
# Where `vc` is not on the PATH, a terminal types the launcher's full path instead; main works it out (see
# _terminal_command). The lines that tell a person to run a command say so with it; `vc help` keeps `vc`.
TERMINAL = None
# Commands that work but are not in `vc help`: the settings file for the few switches that need an
# escape hatch, and what programs and installers start. `vc state` is for a program that shows what the
# voice is doing: `vc` alone shows a person the same sentence, with more.
HIDDEN = ("config", "mcp", "bridge", "helpers", "state")
KEYS_HELP = """\
The play/pause media key. Pause or play.
Double-press that key. Stop: end what plays, and drop what waits.
The previous media key. Go back to the sentence before this one, wherever in it you are.
Double-press that key. Go back to the start of the paragraph before this one; from the first paragraph, to the last paragraph of the reading before it (in the first reading, to its start).
The next media key. Skip to the next sentence; with nothing newer, say where things stand.
Double-press that key. Skip to the start of the next paragraph; from the last paragraph, to the next reading."""
# The commands, as (what to type, what it does). `vc help` prints them in this order, and a
# front-end's own lines (Profile.help_lines) come after the first two.
STATE_HELP = (
    ("", "the state: what is read, and what to type to change it"),
    ("help", "this list"),
)
# What only a Mac has, and what Linux has instead: `vc help` there lists the engines, which it needs, in this order.
MAC_ONLY_HELP = ("setup", "setup quick-action", "setup reader")
LINUX_ENGINE_HELP = (
    ("setup piper", "install a voice: Piper, an open neural voice, with its voice Alba. Linux needs one, and this is the one "
                    "to start with"),
    ("setup kokoro", "or Kokoro, a larger open neural voice, with its voice Emma"),
    ("setup espeak", "or eSpeak NG, a small robotic voice that needs the espeak-ng program from your package manager"),
)
COMMAND_HELP = (
    ("on | off", "the voice on or off"),
    ("play | pause | stop", "pause and play what is read; stop ends it and drops what waits"),
    ("previous | next", "what the keys do: once a sentence, twice quickly a paragraph"),
    ("keys [--session NAME]", "pin the media keys to a session; --last lets them follow the last reading"),
    ("voice [NAME]", "the voice: with a name, use it; without one, the voice each language gets"),
    ("voice others [NAME]", "the voice of other sessions' pings and lines in that voice's language; auto is the main "
                            "session's voice, LANG auto for one language"),
    ("voice catalogue [ENGINE]", "the voices of Kokoro and Piper you can add, with their size, page and terms; "
                                 "a language after it, such as en, keeps that language's"),
    ("voice add ID", "download one voice, and its engine first where it is not installed; --yes to terms not known as open"),
    ("voice remove ID", "delete one voice; the settings that named it go back to auto"),
    ("speed [NUMBER]", "how fast it speaks: NUMBER words a minute, or a multiple of the normal speed such as 1.5x"),
    ("faster | slower", "step the speed: 0.5x to 0.9x by tenths, 1x, 1.1x, 1.25x, 1.5x, 1.75x, 2x the normal speed"),
    ("say [TEXT]", "read any text aloud; --clipboard, --selection, --now, or pipe it in"),
    ("test", "speak one test sentence"),
    ("setup", "one-time: add Siri voices and the media keys"),
    ("setup kokoro", "optional: install Kokoro, an open neural voice, with one voice"),
    ("setup piper", "optional: install Piper, an open neural voice, with one voice"),
    ("setup espeak", "optional: install eSpeak NG, a robotic voice"),
    ("setup quick-action", "optional: read selected text in any app from the Services menu"),
    ("setup reader", "optional: install the Mac app that reads what you select"),
    ("doctor", "check the installation, and what is running"),
)


def command_line(typed, what):
    """One line of `vc help`: what to type, then what it does, in two columns."""
    return "%s %-26s%s" % (TYPED, typed, what)


def as_typed(words):
    """A command as the user types it where this runs: `vc help` in a terminal, `/vc help` in a session (TYPED).

    In a terminal where `vc` is not on the PATH, it is the launcher's full path (TERMINAL).
    """
    return "%s %s" % (TERMINAL or TYPED, words)


def _spelled(line):
    """A line from another part of the engine, with the commands it names written as they are typed here."""
    return line.replace("`vc ", "`%s " % (TERMINAL or TYPED))


def _shown_path(path):
    """A path as a person types it: with ~ for the home folder when that is safe, quoted when it needs it."""
    home = os.path.expanduser("~")
    if home not in ("", "/") and path.startswith(home + os.sep) and re.fullmatch(r"[\w./+-]+", path):
        return "~" + path[len(home):]
    if platforms.IS_WINDOWS:  # cmd takes double quotes; a path without spaces needs none
        return '"%s"' % path if any(letter in path for letter in ' \t&|<>^') else path
    return shlex.quote(path)


def _terminal_command():
    """How a terminal types `vc` where it is not on the PATH: the launcher's full path. None when `vc` is there.

    A newcomer who followed a README has a launcher in a folder that is on no PATH, and a message that says
    "Run `vc setup piper`" leads to "command not found". The launcher (bin/vc) says where it is in VC_LAUNCHER;
    a program that was started some other way has no terminal to write for. The stable launcher
    `~/.voice-companion/bin/vc` is named once it exists and runs this copy; until then the launcher itself.
    """
    launcher = os.environ.get("VC_LAUNCHER")
    if not launcher or not os.path.isfile(launcher):
        return None
    shim = vc_state.CLI_SHIM
    found = shutil.which("vc")
    if found and os.path.realpath(found) in (os.path.realpath(shim), os.path.realpath(launcher)):
        return None
    root = os.path.dirname(os.path.dirname(launcher))
    stable = os.path.isfile(shim) and vc_state.same_folder(vc_state.answering_root(), root)
    return _shown_path(shim if stable else launcher)


def _switched_off():
    return "Voice Companion is off. Type `%s` to turn it on." % as_typed("on")


class Profile:
    """What a front-end adds to the `vc` command. The reader on its own adds nothing.

    A front-end passes one of these to `main`. Its settings are written to the
    same file as the engine's own, and its commands, notes and checks appear
    beside the engine's.
    """

    # Settings: name with underscores -> (default, kind, what it does). The kind
    # is "switch", "phrases" (a list, typed with commas between its phrases), or the
    # smallest whole number the setting may have, or a tuple of words: the setting is
    # one of them (`vc config` refuses any other word). See state.add_settings.
    settings = {}
    # Commands: name -> function(args) that returns an exit code. The front-end
    # adds the parser of each in add_parsers.
    commands = {}
    # Lines for `vc help`, each made with command_line, after the lines for the state and for help.
    help_lines = ()

    def add_parsers(self, sub):
        """Add the parsers of `commands` to the sub-parsers of the command."""

    def status(self, args):
        """(text for the end of the first line of the state that `vc` shows, more lines)."""
        return "", []

    def checks(self, args):
        """Lines for `vc doctor`: (ok, text, how to fix it); ok None is a note."""
        return []

    def changed(self, name, value):
        """`vc config` saved one of `settings`: `value` is what it reads as now. What else follows is the front-end's."""


def _command_rows():
    """The rows of `vc help` for this machine: a Mac has Siri voices, the Quick Action and the reader app; Linux has engines."""
    if sys.platform == "darwin":
        return COMMAND_HELP
    rows = []
    for typed, what in COMMAND_HELP:
        if typed in MAC_ONLY_HELP:
            continue
        if typed == "setup kokoro":
            rows.extend(LINUX_ENGINE_HELP)
        elif typed not in ("setup piper", "setup espeak"):
            rows.append((typed, what))
    return rows


def help_text(profile=None):
    """The keys, then the commands: the state and help first, a front-end's own, then the rest."""
    profile = profile or Profile()
    lines = [command_line(*row) for row in STATE_HELP]
    lines += list(profile.help_lines)
    lines += [command_line(*row) for row in _command_rows()]
    note = ""
    if TERMINAL:
        note = "`vc` is not on your PATH here. Type %s where the list says vc.\n\n" % TERMINAL
    return note + KEYS_HELP + "\n\n" + "\n".join(lines)


def _session(args):
    """The session whose playback a command acts on: the one with the voice."""
    return ownership.owner() or getattr(args, "session", None) or vc_state.current_session()


def _start_for_next(args):
    """Next with nothing newer says where things stand, so it gets a controller when none runs yet. True when one
    was started."""
    session = _session(args)
    if session and not vc_state.is_disabled() and not client.is_available(session):
        config = vc_state.load_config()
        return client.ensure_controller(session, config.get("voice"), vc_state.speech_rate(config))
    return False


def _need_session(args):
    """The session a key typed as a command acts on, or None with a line that says why there is none.

    It is the session whose reading sounds, whichever that is (one voice at a time, see
    sounding.py), or with nothing sounding the one whose reading is paused where the keys act:
    `vc pause`, `vc play` and `vc stop` act on what the state names. With neither it is the
    session with the voice, as ever."""
    reading = sounding.active()
    session = reading[0] if reading else _session(args)
    if not session:
        print("No session is active.")
        return None
    if not client.is_available(session):
        print("The playback controller is not running.")
        return None
    return session


# --- playback ----------------------------------------------------------------

def _other_version(result):
    """A line about a controller of another version, from a refusal by client.command."""
    theirs = result.get("theirs") or {}
    return (
        "Another version of Voice Companion is reading (version %s, protocol %s, in %s). "
        "Its controls are not used from here. `%s` ends it, and the next reading "
        "from this copy replaces it." % (
            theirs.get("version") or "unknown", theirs.get("protocol", "none"), theirs.get("root") or "an unknown folder",
            as_typed("stop"))
    )


def _failed(result, default):
    """The line to print when a command to a controller did not work."""
    if result.get("error") == "version":
        return _other_version(result)
    if result.get("error") == "disabled":
        return _switched_off()  # the voice went off between the check and the command
    return result.get("error", default)


def _describe_error(error):
    if not isinstance(error, dict):
        return None
    when = time.strftime("%Y-%m-%d at %H:%M:%S", time.localtime(error.get("at", 0)))
    detail = _spelled(error.get("message") or "no message")
    return f"last speech error on {when}: voice {error.get('voice')}, exit {error.get('code')}: {detail}"


def _live_error(session, status):
    """The last speech error of a controller, unless a reading that came after it was played to its end."""
    error = status.get("error")
    if not isinstance(error, dict):
        return None
    try:
        history = client.command(session, "history").get("history", [])
    except (OSError, ValueError):
        return error
    for reading in history:
        if reading.get("status") == "played" and reading.get("created", 0) > error.get("at", 0):
            return None
    return error


def show_state(args, profile):
    """What `vc` shows when it is typed alone: the state, and what to type to change it. It says nothing aloud."""
    head, notes = profile.status(args)
    print(f"enabled={not vc_state.is_disabled()}{head}")
    for note in notes:
        print(note)
    print(sounding.now()["sentence"])  # what the voice is doing now, in the one sentence every front end shows
    session = _session(args)
    if session and client.is_available(session):
        try:
            result = client.command(session, "status")
        except (OSError, ValueError):
            result = {}  # it did not answer in time: what it plays is not shown
        if result.get("ok"):
            print(
                f"playing={result.get('playing')} paused={result.get('paused')} "
                f"queue={result.get('queue')} history={result.get('history')} "
                f"cursor={result.get('cursor')} replaying={result.get('replaying')}"
            )
            current = result.get("current")
            if current:
                print(f"current: {current.get('title')}")
            if result.get("held"):
                print("speech is held: the microphone is in use by %s, and nothing that comes meanwhile is read. "
                      "Play or Previous lets it speak anyway."
                      % (", ".join(result.get("held_by") or []) or "a program"))
            problem = _describe_error(_live_error(session, result))
            if problem:
                print(problem)
            return 0
        if result.get("error") == "version":
            print(_other_version(result))
            return 0
    print("No playback controller is running.")
    return 0


def _language_tag(word):
    """A language code in its usual spelling ("JA" -> "ja", "zh-hant" -> "zh-Hant"), or None."""
    match = re.match(r"^([A-Za-z]{2,3})(?:[-_]([A-Za-z]{2,4}))?$", (word or "").strip())
    if not match:
        return None
    tag = match.group(1).lower()
    if match.group(2):
        part = match.group(2)
        tag += "-" + (part.upper() if len(part) == 2 else part.capitalize())
    return tag


def _voice_ladder_lines(config=None):
    """The lines that say which voice each language gets, and how to do better (the head of `vc voice`)."""
    config = vc_state.load_config() if config is None else config
    overrides = config.get("voices") or {}
    lines = []
    for language in VOICE_LANGUAGES:
        described, hint = voices.describe(language)
        used = voices.resolve_voice(config.get("voice"), language, overrides)
        own = overrides.get(language) or overrides.get(language.split("-")[0])
        named = (config.get("voice") or voices.AUTO) != voices.AUTO and used == config.get("voice")
        if used in (own, config.get("voice")) and (own or named):
            lines.append(f"{language:<8} {voices.label(used, language)}  (your choice)")
        elif described:
            lines.append(f"{language:<8} {described}" + (f"  - {hint}" if hint else ""))
        else:
            lines.append(f"{language:<8} none installed")
    return lines


def print_voice_ladder():
    """The voice each language gets, and how to do better."""
    from voice_companion import engines
    config = vc_state.load_config()
    for row in _voice_ladder_lines(config):
        print(row)
    if sys.platform == "darwin":
        print("Each language gets a Siri voice if one is installed, then Premium, Enhanced, basic.")
        print("Download voices in System Settings, Accessibility, Spoken Content, System Voice, Manage Voices.")
    elif sys.platform == "win32":
        print("Each language gets its best installed Windows voice (OneCore); with none for a language, "
              "the first installed engine.")
        print("Add voices in Settings, Time & Language, Speech.")
    else:
        print("Each language gets the voice of the first installed engine: Piper, then Kokoro, then eSpeak.")
    print("Choose one with `%s`. `%s` lists the voices of a language, and `%s` goes back to the best one. "
          "For one language alone: `%s`." % (as_typed("voice NAME"), as_typed("voice en"), as_typed("voice auto"),
                                              as_typed("config voice.ja NAME")))
    others = config.get(OTHERS_VOICES) or {}
    if not others:
        print("Other sessions speak in the main session's voice; `%s` gives them one of their own, in that voice's "
              "language." % as_typed("voice others NAME"))
    else:
        print("Other sessions have a voice of their own in %s (`%s`); `%s` gives them the main session's voice again."
              % (", ".join(sorted(others)), as_typed("voice others"),
                 as_typed("voice others auto")))
    for name, engine in sorted(engines.ENGINES.items()):
        if name == "fake":
            continue
        if engines.installed(name):
            print(f"{engine['title']} is installed: `{as_typed('voice ' + name)}` lists your voices of it, "
                  f"`{as_typed('voice catalogue ' + name)}` those you can add.")
        else:
            print(f"{engine['title']}, {engine['about']}, is "
                  + ("optional" if sys.platform == "darwin" else "not installed")
                  + f": `{as_typed('setup ' + name)}`.")
    return 0


def voice_choices():
    """What a voice menu shows, as one object: what `vc voice --json` prints.

    `languages` has one entry per language of VOICE_LANGUAGES: `voice`, the voice it gets now; `chosen_by`,
    the setting that chose it (`voice.es`, or `voice` for the voice of all), or null when it is the
    default; and `voices`, what could read it: the installed system voices best first, as the default picks
    them (a smaller copy of the same voice left out), then the voices of the installed engines that the user has
    (engines.own: not an engine's whole catalogue, which `vc voice catalogue` gives). A voice's `label` is a menu's
    line as it stands ("Mónica, Enhanced, es-ES", "Piper Cori, High, en-GB": no parentheses), and its `id` is what
    `vc config voice.LANG ID` takes; `installed` is true when it can read now. An engine voice has its `license`
    (the words that say its terms) and its `source`, its page. `engines` says of each engine
    whether it is installed and the disk that removing it frees (`disk_bytes`), or can be on this machine and how much it
    downloads, or why not; `downloads` is what its setup downloads, from where and under which licence (see
    engines.terms), with `line` the sentence that says it, and `licenses` the address of the full list.
    Each language's `others` is the voice of the other sessions for it (the setting `others_voices`): its `voice` is
    the id of the voice's row where the language lists it, and null when they have the main session's voice; `label`
    is its line.
    """
    from voice_companion import engines
    from voice_companion.engines import install
    config = vc_state.load_config()
    overrides = config.get("voices") or {}
    general = config.get("voice") or voices.AUTO
    found = []
    for name, engine in sorted(engines.ENGINES.items()):
        if name == "fake":
            continue
        why = None
        try:
            getattr(install, name + "_supported")()
        except install.SetupError as refusal:
            why = str(refusal)
        plan = getattr(install, name + "_plan")()
        installed = engines.installed(name)
        found.append({"name": name, "title": engine["title"], "about": engine["about"],
                      "installed": installed, "supported": why is None, "why": why,
                      "download_bytes": sum(size for _what, _source, size in plan),
                      "disk_bytes": install.removal_bytes(name) if installed else 0,
                      "downloads": engines.terms(name), "licenses": engines.LICENSES_URL,
                      "samples": engine.get("samples")})
    offered = [engine["name"] for engine in found if engine["installed"]]
    languages = []
    for language in VOICE_LANGUAGES:
        base = language.split("-")[0]
        used = voices.resolve_voice(general, language, overrides)
        # The voice of the Other Sessions for this language, where one is set and reads it (see voices.for_others).
        others = (voices.others_entry(config.get(OTHERS_VOICES), language) or "").strip()
        others_used = voices._named(others, base) if others else None
        others_row = None
        key = language if language in overrides else base
        own = overrides.get(key)
        chosen_by = None
        if own and voices._named(own.strip(), base):
            chosen_by = "voice." + key
        elif voices._named(general.strip(), base):
            chosen_by = "voice"
        rows = []
        for voice in voices.ladder(language):
            quality = "siri" if voice.siri else voices.QUALITY_WORDS.get(voice.quality, "basic").lower()
            name = voice.name.split(" (")[0]  # "Marisol (Premium)": the quality is said once, below
            title = ("Siri %s" % name) if voice.siri else (
                name if quality == "basic" else "%s, %s" % (name, voices.QUALITY_WORDS[voice.quality]))
            label = "%s, %s" % (title, voice.language)
            is_used = used in (voice.identifier, voices._target(voice))
            twin = next((row for row in rows if row["label"] == label), None)
            if twin is not None:  # a smaller copy of a voice listed already (compact beside super-compact)
                twin["used"] = twin["used"] or is_used
                if others_row is None and others_used in (voice.identifier, voices._target(voice)):
                    others_row = twin
                continue
            rows.append({"id": voice.identifier, "label": label, "quality": quality,
                         "language": voice.language, "engine": None, "installed": True, "used": is_used,
                         "license": None, "source": None})
            if others_row is None and others_used in (voice.identifier, voices._target(voice)):
                others_row = rows[-1]
        engine_rows = [row for name in offered for row in engines.own(name, language)]
        for row in engine_rows:
            name = engines.split(row["id"])[0]
            license, source = engines.voice_terms(row["id"])
            rows.append({"id": row["id"], "label": engines.menu_label(row), "quality": "engine",
                         "language": row["language"], "engine": name,
                         "installed": engines.installed(name) and engines.downloaded(row["id"]),
                         "used": used == row["id"], "license": license, "source": source})
            if others_row is None and others_used == row["id"]:
                others_row = rows[-1]
        if not others:
            chosen = {"voice": None, "label": None}
        elif others_row is not None:
            chosen = {"voice": others_row["id"], "label": others_row["label"]}
        else:  # a voice the list does not have, or one that cannot read now: its line in a menu's form all the same
            row = engines.find(others)
            chosen = {"voice": others, "label": engines.menu_label(row) if row else voices.label(others)}
        languages.append({"language": language, "voice": used, "chosen_by": chosen_by, "voices": rows,
                          "others": chosen})
    return {"languages": languages, "engines": found}


def _voice_filter(needle, tags):
    """What `vc voice FILTER` keeps, as a test of a voice's language tag and the words of its name.

    A filter that names a language some voice speaks ("en", "ja", "zh-Hant") keeps the voices of that
    language and no others. "en" is also inside "Enhanced" and "eloquence", so as a part of a name it
    would bring the German voices that have those. Any other filter is a part of a name.
    """
    wanted = _language_tag(needle)
    if wanted and any(voices.speaks(tag, wanted) for tag in tags):
        return lambda language, words: voices.speaks(language, wanted)
    return lambda language, words: needle in f"{words} {language}".lower()


def _voice_lines(needle):
    """(the lines that list the installed voices a filter keeps, whether any voice matched)."""
    from voice_companion import engines
    engine_voices = [(name, voice) for name in sorted(engines.ENGINES) for voice in engines.own(name)]
    try:
        import AVFoundation
        listed = AVFoundation.AVSpeechSynthesisVoice.speechVoices()
    except ImportError:
        listed = None
    say = voices.say_voices() if listed is None else {}
    tags = [str(voice.language() or "") for voice in listed or ()] + [tag for _name, tag in say.values()]
    keeps = _voice_filter(needle, tags + [voice["language"] for _engine, voice in engine_voices])
    # An engine's name as the filter lists all its voices.
    engine_rows = [(voice["language"], voice["name"], voice["id"], engine) for engine, voice in engine_voices
                   if needle == engine or keeps(voice["language"], f"{engine} {voice['id']} {voice['name']}")]
    lines, rows, names = [], [], []
    if listed is None:
        names = sorted(key for key, (_name, tag) in say.items() if keeps(tag, key))
        lines += [say[name][0] for name in names]
        if names and sys.platform == "win32":
            lines.append("Add voices in Settings, Time & Language, Speech.")
        elif names:
            lines.append("Run `%s` to list voice identifiers and use Siri voices." % as_typed("setup"))
    else:
        for voice in listed:
            name = voice.name() or ""
            language = voice.language() or ""
            identifier = voice.identifier() or ""
            if keeps(language, f"{name} {identifier}"):
                rows.append((language, name, identifier))
        lines += [f"{name:<22} {language:<6} {identifier}" for language, name, identifier in sorted(rows)]
    lines += [f"{name:<22} {language:<6} {identifier}" for language, name, identifier, _engine in sorted(engine_rows)]
    if needle in ("kokoro", "piper"):
        lines.append("`%s` lists the voices of %s you can add." % (as_typed("voice catalogue " + needle),
                                                                   engines.ENGINES[needle]["title"]))
    return lines, bool(rows or engine_rows or names)


def print_voices(pattern=None):
    """The voice each language gets; with a filter, the installed voices it keeps."""
    needle = (pattern or "").strip().lower()
    if not needle:
        return print_voice_ladder()
    lines, found = _voice_lines(needle)
    for line in lines:
        print(line)
    if not found:
        print("No matching voices.")
    return 0


def _voice_problem(problem):
    """The line that says why a voice cannot be used, with how to find one that can."""
    if "`vc " in problem:
        return _spelled(problem)
    return problem + " Run `%s` to list them, or use `auto`." % as_typed("voice")


def _parse_speed(text):
    """The speed written in `text`, in words a minute, or None when it is not a number in range."""
    try:
        value = int(text)
    except (TypeError, ValueError):
        return None
    return value if vc_state.MIN_RATE <= value <= vc_state.MAX_RATE else None


def _speed_range():
    return "a number of words a minute from %d to %d. The default is %d." % (
        vc_state.MIN_RATE, vc_state.MAX_RATE, vc_state.DEFAULT_CONFIG["rate"])


def _times(multiple):
    """A multiple as it is written and said: 1.25×, and 1×."""
    return "%g×" % multiple


def _multiple_range():
    return "%s to %s" % (_times(vc_state.MIN_SPEED), _times(vc_state.MAX_SPEED))


def _speed_line(config):
    """The speed in one line: the multiple, the words a minute a voice is given, and the normal speed."""
    return "%s (%d words a minute; normal speed %d)" % (
        _times(config["speed"]), vc_state.speech_rate(config), config["rate"])


def _chosen_multiple(text):
    """The multiple written in `text` (1.5x, 1.5×, x1.5), held to two decimals, or None when it is none or out of
    the range there is."""
    multiple = vc_state.parse_multiple(text)
    if multiple is None or not vc_state.MIN_SPEED <= multiple <= vc_state.MAX_SPEED:
        return None
    return vc_state.held_multiple(multiple)


def _typed_multiple(text):
    """What was typed for a multiple of the normal speed, written so that it reads: 1,5x is 1.5x, and a number alone
    from MIN_SPEED to MAX_SPEED is a multiple, 2 is 2x, because a number of words a minute is never so small.

    Any other text stays as it was typed: a number of words a minute (see speed_command) or no speed at all.
    """
    text = re.sub(r",(?=\d)", ".", text.strip())  # a comma may be the decimal mark
    if re.fullmatch(r"\d+(?:\.\d+)?|\.\d+", text) and vc_state.MIN_SPEED <= float(text) <= vc_state.MAX_SPEED:
        return text + "x"
    return text


def voice_command(args):
    """`vc voice` lists the voices. `vc voice NAME` uses that voice.

    A name that is no voice is taken as a filter: a language, a part of a name or an engine's name
    lists the voices it matches, so that the list is one command away from the choice.
    `vc voice others` is the voice of other sessions (see others_voice_command); `vc voice catalogue`, `add` and
    `remove` are the voices that can be added (VOICE_ACTIONS).
    """
    words = [word for word in args.name if word.strip()]
    if words and words[0].lower() in VOICE_ACTIONS:
        return VOICE_ACTIONS[words[0].lower()](args, words[1:])
    if getattr(args, "json", False):
        print(json.dumps(voice_choices(), ensure_ascii=False))
        return 0
    name = " ".join(args.name).strip()
    if not name:
        return print_voices()
    first, _space, rest = name.partition(" ")
    if first.lower() == OTHERS:
        return others_voice_command(rest.strip())
    ok, problem = voices.check_voice(name)
    if ok:
        vc_state.save_config({"voice": name})
        print("The voice is now %s." % voices.label(name))
        return 0
    return _no_voice_named(name, problem, "voice NAME")


def others_voice_command(name):
    """`vc voice others` says the voice of other sessions in each language that has one. `vc voice others NAME` uses that
    voice for them in its own language; `vc voice others auto` gives them the main session's voice in every language
    again, and `vc voice others LANG auto` in that one.

    The session the voice is with is the main session; every other one is one of the other sessions, and speaks
    through it: its pings, the line of what waits there, and the reply Play reads after a ping. Those lines are read
    in the voice set for their language (the setting `others_voices`, language -> voice), so that the user hears they
    come from elsewhere; a language with none has the main session's voice. Any voice can be named, of `say`, Siri or
    an engine: it goes under its own language (voices.language_key), which is the only language it can read.
    """
    config = vc_state.load_config()
    chosen = dict(config.get(OTHERS_VOICES) or {})
    if not name:
        if not chosen:
            print("Other sessions speak in the main session's voice. `%s` gives them a voice of their own, in that "
                  "voice's language." % as_typed("voice others NAME"))
            return 0
        for language, voice in sorted(chosen.items()):
            print("%s: other sessions speak in %s." % (language, voices.label(voice)))
        print("Every other language: the main session's voice. `%s` gives them the main session's voice again; `%s` "
              "for one language." % (as_typed("voice others auto"), as_typed("voice others LANG auto")))
        return 0
    if name == voices.AUTO:
        vc_state.save_config({OTHERS_VOICES: {}})
        print("Other sessions speak in the main session's voice again.")
        return 0
    words = name.split()
    if len(words) == 2 and words[1].lower() == voices.AUTO and _language_tag(words[0]):
        return _others_for_language(_language_tag(words[0]), voices.AUTO)
    ok, problem = voices.check_voice(name)
    if not ok:
        return _no_voice_named(name, problem, "voice others NAME")
    language = voices.language_key(name)
    if not language:
        print("The language of %s is not known, so it cannot be told which lines it reads. Name its language: `%s`."
              % (voices.label(name), as_typed("config others_voice.LANG %s" % name)))
        return 1
    return _others_for_language(language, name)


def _others_for_language(language, value):
    """The voice of other sessions for one language (`vc config others_voice.LANG ID`, `vc voice others ID`): a voice,
    or `auto` for the main session's voice. The voice must read that language."""
    chosen = dict(vc_state.load_config().get(OTHERS_VOICES) or {})
    if value == voices.AUTO:
        chosen.pop(language, None)
        vc_state.save_config({OTHERS_VOICES: chosen})
        print("%s: other sessions speak in the main session's voice again." % language)
        return 0
    ok, problem = voices.check_voice(value, language)
    if not ok:
        print(_spelled(problem) if "`vc " in problem
              else problem + " Run `%s` to list them." % as_typed("voice " + language))
        return 1
    chosen[language] = value
    vc_state.save_config({OTHERS_VOICES: chosen})
    print("%s: other sessions now speak in %s." % (language, voices.label(value)))
    return 0


# --- the voices that can be added: `vc voice catalogue`, `add`, `remove` ---------------------------------------------

NOT_PART = "Voices are not part of Voice Companion: you download them and use them under their own licences."


def _engine_facts(name):
    """What `vc voice catalogue --json` says of an engine besides its voices: whether it is installed, or can be and why
    not; its sample page; what setting it up takes before its first voice (`setup_bytes`), and what that downloads, from
    where and under which licence (`downloads`, the engine's sentences, without the voice's), with the full list."""
    from voice_companion import engines
    from voice_companion.engines import install
    why = None
    try:
        getattr(install, name + "_supported")()
    except install.SetupError as refusal:
        why = str(refusal)
    first = engines.first_voice(name)
    setup_bytes = sum(size for _what, _source, size in getattr(install, name + "_plan")(first)) \
        - install.voice_bytes(first)
    return {"name": name, "title": engines.ENGINES[name]["title"], "installed": engines.installed(name),
            "supported": why is None, "why": why, "samples": engines.ENGINES[name]["samples"],
            "setup_bytes": setup_bytes, "downloads": engines.engine_parts(name), "licenses": engines.LICENSES_URL}


def voice_catalogue(engine=None, language=None):
    """What `vc voice catalogue --json` prints: {"engines": [...], "note"}. Each engine as _engine_facts says it, with
    `catalogue` (for Piper: when its list was fetched, how old it is, and why the network was not reached, if it was
    not; `error` when there is no list at all), `languages` (the languages of all its voices) and `voices`, those of
    `language` (all with none): id, engine, name, language, quality, label (a menu's line), size_bytes, page (where
    its terms are), license (the words that say them), terms ("open", "restricted", "unknown"), line (the sentence
    setup says of it) and here (it is one of the user's voices)."""
    from voice_companion import engines
    from voice_companion.engines import catalogue
    found = []
    for name in ("kokoro", "piper"):
        if engine and engine != name:
            continue
        facts = _engine_facts(name)
        facts["catalogue"] = None
        try:
            rows, listed = catalogue.voices(name)
        except catalogue.CatalogueError as error:
            rows, facts["catalogue"] = [], {"fetched": None, "age_seconds": None, "revision": None,
                                            "offline": None, "error": str(error)}
        else:
            if listed is not None:
                facts["catalogue"] = {"fetched": listed["fetched"], "age_seconds": int(listed["age"]),
                                      "revision": listed.get("revision"), "offline": listed["offline"], "error": None}
        facts["languages"] = sorted({row["language"] for row in rows})
        facts["voices"] = [row for row in rows if catalogue._speaks(row["language"], language)]
        found.append(facts)
    return {"engines": found, "note": NOT_PART}


def _catalogue_words(words):
    """(engine, language, problem) from the words after `vc voice catalogue`: an engine's name, a language, or both."""
    engine = language = None
    for word in words:
        if word.lower() in ("kokoro", "piper") and engine is None:
            engine = word.lower()
        elif _language_tag(word) and language is None:
            language = _language_tag(word)
        else:
            return None, None, "`%s` is neither kokoro, piper nor a language. Type `%s` for the voices of both." % (
                word, as_typed("voice catalogue"))
    return engine, language, None


def voice_catalogue_command(args, words):
    """`vc voice catalogue [ENGINE] [LANGUAGE] [--json]`: the voices that can be added, with their size, their page and
    their terms, and whether they are here; the engine's sample page to hear them first."""
    from voice_companion.engines import catalogue, install
    engine, language, problem = _catalogue_words(words)
    if problem:
        print(problem)
        return 1
    found = voice_catalogue(engine, language)
    if getattr(args, "json", False):
        print(json.dumps(found, ensure_ascii=False))
        return 0
    listed = 0
    for facts in found["engines"]:
        state = facts["catalogue"] or {}
        if state.get("error"):
            print("%s: %s" % (facts["title"], state["error"]))
            continue
        voices_here = facts["voices"]
        listed += len(voices_here)
        head = "%s: %d voice%s%s" % (facts["title"], len(voices_here), "" if len(voices_here) == 1 else "s",
                                     " for " + language if language else "")
        if state.get("fetched") is not None:
            head += " (its list %s%s)" % (catalogue.age_words(state["age_seconds"]),
                                         ": the network was not reached" if state.get("offline") else "")
        print(head + ". Hear them first: %s" % facts["samples"])
        if not facts["installed"]:
            print("  Not installed: the first voice you add installs it, about %s more%s." % (
                install.megabytes(facts["setup_bytes"]),
                "" if facts["supported"] else ", but " + facts["why"][:1].lower() + facts["why"][1:]))
        for row in voices_here:
            terms = row["license"] if row["terms"] == "open" else "%s, %s" % (row["license"], row["page"])
            print("  %-34s %-28s %7s  %-4s  %s" % (row["id"], row["label"].split(" ", 1)[1],
                                                 install.megabytes(max(row["size_bytes"], 1000000)),
                                                 "here" if row["here"] else "", terms))
    if listed:
        print("`%s` downloads one, `%s` deletes it. %s" % (as_typed("voice add ID"), as_typed("voice remove ID"),
                                                          NOT_PART))
    elif not any((facts["catalogue"] or {}).get("error") for facts in found["engines"]):
        print("No voice of %s speaks %s." % (_either([facts["title"] for facts in found["engines"]]), language))
    return 0 if listed or not any((facts["catalogue"] or {}).get("error") for facts in found["engines"]) else 1


def terms_notice(row):
    """What is said before a voice whose terms are not open is downloaded: its terms, its page, and that voices are not
    part of Voice Companion. The app's dialog says the same (the app's addVoiceQuestion)."""
    from voice_companion import engines
    shown = engines.label(row["id"])
    if row["terms"] == "restricted":
        first = "%s is %s. Read its page before you use it: %s" % (shown, row["license"], row["page"])
    elif row["license"] == engines.UNKNOWN_TERMS:
        first = "The terms of %s are not known here: see its page, %s" % (shown, row["page"])
    else:
        first = "%s: %s, %s" % (shown, row["license"], row["page"])
    return first + "\n" + NOT_PART


def _resolved(word):
    """The id of one of the user's voices from what was typed: the id with the engine's name, or the id alone where one
    engine has it."""
    from voice_companion import engines
    if engines.split(word)[0]:
        return word
    mine = [row["id"] for name in ("kokoro", "piper") for row in engines.own(name) if row["id"].split(":", 1)[1] == word]
    return mine[0] if len(mine) == 1 else word


def voice_add_command(args, words):
    """`vc voice add ID [--yes] [--dry-run]`: download one voice; where its engine is not installed, its setup runs first,
    with that voice (it says what it downloads, from where and under which licence, as `vc setup NAME` does). A voice
    whose terms are not open asks first: yes at a terminal, else `--yes`. Its progress is setup's lines; a signal to
    end (the app's Cancel) ends it and deletes what was half-downloaded."""
    from voice_companion import engines
    from voice_companion.engines import catalogue, install
    if len(words) != 1:
        print("Name one voice: `%s`. `%s` lists them." % (as_typed("voice add ID"), as_typed("voice catalogue")))
        return 1
    try:
        row = catalogue.lookup(words[0])
    except catalogue.CatalogueError as error:
        print(str(error))
        return 1
    if row is None:
        print("%s is not a voice of Kokoro or Piper. `%s` lists them." % (words[0], as_typed("voice catalogue")))
        return 1
    voice, name = row["id"], row["engine"]
    if row["here"]:
        print("%s is already one of your voices." % engines.label(voice))
        return 0
    if row["terms"] != "open" and not args.yes and not args.dry_run:
        print(terms_notice(row))
        if not sys.stdin.isatty():
            print("Run `%s` to download it all the same." % as_typed("voice add %s --yes" % voice))
            return 1
        try:
            answer = input("Download it? Type yes to go on: ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing was downloaded.")
            return 1
    if not args.dry_run:
        import signal

        def cancel(_signum, _frame):
            raise install.Cancelled("The download was cancelled. Nothing was added.")

        signal.signal(signal.SIGTERM, cancel)
    try:
        if engines.installed(name):
            install.add_voice(voice, dry_run=args.dry_run)
        else:
            if row["terms"] != "open" and args.dry_run:
                print("It would ask first: " + terms_notice(row).split("\n")[0])
            {"kokoro": install.install_kokoro, "piper": install.install_piper}[name](dry_run=args.dry_run, voice=voice)
    except install.SetupError as error:
        print(str(error))
        if not engines.installed(name):
            print("Nothing was installed. Voice Companion keeps using the voices it had.")
        return 1
    if not args.dry_run:
        print("`%s` reads with it; `%s` for one language only." % (
            as_typed("voice " + voice), as_typed("config voice.%s %s" % (row["language"].split("-")[0], voice))))
    return 0


def voice_remove_command(args, words):
    """`vc voice remove ID [--dry-run]`: delete one of the user's voices (install.remove_voice)."""
    from voice_companion import engines
    from voice_companion.engines import install
    if len(words) != 1:
        print("Name one voice: `%s`. `%s` lists yours." % (as_typed("voice remove ID"), as_typed("voice")))
        return 1
    voice = _resolved(words[0])
    if engines.split(voice)[0] not in ("kokoro", "piper"):
        print("%s is not a voice of Kokoro or Piper. `%s` lists your voices." % (words[0], as_typed("voice")))
        return 1
    return install.remove_voice(voice, dry_run=args.dry_run)


VOICE_ACTIONS = {"catalogue": voice_catalogue_command, "add": voice_add_command, "remove": voice_remove_command}


def _no_voice_named(name, problem, typed):
    """Say that no voice is named `name`: list the voices it matches as a filter, or say why none can be used."""
    lines, found = _voice_lines(name.lower())
    if found:
        print("No voice is named %s. These voices match it:" % name)
        for line in lines:
            print(line)
        print("Use one of these names with `%s`." % as_typed(typed))
        return 0
    print(_voice_problem(problem))
    return 1


def speed_command(args):
    """`vc speed` says how fast the voice speaks. `vc speed NUMBER` sets the normal speed, in words a minute.

    `vc speed 1.5x` (1.5× and x1.5 as well) sets a multiple of that normal speed, which `vc faster` and `vc slower`
    step through. A number alone from 0.5 to 4 is that multiple too (`vc speed 1.5`), since words a minute are never
    so few, and a comma may be the decimal mark (`vc speed 1,5x`). The speed a voice is given is the two together
    (see state.speech_rate). A reading that is going on is not touched: it goes on as it was, and what is read next
    takes the new speed, which is how `vc speed NUMBER` has always worked.
    """
    config = vc_state.load_config()
    if args.number is None:
        print(_speed_line(config))
        print("Type `%s` or `%s` to step it, `%s` for a multiple of the normal speed, or `%s` for the normal speed, "
              "from %d to %d words a minute. The default is %d."
              % (as_typed("faster"), as_typed("slower"), as_typed("speed 1.5x"), as_typed("speed NUMBER"),
                 vc_state.MIN_RATE, vc_state.MAX_RATE, vc_state.DEFAULT_CONFIG["rate"]))
        return 0
    typed = _typed_multiple(args.number)
    if vc_state.parse_multiple(typed) is not None:
        multiple = _chosen_multiple(typed)
        if multiple is None:
            print("A multiple of the normal speed is from %s." % _multiple_range())
            return 1
        config = vc_state.save_config({"speed": multiple})
        print("The voice now speaks at %s." % _speed_line(config))
        return 0
    value = _parse_speed(args.number)
    if value is None:
        print("Speed is %s A multiple of it is written 1.5x, from %s." % (_speed_range(), _multiple_range()))
        return 1
    config = vc_state.save_config({"rate": value})
    if config["speed"] == 1:
        print("The voice now speaks %d words a minute." % value)
    else:
        print("The normal speed is now %d words a minute; at %s the voice speaks %d."
              % (value, _times(config["speed"]), vc_state.speech_rate(config)))
    return 0


def step_speed(by):
    """`vc faster` (1) and `vc slower` (-1): the next step of the multiple, which stops at the end of the steps.

    A multiple that `vc speed 3x` set beyond the last step is not the fastest there is, so it is not said to be:
    the stop is the step's, and `vc speed` goes on from there up to the limit.
    """
    config = vc_state.load_config()
    step = vc_state.next_speed(config["speed"], by)
    if step is None:
        last, limit = ((vc_state.SPEED_STEPS[-1], vc_state.MAX_SPEED) if by > 0
                       else (vc_state.SPEED_STEPS[0], vc_state.MIN_SPEED))
        beyond = (config["speed"] - last) * by > 1e-9  # past the last step in this direction
        at_the_limit = (config["speed"] - limit) * by > -1e-9
        if beyond and not at_the_limit:
            print("The voice speaks at %s. `%s` stops at %s; `%s` sets a multiple %s %s." % (
                _speed_line(config), as_typed("faster" if by > 0 else "slower"), _times(last), as_typed("speed Nx"),
                "up to" if by > 0 else "down to", _times(limit)))
        else:
            print("That is already the %s: %s." % ("fastest" if by > 0 else "slowest", _speed_line(config)))
        return 0
    config = vc_state.save_config({"speed": step})
    print("The voice now speaks at %s." % _speed_line(config))
    return 0


# --- settings --------------------------------------------------------------------

def print_config(profile):
    config = vc_state.load_config()
    print(f"voice={voices.label(config.get('voice'))}")
    print(f"rate={config.get('rate')}")
    print("speed=%g" % config.get("speed", 1))
    for language, chosen in sorted((config.get("voices") or {}).items()):
        print(f"voice.{language}={chosen}")
    for language, speed in sorted((config.get("rates") or {}).items()):
        print(f"rate.{language}={speed}")
    for language, chosen in sorted((config.get(OTHERS_VOICES) or {}).items()):
        print(f"{OTHERS_VOICE}.{language}={chosen}")
    for key in BOOL_SETTINGS:
        print(f"{key}={'on' if config.get(key) else 'off'}")
    for key, (_default, kind, _what) in profile.settings.items():
        print(f"{key}={_shown(config.get(key), kind)}")
    return 0


def _shown(value, kind):
    """A front-end's setting as `vc config` prints it: on or off, the phrases with commas between them, or itself."""
    if kind == "switch":
        return "on" if value else "off"
    if kind == vc_state.PHRASES:
        return ", ".join(value or ())
    return value


def _stop_media_helper():
    vc_state.stop_media_helper()


def _either(words):
    """The words as "A", "A or B" or "A, B or C"."""
    return " or ".join(filter(None, [", ".join(words[:-1]), words[-1]]))


def _takes_phrases(key, profile):
    """True when `key`, as typed after `vc config`, names a front-end's setting of phrases."""
    found = profile.settings.get(key.replace("-", "_")) if isinstance(key, str) else None
    return bool(found) and found[1] == vc_state.PHRASES


def set_config(args, profile):
    config = vc_state.load_config()
    if not args.key:
        return print_config(profile)
    key = args.key.replace("-", "_")
    extra = profile.settings.get(key)
    if extra and vc_state.is_choice(extra[1]):
        if args.value is None:
            print(f"{key}={config[key]}")
            return 0
        value = vc_state.as_choice(args.value, extra[1])
        if value is None:
            print(f"{args.key} takes {_either(extra[1])}, not {args.value!r}.")
            return 1
    elif extra and extra[1] == vc_state.PHRASES:
        if args.value is None:
            print(f"{key}={_shown(config[key], extra[1])}")
            return 0
        value = list(vc_state.as_phrases(args.value))  # none at all: the setting reads as its default again
    elif extra and extra[1] != "switch":
        if args.value is None:
            print(f"{key}={config[key]}")
            return 0
        try:
            value = max(int(extra[1]), int(args.value))
        except ValueError:
            print(f"{args.key} must be a number.")
            return 1
    elif key == "rate":
        if args.value is None:
            print(f"rate={config[key]}")
            return 0
        value = _parse_speed(args.value)
        if value is None:
            print("rate must be " + _speed_range())
            return 1
    elif key == "speed":
        # The multiple of the normal speed, written as `vc speed` takes it; a number alone is a multiple here.
        if args.value is None:
            print(f"speed={config[key]}")
            return 0
        value = _chosen_multiple(_typed_multiple(args.value))
        if value is None:
            print("speed must be a multiple of the normal speed, from %s, written 1.5 or 1.5x." % _multiple_range())
            return 1
    elif key.startswith("rate."):
        # A speed for one language: `vc config rate.es 140`.
        language = _language_tag(args.key.split(".", 1)[1])
        if not language:
            print("Name a language by its code, for example rate.ja, rate.es or rate.zh-Hant.")
            return 1
        speeds = dict(config.get("rates") or {})
        if args.value is None:
            print(f"rate.{language}={speeds.get(language, config.get('rate'))}")
            return 0
        value = _parse_speed(args.value)
        if value is None:
            print("rate must be " + _speed_range())
            return 1
        if value == config.get("rate"):
            speeds.pop(language, None)  # the setting's own speed: no line of its own
        else:
            speeds[language] = value
        vc_state.save_config({"rates": speeds})
        print(f"rate.{language}={value}")
        return 0
    elif key.startswith("voice."):
        # A voice for one language: `vc config voice.ja Kyoko`.
        language = _language_tag(args.key.split(".", 1)[1])
        if not language:
            print("Name a language by its code, for example voice.ja, voice.es or voice.zh-Hant.")
            return 1
        chosen = dict(config.get("voices") or {})
        if args.value is None:
            print(f"voice.{language}={chosen.get(language, voices.AUTO)}")
            return 0
        value = args.value.strip()
        if value and value != voices.AUTO:
            ok, problem = voices.check_voice(value, language)
            if not ok:
                print(_spelled(problem) if "`vc " in problem
                      else problem + " Run `%s` to list them." % as_typed("voice " + language))
                return 1
            chosen[language] = value
        else:
            chosen.pop(language, None)
        vc_state.save_config({"voices": chosen})
        print(f"voice.{language}={value or voices.AUTO}")
        return 0
    elif key.startswith(OTHERS_VOICE + "."):
        # The voice of other sessions for one language: `vc config others_voice.es Mónica`, or `auto`.
        language = _language_tag(args.key.split(".", 1)[1])
        if not language:
            print("Name a language by its code, for example others_voice.ja, others_voice.es or others_voice.zh-Hant.")
            return 1
        if args.value is None:
            print(f"{OTHERS_VOICE}.{language}={(config.get(OTHERS_VOICES) or {}).get(language, voices.AUTO)}")
            return 0
        return _others_for_language(language, args.value.strip() or voices.AUTO)
    elif key == OTHERS_VOICE:
        # The voice of other sessions without a language: the one of the voice named (see others_voice_command).
        if args.value is None:
            for language, voice in sorted((config.get(OTHERS_VOICES) or {}).items()):
                print(f"{OTHERS_VOICE}.{language}={voice}")
            return 0
        return others_voice_command(args.value.strip())
    elif key == "voice":
        if args.value is None:
            print(f"{key}={config[key]}")
            return 0
        value = args.value.strip()
        if not value:
            print(f"{key} cannot be empty.")
            return 1
        ok, problem = voices.check_voice(value)
        if not ok:
            print(_voice_problem(problem))
            return 1
    elif key in BOOL_SETTINGS or (extra and extra[1] == "switch"):
        if args.value is None:
            print(f"{key}={'on' if config[key] else 'off'}")
            return 0
        word = args.value.strip().lower()
        if word not in ON_WORDS | OFF_WORDS:
            print(f"{args.key} takes on or off, not {args.value!r}.")
            return 1
        value = word in ON_WORDS
    else:
        names = ", ".join(sorted(k.replace("_", "-") for k in list(BOOL_SETTINGS) + list(profile.settings)
                                 + ["voice", OTHERS_VOICE, "rate", "speed"]))
        print(f"Unknown setting {args.key!r}. Settings: {names}.")
        return 1
    saved = vc_state.save_config({key: value})
    if key == "media_keys" and value is False:
        _stop_media_helper()
    if extra:
        profile.changed(key, saved[key])
    if extra and extra[1] == vc_state.PHRASES:
        print(f"{key}={_shown(saved[key], extra[1])}")  # what counts now: the default, when none was given
        return 0
    print(f"{key}={'on' if value is True else 'off' if value is False else value}")
    return 0


# --- say ---------------------------------------------------------------------------
MAX_SAY_CHARS = 200000
SAY_PATIENCE = 20.0


def _read_command(*commands):
    """The output of the first of `commands` whose program is here, or ""."""
    for command in commands:
        if not shutil.which(command[0]):
            continue
        try:
            done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            continue
        if done.returncode != 0:
            continue  # the tool is here but cannot reach its display: try the next
        return done.stdout.decode("utf-8", "replace")
    return ""


def _clipboard():
    if sys.platform == "darwin":
        return _read_command(["/usr/bin/pbpaste"])
    if sys.platform == "win32":
        return _read_command(["powershell", "-NoProfile", "-Command",
                              "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-Clipboard -Raw"])
    return _read_command(["wl-paste", "--no-newline"], ["xclip", "-o", "-selection", "clipboard"])


def _selection():
    """The text selected in another app: the primary selection on X11 or Wayland."""
    if sys.platform != "linux":
        return ""  # on macOS the Quick Action passes the selection instead
    return _read_command(["wl-paste", "--primary", "--no-newline"],
                         ["xclip", "-o", "-selection", "primary"])


def say_text(args):
    """Read text aloud: the arguments, the clipboard, or standard input."""
    from voice_companion import say
    if args.text:
        source = " ".join(args.text)
    elif args.clipboard:
        source = _clipboard()
    elif args.selection:
        if sys.platform == "win32":
            print("Reading the selection is not on Windows yet. Give the text as an argument, with `--clipboard`, or pipe it in.")
            return 0
        source = _selection()
        if not source.strip():
            print("Nothing is selected, or no selection tool is installed "
                  "(wl-clipboard for Wayland, xclip for X11).")
            return 1
    elif not sys.stdin.isatty():
        source = sys.stdin.read(MAX_SAY_CHARS + 1)
    else:
        print("Give the text to read: `%s`, `%s`, or pipe it in." % (as_typed('say "some text"'),
                                                                    as_typed("say --clipboard")))
        return 1
    # A reading of another version of Voice Companion may still be going. Wait
    # a little for it to finish, not for as long as it takes.
    client.PATIENCE = min(client.PATIENCE or SAY_PATIENCE, SAY_PATIENCE)
    ok, message = say.read_aloud(source[:MAX_SAY_CHARS], now=args.now)
    print(_spelled(message))
    return 0 if ok else 1


# --- checks ------------------------------------------------------------------------

def test_voice(args):
    """Speak one sentence through the whole pipeline and report what happened."""
    if vc_state.is_disabled():
        print("Voice Companion is off. Run `%s` first." % as_typed("on"))
        return 1
    config = vc_state.load_config()
    session = "vc-test"
    source = " ".join(args.text) if args.text else words.say("test.sound")
    language, voice_language = prepare.languages_of(source, config)
    from voice_companion import say
    silent = say.silent_reason(config, voice_language)
    if silent:
        print(_spelled(silent))
        print("Test sentence was not played.")
        return 1
    text = prepare.prepare(source, language, voice_language, config)
    result = client.enqueue(session, text, "test-%d" % int(time.time()), config.get("voice"),
                            vc_state.speech_rate(config), language=voice_language)
    if not result.get("ok"):
        print("Could not start playback: %s" % result.get("error", "unknown error"))
        return 1
    if result.get("voice") == "elsewhere":
        # One voice at a time: the sentence waits for the reading that sounds, and is said after it.
        try:
            client.command(session, "retire")
        except (OSError, ValueError):
            pass
        print("Another reading has the voice. The test sentence is said when that reading ends or is paused.")
        return 0
    outcome, problem = "unknown", None
    # A front-end that someone waits for sets client.PATIENCE: it cannot wait a minute.
    quick = client.PATIENCE is not None
    deadline = time.time() + (3.0 if quick else 60)
    while time.time() < deadline:
        time.sleep(0.2)
        try:
            history = client.command(session, "history").get("history", [])
            status = client.command(session, "status")
        except (OSError, ValueError):
            break
        problem = _describe_error(status.get("error"))
        if history and history[-1].get("status") not in ("queued", "playing"):
            outcome = history[-1].get("status")
            break
    try:
        # Not finished yet: let it finish, then go.
        client.command(session, "retire" if outcome == "unknown" else "shutdown")
    except (OSError, ValueError):
        pass
    print("voice: %s" % voices.label(voices.resolve_voice(config.get("voice"), voice_language, config.get("voices")), voice_language))
    if problem:
        print(problem)
    if outcome == "unknown" and quick and not problem:
        print("The test sentence is playing.")
        return 0
    if outcome == "played":
        print("Test sentence %s." % ("played with the fallback voice" if problem else "played"))
        return 0
    print("Test sentence was not played (status: %s)." % outcome)
    from voice_companion.engines import sound
    playable, what, fix = sound.check()
    if not playable:  # the usual reason on Linux: say it, and what to do
        print("%s %s" % (what, fix))
    return 1


def _microphone_notes():
    """Lines for `vc doctor` about the microphone: the rule, whether it can be read, who has it now."""
    from voice_companion import microphone
    print("info     speech stops while a microphone is in use")
    watching = microphone.Microphone()
    if watching.reader.snapshot() is None:
        print("info     the microphone cannot be read on this machine, so speech is never held")
        return
    users = frozenset()
    for attempt in range(microphone.DICTATION_POLLS + 2):
        users = watching.look()
        if users or not watching.details.get("dictation_flag"):
            break
        time.sleep(microphone.POLL_SECONDS)  # the built-in dictation needs a few looks to be told from our own voice
    if users:
        print("info     a microphone is in use now: %s" % ", ".join(watching.names(users)))
    else:
        print("info     no microphone is in use")
    for session in client.live_sessions():
        try:
            answer = client.command(session, "status")
        except (OSError, ValueError):
            continue
        if answer.get("held"):
            print("info     speech is held in session %s: %s" % (session, ", ".join(answer.get("held_by") or [])))


def doctor(args, profile):
    """Check the pieces Voice Companion needs and say how to fix what is missing."""
    problems = 0

    def line(ok, text, fix=None):
        nonlocal problems
        print(("ok       " if ok else "PROBLEM  ") + text)
        if not ok:
            problems += 1
            if fix:
                print("         " + fix)

    line(sys.version_info >= (3, 8), "Python %d.%d at %s" % (sys.version_info[0], sys.version_info[1], sys.executable),
         "Python 3.8 or newer is needed.")
    pyobjc = False
    windows = False
    if sys.platform == "darwin":
        line(os.access("/usr/bin/say", os.X_OK), "macOS `say` command", "Voice Companion needs macOS.")
        try:
            import AVFoundation  # noqa: F401
            import MediaPlayer  # noqa: F401
            pyobjc = True
        except Exception:
            pyobjc = False
        line(pyobjc, "PyObjC (Siri voices and the media keys)",
             "Optional. Without it, system voices still work. Add it with: " + as_typed("setup"))
    else:
        from voice_companion import engines as _engines
        have = [name for name in _engines.AUTO_ENGINES if _engines.installed(name)]
        windows = sys.platform == "win32" and bool(voices.installed())
        if windows and not have:
            # Windows's own voices are the speech engine a fresh PC starts with; Piper is an addition.
            line(True, "a speech engine is installed: Windows's own voices")
        else:
            line(bool(have), "a speech engine is installed",
                 "Install one with `%s`, `%s` or `%s`." % (
                     as_typed("setup piper"), as_typed("setup kokoro"), as_typed("setup espeak")))
        if sys.platform in ("linux", "win32"):
            from voice_companion.engines import sound
            playable, what, fix = sound.check()
            if playable and not what and sys.platform == "win32" and not windows:
                # No engine and no Windows voice either: there is nothing yet that could prove the sound output.
                print("info     sound cannot be checked until a voice is installed: "
                      "the engine's first test proves the output")
            elif playable:
                if not what and windows:
                    what = "through Windows's own voices"
                print("ok       sound can be played%s" % (" " + what if what else ""))
            else:
                line(False, what, fix)
    config = vc_state.load_config()
    ok, problem = voices.check_voice(config.get("voice"))
    line(ok, "voice: %s" % voices.label(config.get("voice")),
         _spelled(problem) + " Set another with `%s`." % as_typed("voice"))
    for language, others in sorted((config.get(OTHERS_VOICES) or {}).items()):
        ok, problem = voices.check_voice(others, language)
        line(ok, "voice of other sessions in %s: %s" % (language, voices.label(others)),
             _spelled(problem) + " Set another with `%s`, or `%s`." % (as_typed("voice others NAME"),
                                                                       as_typed("voice others %s auto" % language)))
    if sys.platform == "win32":
        # Which Windows voice each language gets, and that Piper would sound better: as `vc voice` says.
        print("info     the voice each language gets:")
        for row in _voice_ladder_lines(config):
            print("info     " + row)
    try:
        vc_state.ensure_dirs()
        writable = os.access(vc_state.VC_HOME, os.W_OK)
    except OSError:
        writable = False
    line(writable, "state folder %s" % vc_state.VC_HOME, "The folder must be writable.")
    disabled = vc_state.is_disabled()
    line(not disabled, "the voice is switched off" if disabled else "the voice is switched on",
         "Run `%s`." % as_typed("on"))
    _microphone_notes()
    for ok, text, fix in profile.checks(args):
        if ok is None:
            print("info     " + text)
        else:
            line(ok, text, fix)
    from voice_companion import engines
    for name, engine in sorted(engines.ENGINES.items()):
        if name == "fake":
            continue
        wanted = [value for value in [config.get("voice")] + list((config.get(OTHERS_VOICES) or {}).values())
                  + list((config.get("voices") or {}).values()) if engines.split(value)[0] == name]
        if engines.installed(name):
            state_word = "running" if engines.running(name) else "starts with the next reading"
            print("info     %s engine: installed, %s" % (engine["title"], state_word))
        elif wanted:
            line(False, "%s engine for the voice %s" % (engine["title"], wanted[0]),
                 "It is not installed, so another voice is used. Run `%s`." % as_typed("setup " + name))
        elif sys.platform == "darwin":
            print("info     %s engine: not installed (optional: %s)" % (engine["title"], as_typed("setup " + name)))
        else:
            print("info     %s engine: not installed (%s)" % (engine["title"], as_typed("setup " + name)))
    if sys.platform == "darwin":
        from voice_companion import quick_action
        print("info     Quick Action for selected text: %s" % (
            "installed" if quick_action.installed() else "not installed (optional: %s)" % as_typed("setup quick-action")))
    print("info     engine copy: version %s, protocol %d, in %s" % (__version__, protocol.CONTROL, vc_state.ENGINE_ROOT))
    print("info     the shared `vc` command runs: %s" % (vc_state.answering_root() or "nothing; no copy is recorded"))
    live = client.live_sessions()
    print("info     playback controllers running: %d" % len(live))
    for session in live:
        try:
            error = _live_error(session, client.command(session, "status"))
        except (OSError, ValueError):
            continue
        if error:  # a speech that failed is a problem, whatever else is in order
            line(False, _describe_error(error), "Run `%s` to try again." % as_typed("test"))
    if sys.platform == "win32":
        from voice_companion import hotkeys_windows
        if config.get("media_keys", True):
            helper = vc_state.media_helper_pid() is not None
            print("info     key helper: %s" % ("running" if helper else "starts with the next reading"))
            print("info     shortcuts: %s" % hotkeys_windows.summary())
        else:
            print("info     shortcuts: off (the media-keys setting)")
        # Not ours on Windows: the hardware media keys stay with Windows's own media controls, whatever the
        # shortcut setting says, so they are never taken from a player the user started.
        print("info     media keys: left to Windows's own media controls, so they are never taken from another player")
    elif config.get("media_keys", True) and pyobjc:
        helper = vc_state.media_helper_pid() is not None
        print("info     media-key helper: %s" % ("running" if helper else "starts with the next reading"))
    elif sys.platform != "darwin" and config.get("media_keys", True):
        helper = vc_state.media_helper_pid() is not None
        print("info     media-key helper (MPRIS): %s" % (
            "running" if helper else "starts with the next reading"))
    try:
        with open(vc_state.LOG, "r", encoding="utf-8", errors="replace") as handle:
            failures = [row.rstrip() for row in handle if " SPEECH failed " in row]
        if failures:
            print("info     last speech failure: %s" % failures[-1][:200])
    except OSError:
        pass
    print("No problems found." if not problems else "%d problem(s) found." % problems)
    return 0 if not problems else 1


# --- setup ---------------------------------------------------------------------------
# Siri voices and the media keys need PyObjC, which macOS does not ship. Setup
# puts it in an environment of our own, so nothing else on the Mac changes.
PYOBJC_PACKAGES = ("pyobjc-framework-AVFoundation", "pyobjc-framework-MediaPlayer")
PYOBJC_CHECK = "import AVFoundation, MediaPlayer, AppKit"


def _has_pyobjc(python):
    try:
        return subprocess.run([python, "-c", PYOBJC_CHECK], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _base_python():
    """The interpreter to build the environment from: never the environment's own."""
    if sys.platform != "darwin":
        if os.access("/usr/bin/python3", os.X_OK):
            return "/usr/bin/python3"
    elif os.access("/usr/bin/python3", os.X_OK):
        try:
            tools = subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True, timeout=10)
            if tools.returncode == 0:
                return "/usr/bin/python3"
        except (OSError, subprocess.SubprocessError):
            pass
    inside = os.path.realpath(vc_state.VENV) + os.sep
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        candidate = os.path.join(folder, "python3")
        if os.access(candidate, os.X_OK) and not os.path.realpath(candidate).startswith(inside):
            return candidate
    return None


def _restart_helpers():
    """Helpers keep the interpreter they started with; let them start again."""
    client.retire_all()
    _stop_media_helper()


def setup_engine(args):
    """Install or remove an optional speech engine."""
    from voice_companion import engines
    from voice_companion.engines import install
    name = args.target
    if name not in engines.ENGINES or name == "fake":
        known = ["setup", "setup quick-action", "setup reader"] + ["setup " + n for n in sorted(engines.ENGINES)
                                                                   if n != "fake"]
        print(_spelled("`vc setup %s` is not known. Use %s." % (name, _either(["`vc %s`" % n for n in known]))))
        return 1
    if args.remove:
        return install.remove(name, dry_run=args.dry_run)
    if engines.installed(name) and not args.force and not args.dry_run:
        print("%s is already installed. `%s` adds a voice, and `%s` installs it again." % (
            engines.ENGINES[name]["title"], as_typed("voice add ID"), as_typed("setup %s --force" % name)))
        return 0
    recipes = {"kokoro": install.install_kokoro, "piper": install.install_piper,
               "espeak": install.install_espeak}
    recipe = recipes.get(name)
    if recipe is None:
        print("%s cannot be installed on this machine." % engines.ENGINES[name]["title"])
        return 1
    try:
        recipe(dry_run=args.dry_run)
    except install.SetupError as error:
        print(str(error))
        print("Nothing was installed. Voice Companion keeps using the voices it had.")
        return 1
    if args.dry_run:
        return 0
    chosen = engines.default_voice(name, "en")
    if (vc_state.load_config().get("voice") or voices.AUTO) == voices.AUTO and chosen:
        vc_state.save_config({"voice": chosen})
        print("English text is now read by %s." % voices.label(chosen))
    print("`%s` lists the voices you can add, and `%s` adds one." % (as_typed("voice catalogue " + name),
                                                                   as_typed("voice add ID")))
    if sys.platform == "darwin":
        print("`%s` goes back to your Mac's own voices." % as_typed("voice auto"))
    else:
        print("`%s` picks the best installed engine again." % as_typed("voice auto"))
    return 0


QUICK_ACTION_TARGETS = ("quick-action", "service")


def setup_quick_action(args):
    """Install or remove the Quick Action that reads selected text in any app."""
    if sys.platform == "win32":
        print("The Quick Action is not on Windows yet.")
        return 0
    if sys.platform != "darwin":
        print("The Quick Action uses the macOS Services menu, so it is macOS-only.")
        print("On Linux, bind a key to a command that pipes the selection to `vc say --now`, "
              "for example: wl-paste --primary | vc say --now")
        return 1
    from voice_companion import quick_action
    if args.remove:
        if args.dry_run:
            print("Would remove %s." % quick_action.path())
            return 0
        print("Removed the Quick Action." if quick_action.remove() else "The Quick Action is not installed.")
        return 0
    if args.dry_run:
        print("Would write %s" % quick_action.path())
        print("It runs: %s" % quick_action.command())
        return 0
    try:
        bundle = quick_action.install()
    except OSError as error:
        print("Could not install the Quick Action: %s" % error)
        return 1
    print("Installed %s" % bundle)
    print("Select text in any app, then choose Services, %s." % quick_action.NAME)
    print("Give it a key in System Settings, Keyboard, Keyboard Shortcuts, Services, Text.")
    print("A new Quick Action can take a minute, or a restart of the app, to show up.")
    return 0


READER_URL = "https://github.com/BeardBourne/voice-companion-desktop-app"
READER_CLONE_SECONDS = 300  # the longest the download of the app's repository may take
READER_FOLDER = "reader-app"  # under the home folder: where the app's repository is kept (see setup_reader)


def setup_reader(args):
    """Install the Mac app that reads what you select: fetch its repository to a folder of its own, run its install.sh.

    The repository is kept in READER_FOLDER under the home folder, and replaced on each run, not fetched to a
    temporary folder: what install.sh prints afterwards, `git pull` and `./install.sh` to update the app and
    `./uninstall.sh` to remove it, is about the folder it ran in, and must name one that is still there. A fetch
    that fails leaves the copy there was. The repository is private for now, so the clone uses the user's own
    git access and never asks for a password. install.sh gets `--yes` (it asks nothing), and `--app-dir` and
    `--no-launch` when they were given; VC_HOME is as it is. Its exit status is ours: 0 done, 1 failed.
    An option the command line does not take is refused before this runs, with status 1, so install.sh
    never gets one.
    """
    if sys.platform != "darwin":
        print("The reader app is for the Mac, so `%s` does nothing here." % as_typed("setup reader"))
        return 1
    if args.remove or args.force:
        print("`%s` installs the app and takes no `%s`." % (as_typed("setup reader"),
                                                             "--remove" if args.remove else "--force"))
        return 1
    options = ["--yes"]
    if args.app_dir:
        options += ["--app-dir", os.path.abspath(os.path.expanduser(args.app_dir))]  # install.sh runs in another folder
    if args.no_launch:
        options.append("--no-launch")
    folder = os.path.join(vc_state.VC_HOME, READER_FOLDER)
    if args.dry_run:
        print("Would fetch the reader app into %s and run: sh install.sh %s" % (folder, " ".join(options)))
        return 0
    fresh = folder + ".new"  # fetched beside the copy there was, which goes only when this one is whole
    shutil.rmtree(fresh, ignore_errors=True)
    try:
        fetched = subprocess.run(
            ["git", "clone", "--quiet", "--depth", "1", READER_URL, fresh], stdin=subprocess.DEVNULL,
            env=dict(os.environ, GIT_TERMINAL_PROMPT="0"), timeout=READER_CLONE_SECONDS).returncode == 0
    except OSError:
        print("Fetching the reader app needs git, which was not found.")
        return 1
    except subprocess.TimeoutExpired:
        fetched = False
    if not fetched or not os.path.isfile(os.path.join(fresh, "install.sh")):
        shutil.rmtree(fresh, ignore_errors=True)
        print("The reader app could not be fetched. It is not public yet, so only people the developer has "
              "given access to can install it. Nothing was changed.")
        return 1
    try:
        shutil.rmtree(folder, ignore_errors=True)
        os.replace(fresh, folder)
    except OSError as error:
        shutil.rmtree(fresh, ignore_errors=True)
        print("The reader app could not be put in %s: %s" % (folder, error.strerror or error))
        return 1
    status = subprocess.run(["sh", "install.sh"] + options, cwd=folder).returncode
    if status == 0:
        print("The app's repository is kept in %s: update the app with `git pull` and `./install.sh` there, "
              "remove it with `./uninstall.sh`." % folder)
    return status if status >= 0 else 1  # a script that a signal ended has failed


def setup(args):
    target = getattr(args, "target", None)
    if target == "reader":
        return setup_reader(args)
    if getattr(args, "app_dir", None) or getattr(args, "no_launch", False):
        print("`--app-dir` and `--no-launch` are for `%s`." % as_typed("setup reader"))
        return 1
    if target in QUICK_ACTION_TARGETS:
        return setup_quick_action(args)
    if target:
        return setup_engine(args)
    if sys.platform == "win32":
        print("Siri voices and the media keys are macOS-only; here a speech engine reads the text.")
        print("Install Piper with `%s`." % as_typed("setup piper"))
        return 0
    if sys.platform != "darwin":
        print("Siri voices and the media keys are macOS-only; here a speech engine reads the text.")
        print("Install one with `%s`, `%s` or `%s`." % (
            as_typed("setup piper"), as_typed("setup kokoro"), as_typed("setup espeak")))
        return 0
    venv = vc_state.VENV
    venv_python = os.path.join(venv, "bin", "python3")
    if args.remove:
        if not os.path.isdir(venv):
            print("There is no private environment to remove.")
            return 0
        if args.dry_run:
            print(f"Would remove {venv}.")
            return 0
        shutil.rmtree(venv, ignore_errors=True)
        _restart_helpers()
        print(f"Removed {venv}. Voice Companion uses the system Python again.")
        return 0
    base = _base_python()
    if not base:
        print("No Python 3 was found. Install the Command Line Tools with: xcode-select --install")
        return 1
    if not args.force:
        current = venv_python if os.access(venv_python, os.X_OK) else base
        if _has_pyobjc(current):
            print("Siri voices and the media keys are already available; nothing to set up.")
            return 0
    steps = (
        [base, "-m", "venv", "--clear", venv],
        # Prebuilt packages only: without this, pip may pick a newer release
        # that has no build for this Python and try to compile it.
        [venv_python, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
         "--only-binary", ":all:", *PYOBJC_PACKAGES],
    )
    print(f"Making a private Python environment in {venv}")
    print("and downloading PyObjC from PyPI into it. Nothing outside that folder changes.")
    if args.dry_run:
        for step in steps:
            print("would run: " + " ".join(step))
        return 0
    vc_state.ensure_dirs()
    # An environment that works is set aside, not thrown away: if the new one
    # cannot be made (no network, say), the old one comes back.
    kept = venv + ".before"
    had = os.path.isdir(venv)
    if had:
        shutil.rmtree(kept, ignore_errors=True)
        os.rename(venv, kept)

    def undo():
        # A half-made environment would be picked up and fail on every reading.
        shutil.rmtree(venv, ignore_errors=True)
        if had:
            os.rename(kept, venv)

    for step in steps:
        try:
            done = subprocess.run(step, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900)
        except (OSError, subprocess.SubprocessError) as error:
            done = None
            problem = str(error)
        else:
            problem = (done.stderr or done.stdout or "").strip()
        if done is None or done.returncode != 0:
            undo()
            print("Setup failed while running: " + " ".join(step[:4]) + " ...")
            for row in problem.splitlines()[-6:]:
                print("  " + row)
            print("Nothing was changed. Voice Companion keeps using %s." % (
                "the environment it had" if had else "the system voices"))
            return 1
    if not _has_pyobjc(venv_python):
        undo()
        print("Setup finished but PyObjC does not load. Nothing was changed.")
        return 1
    shutil.rmtree(kept, ignore_errors=True)
    _restart_helpers()
    print("Done. Siri voices and the media keys are available from the next reading.")
    print("Run `%s` to see the voice each language gets." % as_typed("voice"))
    return 0


# --- entry ---------------------------------------------------------------------------

HELPERS_PATIENCE = 5.0


def helpers_command(args):
    """Ask the helpers of one copy, or of every copy, to finish and leave, or to stop at once.

    Installers use this before they replace or remove a copy of the engine:
    controllers, engine servers and the media-key helper keep running the code
    they started with. With --root, helpers that run another copy are left alone.
    """
    root = os.path.abspath(args.root) if args.root else None
    if args.action == "stop":
        found = _running_helpers(root)
        # Stopped, and gone before this returns: a controller that is still
        # shutting down would write into a folder that is about to be removed.
        client.shutdown_all(only_root=root, wait=HELPERS_PATIENCE)
    else:
        client.retire_all(only_root=root)
    vc_state.stop_media_helper(only_root=root, wait=HELPERS_PATIENCE if args.action == "stop" else 0.0)
    if args.action == "stop":
        print(_stopped(*found))
    return 0


def _running_helpers(root=None):
    """(playback controllers, engine servers, whether the media-key helper) that run now, of the copy in `root` or of all."""
    from voice_companion import engines
    controllers = len(client.controllers(root))
    servers = [engines.ENGINES[name]["title"] for name in engines.live()
               if root is None or vc_state.same_folder((engines.ping(name) or {}).get("root"), root)]
    helper = vc_state.media_helper_pid() is not None and (
        root is None or vc_state.same_folder(vc_state.read_json(vc_state.MEDIA_READY).get("root"), root))
    return controllers, servers, helper


def _stopped(controllers, servers, helper):
    """One line that says what `helpers stop` ended."""
    parts = []
    if controllers:
        parts.append("%d playback controller%s" % (controllers, "" if controllers == 1 else "s"))
    parts += ["the %s voice server" % title for title in servers]
    if helper:
        parts.append("the media-key helper")
    if not parts:
        return "Nothing of Voice Companion was running."
    return "Stopped %s." % (" and ".join(filter(None, [", ".join(parts[:-1]), parts[-1]])))


def turn_off():
    """The master switch, off: nothing is read from now on, and every controller is told. A front end may add to this.

    With a controller listening, it says "VC off." and turns the switch off itself (the switch
    must be heard); the switch here is the fallback for when nothing can announce it. A controller
    of another version is only ended, so its answer does not count as an announcement.

    One controller says the line, the one that is sounding first: it takes the voice for it. The
    others are only told to stop, so the line is heard once and nothing waits behind it."""
    live = list(client.live_sessions())
    sounds = sounding.holder()
    live.sort(key=lambda session: session != sounds)  # the one that sounds says it
    announced = False
    for session in live:
        try:
            answer = client.command(session, "interrupt" if announced else "off")
            announced = announced or bool(isinstance(answer, dict) and answer.get("ok") and not answer.get("foreign"))
        except (OSError, ValueError):
            pass
    if not announced:
        vc_state.set_disabled(True)
    print("Voice Companion is off.")
    return 0


def state_command(args):
    """`vc state`: what the voice is doing now, in one sentence; with --json, as one object.

    For a program that shows it, such as a menu: the object is that of sounding.now, and the
    sentence is the one in it. Nothing is said aloud, and no controller is started or asked."""
    found = sounding.now()
    print(json.dumps(found) if args.json else found["sentence"])
    return 0


def keys_command(args):
    """Which session the media keys act on: pinned with --session, released with --last, shown alone.

    What it says is what the keys do (sounding.key_session): the session that is read, or whose reading
    is paused, comes before the session they are pinned to, and that before the session that read last.
    """
    if getattr(args, "last", False):
        vc_state.set_keys_pin(None)
        print("The keys follow the last reading.")
        return 0
    name = getattr(args, "session", None)
    if name:
        vc_state.set_keys_pin(name)
    pinned, acting = vc_state.keys_pin(), sounding.key_session()
    if name:
        if acting in (None, pinned):
            print("The keys act on %s." % pinned)
        else:
            print("The keys act on %s once %s is no longer read or paused." % (pinned, acting))
    elif pinned and acting in (None, pinned):
        print("The keys act on %s (pinned)." % pinned)
    elif pinned:
        print("The keys act on %s while it is read or paused, then on %s (pinned)." % (acting, pinned))
    elif acting:
        print("The keys follow the last reading; now that is %s." % acting)
    else:
        print("The keys follow the last reading.")
    return 0


# Said by `vc on` when the switch is on but the controller did not turn it on itself: it did not answer in time, or
# could not take the command.
ON_UNHEARD = "Voice Companion is on. Playback did not answer in time, so you may not hear \"VC on.\""


def turn_on(args):
    """The master switch, on: what comes is read again, and the controller of the session with the
    voice says "Voice on."; one is started when none listens, so the switch is heard.

    The controller's own on() turns the switch on, then says "VC on.", so the switch is not set here
    while it can. When it does not take the command in time (a new controller lists the voices
    before its first reading, which takes seconds on a busy machine), or cannot take it, the switch
    is turned on here, so `vc on` never leaves the voice off, and the line says the words may not be
    heard. A controller that gets to the command later finds the switch on and only plays what waits."""
    session = _session(args) or vc_state.current_session() or "vc-say"
    try:
        client.ensure_controller(session)
    except (OSError, ValueError):
        pass
    asked = False
    if client.is_available(session):
        asked = True
        try:
            client.command(session, "on", timeout=client.switch_timeout())
        except (OSError, ValueError):
            pass
    if vc_state.is_disabled():
        vc_state.set_disabled(False)
        if asked:
            print(ON_UNHEARD)
            return 0
    print("Voice Companion is on.")
    return 0


# What a typed key command says to the controller. The words on the right are the protocol's, which
# the media-key helper and every other version of the controller share.
CONTROLS = {"play": "resume", "pause": "pause", "stop": "interrupt", "previous": "previous", "next": "next"}


class _Refused(Exception):
    """A command line the parser cannot take, as argparse words it."""


class _Parser(argparse.ArgumentParser):
    """A parser that never prints its usage: a line it cannot take is answered in one line (see _refusal).

    Its sub-commands have no -h of their own either. `-h` and `--help` are `vc help` wherever they are (main), and
    argparse would take a shortened form, such as `--he`, for its own help and print the usage.
    """

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("add_help", False)
        super().__init__(*args, **kwargs)

    def error(self, message):
        raise _Refused(message)


def build_parser(profile=None):
    """The parser of the `vc` command and its table of sub-commands, with a front-end's own added."""
    profile = profile or Profile()
    parser = _Parser(prog="vc", description=__doc__)  # `vc help` is the help
    parser.add_argument("--session", default=None, help="act on this session instead of the one that has the voice")
    sub = parser.add_subparsers(dest="command")  # no command at all is the state

    for name in ("on", "off", "help", "doctor", "mcp", "bridge") + tuple(CONTROLS):
        sub.add_parser(name)
    for name in ("faster", "slower"):
        sub.add_parser(name)

    config = sub.add_parser("config")
    config.add_argument("key", nargs="?")
    config.add_argument("value", nargs="?")

    voice_parser = sub.add_parser("voice")
    voice_parser.add_argument("name", nargs="*", help="the voice to use; the voices are listed when left out")
    voice_parser.add_argument("--json", action="store_true", help="what a voice menu shows, as one JSON object")
    voice_parser.add_argument("--yes", action="store_true",
                              help="for `voice add`: download a voice whose terms are not known as open without asking")
    voice_parser.add_argument("--dry-run", action="store_true", help="for `voice add` and `voice remove`: say what would be done")

    speed_parser = sub.add_parser("speed")
    speed_parser.add_argument("number", nargs="?", help="words a minute, or a multiple of that such as 1.5x")

    test_parser = sub.add_parser("test")
    test_parser.add_argument("text", nargs="*")

    say_parser = sub.add_parser("say")
    say_parser.add_argument("text", nargs="*", help="the text to read; standard input when left out")
    say_parser.add_argument("--clipboard", action="store_true", help="read what is on the clipboard")
    say_parser.add_argument("--selection", action="store_true",
                            help="read the text selected in another app (Linux)")
    say_parser.add_argument("--now", action="store_true", help="stop what is being read and read this at once")

    setup_parser = sub.add_parser("setup")
    setup_parser.add_argument("target", nargs="?", help="an optional engine to install, for example kokoro")
    setup_parser.add_argument("--remove", action="store_true",
                              help="remove what it set up: an engine with its files, server and the settings that "
                                   "name its voices; the Quick Action; or, with no target, the private environment")
    setup_parser.add_argument("--force", action="store_true", help="rebuild it even if PyObjC already loads")
    setup_parser.add_argument("--dry-run", action="store_true", help="show what would run")
    setup_parser.add_argument("--app-dir", default=None, metavar="DIR", help="for `setup reader`: where the app goes")
    setup_parser.add_argument("--no-launch", action="store_true", help="for `setup reader`: do not start the app")

    keys_parser = sub.add_parser("keys")
    keys_parser.add_argument("--session", default=None, help="pin the media keys to this session")
    keys_parser.add_argument("--last", action="store_true", help="let the keys follow the last reading again")

    state_parser = sub.add_parser("state")
    state_parser.add_argument("--json", action="store_true", help="the whole state as one JSON object")

    helpers_parser = sub.add_parser("helpers")
    helpers_parser.add_argument("action", choices=("retire", "stop"))
    helpers_parser.add_argument("--root", default=None, help="only helpers that run the copy of the engine in this folder")

    profile.add_parsers(sub)
    return parser, sub


def command_names(profile=None, hidden=False):
    """The commands there are, in the order they were added; with `hidden`, the ones `vc help` leaves out."""
    _parser, sub = build_parser(profile)
    return [name for name in sub.choices if (name in HIDDEN) == hidden]


def _command_word(argv):
    """The command typed in `argv`: the first word that is no option and no option's value."""
    skip = False
    for word in argv:
        if skip:
            skip = False
        elif word == "--session":
            skip = True
        elif not word.startswith("-"):
            return word
    return None


def _typed_words(argv):
    """The words of `argv` as the user typed them: without `--session` and its value, which a front end adds."""
    typed, skip = [], False
    for word in argv:
        if skip:
            skip = False
        elif word == "--session":
            skip = True
        else:
            typed.append(word)
    return typed


# The word argparse names when a word is not one a command takes: "argument state: invalid choice: 'maybe' ...".
_CHOICE = re.compile(r"invalid choice: ('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")")


def _not_taken(message, rest):
    """The words a command does not take, from argparse's message: the choice it refused; for a word that is
    missing, none; else all the words after the command."""
    found = _CHOICE.search(message)
    if found:
        try:
            return [str(ast.literal_eval(found.group(1)))]
        except (ValueError, SyntaxError):
            pass
    if "required" in message or "expected" in message:
        return []
    return rest


def _refusal(argv, sub, message="", extra=()):
    """One short line for a command line that cannot be run as typed, in place of argparse's usage and error.

    `extra` holds the words left over once the command took what it takes, which are the ones named: "`speed` does
    not take `now`." Otherwise argparse's `message` says what is wrong.
    """
    typed = _typed_words(argv)
    word = _command_word(argv)
    where = "Type `%s` for the commands." % as_typed("help")
    if word not in sub.choices:
        return "`%s` is not a command. %s" % (" ".join(typed), where) if typed else "That is not a command. " + where
    rest = typed[typed.index(word) + 1:] if word in typed else []
    takes = [action for action in sub.choices[word]._actions if not isinstance(action, argparse._HelpAction)]
    if not takes:
        return "`%s` takes nothing after it. %s" % (word, where)
    wrong = list(extra) or _not_taken(message, rest)
    if wrong:
        return "`%s` does not take `%s`. %s" % (word, " ".join(wrong), where)
    return "`%s` needs more after it. %s" % (word, where)


def _control(args, cmd):
    """A key typed as a command: send it to the controller of the session and say what came of it."""
    if vc_state.is_disabled():
        print(_switched_off())  # nothing plays while the voice is off, and a key would only say "disabled"
        return 1
    # Next with nothing newer says where things stand, so it needs a controller. One started now lists the voices
    # and loads what it reads with before it answers, seconds on a busy machine: it is waited for as `vc on` waits.
    started = cmd == "next" and _start_for_next(args)
    session = _need_session(args)
    if not session:
        return 1
    timeout = client.switch_timeout() if started else 2.0
    try:
        if cmd in ("previous", "next"):
            # Bound to a key, this runs once per press; the controller makes a
            # paragraph step of two quick presses, so it needs the moment of each.
            result = client.command(session, CONTROLS[cmd], timeout=timeout, at=STARTED)
        else:
            result = client.command(session, CONTROLS[cmd], timeout=timeout)
    except (OSError, ValueError):
        print("Playback did not answer in time. Try again in a moment.")
        return 1
    if not result.get("ok"):
        print(_failed(result, "command failed"))
        return 1
    if cmd == "play":
        print("Playing." if result.get("playing") else "Nothing to play.")
    elif cmd == "pause":
        print("Paused." if result.get("paused") else "Nothing is playing.")
    elif cmd == "stop":
        print("Stopped. What comes next will play.")
    else:
        current = result.get("current")
        if result.get("standing"):
            print(result["standing"])  # nothing was newer: where things stand, as the voice says it
        elif current and result.get("sentences"):
            print(f"Sentence {result.get('sentence', 0) + 1} of {result.get('sentences')}: {current.get('title')}")
        else:
            print("Nothing is playing.")
    return 0


def main(argv=None, profile=None):
    global TERMINAL
    platforms.utf8_stdio()
    profile = profile or Profile()
    if TYPED == "vc":
        TERMINAL = _terminal_command()
    vc_state.add_settings({key: (default, kind) for key, (default, kind, _what) in profile.settings.items()})
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["media"]:
        # Not for people: the Now Playing app starts its helper this way.
        if sys.platform == "win32":
            from voice_companion import media_windows
            return media_windows.main(argv[1:])
        if sys.platform == "darwin":
            from voice_companion import media
            return media.main(argv[1:])
        from voice_companion import media_linux
        return media_linux.main(argv[1:])
    if "-h" in argv or "--help" in argv:
        # Anywhere, as after the `--session` a front end puts first: the help is `vc help`, never argparse's usage.
        print(help_text(profile))
        return 0
    parser, sub = build_parser(profile)
    word = _command_word(argv)
    if word is not None and word not in sub.choices:
        print("`%s` is not a command. Type `%s` for the commands." % (word, as_typed("help")))
        return 1
    try:
        args, extra = parser.parse_known_args(argv)
    except _Refused as refused:
        print(_refusal(argv, sub, message=str(refused)))
        return 1
    if extra and args.command == "config" and _takes_phrases(args.key, profile):
        # A list typed without quotes, `vc config confirm-words yes, sure`, comes as several words: they are its value.
        args.value, extra = " ".join(word for word in [args.value] + extra if word), []
    if extra:
        print(_refusal(argv, sub, extra=extra))  # words after a command that it does not take
        return 1
    cmd = args.command

    if cmd is None:
        return show_state(args, profile)
    if cmd in profile.commands:
        return profile.commands[cmd](args)
    if cmd == "help":
        print(help_text(profile))
        return 0
    if cmd == "voice":
        return voice_command(args)
    if cmd == "speed":
        return speed_command(args)
    if cmd in ("faster", "slower"):
        return step_speed(1 if cmd == "faster" else -1)
    if cmd == "config":
        return set_config(args, profile)
    if cmd == "helpers":
        return helpers_command(args)
    if cmd == "keys":
        return keys_command(args)
    if cmd == "state":
        return state_command(args)
    if cmd == "test":
        return test_voice(args)
    if cmd == "say":
        return say_text(args)
    if cmd == "mcp":
        from voice_companion import mcp_server
        return mcp_server.serve()
    if cmd == "bridge":
        # Not for people: a program that reads on its own talks JSON lines to it. See bridge.py.
        from voice_companion import bridge
        return bridge.serve()
    if cmd == "doctor":
        return doctor(args, profile)
    if cmd == "setup":
        return setup(args)

    if cmd == "on":
        return turn_on(args)

    if cmd == "off":
        return turn_off()

    return _control(args, cmd)


def run(argv, profile=None):
    """Run a command in-process and return (exit code, printed text)."""
    buffer = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        try:
            code = main(argv, profile)
        except SystemExit as stop:  # argparse reports usage errors this way
            code = stop.code if isinstance(stop.code, int) else 1
        except Exception as error:
            print("vc failed: %s" % error)
            code = 1
    return code, buffer.getvalue()


if __name__ == "__main__":
    raise SystemExit(main())
