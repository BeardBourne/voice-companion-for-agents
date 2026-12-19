#!/usr/bin/env python3
"""Per-session playback controller for the voice companion.

Owns the queue, the audible speech process and an in-memory reading history.
A reading is spoken sentence by sentence, one process per sentence, so pause,
resume and the previous and next keys can work at the level of a sentence.
Interrupt stops the process and clears the queue. The readings kept are a plain
playlist: a key that moves to one of them plays it, and the ones after it follow
in order to the end of the list. What played before the key ends and is not
taken up again, and a replay gives way to anything new.

The previous and next keys move by a sentence when pressed once and by a paragraph
when pressed twice quickly. The first press acts at once; a second one within
DOUBLE_PRESS seconds turns the step into a paragraph step, counted from where the
listener was before the first. While a text that a reader front end hands over
in batches is being read, no press leaves it (see Controller._text_within), and
the paragraph step never does (see paragraph_forward). A cue (see cues.py) is
played like a sentence but is not one: the keys step over it.

Every reading has a kind, and the kind decides where it goes and what it cuts
(see KINDS below and docs/architecture.md, "Kinds and priorities"). A cut is
gentle: the sentence being said finishes, a short pause follows, then the
reading that cut it.

A front end can arm the heartbeat of a turn: "Still working." after a silence,
from this controller's own timer, since no hook fires while an agent thinks
(see Controller.heartbeat).

Every session has a controller of its own, and at most one of them has a reading
sounding: a controller takes the one voice of the machine before it starts a speech
process, and what it has to say while another controller has the voice waits
(see sounding.py and Controller._take_voice).
"""
import argparse
import collections
import json
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from voice_companion import __version__  # noqa: E402
from voice_companion import client  # noqa: E402
from voice_companion import cues as vc_cues  # noqa: E402
from voice_companion import keyhelper  # noqa: E402
from voice_companion import languages  # noqa: E402
from voice_companion import microphone  # noqa: E402
from voice_companion import ownership  # noqa: E402
from voice_companion import platforms  # noqa: E402
from voice_companion import protocol  # noqa: E402
from voice_companion import readers  # noqa: E402
from voice_companion import sounding  # noqa: E402
from voice_companion import standing  # noqa: E402
from voice_companion import state  # noqa: E402
from voice_companion import voices  # noqa: E402
from voice_companion import words as vc_words  # noqa: E402

MAX_HISTORY = 50
DEFAULT_VOICE = os.environ.get("VC_VOICE") or "Samantha (English (US))"
DEFAULT_RATE = int(os.environ.get("VC_RATE") or "204")
# Only the explicit `reply_back` step has this rule now, and the keys have none: pressed this long into the
# first sentence of a reply it reads the reply from its start; pressed sooner, it goes to the reply before.
RESTART_THRESHOLD = float(os.environ.get("VC_RESTART_THRESHOLD") or "2.0")
# Two presses closer than this are one gesture: Previous and Next move by a paragraph. It was
# 0.45 s, which a normal walking rhythm of taps collided with: walking back a sentence at a
# time turned every second tap into a paragraph jump. 0.25 s still takes a deliberate double tap.
DOUBLE_PRESS = float(os.environ.get("VC_DOUBLE_PRESS") or "0.25")
# The pause the renderer writes between two list items, quoted lines or paragraphs (450 ms and
# up). A sentence begins where such a pause stands, even without a stop before it (see _chunks).
ITEM_PAUSE_MS = 450
# The pause the renderer writes between two paragraphs (700 ms; 900 before a heading). A chunk
# that begins with one of these opens a paragraph, for the two presses that move by a paragraph.
PARAGRAPH_MS = 700
PAUSE_SETTLE = float(os.environ.get("VC_PAUSE_SETTLE") or "0.2")
RESUME_MODE = os.environ.get("VC_RESUME_MODE") or "restart"


def _restart_mode():
    """True when pause ends the speech process and resume starts its sentence again.

    Where a process cannot be suspended (Windows has no SIGSTOP), pause always ends it and
    resume starts the sentence again, whatever RESUME_MODE says.
    """
    return RESUME_MODE == "restart" or not platforms.can_suspend()
# A controller with nothing to play for this long exits; the next reading
# starts a fresh one. Zero keeps it forever.
IDLE_EXIT = float(os.environ.get("VC_IDLE_EXIT") or "3600")
# A controller that leaves takes its socket away a moment before it lets go of its lock, and a
# copy that waited for it to leave starts one of its own as soon as the socket is gone. So the
# lock is asked for again for this long before a new controller gives up.
LOCK_PATIENCE = 1.0
STALE_FILE_SECONDS = 3600.0
# One voice at a time (see sounding.py): a controller that has something to say while another one has
# the voice asks again this often.
VOICE_POLL = 0.1
# What waited for the voice starts when the voice has been free for this long, not the instant it is
# free: a beat between two voices, as there is between a reading that was cut and the one that cut it.
# It is also the time the listener has: a `read` that ends one reading and starts the next, a pause
# that is taken back at once, lets nothing in between.
VOICE_BEAT = float(os.environ.get("VC_VOICE_BEAT") or "0.25")
# How long a controller that acts for the listener waits for the one that has the voice to give way.
GIVE_WAY_SECONDS = float(os.environ.get("VC_GIVE_WAY") or "1.5")
# How often a controller that waits for the voice asks the lock whether the holder its record names
# is still there (see _voice_settled).
STALE_LOOK_SECONDS = 1.0
# A reading that reads on (the reader bridge hands a text over in batches) keeps the voice this long
# after its last sentence: the next batch may be on its way, and the bridge says that the reading is
# over a moment after its end (bridge.GRACE_SECONDS, and one or two of its looks).
KEEP_SECONDS = float(os.environ.get("VC_VOICE_KEEP") or "0.8")
# What a key answers when the controller that has the voice did not give way in time.
VOICE_ELSEWHERE = "another reading has the voice"
# How many of the latest chunk starts the controller remembers for a front end that follows the voice
# (see `status`). One that looks a few times a second never misses any, however fast the voice is.
TRAIL = 64


LOOKAHEAD = "\x1e"  # separates the text to speak from the text that comes next

# A cue is a label Voice Companion says itself (see cues.py): "Table on screen."
# It is said a little quieter than the text, at the same speed (the owner, 2026-11-29:
# labels and steps as fast as everything else), so that a listener can tell it from
# what is being read. `say` cannot be made quieter, so a `say` voice says a cue just
# like the text. The silence after a label arrives with the label ("after");
# before one there is a short beat of our own. A cue is played like a sentence but
# it is not one: the previous and next keys, the count of sentences, the history
# and the Now Playing title leave it out.
CUE_VOLUME = 0.6  # of the usual level, about 4 dB down
CUE_LEAD_MS = 300
# The silence between a reading that was cut and the reading that cut it.
CUT_PAUSE_MS = 300
# A stream is asked to stop after the sentence it is saying with SIGINFO, a signal
# macOS ignores unless a program listens for it (speak.py does): a stream that has
# not started listening yet goes on unharmed, where SIGUSR1 would end it. The ask
# is made again after every sentence for as long as the cut stands.
# SIGINFO is macOS's; Linux has no such signal. SIGWINCH is the portable
# stand-in: its default action is to be ignored, so an ask that arrives before
# the stream listens is lost and never fatal, as with SIGINFO.
CUT_SIGNAL = getattr(signal, "SIGINFO", getattr(signal, "SIGWINCH", None))
# A Siri voice (and Windows's own voice) is spoken by one process for a whole run of chunks, fed
# as JSON lines: one audio device for the reading, because a device opened for every sentence
# ticks at every sentence end, and a Windows voice would also start PowerShell for every one.
# VC_SPEECH_STREAM=0 brings back the one-process-per-sentence way.
STREAM_ENABLED = os.environ.get("VC_SPEECH_STREAM", "1") != "0"
MAX_AFTER_MS = 2000  # as long as the longest pause the renderer lets through
# Commands that a listener uses to steer playback: the media keys and what the
# `vc` command does in their place. The hints that explain the keys stay away
# for a while after any of them (cues.hint_due).
USER_KEYS = ("pause", "resume", "toggle", "previous", "next", "sentence_back", "sentence_forward",
             "reply_back", "reply_forward", "back", "forward", "replay")
# Of those, the ones that start speech: pressed while a microphone holds speech back, they win.
PLAYS = tuple(name for name in USER_KEYS if name != "pause")
# What the listener does that may take the voice from another controller (see Controller._take_voice):
# a key that starts speech, and the switch, which is heard.
TAKES = PLAYS + ("on", "off")
# The heartbeat (see Controller.heartbeat): "Still working." after this many seconds in which
# nothing was said inside a turn (the plan: twenty), unless the front end asks for another number.
HEARTBEAT_AFTER = 20.0
# An armed heartbeat that its front end has not renewed for this long ends by itself: a turn that
# ended without a word, as one stopped with Esc does, does not keep it going.
HEARTBEAT_LASTS = 600.0
# How much of a watched file is read at a time when the heartbeat looks for the end of its turn there.
WATCH_CHUNK = 256 * 1024
# The short sound that says the user's message arrived (the plan's "Your message received"): a quiet system
# sound, played by SOUND_PLAYER. A test that stands in for `say` (VC_SAY, see voices.STUBBED) hears no sound
# either, unless it names a stand-in for the player in VC_SOUND.
if sys.platform == "darwin":
    CHIME = "/System/Library/Sounds/Tink.aiff"
    CHIME_VOLUME = "0.3"
    SOUND_PLAYER = os.environ.get("VC_SOUND") or ("" if voices.STUBBED else "/usr/bin/afplay")
elif sys.platform == "win32":
    # Windows has no chime file: its own notification sound plays by name. The three short sounds
    # play WAV files through winsound, a small helper process of Python's own (see _play).
    # VC_SOUND may name a stand-in.
    CHIME = "SystemNotification"
    CHIME_VOLUME = ""
    SOUND_PLAYER = os.environ.get("VC_SOUND") or ("" if voices.STUBBED else "winsound")
else:
    # Linux desktops that follow freedesktop keep their sounds here. The
    # PipeWire or PulseAudio player takes no level: the file is already quiet.
    CHIME = "/usr/share/sounds/freedesktop/stereo/complete.oga"
    CHIME_VOLUME = ""
    SOUND_PLAYER = os.environ.get("VC_SOUND") or (
        "" if voices.STUBBED else (shutil.which("paplay") or shutil.which("pw-play") or ""))
WINSOUND_PLAY = "import sys, winsound; winsound.PlaySound(sys.argv[1], winsound.SND_FILENAME)"
WINSOUND_ALIAS = "import sys, winsound; winsound.PlaySound(sys.argv[1], winsound.SND_ALIAS)"


# Three more short sounds, one meaning each (see Controller._sound, and docs/architecture.md, "One voice
# at a time"). They are files of the package, soft as they are and under a second, made by
# scripts/make_sounds.py, and SOUND_PLAYER plays them as it plays the chime.
#   arrived  something came for the listener, and waits because another controller has the voice
#   end      the text a reader front end handed over through the bridge has ended: the front end asks for it
#   nothing  Play was pressed, and there is nothing to read
SOUNDS = ("arrived", "end", "nothing")
SOUND_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sounds")
SOUND_SECONDS = 0.6  # none of them lasts longer: the voice is kept that long for the sound of an end


def _spawn_speech(voice, rate, text, error_path=None, language="en", overrides=None, upcoming=None, volume=None):
    """Start one speech process and hand it the text on its standard input.

    `upcoming` is the sentence after this one. An engine voice prepares it
    while this one plays; a system voice has no use for it and never sees it.
    `volume` is below 1 for a cue or a step. `say` cannot take one, so the volume also rides
    along in the environment as VC_VOLUME, which `say` ignores: a stand-in voice reads it there
    to tell a quieter label or step from the text, now that both are said at one speed.
    """
    errors = subprocess.DEVNULL
    handle = None
    if error_path:
        try:
            handle = open(error_path, "wb")
            errors = handle
        except OSError:
            handle = None
    command = voices.speech_command(voice, rate, language, overrides, volume)
    if upcoming and voices.takes_lookahead(command):
        text = text + LOOKAHEAD + upcoming
    try:
        proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=errors,
            env=None if volume is None else dict(os.environ, VC_VOLUME="%.2f" % volume),
            **platforms.child_kwargs()
        )
    finally:
        if handle is not None:
            handle.close()
    try:
        proc.stdin.write(text.encode("utf-8"))
        proc.stdin.close()
    except OSError:
        pass
    return proc


def _streamable(voice, language="en", overrides=None):
    """True when this voice's speech helper can speak a whole run in one process.

    speak.py is the Mac's helper; windows_voices.py on Windows is the same shape for Windows's own
    voices: one helper for the reading, one PowerShell worker for the voice, the next sentence made
    while the current one plays.
    """
    if not STREAM_ENABLED:
        return False  # VC_SPEECH_STREAM=0: a sentence per process, as before
    try:
        command = voices.speech_command(voice, 204, language, overrides)
    except Exception:
        return False
    if len(command) < 2:
        return False
    if command[1].endswith("speak.py"):
        return True
    return sys.platform == "win32" and command[1].endswith("windows_voices.py")


def _ends(language):
    """(marks that end a sentence before a space, marks that end one anywhere).

    Which marks those are depends on the language: in Japanese and Chinese a
    "." is a decimal point or a list number, and "。" ends the sentence.
    """
    narrow = languages.narrow_ends(language) or "!?"
    return "[%s]" % re.escape(narrow), "[%s]" % languages.WIDE_ENDS


def _title(text, language="en"):
    plain = re.sub(r"\[\[slnc \d+\]\]", " ", text or "")
    plain = re.sub(r"\s+", " ", plain).strip()
    if not plain:
        return "Reading"
    narrow, wide = _ends(language)
    match = re.match(r"(.{1,80}?(?:%s(?=\s|$)|%s))" % (narrow, wide), plain)
    return (match.group(1) if match else plain[:80]).strip()


def _chunks(text, language="en"):
    """Split rendered text at sentence boundaries for restartable pause.

    A long silence the renderer writes marks a new sentence too, whatever the marks
    before it: 450 ms between list items and quoted lines and after a heading, 700 ms
    between paragraphs, 900 before a heading. A heading that ends without a stop, or a
    quoted lead line, is a sentence of its own this way, not glued to what follows.
    """
    plain = (text or "").strip()
    if not plain:
        return [""]
    narrow, wide = _ends(language)
    # Chinese and Japanese sentences end without a following space.
    parts = re.split(r"(?<=%s)\s+|(?<=%s)\s*" % (narrow, wide), plain)
    chunks = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        start = 0
        for match in re.finditer(r"\[\[slnc (\d+)\]\]", part):
            if int(match.group(1)) >= ITEM_PAUSE_MS and match.start() > start:
                piece = part[start:match.start()].strip()
                if piece:
                    chunks.append(piece)
                start = match.start()
        piece = part[start:].strip()
        if piece:
            chunks.append(piece)
    return chunks or [plain]


def _plain_cue(text):
    """The words of a cue with nothing in them that a voice could obey or misread.

    The cue words are ours and carry none; a front end could still pass any
    string, so the same two things the renderer does are done here: control
    characters go, and a pair of square brackets is opened up.
    """
    text = re.sub("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]", " ", str(text or ""))
    return " ".join(re.sub(r"\[(?=\[)", "[ ", text).split())


def _milliseconds(value):
    try:
        return max(0, min(MAX_AFTER_MS, int(value)))
    except (TypeError, ValueError, OverflowError):
        return 0


def _pause(milliseconds):
    return "[[slnc %d]] " % milliseconds if milliseconds > 0 else ""


# What a reading given as segments is made of: its chunks, which of them are cues, the hints
# the cues offer, the silence before some chunks, the first words of the text, the source of
# each chunk (a list as long as the chunks), and the chunks a segment said begin a paragraph.
Pieces = collections.namedtuple("Pieces", "chunks cues hints leads first sources paragraphs")


def _source(value):
    """A source as a front end gave it: a number or a string, kept as it came. Anything else is none.

    A source is the front end's own name for the segment a chunk came from (the number of a
    sentence in its document, say). The controller never reads it: it hands it back in `status`.
    A truth value is not a number here, and a number that JSON cannot write is no source.
    """
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value if value == value and abs(value) != float("inf") else None
    return None


def _segment_chunks(segments, language):
    """The `Pieces` of a reading given as segments.

    A text segment is cut into sentences as any text is. A cue is a chunk of its
    own, played like a sentence but not one of them: it is in `cues`. A cue that
    offers a hint has {chunk: (name of the hint, the longer words with it)} in
    `hints`. A silence is not part of the words: it is in `leads`, {chunk: ms}, said
    when the chunk follows the one before it and left out when a key jumps to it.
    The silence after a cue leads the sentence after it, where every voice honours a
    pause; a short beat of our own leads a cue, or the cue's `before` when it asks for more. A label with no words is left out and
    its silence stays. `first` is the first text of the reading, which gives its
    title: a cue never does. A segment may carry a `source`; every chunk that comes
    from a text segment has its source, and a cue has its own: the label that stands
    for a block of a front end's document (the reader bridge's "Table on screen.")
    carries the id of that block, so that the front end is told when the voice comes
    to it. A cue of a reply carries none.

    A text segment may say `paragraph` true: it begins a paragraph (the reader bridge's mark). Its
    first chunk is then in `paragraphs`, a start for the two presses that move by a paragraph, and
    the pause between two paragraphs (PARAGRAPH_MS) leads it, or the longer silence after a cue.
    """
    chunks, cues, hints, leads, silence, first, sources = [], set(), {}, {}, 0, None, []
    paragraphs = set()
    for segment in segments if isinstance(segments, list) else []:
        if not isinstance(segment, dict) or not isinstance(segment.get("text"), str):
            continue
        after = _milliseconds(segment.get("after"))
        if segment.get("cue"):
            words = _plain_cue(segment["text"])
            if not words:
                silence = max(silence, after)
                continue
            lead = max(silence, _milliseconds(segment.get("before")) if chunks else 0) or (
                CUE_LEAD_MS if chunks else 0)
            if lead:
                leads[len(chunks)] = lead
            name, longer = segment.get("hint"), _plain_cue(segment.get("with_hint"))
            if name in vc_cues.HINTS and longer:
                hints[len(chunks)] = (name, longer)
            cues.add(len(chunks))
            chunks.append(words)
            sources.append(_source(segment.get("source")))
            silence = after
        elif segment["text"].strip():
            if first is None:
                first = segment["text"]
            source = _source(segment.get("source"))
            opens = segment.get("paragraph") is True
            for number, chunk in enumerate(_chunks(segment["text"], language)):
                if number == 0:
                    lead = max(silence, PARAGRAPH_MS if opens else 0)
                    if lead:
                        leads[len(chunks)] = lead
                    if opens:
                        paragraphs.add(len(chunks))
                chunks.append(chunk)
                sources.append(source)
            silence = 0
    return Pieces(chunks, cues, hints, leads, first, sources, paragraphs)


def _within(payload):
    """The readings a step may go to, from the `within` of a command: a list of names, or None for any."""
    value = payload.get("within")
    if not isinstance(value, list):
        return None
    return {name for name in value if isinstance(name, str)}


def _text_starts(batches):
    """Where the paragraphs of a text handed over in batches begin, in order: (batch, sentence) pairs.

    The text begins one, and within each batch so do the sentences its marks and pauses give
    (Reading.paragraph_starts). A batch that goes on with the one before it begins one only when
    its first sentence is marked: where a batch begins is the front end's choice, not the text's.
    """
    return [(place, number) for place, batch in enumerate(batches) for number in batch.paragraph_starts()
            if number > 0 or place == 0 or batch.opens_paragraph()]


def _ahead(reading, index):
    """Chunk `index` as it is said when it follows the chunk before it: its silence, then its words."""
    return _pause(reading.leads.get(index, 0)) + reading.chunks[index]


def _delivery(reading, index):
    """(rate, volume) of sentence `index`: a cue and a step are a little quieter, any other as asked."""
    if index in reading.cues or reading.kind == "step":
        return reading.rate, CUE_VOLUME
    return reading.rate, None


def _same(text):
    """The words of a reading, to tell whether two steps say the same: no pauses, no case, single spaces."""
    return " ".join(re.sub(r"\[\[slnc \d+\]\]", " ", text or "").split()).casefold()


def _rate(value, default):
    """A rate in words a minute as a front end gave it, or `default` when it gave none that is a number."""
    try:
        return int(value or default)
    except (TypeError, ValueError):
        return default


def _reply(value):
    """The reply a ping announces, as a front end gave it with the ping, or None when it gave none.

    It is what Play reads after the ping (see Controller._play_pinged), the way a final reply is
    read: {"reading_id": its id, "text": what a voice says, "segments": the same in pieces, with
    cues (optional), "language": the language of the voice that reads it (optional)}.
    """
    if not isinstance(value, dict) or not isinstance(value.get("text"), str) or not value["text"].strip():
        return None
    reading_id = value.get("reading_id")
    reply = {"text": value["text"],
             "reading_id": reading_id if isinstance(reading_id, str) and reading_id else
             "reply-%d" % int(time.time() * 1000)}
    if isinstance(value.get("segments"), list):
        reply["segments"] = value["segments"]
    if isinstance(value.get("language"), str):
        reply["language"] = value["language"]
    return reply

def _seconds(value, default):
    """A number of seconds a front end gave, or `default` when it gave none that makes sense."""
    try:
        found = float(value)
    except (TypeError, ValueError):
        return default
    return found if 0.1 <= found <= 86400 else default


def _watch(payload, same):
    """The fields that let a heartbeat see the end of a turn that no event says (see Controller.heartbeat).

    `watch` is a file the agent writes to, `ends_on` the texts that say the turn is over once they
    arrive there. Only what the file gains after the turn's first arming counts, so a renewal of the
    same turn (`same`, its beat) keeps what that arming found. Empty when the front end gave none.
    """
    if same is not None and same.get("watch"):
        return {key: same[key] for key in ("watch", "ends_on", "offset")}
    path, marks = payload.get("watch"), payload.get("ends_on")
    marks = [marks] if isinstance(marks, str) else marks
    marks = [mark.encode("utf-8") for mark in marks if isinstance(mark, str) and mark] if isinstance(marks, list) else []
    if not (isinstance(path, str) and path and marks):
        return {}
    try:
        offset = os.path.getsize(path)
    except OSError:
        offset = 0  # not there yet: all it gets is new
    return {"watch": path, "ends_on": marks[:8], "offset": offset}


def _turn_over(beat):
    """True when the file a beat watches has gained one of its ending texts since the turn was armed.

    The next look starts where this one ended, less the length of the longest text, so a text that was
    half written then is still found. A file that cannot be read ends nothing.
    """
    path, marks = beat.get("watch"), beat.get("ends_on")
    if not (path and marks):
        return False
    keep = max(len(mark) for mark in marks) - 1
    try:
        with open(path, "rb") as handle:
            end = handle.seek(0, os.SEEK_END)
            start = beat.get("offset") or 0
            if end < start:
                start = 0  # the file was written anew: all it holds is new
            handle.seek(start)
            tail = b""
            while True:
                chunk = handle.read(WATCH_CHUNK)
                if not chunk:
                    break
                seen = tail + chunk
                if any(mark in seen for mark in marks):
                    return True
                tail = seen[-keep:] if keep else b""
    except OSError:
        return False
    beat["offset"] = max(start, end - keep)
    return False


# What a reading is (the plan of record):
#   final   a final reply. A reading the user asked for (vc say, the Quick Action, the reader
#           bridge) is read as one: it cuts and drops what a reply does. One a reader front end
#           starts (`by` "reader") plays in its own session and is one-time: it is in the list
#           while its text goes on, and leaves it when that ends (see _forget_reader).
#   update  what the agent writes between its tool calls
#   prompt  the prompt line: something waits for the user, said at once and in full
#   step    what the agent is doing now ("Reading.", "Running the tests"): said the moment
#           it starts, or not at all
#   ping    a line from a session that is not the current one ("Voice companion engine
#           replied: the stream bug is fixed."). Not the `ping` command of the protocol.
KINDS = protocol.KINDS
# What waits is said in this order: prompt lines, then final replies, then pings, then
# updates; within a kind, in the order they came. The current session's reply goes before
# another session's ping, and a ping before an update, which a long turn would otherwise
# keep sending ahead of it. A step never waits behind anything. A final reply that follows
# another is said right after that one, and nothing comes between them (see Controller._place).
RANK = {"prompt": 0, "final": 1, "ping": 2, "update": 3, "step": 4}
# What a new reading cuts while it plays, gently. A prompt line never cuts a final reply:
# it follows it. A ping cuts nothing: it waits for the pause between two readings. A final
# reply cuts a ping, whose reply Play still reads, since it was announced when the ping began.
# An update never cuts an update: the one that plays is said to its end, and only the newest waits.
CUTS = {"final": ("update", "step", "ping"), "update": ("step",), "prompt": ("update", "step"),
        "step": ("step",), "ping": ()}
# What a new reading drops from those that wait. The newest step wins, and a step never
# waits behind another reading, so every reading drops a step that waits.
DROPS = {"final": ("update", "step"), "update": ("update", "step"), "prompt": ("step",),
         "ping": ("step",), "step": ("step",)}
# Kinds that play live only: they are not kept in the history, and the keys never come back to them.
# The list holds final replies, and with them what the user asked for (vc say, the Quick Action, the
# reader bridge), which is read as one; a reader front end's reading leaves it when its text ends.
# Updates, prompt lines and steps play live (the plan, "Keys"), and so does a ping.
LIVE_ONLY = ("update", "prompt", "step", "ping")
# Pings that wait are said one by one up to this many; the rest merge into one line of the word list.
MAX_PINGS = 3
PASSIVE_COMMANDS = ("ping", "status", "history")
KEYS = ("previous", "next")
_CONTROL_SUFFIXES = (".sock.lock", ".media.json", ".live.err", ".replay.err", ".pid", ".sock")


def _socket_alive(path):
    try:
        probe, _token = platforms.connect(path, timeout=0.2)
    except OSError:
        return False
    probe.close()
    return True


def prune_control_dir(keep_key):
    """Remove what controllers of ended sessions left behind."""
    try:
        names = os.listdir(state.CONTROL_DIR)
    except OSError:
        return
    live = {keep_key}
    for name in names:
        if name.endswith(".pid") and _socket_alive(state.socket_path(name[:-4])):
            live.add(name[:-4])
    now = time.time()
    for name in names:
        suffix = next((s for s in _CONTROL_SUFFIXES if name.endswith(s)), None)
        if suffix is None or name[: -len(suffix)] in live:
            continue
        path = os.path.join(state.CONTROL_DIR, name)
        try:
            if now - os.path.getmtime(path) > STALE_FILE_SECONDS:
                os.unlink(path)
        except OSError:
            pass


class Reading:
    def __init__(self, reading_id, text, voice, rate, kind="final", language="en", overrides=None,
                 segments=None):
        self.id = reading_id
        self.text = text
        self.voice = voice
        self.rate = rate
        self.kind = kind if kind in KINDS else "final"  # see KINDS
        self.merged = 0  # for the one line that stands for pings past MAX_PINGS: how many it stands for
        self.senders = set()  # for that line: the sessions whose pings it stands for, when they gave one
        self.reply = None  # for a ping: the reply it announces, which Play reads after it (see _reply)
        # The session it speaks for, when the front end gave one: a ping's, or a line of what waits
        # in another session. A line of another session is read in the voice of other sessions.
        self.sender = None
        # For a final reply: the id of the reading whose text it goes on with (the reader bridge's next
        # batch), or None. A replay of that reading does not give way to it (see _new_to).
        self.continues = None
        # For a final reply: the id of the reading it is said right after, such as a line said after a
        # reply (see Controller._place), or None.
        self.follows = None
        # For a final reply: more of its text may follow (the reader bridge hands a text over in batches).
        # The voice is kept for a moment after its last sentence (see Controller._linger).
        self.reads_on = False
        # The listener asked for it now (a `read` of the reader bridge, `vc say --now`): it takes the voice
        # from another controller, and goes before what only waited for the voice here (see _place).
        self.takes = False
        # Who started it, for the state every front end shows (sounding.now): "reader" for a reader front
        # end (the bridge, `vc say`), "agent" for an agent's session. `label` is what a reader front end
        # calls what it reads, such as the name of the app the text is in; never text of the reading.
        self.by = "agent"
        self.label = None
        self.retried = False
        # The language the text is written in decides which voice can read it.
        self.language = language or "en"
        self.overrides = overrides or None
        self.chunks = _chunks(text, self.language)
        # Which chunks are cues, and which of those offer a hint. `text` stays the
        # reading without cues, what a controller that does not know them says.
        self.cues = set()
        self.hints = {}
        self.leads = {}  # chunk -> the silence, in ms, that comes before it when it follows another
        self.hinted = {}  # chunk -> whether its hint was said, decided when it was first heard
        self.sources = [None] * len(self.chunks)  # chunk -> the source its segment carried, if it had one
        self.paragraphs = set()  # the chunks a segment said begin a paragraph (see _segment_chunks)
        title = text
        if segments:
            found = _segment_chunks(segments, self.language)
            if any(index not in found.cues for index in range(len(found.chunks))):  # cues alone are no reading
                self.chunks, self.cues, self.hints, self.leads = found.chunks, found.cues, found.hints, found.leads
                self.sources, self.paragraphs = found.sources, found.paragraphs
                title = found.first or text
        # The sentences are the chunks that are not cues. `numbers` says which sentence each
        # chunk belongs to: a cue belongs to the one before it, or to none (-1) at the start.
        self.stops = [index for index in range(len(self.chunks)) if index not in self.cues]
        self.numbers, number = [], -1
        for index in range(len(self.chunks)):
            if index not in self.cues:
                number += 1
            self.numbers.append(number)
        self.title = _title(title, self.language)
        self.created = time.time()
        self.status = "queued"

    def sentence_of(self, chunk):
        """The number of the sentence a chunk belongs to; -1 for a cue before the first."""
        return self.numbers[max(0, min(len(self.numbers) - 1, chunk))]

    def start_of(self, number):
        """The chunk where sentence `number` begins, without any cue before it."""
        return self.stops[max(0, min(len(self.stops) - 1, number))]

    def paragraph_starts(self):
        """The numbers of the sentences that begin a paragraph: the first, and each one a long
        pause stands before (the renderer writes 700 ms between paragraphs, 900 before a heading,
        at the start of the chunk that opens the paragraph), and each one its segment marked."""
        starts = [0]
        for chunk, text in enumerate(self.chunks):
            if chunk in self.cues:
                continue
            match = re.match(r"\s*\[\[slnc (\d+)\]\]", text)
            number = self.numbers[chunk]
            opens = chunk in self.paragraphs or (match and int(match.group(1)) >= PARAGRAPH_MS)
            if opens and number > starts[-1]:
                starts.append(number)
        return starts

    def opens_paragraph(self):
        """True when the first sentence is marked as the start of a paragraph (see _segment_chunks).

        Every reading begins with a paragraph of its own (paragraph_starts), but a batch of a reader
        front end that goes on with the batch before it begins one only when its first sentence says so."""
        return self.start_of(0) in self.paragraphs

    def brief(self, index):
        return {
            "index": index,
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "status": self.status,
            "created": self.created,
        }


class Controller:
    def __init__(self, session, voice=DEFAULT_VOICE, rate=DEFAULT_RATE):
        self.session = session
        self.voice = voice
        self.rate = rate
        self.sock_path = state.socket_path(session)
        self.pid_path = state.pid_path(session)
        self.media_path = state.media_path(session)
        self.history = []
        self.queue = []
        self.cursor = -1
        self.current = None
        self.proc = None
        # One speech process for a run of chunks (a Siri voice): see _streamable.
        self.stream_proc = None
        self.stream_buffer = b""
        self.stream_control = False  # the open stream is asked to stop after a sentence on its input (Windows)
        self.stream_first = 0  # the chunk the open stream started with
        self.stream_fed = 0    # the last chunk index fed into the stream
        self.stream_done = -1  # the last chunk the stream has reported spoken
        self.dying = []        # speech processes that are closing and still to be reaped
        self.live_paused = False
        self.live_chunk = 0
        self.replay_proc = None
        self.replay_reading = None
        self.replay_paused = False
        self.replay_chunk = 0
        self.replay_began = 0.0  # when the replay that plays began: what comes after it is new to it
        self.active_since = None
        self.chunk_since = None  # when the sentence that is playing started
        self.moves = 0  # how many chunks the voice has started since this controller began
        self.trail = collections.deque(maxlen=TRAIL)  # (number, reading id, source) of the latest starts that had a source
        self.last_position = None  # (reading, sentence) spoken last
        self.passed = collections.deque(maxlen=MAX_HISTORY)  # the ids of the latest readings kept out of the history
        self.last_step = None  # the words of the step said last, until something else is said
        self.last_said = None  # the id of the reading whose words began last: what a reading that follows it needs
        self.pinged = None  # the reply the last ping said announced: Play, with nothing playing, reads it
        self.cut_pause = False  # the reading that starts next follows a cut: a short pause comes first
        self.gesture = None  # the last press of a key, while a second may follow
        self.helper = keyhelper.KeyHelper(session)  # the key helper: started with the first sentence (see _spawn_media)
        self.last_error = None
        self.last_active = time.time()
        self.lock_handle = None
        self.server = None
        self.running = True
        self.cleaned = False
        # Set after a plugin update: finish what is queued, then exit so the
        # next reading starts a controller from the new code.
        self.retiring = False
        # A Play the reader front end was asked about (see _play_with_reader): (deadline, command)
        # until it answers took or pass, or the deadline passes.
        self.play_ask = None
        # The switch said off: the line "VC off." is said first, and the master switch goes off
        # when nothing plays any more (see off()).
        self.disable_when_quiet = False
        # A microphone in use stops speech (see microphone.py and _mic_hold). `held` is that state:
        # while it lasts, nothing new is said and nothing waits for it to end.
        self.mic = microphone.Microphone()
        self.watch = microphone.Watch()
        self.held = False
        self.held_by = []
        self.mic_next = 0.0
        self.mic_looking = False
        self.mic_idle = 0.0  # the last moment there was nothing to look for (see _mic_tick)
        self.own_known = (0.0, frozenset())
        # The heartbeat, "Still working." after a silence inside a turn (see heartbeat). `beat` is
        # what the front end armed, None when it is off. `quiet_since` is when the voice last went
        # quiet, or the heartbeat was armed. `user_waits` is set by a prompt line: something waits
        # for the user, and the heartbeat says nothing until the front end renews it.
        self.beat = None
        self.quiet_since = time.time()
        self.user_waits = False
        self.ended_turns = collections.deque(maxlen=MAX_HISTORY)  # turns a front end said have ended
        # The fate of readings that left the list (a reader's reading is one-time), for the bridge that
        # follows them: [{"id", "status"}]. The reader bridge asks for the history to learn how its reading
        # ended; a reading no longer in the list is found here.
        self.ended = collections.deque(maxlen=MAX_HISTORY)
        self.lingering = None  # the reading whose voice is kept for a moment after its last sentence (see _linger)
        self.chime_proc = None  # the short sound that says a message arrived, while it plays
        # One voice at a time (see sounding.py and _take_voice). `one_voice` is the lock between the
        # controllers, opened in start(): a controller that does not serve, as a test drives one, shuts
        # nobody out and waits for nobody.
        self.one_voice = None
        self.token = None  # the token every request must carry on a Windows endpoint (see platforms.bind_endpoint)
        self.stream_reader = None  # reads a stream's pipe where select cannot (Windows; see _drain_stream)
        self.reader_followed = False  # the pointer is on this session because of a reader's reading (see _current_back)
        self.voice_elsewhere = False  # what was to start last found the voice with another controller
        self.voice_free_since = None  # when a reading that waits first found the voice free (see _voice_settled)
        self.asked = False  # what is being done is the listener's own action: it may take the voice
        self.paused_since = None  # since when the reading here is paused, as the record says it (see _media)
        self.stale_looked = 0.0  # when the lock was last asked whether its record names a holder that is gone
        self.keep_voice_until = 0.0  # the voice stays here until then though nothing sounds (see _linger)

    # --- setup ---------------------------------------------------------
    def start(self):
        state.ensure_dirs()
        # One controller per session. The lock closes the check/unlink/bind race
        # that could otherwise leave two controllers owning one socket.
        try:
            self.lock_handle = open(self.sock_path + ".lock", "a+", encoding="utf-8")
        except OSError:
            return 1
        deadline = time.time() + LOCK_PATIENCE
        while True:
            try:
                held = platforms.try_lock(self.lock_handle)
            except OSError:  # the lock cannot be used here: serve anyway, as before there was a rule
                held = True
            if held:
                break
            if time.time() >= deadline:
                self.lock_handle.close()
                self.lock_handle = None
                return 1
            time.sleep(0.05)
        try:
            os.chmod(self.sock_path + ".lock", 0o600)
        except OSError:
            pass
        if os.path.exists(self.sock_path):
            if platforms.endpoint_answers(self.sock_path, timeout=0.3):
                try:
                    platforms.unlock(self.lock_handle)
                    self.lock_handle.close()
                except OSError:
                    pass
                self.lock_handle = None
                return 1
            try:
                os.unlink(self.sock_path)
            except OSError:
                pass
        self.server = socket.socket(socket.AF_INET if platforms.IS_WINDOWS else socket.AF_UNIX, socket.SOCK_STREAM)
        self.token = platforms.bind_endpoint(self.server, self.sock_path)
        self.server.listen(64)
        self.server.setblocking(False)
        with open(self.pid_path, "w", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))
        try:
            os.chmod(self.pid_path, 0o600)
        except OSError:
            pass
        self.one_voice = sounding.OneVoice(self.session)
        self._media("stopped", None)
        prune_control_dir(state.session_key(self.session))
        return 0

    def _media(self, status, reading):
        """Write the record of this session's voice: what the Now Playing helper, a menu and the state read.

        `state` says whether a reading plays here or is paused, and `waiting` how many readings
        wait: a batch that goes on with a reading (the reader bridge's next one) is more of that
        reading, and is not counted. `waiting_by` says for which sessions they wait (see _waits):
        a ping of another session waits here, where the voice is, and speaks for that session.
        `by`, `label` and `sender` say who started the reading that plays or is paused, what its
        front end calls it and which session a line speaks for (see sounding.now). None of them
        is text of the reading. `paused_since` says since when the reading is paused: of several
        paused readings, each in a controller of its own, Play takes up the one paused last (see
        sounding.key_session).
        """
        if status != "paused":
            self.paused_since = None
        elif self.paused_since is None:
            self.paused_since = time.time()
        # The title is the reading's first sentence, shown by macOS as a song
        # title would be. It can be turned off; the helper then shows our name.
        title = None
        if reading is not None and state.load_config().get("now_playing_title", True):
            title = reading.title
        try:
            state.write_json(
                self.media_path,
                {
                    "state": status,
                    "title": title,
                    "session": self.session,
                    "updated": time.time(),
                    "paused_since": self.paused_since,
                    "waiting": sum(1 for waiting in self.queue if waiting.continues is None),
                    "waiting_by": self._waits(),
                    "by": reading.by if reading is not None else None,
                    "label": reading.label if reading is not None else None,
                    "sender": reading.sender if reading is not None else None,
                },
            )
        except OSError:
            pass  # a full disk must not stop the reading

    def _waits(self):
        """How many readings wait here for each session they speak for, by the key of the session.

        A reading speaks for the session that sent it with a `sender`, as a ping of another
        session does, and else for the session of this controller. The one line that stands for
        several pings counts once for each session it stands for. A batch that goes on with a
        reading is not counted.
        """
        counts = {}

        def count(session, number=1):
            key = state.session_key(session or self.session)
            counts[key] = counts.get(key, 0) + number

        for waiting in self.queue:
            if waiting.continues is not None:
                continue
            if waiting.merged:
                for sender in sorted(waiting.senders):
                    count(sender)
                if waiting.merged > len(waiting.senders):
                    count(None, waiting.merged - len(waiting.senders))  # pings that named no session
            else:
                count(waiting.sender)
        return counts

    # --- active stream -------------------------------------------------
    # A replay and a live reading never sound together: a replay ends the live
    # reading it finds (see _start_replay). Pause, resume, toggle, status and Now
    # Playing use whichever of the two there is, the active stream.
    def _active_proc(self):
        if self.replay_reading is not None:
            return self.replay_proc
        return self.proc

    def _active_reading(self):
        return self.replay_reading if self.replay_reading is not None else self.current

    def _active_paused(self):
        if self.replay_reading is not None:
            return self.replay_paused
        return self.live_paused

    def _sync_media(self):
        reading = self._active_reading()
        proc = self._active_proc()
        if reading is None:
            self._media("stopped", None)
            return
        paused = self._active_paused()
        if paused:
            self._media("paused", reading)
        elif proc is None:
            self._media("stopped", None)
        else:
            self._media("playing", reading)

    def _mark_active(self):
        self.active_since = time.time()

    def _history_index(self, reading):
        try:
            return self.history.index(reading)
        except ValueError:
            return self.cursor

    def _spawn_media(self):
        """Start the key helper unless one runs (see keyhelper.py): with the first sentence of a reading."""
        self.helper.start()

    # --- playback ------------------------------------------------------
    def _error_path(self, stream):
        return os.path.join(state.CONTROL_DIR, "%s.%s.err" % (state.session_key(self.session), stream))

    def _speech_failed(self, reading, code, stream):
        """Record a failed speech process. Return True when a retry is running."""
        message = ""
        try:
            with open(self._error_path(stream), "r", encoding="utf-8", errors="replace") as handle:
                message = " ".join(handle.read(400).split())
        except OSError:
            pass
        voice = voices.resolve_voice(reading.voice, reading.language, reading.overrides)
        fallback = voices.fallback_voice(reading.language)
        self.last_error = {
            "at": time.time(),
            "voice": voice,
            "code": code,
            "message": message[:200],
        }
        state.log("SPEECH failed voice=%s code=%s %s" % (voice, code, message[:200]))
        if reading.retried or voice == fallback:
            return False
        # Most failures are about the voice: a missing asset or missing PyObjC.
        # Try the plainest voice for this language once before giving up.
        self._note_fallback(self.last_error, fallback)
        reading.retried = True
        reading.voice = fallback
        reading.overrides = None
        if stream == "live":
            return self._spawn_live_chunk(reading, self.live_chunk)
        return self._spawn_replay_chunk(reading, self.replay_chunk)

    def _note_fallback(self, error, fallback):
        """Leave a note where the agent's hooks and `vc test` read it: a reading fell back to the system voice.

        The plainest voice is heard, not the chosen one; without the note the degradation
        is silent. It names what failed and why, and the plugin tells the user.
        """
        record = dict(error, fallback=fallback)
        path = os.path.join(state.VC_HOME, "last-fallback.json")
        try:
            part = path + ".part"
            with open(part, "w", encoding="utf-8") as handle:
                json.dump(record, handle)
            os.replace(part, path)
        except (OSError, TypeError, ValueError):
            pass

    def _upcoming(self, reading, index):
        """The sentence that follows chunk `index`, when the same voice reads it.

        A cue and a step are said at another speed, and an engine prepares the next
        sentence at the speed of this one, so nothing is prepared across the edge of a
        cue, or between a step and a reading that is not one.
        """
        if index in reading.cues:
            return None
        if index + 1 < len(reading.chunks):
            return None if index + 1 in reading.cues else _ahead(reading, index + 1)
        for waiting in self.queue:
            if waiting is reading:
                continue
            # The voices of a language too: a line of another session may have a voice of its own.
            same = (waiting.voice, waiting.overrides, waiting.language, waiting.rate, waiting.kind == "step") == (
                reading.voice, reading.overrides, reading.language, reading.rate, reading.kind == "step")
            return _ahead(waiting, 0) if same and 0 not in waiting.cues else None
        return None

    def _words(self, reading, index):
        """What to say for chunk `index`. A cue that offers a hint says it while it is due.

        That is decided when the cue is first heard and kept for a replay or a
        resume, and a hint that is said is counted then, so a reading that never
        plays uses up nothing.
        """
        text = reading.chunks[index]
        offered = reading.hints.get(index)
        if not offered:
            return text
        name, longer = offered
        if index not in reading.hinted:
            reading.hinted[index] = vc_cues.hint_due(name)
            if reading.hinted[index]:
                vc_cues.hint_given(name)
        return longer if reading.hinted[index] else text

    def _spoken(self, reading, index, follows, lead=0):
        """What to say for chunk `index`: with its silence before it when it `follows` the one before.

        A key that jumps to a sentence gets no silence first: the press would seem to do nothing.
        `lead` is a silence of at least that many ms first all the same: the pause after a cut.
        """
        silence = max(reading.leads.get(index, 0) if follows else 0, lead)
        return _pause(silence) + self._words(reading, index)

    def _started(self, reading, index):
        """Note that the voice started chunk `index` of a reading, for a front end that follows it."""
        self.moves += 1
        if reading.sources[index] is not None:
            self.trail.append((self.moves, reading.id, reading.sources[index]))
        # The same step twice in a row is said once, until something else is said.
        self.last_step = _same(reading.text) if reading.kind == "step" else None
        self.last_said = reading.id

    def _at(self, reading, index):
        """Remember chunk `index` as the place the voice is in, for the keys. A reading that plays live only is no place."""
        if reading.kind not in LIVE_ONLY:
            self.last_position = (reading, index)

    def _spawn_live_chunk(self, reading, index, follows=False, lead=0):
        if _streamable(reading.voice, reading.language, reading.overrides):
            return self._spawn_stream(reading, index, follows, lead)
        text = self._spoken(reading, index, follows, lead)
        self._spawn_media()
        rate, volume = _delivery(reading, index)
        try:
            proc = _spawn_speech(reading.voice, rate, text, self._error_path("live"),
                                 reading.language, reading.overrides, self._upcoming(reading, index), volume)
        except OSError:
            return False
        self.current = reading
        self.proc = proc
        self.live_paused = False
        self.live_chunk = index
        if index == 0 or index not in reading.cues:
            self.chunk_since = time.time()  # a cue goes on with the sentence it follows
        self._at(reading, index)
        reading.status = "playing"
        self._started(reading, index)
        return True

    def _spawn_stream(self, reading, index, follows=False, lead=0, replay=False):
        """Speak the rest of a reading through one process: every chunk fed at once, each reported.

        The reading is the live one, or with `replay` the one a key moved to. The two never sound
        together (see _start_replay), so one stream at most is open, and a replay is spoken this
        way too: one audio device for the reading, so that its sentences do not tick (see
        STREAM_ENABLED). When what waits cuts this reading (for a replay: something new it gives
        way to, see _new_to), only the chunk at `index` is fed: the stream ends after it by
        itself, and the cut follows (see _finish_live and _finish_replay). A chunk's start is
        noted when the stream says its words began (see _stream_began): a stream asked to stop
        may never begin the chunk it was given.
        """
        self._spawn_media()
        command = list(voices.speech_command(reading.voice, reading.rate, reading.language, reading.overrides))
        command = command + ["--stream"]
        # Windows's own voice reads a control line on the stream's input: `{"end": true}` after the chunks
        # (its input stays open for a cut) and `{"stop": true}` to stop after the sentence being said,
        # since Windows has no signal for that. speak.py is asked with a signal instead.
        control = sys.platform == "win32" and len(command) > 1 and command[1].endswith("windows_voices.py")
        errors = subprocess.DEVNULL
        handle = None
        error_path = self._error_path("replay" if replay else "live")
        if error_path:
            try:
                handle = open(error_path, "wb")
                errors = handle
            except OSError:
                handle = None
        try:
            proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=errors, **platforms.child_kwargs())
        except OSError:
            return False
        finally:
            if handle is not None:
                handle.close()
        cut = self._new_to(reading) if replay else self._cut_due(reading)
        last = index if cut else len(reading.chunks) - 1
        try:
            for k in range(index, last + 1):
                chunk_rate, chunk_volume = _delivery(reading, k)
                line = json.dumps({"text": self._spoken(reading, k, follows=(follows or k > index),
                                                        lead=lead if k == index else 0),
                                   "rate": chunk_rate, "volume": 1.0 if chunk_volume is None else chunk_volume})
                proc.stdin.write((line + "\n").encode("utf-8"))
            if control:
                proc.stdin.write(b'{"end": true}\n')
                proc.stdin.flush()
            else:
                proc.stdin.close()
        except OSError:
            pass
        if replay:
            self.replay_reading = reading
            self.replay_proc = proc
            self.replay_paused = False
            self.replay_chunk = index
            reading.status = "replaying"
        else:
            self.current = reading
            self.proc = proc
            self.live_paused = False
            self.live_chunk = index
            reading.status = "playing"
        self.stream_proc = proc
        self.stream_buffer = b""
        self.stream_control = control
        self.stream_first = index
        self.stream_fed = last
        self.stream_done = index - 1
        if index == 0 or index not in reading.cues:
            self.chunk_since = time.time()
        self._at(reading, index)
        # The same step twice in a row is said once (see _started): known at once, not when its words begin.
        self.last_step = _same(reading.text) if reading.kind == "step" else None
        return True

    def _stream_replays(self):
        """True when the open stream speaks the replay, not the live reading."""
        return self.stream_proc is not None and self.stream_proc is self.replay_proc

    def _stream_advanced(self):
        """The stream has said chunk `stream_done`: the voice goes on with the chunk after it, if it was fed one.

        The stream reports a chunk when it has said it, so the chunk being said is the one after
        the last report: the keys and `where` go there at once. Its start is noted when its
        words begin (_stream_began).
        """
        replay = self._stream_replays()
        reading = self.replay_reading if replay else self.current
        if reading is None or self.stream_done >= self.stream_fed:
            return
        following = self.stream_done + 1
        if replay:
            self.replay_chunk = following
        else:
            self.live_chunk = following
        if following not in reading.cues:
            self.chunk_since = time.time()
        self._at(reading, following)
        if self._replay_yields() if replay else self._cut_due():
            self._stop_after_sentence()  # asked again: an ask that came before the stream listened is lost

    def _stream_began(self):
        """The words of the chunk after the last one reported have begun: note its start (see _started).

        Noted only now, never when the chunk is fed or the one before it ends: a stream asked to
        stop after its sentence leaves the next chunk unsaid, and a front end that follows the
        voice (`moves`, `trail`) must not be told of a sentence nobody heard.
        """
        reading = self.replay_reading if self._stream_replays() else self.current
        began = self.stream_done + 1
        if reading is not None and began <= self.stream_fed:
            self._started(reading, began)

    def _drain_stream(self):
        """Take what the open stream reports. True when it has finished the reading."""
        if self.stream_proc is None:
            return False
        stream = self.stream_proc.stdout
        if platforms.pipe_selectable(stream):
            while True:
                ready, _, _ = select.select([stream], [], [], 0)
                if not ready:
                    break
                piece = stream.read1(4096) if hasattr(stream, "read1") else stream.read(4096)
                if not piece:
                    break
                self.stream_buffer += piece
        else:
            # Windows selects on sockets only: a thread reads the pipe (see platforms.PipeReader).
            if self.stream_reader is None:
                self.stream_reader = platforms.PipeReader(stream)
            if self.stream_proc.poll() is not None:
                # The process has ended but the thread may not have read to the end of the pipe yet:
                # wait a moment for it, so every report the stream left is taken before it is judged.
                deadline = time.monotonic() + 5.0
                while not self.stream_reader.eof and time.monotonic() < deadline:
                    self.stream_buffer += self.stream_reader.read_available(wait=0.05)
                self.stream_buffer += self.stream_reader.read_available()
            else:
                self.stream_buffer += self.stream_reader.read_available()
        finished = False
        while b"\n" in self.stream_buffer:
            line, self.stream_buffer = self.stream_buffer.split(b"\n", 1)
            word = line.strip()
            if word == b"began":
                self._stream_began()
            elif word == b"spoke":
                self.stream_done += 1
                self._stream_advanced()
                if self.stream_done >= self.stream_fed:
                    finished = True
        if finished:
            # The reading has been spoken through: let the process close on its
            # own (its tail flushes as it goes), and go on with the finish path.
            replay = self._stream_replays()
            self._forget_stream()
            # Where a pipe is read by a thread (Windows), the next stream makes its own reader; this one
            # has had every report. It is left to finish with its process rather than closed under it.
            self.stream_reader = None
            if replay:
                self.dying.append(self.replay_proc)
                self.replay_proc = None
                self._finish_replay()
            else:
                self.dying.append(self.proc)
                self.proc = None
                self._finish_live()
        return finished

    def _spawn_replay_chunk(self, reading, index, follows=False):
        if _streamable(reading.voice, reading.language, reading.overrides):
            return self._spawn_stream(reading, index, follows, replay=True)
        text = self._spoken(reading, index, follows)
        self._spawn_media()
        upcoming = None
        if index not in reading.cues and index + 1 < len(reading.chunks) and index + 1 not in reading.cues:
            upcoming = _ahead(reading, index + 1)
        rate, volume = _delivery(reading, index)
        try:
            proc = _spawn_speech(reading.voice, rate, text, self._error_path("replay"),
                                 reading.language, reading.overrides, upcoming, volume)
        except OSError:
            return False
        self.replay_reading = reading
        self.replay_proc = proc
        self.replay_paused = False
        self.replay_chunk = index
        if index == 0 or index not in reading.cues:
            self.chunk_since = time.time()  # a cue goes on with the sentence it follows
        self._at(reading, index)
        reading.status = "replaying"
        self._started(reading, index)
        return True

    def _mark_current(self, reading=None):
        """This session reads now, so the media keys act on it. A pointer that cannot be written
        leaves the keys where they were: the reading goes on all the same, and is never lost.

        A reading a reader front end started (`by` "reader") marks it too while it sounds: whoever
        stops what the voice was reading (the add-on's follow, when the user writes in a session)
        finds it there and ends it. When the reading has ended and nothing else plays, is paused or
        waits here, `_current_back` puts the pointer back to the session with the voice.
        """
        try:
            state.set_current(self.session)
            self.reader_followed = reading is not None and reading.by == "reader"
        except OSError:
            pass

    def _current_back(self):
        """A reader's reading has ended: the pointer the keys follow goes back to the session with the voice.

        Point 2 of the policy: when the reading ends, the voice is with the session it was with
        before, the one pinned (`ownership.owner`, `vc stay`) or the one the user last wrote in,
        and with nobody when there is none. A pointer another session or a message has set since
        is left as it is; a reading of an agent keeps the pointer on its own session, as it always did.

        A text that reads on has not ended while it is in the list: between two batches nothing
        plays or waits here for a moment, the next batch may be on its way, and a key pressed in
        that moment is meant for the text. So the pointer stays until the text has left the list.
        """
        if not self.reader_followed:
            return
        if (self.current is not None or self.replay_reading is not None or self.queue
                or self.live_paused or self.replay_paused):
            return
        if any(reading.by == "reader" for reading in self.history):
            return  # its text is still in the list: it has not ended
        self.reader_followed = False
        try:
            if state.current_session() != self.session:
                return
            owner = ownership.owner()
            if owner:
                state.set_current(owner)
            else:
                os.unlink(state.CURRENT)
        except OSError:
            pass

    def _start_next(self):
        waited, self.voice_elsewhere = self.voice_elsewhere, False
        if self.proc is not None or self.replay_reading is not None:
            return
        if self.live_paused or state.is_disabled():
            return
        if self.queue and not self._take_voice(waited=waited, reading=self.queue[0]):
            # Another controller has the voice: what is here waits, and the serving loop asks again.
            if not waited:
                self._sync_media()  # written once, not at every ask
            return
        if self.queue:
            self._mic_tick(force=True)  # a look before a reading starts: a microphone may have come into use
        if self.held:
            self._sync_media()
            return
        while self.queue:
            reading = self.queue.pop(0)
            self.live_chunk = 0
            self._mark_current(reading)
            lead, self.cut_pause = (CUT_PAUSE_MS if self.cut_pause else 0), False
            if not self._spawn_live_chunk(reading, 0, follows=True, lead=lead):
                reading.status = "failed"
                self.current = None
                self._forget_reader(reading)
                continue
            self.cursor = self._history_index(reading)
            if reading.kind == "ping" and reading.reply is not None:
                self.pinged = reading.reply  # announced now: Play reads it from here on (see _play_pinged)
            self._mark_active()
            self._sync_media()
            return
        self.cut_pause = False
        self._sync_media()

    # --- one voice at a time ---------------------------------------------
    def _take_voice(self, asked=False, waited=False, reading=None):
        """Take the one voice of the machine for speech that is about to start. True when this controller has it.

        At most one controller has a reading sounding (see sounding.py). When another one has
        the voice, what was to start does not: the caller starts nothing, the reading stays in
        line or paused, and the serving loop asks again (see _voice_tick). What comes by itself
        never takes the voice. The listener's own action does (`asked`, here or for the whole
        command, see handle): a key that starts speech, a reading sent with `take`, the switch.
        Then the controller that has the voice is asked to give way first (see _ask_for_voice).
        A reading that has `waited` for the voice starts a beat after the voice is free, not
        the instant it is (see _voice_settled). And while the listener's own action is taking the
        voice somewhere (sounding.take_begins), nothing that comes by itself starts: the voice
        may be free for a moment in the middle of that take. The session is marked current when
        it takes the voice, so the keys act on what sounds.
        """
        voice = self.one_voice
        if voice is None or voice.mine:
            return True  # it is here already; or this controller does not serve, and shuts nobody out
        asked = asked or self.asked
        if not asked and (sounding.take_under_way() or (waited and not self._voice_settled())):
            self.voice_elsewhere = True
            return False
        if not voice.take(asked=asked) and not (asked and self._ask_for_voice()):
            self.voice_elsewhere = True
            return False
        self.voice_free_since = None
        self._mark_current(reading)
        return True

    def _voice_settled(self):
        """True when the voice has been free for a beat (VOICE_BEAT), as a reading that waited finds it.

        The moment a reading ends, or is stopped, is often the moment the listener starts the
        next thing: the reader app ends its reading and reads the new selection, a pause is taken
        back. What waited would slip in between, say a word and be cut off. So it starts when
        nobody has had the voice for a beat. Nothing is locked to find that out (sounding.holder).

        The record may name a controller that died, whose process number another process has
        now. The lock is asked about that once a second, and a record nobody stands behind is
        taken out (OneVoice.clear_stale): what waits here does not wait for ever.
        """
        if sounding.holder() is not None:
            self.voice_free_since = None
            now = time.monotonic()
            if now - self.stale_looked >= STALE_LOOK_SECONDS:
                self.stale_looked = now
                self.one_voice.clear_stale()
            return False
        if sounding.take_under_way():
            self.voice_free_since = None
            return False
        now = time.monotonic()
        if self.voice_free_since is None:
            self.voice_free_since = now
        return now - self.voice_free_since >= VOICE_BEAT

    def _ask_for_voice(self):
        """Ask the controller that has the voice to give way, and take the voice. True when this controller has it.

        The listener's own action takes the voice, as `vc say --now` always did: the controller
        that has it is told `interrupt`, which ends what plays there and drops what waits, and
        which a controller of any version obeys. It lets the voice go before it answers. One
        that does not give way in time keeps the voice, and what was to start here waits.

        The take is said to be under way for as long as it lasts (sounding.take_begins): the
        voice is free for a moment between the other controller letting it go and this one
        taking it, and nothing that comes by itself, there or anywhere, starts in that moment.
        """
        voice, told = self.one_voice, None
        deadline = time.monotonic() + GIVE_WAY_SECONDS
        sounding.take_begins()
        try:
            while True:
                if voice.take(asked=True):
                    return True
                other = sounding.holder()
                if other and other not in (voice.session, told):
                    told = other
                    try:
                        client.command(other, "interrupt")
                    except (OSError, ValueError):
                        pass  # it is gone, or slow to answer: the lock says which
                    state.log("VOICE asked of session %s, for the listener" % other)
                    continue
                if time.monotonic() >= deadline:
                    return False
                time.sleep(0.02)
        finally:
            sounding.take_ends()

    def _sounding(self):
        """True while a speech process of this controller makes sound. One the listener paused makes none."""
        return self._active_proc() is not None and not self._active_paused()

    def _waits_for_voice(self):
        """True while a reading here waits because another controller has the voice."""
        return bool(self.voice_elsewhere and self.queue)

    def _settle_voice(self):
        """Let the voice go when nothing of this controller sounds any more, so that what waits elsewhere may speak.

        Called when the serving loop has looked at everything, and before a command is answered,
        never between two sentences or two readings, which follow each other in one step. So the
        voice stays here from the first sentence of a reading to the end of the last one that
        waits behind it, and it is free the moment the listener pauses.

        With nothing in line here, nothing waits for the voice either: the next reading that
        comes has not waited, whatever was dropped here before it (see _take_voice).
        """
        self._current_back()  # a reader's reading that has ended leaves the pointer with the voice
        if not self.queue:
            self.voice_elsewhere, self.voice_free_since = False, None
        voice = self.one_voice
        if voice is None or not voice.mine:
            return
        if self._sounding():
            self.keep_voice_until = 0.0
            return
        if time.time() < self.keep_voice_until:
            return
        self.keep_voice_until = 0.0
        lingering, self.lingering = self.lingering, None
        if (lingering is not None and lingering.by == "reader" and not self.queue
                and lingering is not self.current and lingering is not self.replay_reading):
            self._forget_reader(lingering)  # no next batch came, and no bridge said it ended
        voice.free()

    def _linger(self, reading):
        """Keep the voice for a moment after the last sentence of a reading that reads on.

        The reader bridge hands a text over in batches, and says that a reading is over a moment
        after its last sentence (bridge.GRACE_SECONDS): the next batch may be on its way. Without
        this moment, what waits in another controller would start between two batches, or under
        the sound of the end, which a front end may ask for then (see cue). Only a reading that was
        said to its end keeps the voice, and only while nothing sounds or waits here.
        """
        voice = self.one_voice
        if (voice is not None and voice.mine and reading is not None and reading.reads_on
                and reading.status == "played" and not self.queue and not self._sounding()):
            self.keep_voice_until = time.time() + KEEP_SECONDS
            self.lingering = reading

    def _voice_tick(self):
        """One look of the serving loop at the one voice: what waited for it starts once it is free.

        What still waits when the voice has been switched off is dropped: nothing is read from
        then on, and said when the voice comes on again it would be old.
        """
        try:
            if self.queue and self.proc is None and self.replay_reading is None and not self.live_paused:
                if state.is_disabled():
                    dropped = list(self.queue)
                    for reading in dropped:
                        reading.status = "dropped"
                    self.queue.clear()
                    for reading in dropped:
                        self._forget_reader(reading)
                    self._sync_media()
                else:
                    self._start_next()
        finally:
            self._settle_voice()  # also when a start raised: a voice taken for nothing is not kept

    # --- kinds, priorities and cuts --------------------------------------
    def _cut_due(self, reading=None):
        """True when a reading that waits cuts `reading`, or the live one: see CUTS."""
        reading = reading or self.current
        return reading is not None and any(reading.kind in CUTS[waiting.kind] for waiting in self.queue)

    def _stop_after_sentence(self):
        """Ask the open stream to stop after the sentence it is saying.

        A voice spoken one process a sentence needs no ask: the cut is made between two of its
        processes (see _finish_live and _finish_replay). The stream asked is the one the listener
        hears, the live reading's or a replay's. On macOS speak.py is asked with CUT_SIGNAL; on
        Windows windows_voices.py is asked with a `{"stop": true}` line on its input, which keeps
        stdin open until the stream has ended (see _spawn_stream).
        """
        proc = self.stream_proc
        if proc is None or proc is not self._active_proc() or self._active_paused() or proc.poll() is not None:
            return
        if self.stream_control:
            try:
                proc.stdin.write(b'{"stop": true}\n')
                proc.stdin.flush()
            except (OSError, ValueError):
                pass  # its input has ended: the stream has said all it was fed, or is ending
            return
        if CUT_SIGNAL is None or platforms.IS_WINDOWS:
            return
        try:
            os.kill(proc.pid, CUT_SIGNAL)
        except OSError:
            pass

    def _cut_live(self, reading):
        """End the live reading after the sentence it has said, and start what cut it after a short pause."""
        reading.status = "cut"
        self.current = None
        self.proc = None
        self.live_paused = False
        self.active_since = None
        self.cut_pause = True
        self._forget_reader(reading)
        self._sync_media()
        self._start_next()

    def _finish_live(self, going_on=None):
        """The live speech process has ended: go on with the reading, cut it, or start what is next.

        `going_on` is the chunk to go on with when it is not the one after `live_chunk`: a stream
        that stopped early has said the chunks before it and no more.
        """
        reading = self.current
        code = self.proc.returncode if self.proc is not None else 0
        if reading is not None and code:
            # A positive code is a failed speech command; a negative one means
            # something outside killed it. Neither counts as played.
            self.proc = None
            if code > 0 and self._speech_failed(reading, code, "live"):
                self._sync_media()
                return
            reading.status = "failed" if code > 0 else "interrupted"
            self.current = None
            self.live_paused = False
            self.active_since = None
            self._forget_reader(reading)
            self._sync_media()
            self._start_next()
            return
        next_index = self.live_chunk + 1 if going_on is None else going_on
        if reading is not None and next_index < len(reading.chunks):
            self.proc = None
            if self._cut_due():
                self._cut_live(reading)
                return
            if self._spawn_live_chunk(reading, next_index, follows=True):
                self._sync_media()
                return
            reading.status = "failed"
            self.current = None
            self.proc = None
            self.live_paused = False
            self.active_since = None
            self._forget_reader(reading)
            self._sync_media()
            self._start_next()
            return
        if reading is not None:
            reading.status = "played"
        self.current = None
        self.proc = None
        self.live_paused = False
        self.active_since = None
        if reading is not None and not reading.reads_on:
            self._forget_reader(reading)  # a text read on in batches stays until the bridge says it has ended
        self._sync_media()
        self._start_next()
        self._linger(reading)

    def _signal(self, proc, sig):
        if not proc:
            return
        if platforms.IS_WINDOWS:
            return  # no signals to send: stopping a process ends it (see _stop_proc)
        try:
            os.killpg(proc.pid, sig)
        except OSError:
            try:
                os.kill(proc.pid, sig)
            except OSError:
                pass

    def _reap_active(self):
        if self._reap_replay():
            return True
        if self.dying:
            self.dying = [proc for proc in self.dying if proc.poll() is None]
        return self._reap_live()

    def _reap_replay(self):
        """Follow the replay's speech process. True when it has ended.

        A replay spoken through a stream is judged as the live reading is (see _reap_live): its
        reports first. One that ended before its last report was asked to stop after a sentence:
        the replay goes on, or gives way, after the last chunk it said.
        """
        proc = self.replay_proc
        if proc is None or proc.poll() is None:
            return False
        if self.stream_proc is not None and self.stream_proc is proc:
            if self._drain_stream():  # it has exited: everything it printed is in the pipe now
                return True
            said, first = self.stream_done, self.stream_first
            self._stop_stream()
            if proc.returncode == 0:
                if said >= first and self.replay_reading is not None:
                    self._at(self.replay_reading, said)  # a stream that said nothing leaves the place where it began
                self._finish_replay(going_on=said + 1)
                return True
        self._finish_replay()
        return True

    def _reap_live(self):
        """Follow the live speech process. True when its reading has finished or it has ended.

        A stream reports each chunk it has said, so its reports are taken before
        the process is judged. A stream that has exited has left all it printed
        in the pipe; only one that exits before its last report cut the reading
        short. Judged the other way round, a reading said through to its end
        looked cut short, and its later sentences were said again. The reports
        are taken first whichever reading the stream speaks: a replay's too.
        """
        if self._drain_stream():
            return True
        if self.proc is None or self.proc.poll() is None:
            return False
        if self.stream_proc is not None and self.stream_proc is self.proc:
            if self._drain_stream():  # it has exited: everything it printed is in the pipe now
                return True
            # The stream ended before it had said all it was fed. Asked to stop after a sentence
            # (a cut), it has said the chunks it reported and no more: the reading goes on, or is
            # cut, after the last of them. A stream that failed is judged as a failure.
            said = self.stream_done
            self._stop_stream()
            if self.proc.returncode == 0:
                if said >= self.stream_first and self.current is not None:
                    self._at(self.current, said)  # a stream that said nothing leaves the place where it began
                self._finish_live(going_on=said + 1)
                return True
        self._finish_live()
        return True

    def _move_on(self):
        """One look of the serving loop at the speech processes: what the stream said, and what has ended."""
        if self.dying:
            self.dying = [proc for proc in self.dying if proc.poll() is None]
        self._reap_live()  # it takes the reports of the open stream first, a replay's too
        self._reap_replay()

    def _forget_stream(self):
        """Forget the open stream without closing its pipe yet (see _stop_proc on Windows).

        Its input is closed, so a helper still reading it hears the end: a chunk it was fed but has
        not begun is not begun, and a helper waiting for more input ends. `_stop_proc` on Windows
        ends the process before closing the pipe its reader thread is on (see there).
        """
        proc = self.stream_proc
        if proc is not None and proc.stdin is not None and not proc.stdin.closed:
            try:
                proc.stdin.close()
            except (OSError, ValueError):
                pass
        self.stream_proc = None
        self.stream_buffer = b""
        self.stream_control = False

    def _stop_stream(self):
        """Forget the open stream, which has ended by itself."""
        if self.stream_reader is not None:
            self.stream_reader.close()
            self.stream_reader = None
        self._forget_stream()

    def _end_proc_now(self, proc):
        """Windows ends a process at once; there is no polite signal to ask it with."""
        try:
            proc.terminate()
        except OSError:
            pass
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass

    def _stop_proc(self, proc):
        if proc is not None and proc is self.stream_proc:
            if platforms.IS_WINDOWS:
                # End the process before closing its pipe. On Windows closing a pipe whose read is
                # still waiting blocks until the writer writes or ends: closing first waited for the
                # stream's next line, and a paused stream said its next sentence meanwhile.
                self._forget_stream()
                self._end_proc_now(proc)
                if self.stream_reader is not None:
                    self.stream_reader.close()
                    self.stream_reader = None
                return
            self._stop_stream()
        if not proc:
            return
        if platforms.IS_WINDOWS:
            self._end_proc_now(proc)
            return
        self._signal(proc, signal.SIGCONT)
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            try:
                proc.terminate()
            except OSError:
                pass
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self._signal(proc, signal.SIGKILL)
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass

    def pause(self):
        # If the reading just ended, pause the next one that auto-started
        # rather than acknowledging a pause while audio keeps going.
        self._reap_active()
        reading = self._active_reading()
        if reading is None or self._active_paused():
            return self.status()
        proc = self._active_proc()
        if proc is None:
            return self.status()
        self._drop(("step",))  # a step that waits can no longer be said at once (see _take_step)
        if _restart_mode():
            # Stop generating; the already-buffered tail drains to silence.
            # Resume starts this sentence again, so no queue is resumed.
            self._stop_proc(proc)
            if self.replay_reading is not None:
                self.replay_proc = None
                self.replay_paused = True
            else:
                self.proc = None
                self.live_paused = True
            self._sync_media()
            return self.status()
        if PAUSE_SETTLE > 0:
            time.sleep(PAUSE_SETTLE)
            self._reap_active()
            proc = self._active_proc()
            if proc is None or self._active_paused():
                return self.status()
        self._signal(proc, signal.SIGSTOP)
        if self.replay_reading is not None:
            self.replay_paused = True
        else:
            self.live_paused = True
        self._sync_media()
        return self.status()

    def resume(self):
        if self._reap_active():
            return self.status()
        reading = self._active_reading()
        if reading is None:
            if not self.queue:
                self._play_idle()
            return self.status()
        if not self._active_paused():
            return self.status()
        if not self._take_voice(asked=True, reading=reading):
            return self.status()  # the controller that has the voice did not give way: it stays paused
        if _restart_mode():
            if self.replay_reading is not None:
                index = self.replay_chunk
                if self._spawn_replay_chunk(reading, index):
                    self._sync_media()
                else:
                    self.replay_paused = False
                    self._finish_replay(failed=True)  # goes on with what is next
            else:
                index = self.live_chunk
                if self._spawn_live_chunk(reading, index):
                    self._sync_media()
                else:
                    reading.status = "failed"
                    self.current = None
                    self.live_paused = False
                    self.active_since = None
                    self._forget_reader(reading)
                    self._sync_media()
                    self._start_next()
            return self.status()
        proc = self._active_proc()
        if proc is None:
            return self.status()
        self._signal(proc, signal.SIGCONT)
        if self.replay_reading is not None:
            self.replay_paused = False
            if self._replay_yields():
                self._stop_after_sentence()  # what came while it was paused is new to it: it gives way
        else:
            self.live_paused = False
            if self._cut_due():
                self._stop_after_sentence()  # what came while it was paused cuts it after this sentence
        self._sync_media()
        return self.status()

    def toggle(self):
        reading = self._active_reading()
        if reading is None:
            if not self.queue:
                self._play_idle()
            return self.status()
        if self._active_paused():
            return self.resume()
        if self._active_proc() is None:
            return self.status()
        return self.pause()

    def interrupt(self, keep=None, hand_over=False, unless_waiting=False):
        """End what plays and drop what waits. Return the status.

        With `unless_waiting`, a controller in which nothing plays or is paused, and whose readings
        only wait for the controller that has the voice, is left as it is. That is for whoever
        stops what is being read to read something else (say.stop): what waits for the voice was
        not being read, and it is said when the voice is free again.

        `keep` names kinds of reading that are kept: the hush of a new message keeps the prompt
        lines of other sessions (["prompt"]), whose agents are still blocked. A kept reading that
        waits is said at once, and one that is being said goes on to its end, since a prompt line
        is said in full. One the listener paused ends, as everything else does: kept paused, it
        would hold back every reading after it. A double press, `vc stop`, `off` and anything else
        keep nothing.

        With `hand_over`, the kept readings leave this controller instead, and nothing more is said
        here: the answer lists them in `handed`, the one that was being said first, whole, then
        those that waited, in their order (see _handed). The voice moved to another session, whose
        controller the front end gives them to, so that one voice speaks and the media keys stay
        with that session.
        """
        if unless_waiting and self._waits_for_voice() and self._active_reading() is None:
            return self.status()
        kept = {kind for kind in keep if kind in KINDS} if isinstance(keep, list) else set()
        handed, ended = [], []
        self.keep_voice_until = 0.0  # the listener asked for quiet: the voice is kept for nothing
        # The heartbeat ends with everything else: the listener asked for quiet, or a new prompt
        # starts a turn of its own. The front end arms it again as its turn goes on.
        self.beat = None
        if self.replay_proc:
            self._stop_proc(self.replay_proc)
            self.replay_proc = None
        if self.replay_reading:
            self.replay_reading.status = "interrupted"
            ended.append(self.replay_reading)
            self.replay_reading = None
        self.replay_paused = False
        live = self.current
        said = live is not None and live.kind in kept and self.proc is not None and not self.live_paused
        if not said or hand_over:
            if self.proc:
                self._stop_proc(self.proc)
            if live is not None:
                live.status = "handed" if said else "interrupted"
                if said:
                    handed.append(live)
                else:
                    ended.append(live)
            self.proc = None
            self.current = None
            self.live_paused = False
            self.active_since = None
            self.cut_pause = False
        for reading in self.queue:
            if reading.kind not in kept:
                reading.status = "dropped"
                ended.append(reading)
            elif hand_over:
                reading.status = "handed"
                handed.append(reading)
        self.queue[:] = [reading for reading in self.queue if reading.kind in kept and not hand_over]
        for reading in ended:
            self._forget_reader(reading)
        self._sync_media()
        if self.queue:
            self._start_next()  # what was kept is said now, after the line that is being said if there is one
        answer = self.status()
        if hand_over:
            answer["handed"] = [self._handed(reading) for reading in handed]
        return answer

    @staticmethod
    def _handed(reading):
        """A reading that leaves this controller, as the fields of an `enqueue` that adds it to another.

        Its text is the whole reading without its cues, as a controller that does not know cues
        says it; a ping keeps the reply it announces. A line keeps the session it speaks for, so
        that the controller it goes to reads it in the voice of other sessions when it is one.
        """
        found = {"reading_id": reading.id, "text": reading.text, "kind": reading.kind,
                 "language": reading.language, "voice": reading.voice, "rate": reading.rate}
        if reading.sender is not None:
            found["sender"] = reading.sender
        if reading.reply is not None:
            found["reply"] = dict(reading.reply)
        return found

    def end(self, ids):
        """End the readings with these ids and leave every other reading alone. Return the status.

        `interrupt` ends everything that plays or waits here, the readings of other front ends
        included. A front end that leaves, or that replaces its own reading, ends only what it
        added. A reading that waits is dropped. The one that plays, is paused or is being replayed
        is left as a skip leaves it, and what waits goes on. A replay that ends this way ends its
        run: the list does not go on after it. An id that names nothing, or a reading that has
        been read, is no matter.
        """
        wanted = {value for value in ids if isinstance(value, str)} if isinstance(ids, list) else set()
        for waiting in list(self.queue):
            if waiting.id in wanted:
                waiting.status = "dropped"
                self.queue.remove(waiting)
        ended = False
        live = self.current
        if live is not None and live.id in wanted:
            ended = True
            self._stop_proc(self.proc)
            self.proc = None
            self.current = None
            self.live_paused = False
            self.active_since = None
            live.status = "skipped"
        replay = self.replay_reading
        if replay is not None and replay.id in wanted:
            ended = True
            self._stop_proc(self.replay_proc)
            self._finish_replay(skipped=True)  # the run ends here: what waits goes on
        for reading in list(self.history):
            if reading.id in wanted and reading.by == "reader":
                self._forget_reader(reading)  # it leaves the list: it was one-time (see _forget_reader)
        if ended:
            self._sync_media()
            self._start_next()  # the voice is free: what waits goes on
        return self.status()

    def _elsewhere(self, sender):
        """True when a line speaks for another session than this controller's own.

        Such a line is read in the voice chosen for other sessions in its language (`others_voices`, see
        voices.for_others): a ping, the line of what waits there, and the reply Play reads after
        a ping. A line of this session, and one that names no session, has the voice of all.
        """
        return state.session_key(sender) != state.session_key(self.session)

    def enqueue(self, payload, live=False):
        """Take a reading and put it where its kind says (see KINDS). Return the answer.

        The answer says `added`: True when the reading was taken, to play now or to wait its
        turn. A step can be turned away, with `why` (see _take_step), and so can any reading
        while a microphone is in use (`why` "held", see _refuse_held). A ping that came when
        MAX_PINGS were waiting was `merged` into one line. A ping may carry the reply it announces,
        `reply` (see _reply): once the ping has been said, Play reads that reply when nothing plays
        (see _play_pinged). A final reply may name the reading it `follows` (see _place): when that
        one no longer plays or waits, and something else was said after it, the reply is `late`,
        not said and kept in the list (`listed`). A line may name the session it speaks for,
        `sender`: the line of another session is read in the voice of other sessions (see
        _elsewhere), and so is the reply its ping announces.

        A reading that was taken while another controller has the voice waits for it (see
        _take_voice), and the answer says `voice` "elsewhere". When it came by itself, and one
        more reading waits than before, the short sound `arrived` says so (see _sound), once:
        its words come when the voice is free. A reading the listener asked for now (`take`
        true: a `read` of the reader bridge, `vc say --now`) takes the voice from that controller,
        and goes first in line here (see _place). A final reply may say that it `reads_on`: more
        of its text may follow, and the voice is kept for a moment after its last sentence (see
        _linger).

        `by` "reader" says that a reader front end started the reading (the bridge, `vc say`),
        and `label` what that front end calls what it reads, such as the name of the app the
        text is in. They are kept with the reading for the state every front end shows (see
        _media and sounding.now), and they decide that the reading is one-time: it leaves the
        list when its text ends, by `end` or by its end fate (see _forget_reader). Any other
        reading is an agent's.
        """
        if state.is_disabled():
            return {"ok": False, "error": "disabled", "added": False}
        kind = payload.get("kind") or "final"
        if kind not in KINDS:
            return {"ok": False, "error": "unknown kind: %s" % str(kind)[:20], "added": False}
        text = payload.get("text") or ""
        if not text.strip():
            return {"ok": False, "error": "empty reading", "added": False}
        if kind == "prompt":
            # Something waits for the user, whether or not the line can be said now: the heartbeat
            # keeps quiet until its front end renews it, once the user has answered.
            self.user_waits = True
        reading_id = payload.get("reading_id") or "reading-%d" % int(time.time() * 1000)
        if reading_id in self.passed or any(reading.id == reading_id for reading in self.history):
            return {"ok": True, "duplicate": True, "added": False}
        voice = payload.get("voice") or self.voice
        try:
            rate = int(payload.get("rate") or self.rate)
        except (TypeError, ValueError):
            rate = self.rate
        config = state.load_config()
        # A reading said at the setting (its normal speed times the multiple) takes its language's own
        # speed, if one is set (`vc config rate.es 140`); a speed a front end gave of its own is kept.
        if rate == state.speech_rate(config):
            rate = voices.reading_rate(config, payload.get("language")) or rate
        reading = Reading(
            reading_id, text, voice, rate, kind,
            payload.get("language"), config.get("voices"),
            segments=payload.get("segments"),
        )
        continues = payload.get("continues")
        if kind == "final" and isinstance(continues, str) and continues:
            reading.continues = continues  # the rest of that reading's text (see _new_to)
        follows = payload.get("follows")
        if kind == "final" and isinstance(follows, str) and follows:
            reading.follows = follows  # said right after that reading, or not at all (see _place)
        reading.reads_on = kind == "final" and payload.get("reads_on") is True
        reading.takes = kind != "step" and payload.get("take") is True
        if payload.get("by") == "reader":
            reading.by = "reader"
            reading.label = sounding.title(payload.get("label")) or None
        sender = payload.get("sender")
        if isinstance(sender, str) and sender:
            # The session the line speaks for. One ping of a session waits at a time (see _replace_ping),
            # and the line of another session is read in the voice chosen for other sessions.
            reading.sender = sender
            if self._elsewhere(sender):
                reading.overrides = voices.for_others(reading.overrides, config.get("others_voices"),
                                                      reading.language)
        if kind == "ping":
            reading.reply = _reply(payload.get("reply"))
            if reading.reply is not None:
                # Read in the voice that said the ping: the reply speaks for the same session.
                reading.reply.update(voice=voice, rate=rate)
                if reading.sender is not None:
                    reading.reply["sender"] = reading.sender
        self._mic_tick(force=True, anyway=True)  # a microphone that came into use refuses what comes now
        if self.held:
            return self._refuse_held(reading)
        if kind in LIVE_ONLY or live:
            self.passed.append(reading_id)
        else:
            self._keep(reading)
        answer = {"ok": True, "added": True}
        if kind == "step":
            why = self._take_step(reading)
            if why:
                answer.update(added=False, why=why)
        elif reading.follows is not None and self._after(reading.follows) is None:
            # It belongs right after a reading that something else was said after, or that is gone: said
            # now it would seem to belong to what was heard last. It stays in the list, after that reading.
            reading.status = "dropped"
            answer.update(added=False, why="late", listed=True)
        else:
            waited = len(self.queue)
            self._drop(DROPS[kind])
            if kind == "ping" and self._replace_ping(reading):
                answer["replaced"] = True
            elif kind == "ping" and self._merge_ping(reading):
                answer["merged"] = True
            else:
                # The record is written after the reading has started, or has been found to wait: written
                # in between, it would say for that instant that a reading waits while nothing plays, and
                # a front end that looked just then would show "has a reply waiting" for a reply being read.
                self._place(reading, sync=False)
            if self._cut_due() or self._replay_yields():
                self._stop_after_sentence()
            self._start_next()
            self._sync_media()                 # the record says how many replies wait behind a reading
            if self._waits_for_voice():
                answer["voice"] = "elsewhere"  # it waits for the controller that has the voice
                if len(self.queue) > waited and not self.asked and self.voice_free_since is None:
                    # One more reading waits than before, and it came by itself: the sound says so, once.
                    # A reading that took the place of one that waited (a newer update, a newer ping of
                    # the same session) is nothing new to wait for. Nor is one that comes in the beat
                    # after the voice was let go (see _voice_settled): its words are a moment away.
                    self._sound("arrived")
        answer.update(queued=len(self.queue), history=len(self.history))
        return answer

    def _refuse_held(self, reading):
        """Take nothing new while a microphone is in use, and keep nothing for later (see _mic_hold).

        A final reply still goes into the list, unheard, and the keys start from it: Previous or
        Next reads it from its start once the user has spoken. Any other kind is dropped, as if it
        had never come; its id is remembered, so that one sent again is still a duplicate.
        """
        reading.status = "dropped"
        answer = {"ok": True, "added": False, "why": "held"}
        if reading.kind == "final":
            self._keep(reading)
            self.cursor = len(self.history) - 1
            self.last_position = (reading, 0)
            answer["listed"] = True
        else:
            self.passed.append(reading.id)
        answer.update(queued=len(self.queue), history=len(self.history))
        return answer

    def _text_ids(self, reading):
        """The ids of the readings of one reader's text: `reading` and the batches linked to it by `continues`.

        The reader bridge hands a text over in batches (`read`, then `appends` that name the batch before
        in `continues`). They are one text for the keys (see _batches) and one reading for the policy that
        a reader's reading is one-time: its batches leave the list together when the text ends.
        """
        if reading is None:
            return set()
        known = {item.id: item for item in self.history if item.by == "reader"}
        known.setdefault(reading.id, reading)
        seen, todo = {reading.id}, [reading]
        while todo:
            item = todo.pop()
            earlier = known.get(item.continues)
            if earlier is not None and earlier.id not in seen:
                seen.add(earlier.id)
                todo.append(earlier)
            for other in known.values():
                if other.continues == item.id and other.id not in seen:
                    seen.add(other.id)
                    todo.append(other)
        return seen

    def _leave_list(self, reading):
        """Take one reading of a reader's text out of the list, and remember its fate for the bridge."""
        index = self.history.index(reading)
        self.history.remove(reading)
        if self.cursor > index:
            self.cursor -= 1
        elif self.cursor == index and self.cursor >= len(self.history):
            self.cursor = len(self.history) - 1
        if self.last_position is not None and self.last_position[0] is reading:
            self.last_position = None
        for entry in self.ended:
            if entry["id"] == reading.id:
                entry["status"] = reading.status
                break
        else:
            self.ended.append({"id": reading.id, "status": reading.status})
        if reading.id not in self.passed:
            self.passed.append(reading.id)

    def _forget_reader(self, reading):
        """A reader's reading leaves the list when its text ends: Previous, Next and Play find nothing of it.

        Decided by the reading's `by` ("reader"), not by the name of its session. The readings of the
        text are its batches (see _text_ids): they leave together, and one that still waits is dropped.
        Their fates are kept for a moment (see ended), for the bridge that follows them.
        """
        if reading is None or reading.by != "reader":
            return
        ids = self._text_ids(reading)
        for waiting in list(self.queue):
            if waiting.id in ids:
                waiting.status = "dropped"
                self.queue.remove(waiting)
        for item in list(self.history):
            if item.id in ids:
                self._leave_list(item)

    def _keep(self, reading):
        """Add a reading to the history, which keeps the latest MAX_HISTORY."""
        self.history.append(reading)
        if len(self.history) > MAX_HISTORY:
            dropped = len(self.history) - MAX_HISTORY
            self.history = self.history[-MAX_HISTORY:]
            if self.cursor >= 0:
                # Keep the cursor on the same reading, not the same position.
                self.cursor = max(-1, self.cursor - dropped)

    def _drop(self, kinds):
        """Drop the readings of these kinds that wait."""
        for waiting in [waiting for waiting in self.queue if waiting.kind in kinds]:
            waiting.status = "dropped"
            self.queue.remove(waiting)

    def _place(self, reading, sync=True):
        """Put a reading in line by its RANK: after those that rank as high or higher, before the rest.

        A reading that `follows` another goes right after that one: first in line when that one
        plays, or was said last and nothing plays now. Nothing that comes later goes between
        them, so a prompt line or a ping that ranks higher waits for both: what follows a reply,
        such as a line of the answers its question offers, is heard with it.

        A reading the listener asked for now (`takes`) goes first, whatever its rank: what stopped
        the reading before it (say.stop) left in line here only what had waited for the voice of
        another controller, and that is said after it.

        The record is written at once (see _media), unless the caller writes it itself when it has
        gone on (`sync` false, see enqueue).
        """
        index = None if reading.follows is None else self._after(reading.follows)
        if index is None and reading.takes:
            index = 0
            while index < len(self.queue) and self._follows_on(index):
                index += 1  # after what belongs to the reading that was said last
        elif index is None:
            rank = RANK[reading.kind]
            index = next((number for number, waiting in enumerate(self.queue)
                          if RANK[waiting.kind] > rank and not self._follows_on(number)), len(self.queue))
        else:
            while index < len(self.queue) and self._follows_on(index):
                index += 1  # after what follows that reading already
        self.queue.insert(index, reading)
        if sync:
            self._sync_media()                 # the record says how many replies wait behind a reading

    def _after(self, reading_id):
        """Where a reading that follows `reading_id` goes: right after it when it waits, first in line when it plays
        or is paused, or when nothing plays and its words were the last that began; None when it is none of those."""
        for number, waiting in enumerate(self.queue):
            if waiting.id == reading_id:
                return number + 1
        live = self.current
        if (live.id if live is not None else self.last_said) == reading_id:
            return 0
        return None

    def _follows_on(self, index):
        """True when the reading that waits at `index` follows the one before it: the one that waits there, or for the
        first in line, the one that plays, or that was said last when nothing plays."""
        follows = self.queue[index].follows
        if follows is None:
            return False
        if index:
            return follows == self.queue[index - 1].id
        live = self.current
        return follows == (live.id if live is not None else self.last_said)

    def _merge_ping(self, reading):
        """Fold a ping into one line when MAX_PINGS pings wait already. Return True when it was folded.

        The line says how many it stands for, from the word list ("Two more sessions finished.")
        and waits where the first ping it took in would have waited. It carries the reply of the
        newest ping it took in, which Play reads after it.
        """
        pings = [waiting for waiting in self.queue if waiting.kind == "ping"]
        if sum(1 for waiting in pings if not waiting.merged) < MAX_PINGS:
            return False
        line = next((waiting for waiting in pings if waiting.merged), None)
        count = (line.merged if line is not None else 0) + 1
        if count == 1:
            words = vc_words.say("ping.one_more")
        else:
            words = vc_words.say("ping.more", count=vc_words.number(count))
        merged = Reading("pings-" + reading.id, words, reading.voice, reading.rate, "ping", vc_words.LANGUAGE,
                         reading.overrides)
        merged.merged = count
        merged.senders = (line.senders if line is not None else set()) | ({reading.sender} - {None})
        merged.reply = reading.reply or (line.reply if line is not None else None)
        if line is None:
            self._place(merged)
        else:
            line.status = "merged"
            self.queue[self.queue.index(line)] = merged
            self._sync_media()                 # the record says for which sessions readings wait
        reading.status = "merged"
        return True

    def _replace_ping(self, reading):
        """Let a newer ping of a session stand for the one of that session that waits. Return True when it did.

        A session that finishes twice before its first ping is said is announced once, with its
        newest reply: the newer ping takes the older one's place in line. When the older one was
        folded into the line of pings past MAX_PINGS, that line takes the newer reply and counts
        the session once. A ping that names no `sender` stands for nothing but itself.
        """
        if reading.sender is None:
            return False
        for number, waiting in enumerate(self.queue):
            if waiting.kind != "ping":
                continue
            if waiting.merged and reading.sender in waiting.senders:
                waiting.reply = reading.reply or waiting.reply
                reading.status = "merged"
                return True
            if not waiting.merged and waiting.sender == reading.sender:
                waiting.status = "dropped"
                self.queue[number] = reading
                return True
        return False

    def _why_no_step(self):
        """Why a step cannot be said at once: held, paused, playing or waiting. None when it can.
        Another controller that has the voice turns it away too (`elsewhere`, see _take_step).

        A replay that plays gives way to it after its sentence, as a step that plays does (see
        _replay_yields), and the list it would have gone on with is not taken up again.
        """
        if self.held:
            return "held"
        if self.live_paused or self.replay_paused:
            return "paused"
        if self.current is not None and self.current.kind != "step":
            return "playing"
        if any(waiting.kind != "step" for waiting in self.queue):
            return "waiting"
        return None

    def _take_step(self, reading):
        """Say a step the moment it comes, or never. Return None when it was taken, else why not.

        Something more important that plays, is paused or waits turns it away (a microphone in use
        did already, see enqueue): a step is about this moment, and the voice never falls behind
        the agent. A step that plays is cut by the newer one, gently: the newest wins.
        A replay that plays gives way to it the same way.
        The same words as the step said last, with nothing else said since, are a `repeat`.
        While another controller has the voice it is not said either (`elsewhere`): it would wait.
        The look and the taking are one step of this controller, so no other reading can come
        between them.
        """
        self._reap_active()  # a speech process that has just ended is not playing
        if _same(reading.text) == self.last_step:
            why = "repeat"
        else:
            why = self._why_no_step()
        if why is None and not self._take_voice(reading=reading):
            why = "elsewhere"
        if why is None:
            self._drop(DROPS["step"])
            self.queue.append(reading)
            self._sync_media()                 # the record says how many replies wait behind a reading
            if self._cut_due() or self._replay_yields():
                self._stop_after_sentence()
            self._start_next()
            if reading in self.queue and self.proc is None and self.replay_proc is None:
                self.queue.remove(reading)  # it could not start after all
                why = self._why_no_step() or "held"
        if why:
            reading.status = "dropped"
        return why

    # --- replay and history -------------------------------------------
    def _start_replay(self, index=None, chunk=0):
        """Play reading `index` of the list from chunk `chunk`; the readings after it follow.

        The list is a plain playlist (the owner): from the reading a
        key moves to, playback goes on through the list in order to its end (see _continue_after),
        and nothing remembers where the voice was before. A live reading that plays or is paused
        ends here, whatever its kind, and is not taken up again: a final reply is in the list, so
        the list reads it from its start when it comes to it, and any other kind is gone.
        """
        if state.is_disabled():
            return {"ok": False, "error": "disabled"}
        if not self.history:
            return {"ok": False, "error": "no history"}
        if index is None:
            index = self.cursor if 0 <= self.cursor < len(self.history) else len(self.history) - 1
        try:
            index = int(index)
        except (TypeError, ValueError):
            index = len(self.history) - 1
        index = max(0, min(len(self.history) - 1, index))
        reading = self.history[index]
        if reading is self.current:
            # This is the live reading. Replaying it beside itself would read it twice: start it again.
            return self._restart_live(chunk)
        if not self._take_voice(asked=True, reading=reading):
            return {"ok": False, "error": VOICE_ELSEWHERE}  # nothing here was touched
        self.cursor = index
        fresh = self.replay_reading is None  # a key pressed during a replay goes on with the same one
        ended = []
        if self.replay_proc:
            self._stop_proc(self.replay_proc)
        if self.replay_reading is not None:
            self.replay_reading.status = "interrupted"
            ended.append(self.replay_reading)
        self.replay_proc = None
        self.replay_reading = None
        self.replay_paused = False
        self._drop(("step",))  # a step that waits can no longer be said at once
        if self.current is not None:
            self._stop_proc(self.proc)  # a paused reading has none, or one held with a signal
            self.current.status = "interrupted"
            ended.append(self.current)
            self.current = None
            self.proc = None
            self.live_paused = False
        chain = self._text_ids(reading)
        for old in ended:
            if old.by == "reader" and old.id not in chain:
                self._forget_reader(old)  # another reading took the voice from a reader's text that ended
        was_queued = reading in self.queue
        self._mark_current(reading)
        chunk = max(0, min(len(reading.chunks) - 1, int(chunk or 0)))
        if fresh:
            self.replay_began = time.time()  # before the voice starts: a stream is fed by what is new to it
        if not self._spawn_replay_chunk(reading, chunk):
            self.active_since = None
            self._sync_media()
            self._start_next()  # the voice is free: what waits goes on
            return {"ok": False, "error": "say failed"}
        if was_queued:
            # Replaying a queued reading consumes it; otherwise it would play
            # again from the live queue after the replay ends.
            try:
                self.queue.remove(reading)
            except ValueError:
                pass
        self._mark_active()
        self._sync_media()
        return {"ok": True, "index": index, "total": len(self.history), "title": reading.title}

    def _restart_live(self, chunk=0):
        """Read the live reading again from a sentence. There is no replay beside it (see _start_replay)."""
        reading = self.current
        if not self._take_voice(asked=True, reading=reading):
            return {"ok": False, "error": VOICE_ELSEWHERE}  # it was paused, and it stays paused
        if self.proc:
            self._stop_proc(self.proc)
        self.proc = None
        self.live_paused = False
        chunk = max(0, min(len(reading.chunks) - 1, chunk))
        if not self._spawn_live_chunk(reading, chunk):
            reading.status = "failed"
            self.current = None
            self.active_since = None
            self._forget_reader(reading)
            self._sync_media()
            self._start_next()  # the voice is free: what waits goes on
            return {"ok": False, "error": "say failed"}
        self.cursor = self._history_index(reading)
        self._mark_active()
        self._sync_media()
        return {"ok": True, "index": self.cursor, "total": len(self.history), "title": reading.title}

    def _finish_replay(self, skipped=False, failed=False, going_on=None):
        """The replay's speech process has ended: its next sentence, the next reading of the list, or what waits.

        With nothing new, the reading is read to its end and the list goes on after it (see
        _continue_after). Something new that came meanwhile ends the run after this sentence (see
        _replay_yields). A replay that was skipped or failed ends the run too. When the run ends,
        what waits goes on. `going_on` is the chunk to go on with when it is not the one after
        `replay_chunk`: a stream that stopped early has said the chunks before it and no more.
        """
        reading = self.replay_reading
        code = self.replay_proc.returncode if self.replay_proc is not None else 0
        if reading is not None and code and not skipped and not failed:
            self.replay_proc = None
            if code > 0 and self._speech_failed(reading, code, "replay"):
                self._sync_media()
                return
            failed = True
        next_index = self.replay_chunk + 1 if going_on is None else going_on
        more = reading is not None and next_index < len(reading.chunks)
        # Something new came while the replay played: the replay gives way after this sentence.
        yields = not failed and not skipped and self._replay_yields()
        if more and not failed and not skipped and not yields:
            self.replay_proc = None
            if self._spawn_replay_chunk(reading, next_index, follows=True):
                self._sync_media()
                return
        if reading is not None:
            reading.status = ("failed" if failed else "skipped" if skipped else "cut" if yields and more
                              else "played")
        self.replay_proc = None
        self.replay_reading = None
        self.replay_paused = False
        self.active_since = None
        if yields and more:
            self.cut_pause = True
        self._sync_media()
        if reading is not None and reading.by == "reader":
            if failed:
                self._forget_reader(reading)
            elif yields:
                # Something new came and the replay gave way to it. The text is over, unless a batch
                # of it still waits: that one is read after what came, and the text ends with it.
                ids = self._text_ids(reading)
                if not any(waiting.id in ids for waiting in self.queue):
                    self._forget_reader(reading)
            elif not skipped and not reading.reads_on:
                following = self.history[self.history.index(reading) + 1] if reading in self.history else None
                if following is None or following.id not in self._text_ids(reading):
                    self._forget_reader(reading)
        if not failed and not skipped and not yields and self._continue_after(reading):
            return
        self._start_next()
        self._linger(reading)

    def _replay_yields(self):
        """True when a reading that came after the replay began waits: the replay gives way to it.

        The owner's rule: a replay is the listener's look back, and anything new comes first. A
        reading of any kind that comes while a replay plays cuts it gently, after the sentence it
        is saying, and neither the replay nor the list it would go on with is taken up again; the
        keys bring them back.
        """
        return self.replay_reading is not None and self._new_to(self.replay_reading)

    def _new_to(self, reading):
        """True when a reading waits that came after the replay of `reading` began, and is not its own rest.

        A final reply that `continues` the replayed reading is the rest of the same text: the
        reader bridge hands a long text over in batches and adds the next one as the voice nears
        the end of the last. It is not new to the replay, so the replay does not give way to it:
        it waits for the end of the reading, as it does behind a live one, and is read in its
        turn. So does one that `follows` it, which belongs right after it. Anything else that
        came is new.
        """
        return any(waiting.created >= self.replay_began and reading.id not in (waiting.continues, waiting.follows)
                   for waiting in self.queue)

    def _continue_after(self, reading):
        """Go on with the reading after a replayed one. Return True if it started.

        The list is a plain playlist. When a reading the keys moved to ends, the ones after it
        follow in order up to the newest, the way the next track follows on a player, and then
        the voice stops. Nothing that played before the keys is taken up again. What already
        waited when the run began is not new: it does not end the run (the owner), and it is said in
        its turn when the list has played to its end.
        A reading of the list that still waits to be read has never been heard, so the list
        does not replay it: the run ends there, and the queue reads it as it would have anyway,
        after a prompt line or a ping that waits (see RANK). From there on, what comes waits
        or cuts by the usual rules.
        """
        if reading is None or reading not in self.history:
            return False
        index = self.history.index(reading) + 1
        if index >= len(self.history):
            return False
        if self.history[index] in self.queue:
            return False  # never heard: it is read in its turn (see _start_next)
        return bool(self._start_replay(index).get("ok"))

    def back(self):
        if not self.history:
            return {"ok": False, "error": "no history"}
        return self._start_replay(max(0, self.cursor - 1))

    def forward(self):
        if not self.history:
            return {"ok": False, "error": "no history"}
        return self._start_replay(min(len(self.history) - 1, self.cursor + 1))

    def replay(self, index=None):
        return self._start_replay(index)

    # --- pings and where things stand ------------------------------------
    def _play_idle(self):
        """Play with nothing playing, nothing paused and nothing waiting. True when something starts, or may.

        A reader front end that takes the key reads what the user selected (see readers.py): it is
        told first, and nothing else is done. It hands the key back with `passed` when nothing is
        selected. Without one, Play reads the reply the last ping announced.
        """
        if not state.is_disabled() and readers.ask("play", self.session):
            state.log("KEY play handed to a reader front end")
            return True
        return self._play_pinged()

    # The reader front end is asked, with a Play, whether it has a selection to take the voice with
    # ("a selection + Play is always a user action"): taken means it reads, pass means Play acts here.
    PLAY_ASK_SECONDS = 0.35

    def _play_with_reader(self, command):
        """A Play or ⌃⌥R press: first ask a listening reader front end, then act here if it passes."""
        if not state.is_disabled() and readers.ask("play", self.session):
            self.play_ask = (time.monotonic() + self.PLAY_ASK_SECONDS, command)
            state.log("PLAY asked a reader front end (session %s)" % (self.session or "?"))
            return self.status()
        return self._play_default(command)

    def _play_unasked(self, command):
        """A Play a reader front end pressed itself (`ask` false): no reader front end is asked about it.

        That front end decided that the press is the voice's before it sent it (the bridge's `key`
        play, and its own `toggle` and `resume`): asked back, it would read its selection in place of
        what sounds. So Play does at once what it does without a reader's answer. A Play that waited
        for a reader's answer is over: this press is the newer one."""
        self.play_ask = None
        state.log("PLAY from a reader front end: no reader is asked")
        return self._play_default(command)

    def _play_default(self, command):
        """Play without a reader's answer: pause, continue, or read the reply the last ping announced.

        The reader is not asked again here: it passed already. Play is the listener's own
        action, whenever it comes to this: what it starts may take the voice (see _take_voice).
        With nothing to read at all, the short sound `nothing` says so (see _sound)."""
        was, self.asked = self.asked, True
        try:
            reading = self._active_reading()
            if reading is None:
                if not self.queue and not self._play_pinged():
                    # No reading to continue, no reader front end took the key, and no reply waits.
                    self._sound("nothing")
                return self.status()
            if self._active_paused():
                return self.resume()
            return self.pause() if command == "toggle" else self.status()
        finally:
            self.asked = was

    def _drain_play_ask(self):
        """A reader that did not answer in time: Play does what it does without one."""
        ask = self.play_ask
        if ask is None or time.monotonic() < ask[0]:
            return
        self.play_ask = None
        try:
            self._play_default(ask[1])
        except Exception as error:
            state.log("PLAY default failed: %s: %s" % (type(error).__name__, str(error)[:160]))

    def key_passed(self, key, taken=False):
        """The reader front end's answer to a Play it was asked about.

        `taken`: it is starting a reading of its own — Play does nothing more. Otherwise Play does
        what it does without a reader: pause, continue, or the reply the last ping announced."""
        if key != "play":
            return self.status()
        ask, self.play_ask = self.play_ask, None
        state.log("PLAY answered: " + ("taken" if taken else "pass"))
        if taken:
            return self.status()
        if ask is not None:
            return self._play_default(ask[1])
        if self._active_reading() is None and not self.queue:
            was, self.asked = self.asked, True  # Play, answered late: still the listener's
            try:
                self._play_pinged()
            finally:
                self.asked = was
        return self.status()

    def _play_pinged(self):
        """Read the reply the last ping announced, whichever session it came from. True when it starts.

        Play does this when nothing plays, nothing is paused and nothing waits (the plan, "Ping"), and
        no reader front end takes the key (see _play_idle).
        The reply is read as a final reply is, but live: it belongs to the list of its own session
        (see _relist), not to this one. Play again reads it again.
        """
        reply = self.pinged
        if reply is None or state.is_disabled():
            return False
        again = dict(reply, kind="final", reading_id="%s-%d" % (reply["reading_id"], int(time.time() * 1000)))
        return bool(self.enqueue(again, live=True).get("added"))

    def _say_standing(self):
        """Say where things stand: Next, pressed with nothing playing, nothing waiting and nothing newer.

        One line made by rules from the records of the sessions (see standing.py): the session the
        user last sent a message in, then the others. It is said at once, as a prompt line is, and
        never put in the list. Return the status, with the line as `standing`.
        """
        if self.queue or self._active_reading() is not None or state.is_disabled():
            return self.status()
        try:
            from voice_companion import prepare
            line = standing.line(ownership.owner() or self.session)
            config = state.load_config()
            language, voice_language = prepare.languages_of(line, config)
            text = prepare.prepare(line, language, voice_language, config)
        except Exception as error:  # a line that cannot be made is silence, never a key that fails
            state.log("STANDING failed: %s: %s" % (type(error).__name__, str(error)[:160]))
            return self.status()
        if not text.strip():
            return self.status()
        try:
            rate = int(state.speech_rate(config) or self.rate)
        except (TypeError, ValueError):
            rate = self.rate
        reading = Reading("standing-%d" % int(time.time() * 1000), text, config.get("voice") or self.voice,
                          rate, "prompt", voice_language, config.get("voices"))
        self.passed.append(reading.id)  # kept out of the list: the keys never come back to it
        self._drop(DROPS["prompt"])
        self._place(reading)
        self._start_next()
        answer = self.status()
        answer["standing"] = line
        return answer

    # --- the previous and next keys -------------------------------------
    def _position(self):
        """Where the listener is: (reading, sentence, seconds into it, playing or paused).

        With nothing playing it is where the voice stopped last. A reading that plays live only (an
        update, a step, a ping) is not a place in the list: while one plays, the listener is where the
        voice stopped last.
        """
        reading = self._active_reading()
        if reading is not None and reading.kind not in LIVE_ONLY:
            chunk = self.replay_chunk if self.replay_reading is not None else self.live_chunk
            heard = 0.0
            if not self._active_paused() and self.chunk_since:
                heard = max(0.0, time.time() - self.chunk_since)
            return reading, chunk, heard, True
        if self.last_position is not None and self.last_position[0] in self.history:
            return self.last_position[0], self.last_position[1], 0.0, False
        if 0 <= self.cursor < len(self.history):
            reading = self.history[self.cursor]
            return reading, len(reading.chunks) - 1, 0.0, False
        return None, 0, 0.0, False

    def _batches(self, reading):
        """The batches of the text that `reading` belongs to, in order, when a reader front end hands it over.

        The reader bridge hands a text over as a `read` and the `append`s after it, and each append
        names the batch it goes on with (`continues`). The batches in the list that are linked in
        this way are one text for the two presses that move by a paragraph. A reading that nothing
        links is a text of its own.
        """
        known = {item.id: item for item in self.history}
        first, seen = reading, {reading.id}
        while first.continues in known and first.continues not in seen:
            first = known[first.continues]
            seen.add(first.id)
        batches, seen = [first], {first.id}
        while True:
            later = next((item for item in self.history
                          if item.continues == batches[-1].id and item.id not in seen), None)
            if later is None:
                break
            batches.append(later)
            seen.add(later.id)
        return batches if reading in batches else [reading]

    def _goto(self, reading, chunk):
        """Read a reading from one of its sentences, on whichever stream it is."""
        chunk = max(0, min(len(reading.chunks) - 1, chunk))
        if reading is self.current:
            return self._restart_live(chunk)
        return self._start_replay(self._history_index(reading), chunk)

    def sentence_back(self, origin=None, within=None):
        """One press of Previous: the sentence before this one, wherever in this one the listener is.

        The owner's rule of 2026-12-12: one tap is always the previous sentence, never "this one
        again", so that a listener walking back needs no timing. To hear the sentence again from
        its start, press Previous once and then Next once.

        `within`, when given, lists the readings the step may go to (a front end's own, see
        _within): at the first sentence of the first of them, the step stays there rather than
        going into the reading before it.
        """
        reading, chunk, heard, active = origin or self._position()
        if reading is None:
            return {"ok": False, "error": "no history"}
        # A cue is not a sentence: heard in one, the sentence it follows is where the listener is.
        number = reading.sentence_of(chunk)
        if number > 0:
            return self._goto(reading, reading.start_of(number - 1))
        index = self._history_index(reading)
        if index > 0 and (within is None or self.history[index - 1].id in within):
            # The first sentence of a reply: back into the end of the one before.
            before = self.history[index - 1]
            return self._goto(before, before.start_of(len(before.stops) - 1))
        return self._goto(reading, 0)

    def paragraph_back(self, origin=None, within=None):
        """Two presses of Previous: the paragraph before this one, from its start.

        A paragraph begins at the first sentence of a reading and after the renderer's long pause
        (see PARAGRAPH_MS). From anywhere in the current paragraph, past its start, this goes to
        the start of the paragraph before; at the first paragraph of a reply, back into the last
        paragraph of the one before.

        A text that a reader front end hands over in batches (a reading that `reads_on`) is one
        text here (see _batches): the paragraph before may be in the batch before, and from the
        first paragraph of the text this goes to its start, never into the reading before it.
        """
        reading, chunk, _heard, _active = origin or self._position()
        if reading is None:
            return {"ok": False, "error": "no history"}
        number = reading.sentence_of(chunk)
        if reading.reads_on:
            # A text a reader front end hands over: never out of it, into the reading before it.
            batches = self._batches(reading)
            starts = _text_starts(batches)
            where = (batches.index(reading), number)
            here = max([start for start in starts if start <= where] or starts[:1])
            before = [start for start in starts if start < here]
            place, start = before[-1] if before else starts[0]
            return self._goto(batches[place], batches[place].start_of(start))
        starts = reading.paragraph_starts()
        here = max([start for start in starts if start <= number] or [0])
        before = [start for start in starts if start < here]
        if before:
            return self._goto(reading, reading.start_of(before[-1]))
        index = self._history_index(reading)
        if index > 0 and (within is None or self.history[index - 1].id in within):
            earlier = self.history[index - 1]
            return self._goto(earlier, earlier.start_of(earlier.paragraph_starts()[-1]))
        return self._goto(reading, 0)

    def paragraph_forward(self, origin=None):
        """Two presses of Next: the paragraph after this one, from its start. Return (result, moved by a reply).

        "This one" is where the listener was before the first press, as it is for Previous: that
        press has already moved on by a sentence, and from the last sentence of a paragraph that
        sentence begins the next paragraph, which a count from there would skip. `origin` is that
        place (see press).

        A move by a reply is all that a second quick press would do (see press), as it is for the
        sentence step.

        In a text that a reader front end hands over in batches (a reading that `reads_on`), the next
        paragraph may be in a batch that goes on with this one. With none known, this press does
        nothing more: the text is still being read, and the sentence step of the first press stands.
        """
        if self.current is not None and self.current.kind in LIVE_ONLY:
            return self.reply_forward(), True
        reading, chunk, _heard, _active = origin or self._position()
        if reading is None:
            return self.reply_forward(), True
        number = reading.sentence_of(chunk)
        if reading.reads_on:
            batches = self._batches(reading)
            where = (batches.index(reading), number)
            later = [start for start in _text_starts(batches) if start > where]
            if not later:
                return {"ok": True}, False
            place, start = later[0]
            for passed in batches[where[0] + 1:place]:
                if passed in self.queue:  # a batch the step goes past is not read after the one it goes to
                    self.queue.remove(passed)
                    passed.status = "skipped"
            return self._goto(batches[place], batches[place].start_of(start)), False
        later = [start for start in reading.paragraph_starts() if start > number]
        if later:
            return self._goto(reading, reading.start_of(later[0])), False
        return self.reply_forward(), True

    def sentence_forward(self, origin=None, within=None):
        """Go on to the next sentence. Return (result, True if it moved by a reply).

        A move by a reply is all that a second quick press would do (see press), so that press
        does nothing more. With no place in the list, what plays live is skipped, or with nothing
        playing Next says where things stand (see reply_forward). A reading that plays live only
        (an update, a step, a ping, a prompt line) is skipped too, and what waits plays: Next never
        goes back into the list from one, not even into a reply that was cut off before it (the owner:
        play what comes, by priority). A reply kept unheard
        while a microphone was in use (see _refuse_held) is read from its start: nobody has heard
        any of it, so it is the next reply as well as the next sentence.

        `within`, when given, lists the readings the step may go to (a front end's own, see
        _within): at the last sentence of one of them, the step goes on only into the next of
        them, and otherwise nowhere (the answer says `end`).
        """
        if self.current is not None and self.current.kind in LIVE_ONLY:
            return self.reply_forward(), True
        reading, chunk, _heard, active = origin or self._position()
        if reading is None:
            return self.reply_forward(), True
        if not active and reading.status == "dropped":
            return self._goto(reading, 0), True
        number = reading.sentence_of(chunk)
        if number + 1 < len(reading.stops):
            return self._goto(reading, reading.start_of(number + 1)), False  # a cue is stepped over
        if within is not None:
            after = self._next_reading(reading)
            if after is None or after.id not in within:
                return {"ok": True, "end": True}, False
        return self.reply_forward(), True

    def _next_reading(self, reading):
        """The reading a step by a reply goes to from this one: what waits next while it plays live,
        else the next one in the list. None when there is none."""
        if reading is self.current and self.replay_reading is None:
            return self.queue[0] if self.queue else None
        index = self._history_index(reading)
        return self.history[index + 1] if 0 <= index < len(self.history) - 1 else None

    def set_rate(self, readings, rate):
        """Give the readings listed a new speed, at once: the sentence being said starts again at it.

        A front end that reads on its own (the reader app, through `vc bridge`) sends it when its
        listener picks another speed. A reading that waits, or is in the list, is heard at it when
        it comes; a paused one from its resume, which says its sentence again (RESUME_MODE).
        """
        if not isinstance(readings, list) or not readings:
            return {"ok": False, "error": "no readings"}
        if isinstance(rate, bool) or not isinstance(rate, (int, float)) or rate != rate or abs(rate) == float("inf"):
            return {"ok": False, "error": "rate must be a number"}
        value = min(state.MAX_RATE, max(state.MIN_RATE, int(round(rate))))
        wanted = {name for name in readings if isinstance(name, str)}
        seen = set()
        for reading in [self.current, self.replay_reading] + list(self.queue) + list(self.history):
            if reading is not None and reading.id in wanted and id(reading) not in seen:
                seen.add(id(reading))
                reading.rate = value
        active = self._active_reading()
        if active is not None and active.id in wanted and not self._active_paused() and self._active_proc() is not None:
            chunk = self.replay_chunk if self.replay_reading is not None else self.live_chunk
            self._goto(active, active.start_of(active.sentence_of(chunk)))
        return {"ok": True, "rate": value, "readings": len(seen)}

    def reply_back(self, origin=None):
        """Read this reply from its start; just after its start, the reply before it.

        The keys do not send this (see press): it is for a front end that steps by a reply.
        """
        reading, chunk, heard, active = origin or self._position()
        if reading is None:
            return {"ok": False, "error": "no history"}
        index = self._history_index(reading)
        if active and reading.sentence_of(chunk) <= 0 and heard < RESTART_THRESHOLD and index > 0:
            return self._goto(self.history[index - 1], 0)
        return self._goto(reading, 0)

    def reply_forward(self):
        """Leave this reply for the next one; after the newest, the list stops and what waits plays.

        With nothing playing and nothing newer in the list, say where things stand (_say_standing).
        """
        if self.replay_reading is not None:
            replay = self.replay_reading
            index = self._history_index(replay)
            if index < len(self.history) - 1:
                return self._start_replay(index + 1)
            # At the newest reading the run ends, as it does when the list has played to its end,
            # rather than replaying the same reading from the top: what waited plays (decision 19).
            self._stop_proc(self.replay_proc)
            following = self.queue[0] if self.queue else None
            self._finish_replay(skipped=True)
            if replay.by == "reader" and not (following is not None and following.id in self._text_ids(replay)):
                self._forget_reader(replay)
            return self.status()
        reading = self.current
        if reading is None:
            # Nothing is playing. After going back, or after an interrupt, the
            # readings past the last one heard are still there to be heard.
            where = self._position()[0]
            index = self._history_index(where) if where is not None else self.cursor
            if 0 <= index < len(self.history) - 1:
                return self._start_replay(index + 1)
            return self._say_standing()
        self._stop_proc(self.proc)
        self.proc = None
        self.current = None
        self.live_paused = False
        self.active_since = None
        reading.status = "skipped"
        following = self.queue[0] if self.queue else None
        if reading.by == "reader" and not (following is not None and following.id in self._text_ids(reading)):
            self._forget_reader(reading)
        if self.queue:
            self._start_next()
        else:
            self._sync_media()
        return self.status()

    def _moved(self, result):
        """What a key press answers: the status, and where it went."""
        if not result.get("ok"):
            return result
        status = self.status()
        if "index" in result:
            status["index"], status["title"] = result.get("index"), result.get("title")
        if "standing" in result:
            status["standing"] = result["standing"]
        return status

    def press(self, key, at=None):
        """A press of the previous or the next key.

        Once: a sentence. Twice quickly: a paragraph. The first press acts at
        once, so a single press never waits to find out whether a second one
        follows; the second one then moves by a paragraph from where the listener
        was before the first. `at` is when the key was pressed, if the sender
        knows better than the moment its message arrived here.

        While a text that a reader front end hands over is being read, no press
        leaves it (see _text_within); a reply keeps every rule.
        """
        if state.is_disabled():
            return {"ok": False, "error": "disabled"}
        self._reap_active()
        now = time.time()
        try:
            at = float(at)
        except (TypeError, ValueError):
            at = now
        if abs(now - at) > 5.0:
            at = now
        first, self.gesture = self.gesture, None
        if first and first["key"] == key and 0 <= at - first["at"] <= DOUBLE_PRESS:
            if key == "previous":
                # Two presses: a paragraph, not a reply (the owner, 2026-12-12).
                return self._moved(self.paragraph_back(first["origin"]))
            if first["reply"]:
                return self.status()  # the first press already moved by a reply
            result, reply = self.paragraph_forward(first["origin"])
            # A third quick press goes a paragraph further, from where this one landed.
            self.gesture = {"key": key, "at": at, "origin": first["origin"] if reply else self._position(),
                            "reply": reply}
            return self._moved(result)
        origin = self._position()
        within = self._text_within(origin)
        if key == "previous":
            result, reply = self.sentence_back(origin, within), False
        else:
            result, reply = self.sentence_forward(origin, within)
        self.gesture = {"key": key, "at": at, "origin": origin, "reply": reply}
        return self._moved(result)

    def _text_within(self, origin):
        """The readings one press may go to: the batches of a text a reader front end is reading, or None for any.

        While such a text plays or is paused, no key leaves it, as the bridge's own `back` and
        `forward` never did: Previous at its first sentence says that sentence again, and Next at
        the last sentence handed over does nothing, and the voice reads on. Only Stop, the end of
        the text, or another reading that takes the voice end it. A reply keeps every rule of the
        keys, and so does a text that has ended.
        """
        reading, _chunk, _heard, active = origin
        if reading is None or not active or not reading.reads_on:
            return None
        return {batch.id for batch in self._batches(reading)}

    def history_list(self):
        """The list (Previous and Next go through it), and the fates of reader readings that have left it.

        `ended` gives `{"id", "status"}` of the latest readings that left the list when they ended (a
        reader's reading is one-time), so that the bridge that added one learns how it ended.
        """
        return {
            "ok": True,
            "history": [reading.brief(i) for i, reading in enumerate(self.history)],
            "cursor": self.cursor,
            "ended": [dict(entry) for entry in self.ended],
        }

    # --- master and status --------------------------------------------
    def off(self):
        """The whole engine off. "Voice off." is said first, then the master switch goes off when that
        line has been said: a switch that silenced itself could not announce anything."""
        if state.is_disabled():
            return self.interrupt()
        self.interrupt()
        if self._announce("VC off."):
            self.disable_when_quiet = True
        else:
            state.set_disabled(True)
        return self.status()

    def on(self):
        if self.disable_when_quiet:
            # `off` was said a moment ago, and "VC off." is still being said: the switch is not off yet.
            # The listener's last word counts, so it does not go off when that line ends.
            self.disable_when_quiet = False
            self._announce("VC on.")
            self._start_next()
            return self.status()
        if not state.is_disabled():
            # The switch was on already, so nothing was switched: what waits here came by itself, and
            # it does not take the voice from a reading that sounds in another controller.
            was, self.asked = self.asked, False
            try:
                self._start_next()
            finally:
                self.asked = was
            return self.status()
        state.set_disabled(False)
        self._announce("VC on.")
        self._start_next()
        return self.status()

    def _announce(self, sentence):
        """Say one short sentence at once, as a prompt line: "Voice off.", "Voice on.". True when it was
        taken. The voice and speed are the setting's, as the standing line's are (see _say_standing)."""
        try:
            from voice_companion import prepare
            config = state.load_config()
            language, voice_language = prepare.languages_of(sentence, config)
            text = prepare.prepare(sentence, language, voice_language, config)
        except Exception as error:
            state.log("ANNOUNCE failed: %s: %s" % (type(error).__name__, str(error)[:160]))
            return False
        if not text.strip():
            return False
        try:
            rate = int(state.speech_rate(config) or self.rate)
        except (TypeError, ValueError):
            rate = self.rate
        answer = self.enqueue({"cmd": "enqueue", "kind": "final", "text": text,
                               "reading_id": "switch-%d" % int(time.time() * 1000),
                               "voice": config.get("voice") or self.voice, "rate": rate,
                               "language": voice_language})
        return bool(answer.get("ok") and answer.get("added"))

    def where(self):
        """Where the voice is, for a front end that follows it: the reading in play and the chunk it says.

        None when nothing is playing or paused. `reading` is the id the front end gave the reading
        when it added it, so that it can tell its own readings from others. `chunk` counts from 0
        and `chunks` counts every chunk, cues included; `source` is what the segment that chunk
        came from carried, or None (a segment that had none, as the cues of a reply). While a replay is audible
        it is the replay that is meant, as for pause and resume.
        """
        reading = self._active_reading()
        if reading is None:
            return None
        chunk = self.replay_chunk if self.replay_reading is not None else self.live_chunk
        chunk = max(0, min(len(reading.chunks) - 1, chunk))
        return {
            "reading": reading.id,
            "chunk": chunk,
            "chunks": len(reading.chunks),
            "source": reading.sources[chunk],
            "paused": bool(self._active_paused()),
        }

    def _where_voice(self):
        """Where the one voice is, as far as this controller knows: "here" while it has it, "elsewhere"
        while a reading here waits for the controller that has it, else None."""
        if self.one_voice is not None and self.one_voice.mine:
            return "here"
        return "elsewhere" if self._waits_for_voice() else None

    def status(self, since=None):
        """What is playing and what is waiting.

        `since`, a number of `moves` that the asker has seen, adds `trail`: the chunk starts after it,
        as [number, reading id, source], oldest first. A look at `where` shows only the chunk being
        said, and a voice can say several between two looks.
        """
        proc = self._active_proc()
        reading = self._active_reading()
        paused = self._active_paused()
        where, chunk = self._position()[:2]
        answer = {
            "ok": True,
            "enabled": not state.is_disabled(),
            "playing": bool(proc is not None and not paused),
            "paused": bool(reading is not None and paused),
            "current": reading.brief(-1) if reading else None,
            "queue": len(self.queue),
            "history": len(self.history),
            "cursor": self.cursor,
            "sentence": max(0, where.sentence_of(chunk)) if where is not None else None,
            "sentences": len(where.stops) if where is not None else None,
            "where": self.where(),
            "moves": self.moves,
            "pid": proc.pid if proc else None,
            "replaying": bool(self.replay_reading is not None),
            "session": self.session,
            "error": self.last_error,
            "held": self.held,
            "held_by": list(self.held_by),
            "heartbeat": self.beat is not None,
            "voice": self._where_voice(),
            "protocol": protocol.CONTROL,
            "version": __version__,
            "root": state.ENGINE_ROOT,
        }
        if isinstance(since, int) and not isinstance(since, bool):
            answer["trail"] = [list(entry) for entry in self.trail if entry[0] > since]
        return answer

    # --- a microphone in use -------------------------------------------
    def _mic_wanted(self):
        """Look only while something is playing, waiting or held: an idle controller asks nobody."""
        return bool(self.proc or self.replay_proc or self.queue or self.live_paused or self.replay_paused
                    or self.held)

    def _own_pids(self):
        """Our own process ids: this one, what it started and the helpers it works with. They never record."""
        now = time.time()
        if now - self.own_known[0] < 5.0:
            return self.own_known[1]
        mine = {os.getpid()}
        mine.update(proc.pid for proc in (self.proc, self.replay_proc, self.helper.proc) if proc is not None)
        helper = state.media_helper_pid()
        if helper:
            mine.add(helper)
        if os.path.isdir(os.path.join(state.VC_HOME, "engines")):
            from voice_companion import engines
            for name in engines.live():
                try:
                    pid = engines.request(name, {"cmd": "status"}, timeout=0.3).get("pid")
                except (OSError, ValueError):
                    continue
                if isinstance(pid, int):
                    mine.add(pid)
        self.own_known = (now, frozenset(mine))
        return self.own_known[1]

    def _mic_tick(self, force=False, anyway=False):
        """Look at the microphone if it is time, and hold or release speech as the looks say.

        An idle controller asks nobody, unless `anyway`: a reading that is only wanted when
        nothing holds it back looks first.
        """
        if self.mic_looking:
            return
        if not (anyway or self._mic_wanted()):
            self.mic_idle = time.time()  # nobody looks from here: no standing still, see Watch.update
            return
        now = time.time()
        if not force and now < self.mic_next:
            return
        self.mic_next = now + microphone.POLL_SECONDS
        self.mic_looking = True  # holding pauses, which can start the next reading, which looks
        try:
            try:
                users = self.mic.look(self._own_pids)
            except Exception as error:  # a look that fails is a quiet microphone
                state.log("MIC look failed: %s: %s" % (type(error).__name__, str(error)[:120]))
                users = frozenset()
            # Looks were wanted all the time since the last one when nothing came between them that wanted none:
            # a longer wait was the controller standing still, busy with something else (see Watch.update).
            stood = self.watch.last is not None and self.mic_idle < self.watch.last
            event = self.watch.update(users, now, stood_still=stood)
            if event == "hold":
                self._mic_hold(self.watch.members)
            elif event == "free":
                self._mic_release("the microphone is free")
            elif event == "ceiling":
                state.log("MIC held for %d s with nothing changing: speech is released, and %s is taken for "
                          "background listening until it has stopped once"
                          % (microphone.HOLD_CEILING, "; ".join(microphone.describe(k) for k in sorted(users))))
                self._mic_release()  # the line above is the one line the log gets for this
        finally:
            self.mic_looking = False

    def _mic_hold(self, keys):
        """A microphone came into use: end everything that plays or is paused, and drop what waits.

        The owner's rule ("the microphone interrupts anything"): the user is speaking, so what
        plays would be talked over, and what waits, or was paused, is stale by the time they have
        finished. A replay ends, and so does a reading the listener paused, which is no longer
        theirs to take up: Play has nothing to start. While the hold lasts nothing new is taken
        (see _refuse_held), so nothing plays when it ends.
        """
        self.held = True
        self.held_by = self.mic.names(keys, self._own_pids)
        state.log("MIC held: %s" % (self.mic.reason(keys) or "a microphone is in use"))
        self._end_playing()
        dropped = list(self.queue)
        for reading in dropped:
            reading.status = "dropped"
        self.queue.clear()
        for reading in dropped:
            self._forget_reader(reading)
        self._sync_media()

    def _end_playing(self):
        """End what plays or is paused: a replay, or the live reading."""
        ended = []
        if self.replay_proc is not None:
            self._stop_proc(self.replay_proc)
        if self.replay_reading is not None:
            self.replay_reading.status = "interrupted"
            ended.append(self.replay_reading)
        self.replay_proc = None
        self.replay_reading = None
        self.replay_paused = False
        self._stop_proc(self.proc)  # a paused reading has none, or one held with a signal
        if self.current is not None:
            self.current.status = "interrupted"
            ended.append(self.current)
            self.current = None
        self.proc = None
        self.live_paused = False
        self.active_since = None
        self.cut_pause = False
        for reading in ended:
            self._forget_reader(reading)

    def _mic_release(self, why=None):
        """The microphone is free (or the hold ended otherwise): readings are taken again.

        Nothing was kept for this moment, so nothing plays now. `why` is the line for the log; a
        caller that has logged its own gives none.
        """
        if self.held and why:
            state.log("MIC released: %s" % why)
        self.held = False
        self.held_by = []

    def _to_hear(self, command):
        """True when a command that starts speech has something to start.

        Play with nothing to take up reads the selection of a reader front end that takes the key,
        or the reply the last ping announced, and Next always has something to say: the next
        sentence, or where things stand.
        """
        if command in ("resume", "toggle"):
            idle = self._active_reading() is None and not self.queue
            return bool(self._active_paused() or self.queue
                        or (idle and (self.pinged is not None or readers.listening("play"))))
        if command == "next":
            return True
        return bool(self.history)

    def _mic_override(self):
        """The listener pressed play while a microphone holds speech back: speech wins."""
        state.log("MIC hold overridden: the listener started speech")
        self.held = False
        self.held_by = []

    # --- the heartbeat ---------------------------------------------------
    def heartbeat(self, payload):
        """Arm the heartbeat, or end it: "Still working." after a silence inside a turn (the plan).

        A front end arms it when a turn starts and renews it as the turn goes on, and ends it when
        the turn ends. `on` true arms or renews it; anything else ends it. `after` is how many
        seconds of silence come before the line (HEARTBEAT_AFTER), `lasts` how long an arming
        holds that is not renewed (HEARTBEAT_LASTS), `voice` and `rate` say it. `turn` names the
        turn: once a turn is ended, a renewal of it that comes late arms nothing (`why` "ended").
        Renewing it also says that nothing waits for the user any more (see enqueue).

        A turn can end with no word to the front end: an agent stopped with Esc fires no event.
        `watch` names a file the agent writes to and `ends_on` the texts that it writes there then;
        the line is not said once the file has gained one of them since the turn was armed, and
        the turn counts as ended (see _watch). `chime` true plays the short sound that says the
        user's message arrived (see _chime; `chimed` says whether it played).
        """
        turn = payload.get("turn")
        turn = str(turn)[:120] if turn else None
        if not payload.get("on"):
            if turn and turn not in self.ended_turns:
                self.ended_turns.append(turn)
            self.beat = None
            return {"ok": True, "armed": False}
        if turn and turn in self.ended_turns:
            return {"ok": True, "armed": False, "why": "ended"}
        now = time.time()
        same = self.beat if self.beat is not None and self.beat.get("turn") == turn else None
        if same is None:
            self.quiet_since = now  # the silence of a turn is counted from its arming
        try:
            rate = int(payload.get("rate") or self.rate)
        except (TypeError, ValueError):
            rate = self.rate
        self.beat = {
            "after": _seconds(payload.get("after"), HEARTBEAT_AFTER),
            "until": now + _seconds(payload.get("lasts"), HEARTBEAT_LASTS),
            "turn": turn,
            "voice": payload.get("voice") or self.voice,
            "rate": rate,
        }
        self.beat.update(_watch(payload, same))
        self.user_waits = False
        answer = {"ok": True, "armed": True}
        if payload.get("chime"):
            answer["chimed"] = self._chime()
        return answer

    def _chime(self):
        """Play the short sound that says the user's message arrived (CHIME). Return True when it started.

        Never while the voice is off, in a session that does not have the voice, or while a microphone
        is in use (the owner: the microphone interrupts anything), and never twice at once.
        """
        if not SOUND_PLAYER or state.is_disabled() or not self._heartbeat_ours() or not CHIME:
            return False
        return self._play([SOUND_PLAYER, "-v", CHIME_VOLUME, CHIME] if sys.platform == "darwin"
                          else [SOUND_PLAYER, CHIME])

    def _play(self, argv):
        """Start the player of a short sound. Return True when it started.

        The rules of every sound: never while the voice is off or while a microphone is in use
        (the owner: the microphone interrupts anything), and never two sounds at once. Where no
        player is there, nothing is played, silently.
        """
        if not SOUND_PLAYER or state.is_disabled():
            return False
        self._mic_tick(force=True, anyway=True)  # a microphone that came into use holds this back too
        if self.held or (self.chime_proc is not None and self.chime_proc.poll() is None):
            return False
        # A stand-in named in VC_SOUND is written in Python and run through the interpreter, on every
        # platform, as a stand-in voice is (see voices.speech_command). On Windows, winsound plays a WAV
        # file in a small helper of Python's own, so one sound at a time and the same rules as elsewhere hold.
        if SOUND_PLAYER.lower().endswith(".py"):
            argv = [sys.executable, SOUND_PLAYER] + list(argv[1:])
        elif platforms.IS_WINDOWS and SOUND_PLAYER == "winsound":
            # A file of the package plays by its path; the chime is the name of a Windows sound.
            code = WINSOUND_PLAY if os.path.isfile(argv[-1]) else WINSOUND_ALIAS
            argv = [sys.executable, "-c", code, argv[-1]]
        try:
            self.chime_proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                               **(platforms.child_kwargs() if platforms.IS_WINDOWS else {}))
        except OSError:
            self.chime_proc = None
            return False
        return True

    def _sound(self, name):
        """Play one of the three short sounds of SOUNDS: arrived, end or nothing. Return True when it started.

        They obey the master switch and the microphone as the chime does (see _play). A file
        that is missing plays nothing.
        """
        path = os.path.join(SOUND_FOLDER, "%s.wav" % name)
        if name not in SOUNDS or not os.path.isfile(path):
            return False
        return self._play([SOUND_PLAYER, path])

    def cue(self, name):
        """Play one of the short sounds for a front end that asks for it by name. The answer says `played`.

        A reader front end asks for `end`, through the bridge, when its text has ended, and for
        `nothing` when it found nothing to read. The sound of an end
        is not played over a reading that has begun meanwhile, here or in another controller:
        it is played with the voice. The reading is over, so the voice that was kept for its
        next batch (see _linger) is kept only until the sound has been heard, and a voice that
        was let go already is taken again for that long when it is free. What waits in another
        controller is said after the sound. When another controller has the voice, the listener
        is taking it, or a reading waits here and is about to start, the end goes unmarked.
        """
        if not isinstance(name, str) or name not in SOUNDS:
            return {"ok": False, "error": "unknown sound"}
        if name != "end":
            return {"ok": True, "played": self._sound(name)}
        if self._sounding():
            return {"ok": True, "played": False}
        voice = self.one_voice
        if voice is not None and not voice.mine and (self.queue or sounding.take_under_way() or not voice.take()):
            return {"ok": True, "played": False}
        played = self._sound(name)
        if voice is not None and voice.mine:
            self.keep_voice_until = time.time() + SOUND_SECONDS if played else 0.0
        return {"ok": True, "played": played}

    def _heartbeat_ours(self):
        """True unless another session has the voice: a session that lost it says nothing of its turn."""
        try:
            holder = ownership.owner()
        except Exception:  # an owner record that cannot be read is no reason for silence
            return True
        return holder is None or holder == state.session_key(self.session)

    def _heartbeat_tick(self):
        """Say "Still working." once the voice has been quiet for `after` seconds inside an armed turn.

        Never while anything plays, waits or is paused, while a microphone holds speech back (the
        owner: the microphone interrupts anything), while a prompt line waits for the user, while the
        voice is off, or in a session that does not have the voice. The silence is counted again
        after each of those. The line is a step (see _take_step): a little quieter, said
        at once or never, and the same words twice in a row are said once, so a long silence hears it
        once, until something else is said.
        """
        beat = self.beat
        if beat is None:
            return
        now = time.time()
        if now > beat["until"]:
            self.beat = None
            return
        if self._busy() or self.held or self.user_waits:
            self.quiet_since = now
            return
        if now - self.quiet_since < beat["after"]:
            return
        self.quiet_since = now  # one try for each stretch of silence
        if self.retiring or state.is_disabled() or not self._heartbeat_ours():
            return  # a controller that is to leave after what it has starts nothing new
        if _turn_over(beat):
            # The turn ended with no word to its front end (stopped with Esc): its heartbeat ends with it.
            if beat.get("turn") and beat["turn"] not in self.ended_turns:
                self.ended_turns.append(beat["turn"])
            self.beat = None
            state.log("HEARTBEAT ended: the turn was stopped")
            return
        self.enqueue({"cmd": "enqueue", "kind": "step", "text": vc_words.say("step.still_working"),
                      "reading_id": "heartbeat-%d" % int(now * 1000), "voice": beat["voice"],
                      "rate": beat["rate"], "language": vc_words.LANGUAGE})

    # --- protocol ------------------------------------------------------
    def identity(self):
        """Who this controller is: what a copy that finds it needs to know."""
        return {"ok": True, "session": self.session, "protocol": protocol.CONTROL,
                "version": __version__, "root": state.ENGINE_ROOT}

    def handle(self, payload):
        command = payload.get("cmd")
        if command in USER_KEYS:
            state.note_keys_used()
        # A press that starts speech wins over a microphone that holds it back. The hold
        # ends first, so that what the press does is not undone; what then waits is started after.
        overridden = command in PLAYS and self.held and self._to_hear(command)
        if overridden:
            self._mic_override()
        # What the listener does may take the voice from another controller (see _take_voice): a key
        # that starts speech, the switch, and a reading sent with `take`.
        self.asked = command in TAKES or (command == "enqueue" and payload.get("take") is True)
        try:
            answer = self._dispatch(payload)
            if overridden:
                self._start_next()
        finally:
            self.asked = False
        return answer

    def _dispatch(self, payload):
        command = payload.get("cmd")
        if command == "ping":
            return self.identity()
        if command == "enqueue":
            return self.enqueue(payload)
        if command == "pause":
            return self.pause()
        if command in ("resume", "toggle"):
            if payload.get("ask") is False:
                return self._play_unasked(command)
            return self._play_with_reader(command)
        if command == "passed":
            return self.key_passed(payload.get("key"), payload.get("taken") is True)
        if command == "interrupt":
            return self.interrupt(payload.get("keep"), payload.get("hand_over") is True,
                                  payload.get("unless_waiting") is True)
        if command == "end":
            return self.end(payload.get("readings"))
        if command == "replay":
            return self.replay(payload.get("index"))
        if command == "back":
            return self.back()
        if command == "forward":
            return self.forward()
        if command in KEYS:
            return self.press(command, payload.get("at"))
        if command == "sentence_back":
            return self._moved(self.sentence_back(within=_within(payload)))
        if command == "sentence_forward":
            return self._moved(self.sentence_forward(within=_within(payload))[0])
        if command == "rate":
            return self.set_rate(payload.get("readings"), payload.get("rate"))
        if command == "reply_back":
            return self._moved(self.reply_back())
        if command == "reply_forward":
            return self._moved(self.reply_forward())
        if command == "history":
            return self.history_list()
        if command == "status":
            return self.status(payload.get("since"))
        if command == "off":
            return self.off()
        if command == "on":
            return self.on()
        if command == "heartbeat":
            return self.heartbeat(payload)
        if command == "cue":
            return self.cue(payload.get("name"))
        if command == "shutdown":
            self.running = False
            return {"ok": True}
        if command == "retire":
            self.retiring = True
            return {"ok": True, "busy": self._busy()}
        if command == "list":
            return self._relist(payload)
        return {"ok": False, "error": "unknown command"}

    def _relist(self, payload):
        """Make the list the replies of this session, oldest first: those the keys go through once the voice is here.

        A front end sends them when the voice moves to its session, so that Previous and Next go
        through that session's replies, including those it finished while another session had the
        voice, which were only pinged there. They are listed unheard, as a reply that comes while a
        microphone is in use is, and the keys start from the newest. What was in the list goes. The
        list stays as it is while a reading of it plays, is paused or waits (`why` busy).
        """
        made = []
        config = state.load_config()
        for given in payload.get("readings") if isinstance(payload.get("readings"), list) else []:
            reply = _reply(given)
            if reply is not None:
                reading = Reading(reply["reading_id"], reply["text"], payload.get("voice") or self.voice,
                                  _rate(payload.get("rate"), self.rate), "final", reply.get("language"),
                                  config.get("voices"),
                                  segments=reply.get("segments"))
                reading.status = "dropped"  # listed unheard
                made.append(reading)
        if not made:
            return {"ok": False, "error": "no readings"}
        active = self._active_reading()
        if (active is not None and active.kind == "final") or any(waiting.kind == "final" for waiting in self.queue):
            return {"ok": True, "listed": 0, "why": "busy"}
        self.history = made[-MAX_HISTORY:]
        self.cursor = len(self.history) - 1
        self.last_position = (self.history[-1], 0)
        return {"ok": True, "listed": len(self.history)}

    def _busy(self):
        return bool(
            self.proc is not None
            or self.replay_proc is not None
            or self.queue
            or self.live_paused
            or self.replay_paused
        )

    def serve(self):
        while self.running:
            try:
                self._move_on()
                if self.disable_when_quiet and not self._busy():
                    state.set_disabled(True)
                    self.disable_when_quiet = False
                    state.log("SWITCH off, after the line")
                self._drain_play_ask()
            except Exception as error:  # keep serving; the next reading may be fine
                state.log("CONTROLLER error while moving on: %s: %s" % (type(error).__name__, str(error)[:160]))
                self._reset_after_error()
            try:
                self._mic_tick()
            except Exception as error:  # speech that is not held is better than a controller that stops
                state.log("MIC error: %s: %s" % (type(error).__name__, str(error)[:160]))
            try:
                self._heartbeat_tick()
            except Exception as error:  # a heartbeat that fails is silence, not a controller that stops
                state.log("HEARTBEAT error: %s: %s" % (type(error).__name__, str(error)[:160]))
                self.beat = None
            try:
                self._voice_tick()
            except Exception as error:  # a reading that waits a look longer is better than a controller that stops
                state.log("VOICE error: %s: %s" % (type(error).__name__, str(error)[:160]))
            self.helper.collect()  # `open` exits at once
            now = time.time()
            if self._busy():
                self.last_active = now
            elif self.retiring:
                state.log("CONTROLLER retired session=%s" % self.session)
                break
            elif IDLE_EXIT > 0 and now - self.last_active > IDLE_EXIT:
                state.log("CONTROLLER idle exit session=%s" % self.session)
                break
            # Poll fast only while a speech process may finish; a command
            # wakes the loop at once either way.
            wait = 0.05 if (self.proc or self.replay_proc) else 0.5
            if self._mic_wanted():
                wait = min(wait, microphone.POLL_SECONDS)
            if self._waits_for_voice():
                wait = min(wait, VOICE_POLL)  # another controller has the voice: ask again soon
            if self.keep_voice_until:
                wait = min(wait, max(0.01, self.keep_voice_until - time.time()))  # let it go on time
            try:
                ready, _, _ = select.select([self.server], [], [], wait)
            except OSError:
                break
            if not ready:
                continue
            try:
                conn, _ = self.server.accept()
            except OSError:
                continue
            conn.settimeout(0.5)
            response = {"ok": False, "error": "bad request"}
            try:
                data = platforms.read_request(conn, first_timeout=platforms.FIRST_REQUEST_SECONDS)
                payload = json.loads(data.decode("utf-8")) if data.strip() else {}
                if not platforms.authorized(payload, self.token):
                    response = {"ok": False, "error": "unauthorized"}  # the token of the endpoint file is asked
                else:
                    if payload.get("cmd") not in PASSIVE_COMMANDS:
                        self.last_active = time.time()
                    response = self.handle(payload)
            except Exception as error:
                response = {"ok": False, "error": str(error)}
            try:
                self._settle_voice()  # before the answer: whoever asked for the voice finds it free
            except Exception as error:
                state.log("VOICE error: %s: %s" % (type(error).__name__, str(error)[:160]))
            try:
                conn.sendall((json.dumps(response) + "\n").encode("utf-8"))
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass
        self.cleanup()

    def _reset_after_error(self):
        """Drop whatever was playing, so the queue can go on."""
        for proc in (self.proc, self.replay_proc):
            try:
                self._stop_proc(proc)
            except Exception:
                pass
        failed = []
        for reading in (self.current, self.replay_reading):
            if reading is not None and reading.status in ("playing", "replaying"):
                reading.status = "failed"
                failed.append(reading)
        for reading in failed:
            self._forget_reader(reading)
        self.proc = self.current = None
        self.replay_proc = self.replay_reading = None
        self.live_paused = self.replay_paused = False
        self.active_since = None
        try:
            self._start_next()
        except Exception:
            pass

    def cleanup(self):
        # `serve` ends with this and so does `main`. Once is enough. A second pass wrote the state for
        # Now Playing again after the socket and the pid file were gone, into a folder that whoever
        # waited for them to go may already have been removing.
        if self.cleaned:
            return
        self.cleaned = True
        try:
            if self.replay_proc:
                self._stop_proc(self.replay_proc)
            if self.proc:
                self._stop_proc(self.proc)
        except Exception:
            pass
        self.helper.release()
        if self.one_voice is not None:
            self.one_voice.close()
        self._media("stopped", None)
        for path in (
            self.sock_path,
            self.pid_path,
            self.media_path,
            self._error_path("live"),
            self._error_path("replay"),
        ):
            try:
                os.unlink(path)
            except OSError:
                pass
        if state.current_session() == self.session:
            try:
                os.unlink(state.CURRENT)
            except OSError:
                pass
        if self.server:
            try:
                self.server.close()
            except OSError:
                pass
        if self.lock_handle is not None:
            try:
                platforms.unlock(self.lock_handle)
                self.lock_handle.close()
            except OSError:
                pass
            self.lock_handle = None


def main():
    platforms.utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", required=True)
    parser.add_argument("--voice", default=DEFAULT_VOICE)
    parser.add_argument("--rate", type=int, default=DEFAULT_RATE)
    args = parser.parse_args()

    controller = Controller(args.session, args.voice, args.rate)
    if controller.start() != 0:
        return 0

    def stop_handler(_signum, _frame):
        controller.running = False

    signal.signal(signal.SIGTERM, stop_handler)
    signal.signal(signal.SIGINT, stop_handler)
    try:
        controller.serve()
    finally:
        controller.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
