#!/usr/bin/env python3
"""The reader bridge: one program that reads on its own, and is told where the voice is.

`vc bridge` is for a front end that stays connected, such as an app that finds the text
a user selected, hands over the sentences from there on and marks the sentence that is
being spoken. It talks JSON lines: one object per line on standard input and one on
standard output, each flushed at once. docs/architecture.md tells the whole story.

    {"cmd":"hello","client":"reader-mac","version":"0.1","keys":["play"]}
    {"cmd":"read","batch":1,"language":null,"rate":null,"title":"Slack","sentences":[{"id":1,"text":"First sentence."}]}
    {"cmd":"append","batch":2,"sentences":[{"id":2,"text":"Second one.","paragraph":true},{"id":3,"label":"table"}]}
    {"cmd":"pause"}  {"cmd":"resume"}  {"cmd":"toggle"}    the voice in the reading going on
    {"cmd":"back"}  {"cmd":"forward"}       a sentence back or on, within the readings of this bridge
    {"cmd":"rate","rate":250}               a new speed (words a minute; null for the setting), at once
    {"cmd":"pass","taken":true|false}       the Play key's answer: a reading started (true) or nothing selected
    {"cmd":"key","name":"play"|"previous"|"next"|"stop"}    what that media key does, on whatever is sounding
    {"cmd":"cue","name":"nothing"|"end"}    a short sound: there is nothing to read, or the text has ended
    {"cmd":"state"}                         what the voice is doing now; and from then on, every change of it
    {"cmd":"stop"}   {"cmd":"quit"}

    {"event":"hello","engine":"0.1.0","protocol":12,"commands":[...],"cues":["nothing","end"],
     "labels":["table","code","diagram","formula"],"paragraphs":true,"rate":204,"speed":1,"rates":[90,400]}
    {"event":"sentence","id":2}     the voice has started sentence 2, also after a key moved it there
    {"event":"paused"}  {"event":"resumed"}
    {"event":"rate","rate":250}     the speed of this bridge's readings from now on
    {"event":"play"}                Play was pressed with nothing to read: read the selection, or `pass`
    {"event":"finished"}            everything handed over so far has been spoken
    {"event":"stopped","reason":"stop"|"interrupted"|"replaced"|"off"}
    {"event":"state","voice":"on","sounding":null,"waiting":[],"speed":1,"rate":204,"sentence":"Ready."}
    {"event":"error","message":"..."}

`commands` in the hello lists the commands this bridge takes, so that a front end shows only
the controls it can use; an older bridge sends none and takes hello, read, append, stop and quit.
`rate` is the normal speed of the setting, in words a minute, and `speed` the multiple of it that
`vc speed 1.5x`, `vc faster` and `vc slower` set (1 is the normal speed); an older bridge sends no `speed`.
`rates` is the lowest and the highest a voice is given. The speed a voice is given is `rate` times
`speed`, held to `rates`. `rate` in a `read` is the speed of that reading and of what is appended to it,
in words a minute as given, held to `rates`; null or none is the speed of the setting, `rate` times
`speed`. `back` and `forward` move as the keys do, but never out of the
readings of this bridge: back at the first sentence says it again, and forward at the last
sentence handed over goes nowhere. They and `pause`, `resume`, `toggle` and `rate` need a
reading going on; without one they are an `error`.

`keys` in a hello names the keys the front end answers. The only one is "play": with it, the Play
of the media key, of Control-Option-R and of `vc play` writes `play` first, whatever sounds, since a
selection and Play is always the listener's wish to hear it. The front end reads what the user selected
with a `read`, or answers `pass` when nothing is selected; then Play does what it does without a reader:
it pauses what sounds, continues what is paused, or reads the reply the last ping announced. A front end
that does not answer within about a third of a second is passed over: Play does that by itself. A Play
the front end sends itself (`key`, `toggle`, `resume`) never writes `play`, to it or to another front
end. A later hello changes the keys; one without `keys` answers none. readers.py tells how it works.
The key helper, the program that catches the media keys and Control-Option-R, is started with the
first reading, so after a login the keys did nothing until something had been read. A hello that names
`keys` starts it too (keyhelper.py), as a reading would, with no sound and no controller; one that names
the same keys again does not ask again. With no controller running, the helper hands the Play it catches
to the front end itself, so that the first press after a login is not lost: the front end reads the
selection with a `read`, which starts the controller, or answers `pass`, and nothing more happens.

`title` in a `read` says what is being read, in the front end's words: the name of the app the text
is in, say. It is kept with the reading, and with what is appended to it, for the state; with null
or none the state says "a selection". It is never text of the reading, and no text of a reading is
ever written to a file.

`key` does what a media key does, on whatever is sounding, as `vc play`, `vc previous`, `vc next`
and `vc stop` do: it is for buttons on screen that steer an agent's reply as well as this bridge's
own reading. "play" is the Play/pause key: it pauses what sounds and continues what is paused; with
nothing to continue it reads the reply the last ping announced, or the sound says that there is
nothing to read. No front end that takes the key is asked about it, this one or another: Play does
what its name says, and the front end that sends it has decided that the press is the voice's (one
asked back would read its selection in place of what sounds). It goes to the controller as `toggle`
with `ask` false (protocol 10). A bridge before protocol 10 asks the front ends all the same: the one
that sent the key is then written `play` at once, and answers `pass`. "stop" is that key pressed
twice: it ends what plays and drops what waits. "previous" and "next" move by a sentence, and
pressed twice quickly by a paragraph (see the paragraph mark below). The older `pause`, `resume`,
`toggle`, `back` and `forward` keep their meaning: they steer this bridge's own reading, and never
leave it; `resume` and `toggle` ask no front end either.

`cue` plays one of the engine's short sounds, so that every front end has the same ones (see
docs/architecture.md, "The three sounds"). "nothing" says that there is nothing to read: the front
end looked for something and found nothing. "end" says that its text has ended: the front end asks
for it when the last batch is spoken (`finished`) and no `read` is to follow. Only the front end
knows that. It sends a new `read` right after `finished` whenever its text goes on, and a sound
between two batches would be wrong, so the bridge never plays "end" by itself. The controller that
read the text plays it, not over a reading that has begun there meanwhile, and keeps the voice until
the sound has been heard, so that what waited in another controller is said after it. `cues` in the
hello lists the names a bridge takes, so that a front end asks only for what exists; a bridge from
before it sends none, and a front end then asks for no sound.

`state` is answered with what the voice is doing now, as one event: the object of sounding.now, with
the master switch (`voice`), the reading that sounds or is paused (`sounding`: its `session`, a
`title` to show, `paused`, and `by`, "reader" or "agent"), the sessions whose replies wait
(`waiting`), the speed, and one `sentence` that says it all, the same that `vc state` prints. A front
end that has asked once is told again whenever the sentence changes, at most about once a second,
whatever changed it. One that never asks is never told: an older front end sees no event it does not
know. `commands` in the hello lists `key`, `cue` and `state`. Its protocol number is 7 since one voice at a
time, which came with them, and 8 since the sound of the end is asked for and never played by the bridge.

A sentence may be a `label` in place of a `text`: the name of a block that the front end does not
hand over to be read, because it is for the eyes: a table, a block of code, a diagram, a formula.
The voice says the label of that block there, in the language of the reading and as it says it in
an agent's reply ("Table on screen.", a little quieter, with a silence around it, and the first few
times the hint to pause), and reads on with the sentence after it. `labels` in the hello lists the
names a bridge takes; a bridge from before it lists none and refuses such a sentence, so a front
end hands over a label only where the hello names it. A label has an id as a sentence has, and
`sentence` is written with that id when the voice comes to it, so that the front end can show
which block is meant. It is not a sentence for the keys: `back` and `forward` and the keys
Previous and Next do not stop at it. In a language that has no words for it nothing is said,
and no event is written, as for a sentence the rules leave nothing of. Its protocol number is 9
since a label carries its id to the controller (see protocol.py).

A sentence may say `"paragraph": true`: it begins a paragraph. The voice makes there the pause that
stands between two paragraphs of an agent's reply (700 ms), so that the listener hears the break, and
the two quick presses of Previous and Next stop there. Without marks, a text has no paragraph but its
start: where a batch begins is the front end's choice, not the text's, so an `append` goes on with the
paragraph before it unless its first sentence is marked. The first sentence of a `read` begins a
paragraph anyway, and nothing came before it: a mark there adds nothing. `false`, null or none: no
paragraph begins there; any other value is an `error` that names the sentence. A label may carry the
mark: it keeps its own silences, which are longer, and the paragraph begins with the sentence said
after it, since the keys never stop at a label. The mark of a sentence the rules leave nothing of goes
to the next sentence said in the same way, also in the next batch. `paragraphs` true in the hello says
that a bridge knows the mark (protocol 10). An older one ignores it: there two quick presses know no
paragraph but the start of each batch, and they leave the text from its last batch.

No key leaves a text this bridge hands over while it is being read, that is, while it plays or is
paused (a `read` and the `append`s that follow it; a new `read` is a text of its own), as `back` and
`forward` never did. Previous at its first sentence says that sentence again, and Next at the last
sentence handed over does nothing: the voice reads on. Two quick presses move by its paragraphs and
never out of it either: when no later paragraph is known the second press of Next does nothing more,
and in the first paragraph two quick presses of Previous go to the start of the text. Only Stop, the
end of the text, or another reading that takes the voice end it. An agent's reply keeps every rule of
the keys. A text that has ended has left the list: Previous and Next find nothing of it, as on an
empty list, and a second `read` of the same text is a new reading.

A `read`, with the `append`s that follow it, ends with exactly one `finished` or `stopped`.
A new `read` while one is going on ends it: the old one gets `stopped` with the reason
"replaced", and only then come the events of the new one. When the voice has read the last
batch to its end, the text is `finished`, whatever a key skipped or left inside it on the way;
it is `stopped` when it was left before its end, also after a key took the voice back into it
once its last batch had been read, and when a batch of it failed.

The bridge adds its sentences to a playback controller of its own session (`vc-say`), the way
`vc say` does: a reading a reader front end starts plays in a session of its own and is one-time.
A `read` takes the voice as `vc say --now` does, from whichever controller has it. Each sentence
goes through the rules (`prepare`) and is handed over as a segment of its own, with its id as
the `source`. The bridge learns where the voice is by asking the controller about six times a
second. The controller keeps its latest chunk starts, so a voice faster than the looks loses no
sentence, and `sentence` is written only when the sentence changes. When the reading ends, finished
or stopped, the bridge sends `end` for the readings it added, and they leave the controller's list;
the controller keeps their fate for a moment (`ended` in the answer of `history`) for the bridge to
learn how it ended. The bridge ends only the readings it added, never those of another front end,
and starts no controller before the first `read` (a hello that names `keys` starts the key helper,
which is no controller and makes no sound).
A `key` and a `cue` are the two exceptions, and both are the listener's own doing: a key
acts on whatever sounds, as the key on the keyboard does, and Play, Next and the sound for nothing
get a controller when none runs.
"""
import json
import os
import re
import select
import signal
import socket
import sys
import time

from voice_companion import __version__
from voice_companion import client
from voice_companion import cues
from voice_companion import keyhelper
from voice_companion import ownership
from voice_companion import platforms
from voice_companion import prepare
from voice_companion import protocol
from voice_companion import readers
from voice_companion import say
from voice_companion import sounding
from voice_companion import state
from voice_companion import voices

POLL_SECONDS = 0.15  # how often the controller is asked where the voice is
GRACE_SECONDS = 0.3  # how long the end of a reading waits for what may be on its way: an append, or who took the voice
ASK_SECONDS = 1.0  # the longest the controller may take to answer one question
IDLE_SECONDS = 1.0  # with nothing to follow, how often the bridge looks up from its input
PATIENCE = 5.0  # the longest any wait for a controller may be: a front end waits for the bridge
MAX_SENTENCES = 5000  # in one read or append
MAX_CHARACTERS = 200000  # of text in one read or append, as many as `vc say` takes
SWITCHED_OFF = "Voice Companion is off. Run `vc on` first."
# The commands this bridge takes, as the hello lists them for a front end.
COMMANDS = ("hello", "read", "append", "pause", "resume", "toggle", "back", "forward", "rate", "pass", "key", "cue",
            "state", "stop", "quit")
# The short sounds a front end may ask for with `cue` (the hello lists them). The controller has one more,
# `arrived`, which it plays by itself when something comes to wait for the voice.
CUES = ("nothing", "end")
# The blocks a front end may name with a `label` in place of a sentence's text (the hello lists them): what the
# voice names and does not read, in an agent's reply as well (cues.py).
LABELS = cues.LABELS
PASS_SECONDS = 10.0  # how long a `pass` may come after the `play` it answers
STATE_SECONDS = 1.0  # a front end that asked for the state is told of a change at most this often
# What a key says to a controller, in the words of the protocol: Play is the key that pauses and plays,
# and Stop is what its double press does. The media-key helper sends the same.
KEYS = {"play": "toggle", "previous": "previous", "next": "next", "stop": "interrupt"}

_PAUSE = re.compile(r"\[\[slnc \d+\]\]")
_TAG = re.compile(r"^([A-Za-z]{2,3})(?:[-_]([A-Za-z]{2,4}))?$")


class Problem(Exception):
    """A command that cannot be carried out. The message goes to the front end as an `error`."""


class Gone(Exception):
    """The controller that holds the readings is not there."""


class Closed(Exception):
    """Nobody reads what the bridge writes any more."""


def _is_id(value):
    """True for what a sentence may be called: text or a number JSON can write. A truth value is not a number."""
    if isinstance(value, str):
        return True
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value \
        and abs(value) != float("inf")


def _speakable(words):
    """True when a voice has something to say: a letter or a digit, outside the pauses."""
    return any(char.isalnum() for char in _PAUSE.sub(" ", words or ""))


def _language(value):
    """The tag of a language a front end named, in its usual spelling ("JA" is "ja"), or None."""
    match = _TAG.match(value.strip())
    if not match:
        return None
    tag = match.group(1).lower()
    if match.group(2):
        part = match.group(2)
        tag += "-" + (part.upper() if len(part) == 2 else part.capitalize())
    return tag


class _Lines:
    """The lines that arrive on a file, without ever waiting for a line that is not whole yet."""

    def __init__(self, fd):
        self.fd = fd
        self.pending = b""
        self.eof = False
        # Windows selects on sockets only: a thread reads the pipe there (see platforms.PipeReader).
        self.reader = platforms.PipeReader(fd) if not platforms.pipe_selectable(fd) else None

    def wait(self, seconds, also=None):
        """The whole lines that have arrived, waiting up to `seconds` for something to come.

        `also` is something more to wait for, with a fileno(): the socket keys arrive on.
        """
        if not self.eof:
            if self.reader is not None:
                chunk = self.reader.read_available(wait=seconds, also=also)  # the socket keys arrive on waits too
                if chunk:
                    self.pending += chunk
                elif self.reader.eof:
                    self.eof = True
            else:
                try:
                    ready = select.select([self.fd] + ([also] if also is not None else []), [], [], seconds)[0]
                    if self.fd in ready:
                        chunk = os.read(self.fd, 65536)
                        if chunk:
                            self.pending += chunk
                        else:
                            self.eof = True
                except (OSError, ValueError):
                    self.eof = True
        lines = self.pending.split(b"\n")
        self.pending = lines.pop()  # what has no end yet
        if self.eof and self.pending:
            lines.append(self.pending)
            self.pending = b""
        return lines


def _writer(fd):
    """A function that writes one event as one line, at once. JSON keeps it to ASCII, so no character ends a line."""
    def write(event):
        data = memoryview((json.dumps(event, separators=(",", ":")) + "\n").encode("ascii"))
        while data:
            try:
                data = data[os.write(fd, data):]
            except OSError:
                raise Closed()
    return write


class Bridge:
    """What one front end is reading, and the events that say what became of it."""

    def __init__(self, write):
        self.write = write
        # none: nothing was read yet. reading: a reading is going on and has not ended. finished and
        # stopped: its end was written. Only `reading` takes an append, and a key that brings the
        # voice back into a reading that has ended makes it `reading` again.
        self.phase = "none"
        self.session = None  # the session whose controller holds the readings
        self.started = None  # the session whose controller a key started just now, until that key is sent
        self.ids = []  # the readings it added to that controller since the last read
        self.count = 0
        self.name = "bridge-%d-%x" % (os.getpid(), int(time.time()))
        self.language = self.voice_language = self.voice = self.rate = None
        self.last = None  # (reading, source) of the last `sentence` written
        self.paused = False
        self.moves = 0  # how many chunk starts of the controller have been looked at (see Controller.status)
        self.gone_since = None  # when the voice was first found to have left the reading, for no reason yet known
        self.stopping = False
        self.complained = False
        self.listener = None  # where keys arrive, when the front end answers any (see readers.py)
        self.key_helper = None  # the key helper, asked for at a hello that names keys (see _ask_for_the_helper)
        self.asked = None  # (session, when) of the last `play` written, which a `pass` answers
        self.title = None  # what the front end calls what it reads, for the state (see sounding.now)
        self.tells_state = False  # the front end asked for the state: it is told of every change from then on
        self.state_told = None  # the last `state` written, as sounding.now gave it
        self.unanswered = False  # the controller was slow to answer the last reading handed to it (see _add)
        self.hinted = False  # a label of the reading going on has offered the hint to pause (see _segments)
        self.marked = False  # a paragraph mark that has not found a sentence said yet (see _segments)
        self.next_state = 0.0  # when the state is looked at next

    # --- what is written -------------------------------------------------
    def _error(self, message, command=None):
        event = {"event": "error", "message": message}
        if isinstance(command, dict):
            if isinstance(command.get("cmd"), str):
                event["cmd"] = command["cmd"][:20]
            if _is_id(command.get("batch")):
                event["batch"] = command["batch"]
        self.write(event)

    def _finish(self, kind, reason=None):
        """Write the end of the reading: `finished`, or `stopped` with a reason.

        First its readings leave the controller's list: a reading a reader front end starts is one-time
        and is thrown away when it ends, finished or stopped alike. So whoever hears of the end finds
        nothing of the text in the list any more, however slow the machine is.
        """
        self.phase = "finished" if kind == "finished" else "stopped"
        self.gone_since = None
        self.last = None
        self.paused = False
        self._end_readings()
        self.write({"event": "finished"} if kind == "finished" else {"event": "stopped", "reason": reason})

    # --- what is read ----------------------------------------------------
    def handle(self, raw):
        """One line from the front end. Return False when the bridge is to end."""
        text = raw.decode("utf-8", "replace").strip()
        if not text:
            return True
        try:
            command = json.loads(text)
        except (ValueError, RecursionError) as error:
            self._error("not JSON: %s" % error)  # what went wrong, never the line
            return True
        if not isinstance(command, dict):
            self._error("a command is a JSON object")
            return True
        name = command.get("cmd")
        if name == "quit":
            return False
        methods = {"hello": self.hello, "read": self.read, "append": self.append, "stop": self.stop,
                   "pause": self.pause, "resume": self.resume, "toggle": self.toggle,
                   "back": self.back, "forward": self.forward, "rate": self.set_rate, "pass": self.pass_key,
                   "key": self.key, "cue": self.cue, "state": self.tell_state}
        method = methods.get(name) if isinstance(name, str) else None
        if method is None:
            self._error("unknown command: %s" % (name[:30] if isinstance(name, str) else "none"), command)
            return True
        try:
            method(command)
        except Problem as problem:
            self._error(str(problem), command)
        except Closed:
            raise
        except Exception as error:  # a command that fails must not end the bridge
            sys.stderr.write("vc bridge: %s failed: %s: %s\n" % (name, type(error).__name__, error))
            self._error("%s failed: %s" % (name, type(error).__name__), command)
        return True

    def hello(self, command):
        config = state.load_config()
        listening = self._listen(readers.wanted(command.get("keys")), command.get("client"))
        self.write({"event": "hello", "engine": __version__, "protocol": protocol.CONTROL,
                    "commands": list(COMMANDS), "cues": list(CUES), "labels": list(LABELS), "paragraphs": True,
                    "rate": config.get("rate"), "speed": config.get("speed"),
                    "rates": [state.MIN_RATE, state.MAX_RATE]})
        if listening:
            self._ask_for_the_helper()  # after the answer: the front end does not wait for it

    # --- keys pressed with nothing to read (readers.py) -------------------
    def _listen(self, keys, client_name):
        """Answer these keys from now on, and no others: listen for them, or stop listening.

        True when it began to listen for keys just now: not for the same keys again, not for none."""
        if self.listener is not None and self.listener.keys == keys:
            return False
        self.stop_listening()
        if keys:
            try:
                self.listener = readers.Listener(keys, client_name)
            except OSError as error:
                sys.stderr.write("vc bridge: cannot listen for keys: %s\n" % error)
                return False
            return True
        return False

    def _ask_for_the_helper(self):
        """The front end answers Play: make sure the key helper runs, so that the keys are caught before any reading.

        It is started as a reading starts it (keyhelper.py): no sound, and no controller, which a reading
        would have. A helper that cannot be started is no reason to refuse the hello: the keys then work
        once something has been read, as they did.
        """
        try:
            if self.key_helper is None:
                self.key_helper = keyhelper.KeyHelper()
            self.key_helper.start()
        except Exception as error:
            sys.stderr.write("vc bridge: the key helper was not started: %s: %s\n" % (type(error).__name__, error))

    def stop_listening(self):
        if self.listener is not None:
            self.listener.close()
            self.listener = None
        self.asked = None

    def _keys(self):
        """Write `play` for each Play a controller handed over since the last look."""
        for key, session in self.listener.take() if self.listener is not None else ():
            if key == "play":
                self.asked = (session or state.current_session(), time.monotonic())
                self.write({"event": "play"})

    def pass_key(self, command):
        """The front end's answer to a Play it was handed: `taken` when it starts its own reading.

        Without it, nothing is selected and Play does what it does without a reader. A selection
        read is a user action: the answer comes before the read, so the controller waits for that
        read to take the voice rather than pausing it."""
        asked, self.asked = self.asked, None
        if asked is None or asked[0] is None or time.monotonic() - asked[1] > PASS_SECONDS:
            return  # nothing to answer, or too late: the press is over
        try:
            client.command(asked[0], "passed", key="play", taken=command.get("taken") is True)
        except (OSError, ValueError):
            pass  # no controller: nothing would play

    def _sentences(self, command):
        """The (id, text, label, paragraph) of each sentence of a read or an append. A problem names what is wrong.

        A sentence has its text, or the label of a block in its place: then the text is "" here.
        `paragraph` is True when the sentence begins a paragraph; false, null or none say it does not."""
        items = command.get("sentences")
        if not isinstance(items, list) or not items:
            raise Problem("sentences must be a list with something in it")
        if len(items) > MAX_SENTENCES:
            raise Problem("at most %d sentences at a time" % MAX_SENTENCES)
        found, size = [], 0
        for number, item in enumerate(items, 1):
            if not isinstance(item, dict) or not _is_id(item.get("id")):
                raise Problem("sentence %d needs an id (a number or text) and its text" % number)
            paragraph = item.get("paragraph")
            if paragraph is not None and not isinstance(paragraph, bool):
                raise Problem("sentence %d: paragraph must be true or false" % number)
            if item.get("label") is not None:
                if item.get("text") is not None:
                    raise Problem("sentence %d has a text and a label: it takes one of them" % number)
                if not isinstance(item["label"], str) or item["label"] not in LABELS:
                    raise Problem("sentence %d: its label must be one of %s" % (number, ", ".join(LABELS)))
                found.append((item["id"], "", item["label"], paragraph is True))
                continue
            if not isinstance(item.get("text"), str):
                raise Problem("sentence %d needs an id (a number or text) and its text" % number)
            size += len(item["text"])
            found.append((item["id"], item["text"], None, paragraph is True))
        if size > MAX_CHARACTERS:
            raise Problem("at most %d characters at a time" % MAX_CHARACTERS)
        return found

    def _languages(self, sentences, given, config):
        """(the language the text is written in, the language of the voice that reads it), as `vc say` finds them."""
        if given is None:
            return prepare.languages_of(" ".join(text for _identifier, text, _label, _mark in sentences), config)
        tag = _language(given) if isinstance(given, str) else None
        if tag is None:
            raise Problem("language must be null or a language code such as en or ja")
        return tag, voices.reading_language(config, tag)

    def _segments(self, sentences, language, voice_language, config, starts=False):
        """A segment for each sentence the rules leave something to say of; the others are skipped.

        A label is the cue of its block, as a reply has it (prepare.segments): a silence before it and after
        it, and the hint to pause with the first label of a reading. It carries the id of its sentence as a
        text segment does, so that the controller says when the voice comes to it. In a language that has
        no words for it there is no segment, and nothing is said.

        A sentence marked `paragraph` begins a paragraph: its segment says so, and the controller puts the
        pause between two paragraphs before it and counts it as a start for the two quick presses. A mark
        on a label, or on a sentence the rules leave nothing of, goes to the next sentence that is said, in
        this batch or the next one: the keys stop only at a sentence, and a label keeps its own silences.
        `starts` is for a `read`: nothing came before its first sentence, which begins a paragraph anyway,
        so a mark on it is no pause."""
        segments = []
        marked = self.marked and not starts  # a mark the batch before left for the next sentence said
        for identifier, text, label, paragraph in sentences:
            marked = marked or paragraph
            if label is not None:
                made = prepare.cue(label, voice_language, hint=None if self.hinted else "pause",
                                   after=cues.BLOCK_SILENCE_MS, before=cues.BLOCK_LEAD_MS)
                for segment in made:
                    segment["source"] = identifier
                    if segment.get("hint"):
                        self.hinted = True  # a reading with three tables is told once
                segments.extend(made)
                continue
            try:
                words = prepare.prepare(text, language, voice_language, config)
            except Exception as error:  # a sentence the rules cannot take is skipped, and the rest is read
                sys.stderr.write("vc bridge: the rules failed on a sentence: %s\n" % type(error).__name__)
                continue
            if _speakable(words):
                segment = {"text": words, "source": identifier}
                if marked and (segments or not starts):
                    segment["paragraph"] = True
                marked = False
                segments.append(segment)
        self.marked = marked
        return segments

    def _add(self, session, segments, voice, rate, voice_language, continues=None, take=False):
        """Add one reading of these segments to a session's controller. Return its id, or a line about why not.

        `continues` is the id of the reading this one goes on from: an append names the last one added.
        `take` is for a `read`: the listener asked for it now, so it takes the voice from whichever
        controller has it (see sounding.py). Every batch says that it reads on: more may follow, and
        the voice is kept for the moment in which the next batch may still come. And every batch says
        that a reader front end started it, with the title that front end gave, for the state.
        """
        self.count += 1
        identifier = "%s-%d" % (self.name, self.count)
        text = " ".join(segment["text"] for segment in segments)
        # A final reply: the user asked for it. It is in the list, which is how the bridge learns the fate of
        # its readings (see _settle) and where Previous and Next find them, and it cuts an update or a step
        # that plays and drops the ones that wait, as a reply does. An append says which reading it goes
        # on from: a replay of that one, which gives way to anything new, does not give way to it.
        result = client.enqueue(session, text, identifier, voice, rate, kind="final", language=voice_language,
                                segments=segments, continues=continues, take=take, reads_on=True,
                                by="reader", label=self.title)
        self.unanswered = bool(result.get("unanswered"))
        # A controller that is alive but slow to answer has the text and will read it. One that
        # answered no did not take it, and neither did one that turned it away (a microphone in use).
        if not result.get("ok") and not (result.get("unanswered") and client.is_available(session)):
            return None, result.get("error", "unknown error")
        if result.get("ok") and not result.get("added") and not result.get("duplicate"):
            return None, say.NOT_TAKEN.get(result.get("why"), result.get("why") or "it was not taken")
        return identifier, ""

    def read(self, command):
        """Start a reading, and end the one that was going on. Every read ends with one `finished` or `stopped`."""
        sentences = self._sentences(command)
        given = command.get("language")
        if given is not None and (not isinstance(given, str) or _language(given) is None):
            raise Problem("language must be null or a language code such as en or ja")
        if command.get("rate") is not None:
            self._rate(command.get("rate"), {})  # refused before the reading going on is touched
        if command.get("title") is not None and not isinstance(command.get("title"), str):
            raise Problem("title must be null or a few words that say what is read")
        try:
            self._read(command, sentences, given)
        except Closed:
            raise
        except Exception as error:  # whatever it was, this read has its end
            sys.stderr.write("vc bridge: read failed: %s: %s\n" % (type(error).__name__, error))
            self._error("Could not start playback: %s" % type(error).__name__, command)
            self._finish("stopped", "interrupted")

    def _read(self, command, sentences, given):
        config = state.load_config()
        if state.is_disabled():
            self._leave("off")
            self.ids, self.session = [], None
            self._error(SWITCHED_OFF, command)
            self._finish("stopped", "off")  # the end of this read
            return
        language, voice_language = self._languages(sentences, given, config)
        self.hinted = False  # a new reading: its first label offers the hint again
        segments = self._segments(sentences, language, voice_language, config, starts=True)
        rate = self._rate(command.get("rate"), config)
        if not segments:
            # The old reading is over whether or not the new one has anything to say.
            self._leave("replaced")
            self.ids, self.session = [], None
            self._finish("finished")  # nothing to say: everything handed over has been spoken
            return
        # The listener takes the voice, and says so before anything is ended: ending the old reading
        # lets the voice go for a moment, and what waits for it elsewhere does not start in that moment.
        self.unanswered = False
        sounding.take_begins()
        try:
            self._take(command, segments, config, rate, language, voice_language)
        finally:
            if not self.unanswered:  # a controller that was slow to answer may still take it: the mark runs out
                sounding.take_ends()

    def _take(self, command, segments, config, rate, language, voice_language):
        """End the reading going on, and whatever sounds, and start the new one in its place (see _read)."""
        self._leave("replaced")
        self.ids, self.session = [], None
        say.stop()  # the voice is taken as `vc say --now` takes it, before the session to read in is chosen
        # A front end may name its own session (the app's "VC app"), so its readings never land in
        # an agent's. The takeover itself is not announced (owner, 2026-12-12: it felt annoying).
        override = command.get("session")
        if override is not None and (not isinstance(override, str) or not override.strip()):
            raise Problem("session must be null or a session name")
        session = override.strip() if isinstance(override, str) else say.target_session()
        self.voice, self.rate, self.language, self.voice_language = (
            config.get("voice"), rate, language, voice_language)
        self.title = sounding.title(command.get("title")) or None
        identifier, why = self._add(session, segments, self.voice, self.rate, voice_language, take=True)
        if identifier is None:
            self._error("Could not start playback: %s" % why, command)
            self._finish("stopped", "off" if why == "disabled" else "interrupted")
            return
        self.session, self.ids = session, [identifier]
        self.phase, self.last, self.paused, self.gone_since, self.moves = "reading", None, False, None, 0

    def append(self, command):
        """Add sentences that follow the ones handed over, without a gap."""
        sentences = self._sentences(command)
        if self.phase != "reading":
            raise Problem("nothing is being read: a reading starts with read")
        if state.is_disabled():
            raise Problem(SWITCHED_OFF)
        segments = self._segments(sentences, self.language, self.voice_language, state.load_config())
        if not segments:
            return
        identifier, why = self._add(self.session, segments, self.voice, self.rate, self.voice_language,
                                    continues=self.ids[-1] if self.ids else None)
        if identifier is None:
            raise Problem("Could not add the sentences: %s" % why)
        self.ids.append(identifier)

    def stop(self, command):
        """End the reading. It is answered with `stopped` when there was one to end."""
        self._leave("stop")

    # --- steering the reading going on ----------------------------------
    def _rate(self, given, config):
        """The speed a front end asked for, held to the range a voice is given; the setting's for null: the
        normal speed times the multiple."""
        if given is None:
            return state.speech_rate(config)
        if isinstance(given, bool) or not isinstance(given, (int, float)) or given != given or abs(given) == float("inf"):
            raise Problem("rate must be null or a number of words a minute")
        return min(state.MAX_RATE, max(state.MIN_RATE, int(round(given))))

    def _steer(self, name, **fields):
        """Tell the controller of the reading going on to do what a key does. The events follow from the looks."""
        if self.phase != "reading" or not self.watching():
            raise Problem("nothing is being read: a reading starts with read")
        try:
            answer = client.command(self.session, name, **fields)
        except (OSError, ValueError):
            raise Problem("The playback controller is not there.")
        if isinstance(answer, dict) and answer.get("ok") is False and answer.get("error"):
            raise Problem(str(answer["error"])[:200])
        return answer

    def pause(self, command):
        self._steer("pause")

    # Play from the front end is never handed back to a front end that takes the key (`ask` false): it
    # decided that the press is the voice's before it sent it (see Controller._play_unasked).
    def resume(self, command):
        self._steer("resume", ask=False)

    def toggle(self, command):
        self._steer("toggle", ask=False)

    def back(self, command):
        """A sentence back, as the key goes, but never into a reading that is not this bridge's."""
        self._steer("sentence_back", within=list(self.ids))

    def forward(self, command):
        """The next sentence, as the key goes, but never into a reading that is not this bridge's."""
        self._steer("sentence_forward", within=list(self.ids))

    def set_rate(self, command):
        """A new speed for this bridge's readings: the sentence being said starts again at it."""
        rate = self._rate(command.get("rate"), state.load_config())
        if self.phase != "reading" or not self.watching():
            raise Problem("nothing is being read: a reading starts with read")
        self._steer("rate", readings=list(self.ids), rate=rate)
        self.rate = rate
        self.write({"event": "rate", "rate": rate})

    def _leave(self, reason):
        """Write `stopped` if the reading had not ended yet, and end our readings in the controller.

        The front end is told first: after a stop it waits for the end, and the controller may be slow.
        """
        if self.phase == "reading":
            self._finish("stopped", reason)
        self.close()

    def close(self):
        """End the readings this bridge added, and none that another front end did."""
        self._end_readings()

    def _end_readings(self):
        """Tell the controller that this reading is over: it leaves the controller's list, and none of
        another front end is touched. The session stays, for the sound of the end that may be asked for now."""
        if not self.ids or self.session is None:
            return
        ids, self.ids = list(self.ids), []
        try:
            answer = client.command(self.session, "end", readings=ids)
        except (OSError, ValueError):
            return  # no controller, no reading
        if isinstance(answer, dict) and isinstance(answer.get("moves"), int):
            self.moves = answer["moves"]  # what the voice started before this is not to be told now

    # --- everything that sounds: its keys, the sound for nothing, the state --
    def _controller(self, start=False):
        """The session whose controller a key or a sound goes to, or None when none runs.

        It is the session the keys act on (sounding.key_session); when no controller runs for it,
        the session with the voice, or `vc say`'s own. With `start`, a controller is started when
        none of them has one: for the session with the voice, or `vc say`'s own.
        """
        wanted = (sounding.key_session(), ownership.owner(), say.SESSION)
        for session in dict.fromkeys(filter(None, wanted)):
            if client.is_available(session):
                return session
        if not start:
            return None
        config = state.load_config()
        session = ownership.owner() or say.SESSION
        if not client.ensure_controller(session, config.get("voice"), state.speech_rate(config)):
            return None
        self.started = session  # its first answer is waited for longer: see key
        return session

    def key(self, command):
        """A key, as a button on screen presses it: what that media key does, on whatever is sounding.

        It goes where the media keys go, and where `vc play`, `vc previous`, `vc next` and `vc stop`
        go (sounding.key_session), so it steers an agent's reply as well as a reading of this bridge.
        What follows comes from the looks, as for any key: `sentence`, `paused`, `resumed`, an end.
        Play and Next have something to do when nothing sounds (a reply to read, where things stand
        to say, or the sound for nothing), so they get a controller when none runs. Stop and
        Previous have nothing to do then. Play is never handed back to a front end that takes the
        key (`ask` false), this one or another: the front end that pressed it decided that the
        press is the voice's, and one asked back would read its selection in place of what sounds.
        """
        name = command.get("name")
        if not isinstance(name, str) or name not in KEYS:
            raise Problem("key must be one of %s" % ", ".join(KEYS))
        if state.is_disabled():
            raise Problem(SWITCHED_OFF)
        session = self._controller(start=name in ("play", "next"))
        if session is None:
            return
        fields = {"at": time.time()} if name in ("previous", "next") else {}
        if name == "play":
            fields["ask"] = False
        # A controller started for this key says where things stand or reads a reply before it answers, and the
        # first time it lists the voices and loads what it reads with: seconds on a busy machine.
        started, self.started = self.started == session, None
        try:
            answer = client.command(session, KEYS[name], timeout=client.switch_timeout() if started else 2.0,
                                    **fields)
        except (OSError, ValueError):
            raise Problem("The playback controller is not there.")
        if isinstance(answer, dict) and answer.get("error") == "version":
            raise Problem("Another version of Voice Companion is reading, and its keys are not used from here.")

    def cue(self, command):
        """Play a short sound the front end asks for: `nothing` (it looked, and found nothing) or `end` (its text ended).

        A controller plays it, under the rules of every sound (see Controller.cue): not while the
        voice is off, and not while a microphone is in use. One is started when none runs. A sound
        that cannot be played is no error. The bridge asks for nothing by itself: after a `finished`
        it cannot know whether the text goes on.
        """
        name = command.get("name")
        if name not in CUES:
            raise Problem("cue takes one of: %s" % ", ".join(CUES))
        if state.is_disabled():
            return
        session = self._cue_session(name)
        if session is None:
            return
        try:
            client.command(session, "cue", name=name)
        except (OSError, ValueError):
            pass

    def _cue_session(self, name):
        """The session whose controller plays a sound, or None when none can.

        The sound of the end is played by the controller that read the text: it keeps the voice for a
        moment after the last sentence, and lets it go once the sound has been heard. Any other sound,
        and an end with no such controller, goes where a key goes; one is started when none runs.
        """
        if name == "end" and self.session is not None and client.is_available(self.session):
            return self.session
        return self._controller(start=True)

    def tell_state(self, command=None):
        """What the voice is doing now, as one `state` event; and from now on, every change of it (see _state)."""
        self.tells_state = True
        self._state(always=True)

    def _state(self, always=False):
        """Write `state` when it is not what was told last; with `always`, whatever it says.

        The object is that of sounding.now: read from the records the controllers keep, so it
        covers every reading, also those of other front ends, and asks no controller anything.
        Any part of it that changed is told, not only the sentence: while one reading goes on the
        sentence stays the same, and the readings that wait behind it, the speed and the session
        that sounds still change.
        """
        self.next_state = time.monotonic() + STATE_SECONDS
        found = sounding.now()
        if always or found != self.state_told:
            self.state_told = found
            self.write(dict({"event": "state"}, **found))

    def _state_due(self):
        """Look at the state when the front end asked for it and a second has passed since the last look."""
        if not self.tells_state or time.monotonic() < self.next_state:
            return
        try:
            self._state()
        except Closed:
            raise
        except Exception as error:  # a look that fails is not the end of the bridge
            sys.stderr.write("vc bridge: looking at the state failed: %s: %s\n" % (type(error).__name__, error))

    # --- where the voice is ----------------------------------------------
    def watching(self):
        return bool(self.ids) and self.session is not None

    def _ask(self, payload):
        """Ask the controller something. None when it was slow to answer; Gone when it is not there."""
        try:
            answer = client.request(self.session, payload, timeout=ASK_SECONDS)
        except socket.timeout:
            return None
        except ValueError:
            return None  # an answer that was cut short; the next look will do
        except OSError:
            raise Gone()
        return answer if isinstance(answer, dict) else {}

    def poll(self):
        """Ask the controller where the voice is, and write what changed."""
        if not self.watching():
            return
        try:
            status = self._ask({"cmd": "status", "since": self.moves})
            if status is None:
                return
            where = status.get("where")
            mine = isinstance(where, dict) and where.get("reading") in self.ids
            if mine and self.paused and not where.get("paused"):
                self.paused = False
                self.write({"event": "resumed"})  # before the sentence it goes on with
            self._tell(status)
            if mine:
                self._follow(where)
            elif self.phase == "reading":
                self._settle(status)
        except Gone:
            self.ids, self.session = [], None  # nothing is left to follow
            if self.phase == "reading":
                self._error("The playback controller is not there any more.")
                self._finish("stopped", "interrupted")
        except Closed:
            raise
        except Exception as error:  # a look that fails is not the end of the bridge
            if not self.complained:
                self.complained = True
                sys.stderr.write("vc bridge: looking for the voice failed: %s: %s\n" % (type(error).__name__, error))

    def _tell(self, status):
        """Write `sentence` for every sentence of ours the voice started since the last look, in order.

        A voice can say several between two looks. The controller keeps its latest chunk starts for this.
        """
        moves = status.get("moves")
        for entry in status.get("trail") or []:
            if isinstance(entry, list) and len(entry) == 3 and entry[1] in self.ids:
                self.phase = "reading"  # a key brought the voice back into a reading that had ended
                self._sentence(entry[1], entry[2])
        if isinstance(moves, int):
            self.moves = moves  # a controller that was replaced counts from 0 again, and so do we

    def _sentence(self, reading, source):
        """Write `sentence` when the voice is in another sentence than the last one told."""
        if source is not None and (reading, source) != self.last:
            self.last = (reading, source)
            self.write({"event": "sentence", "id": source})

    def _follow(self, where):
        """The voice is in one of our readings: write `sentence`, `paused` and `resumed` as they change."""
        self.gone_since = None
        self.phase = "reading"  # a key may have brought the voice back; the reading ends again when it leaves
        paused = bool(where.get("paused"))
        self._sentence(where.get("reading"), where.get("source"))
        if paused and not self.paused:
            self.write({"event": "paused"})
        self.paused = paused

    def _settle(self, status):
        """The voice is in none of our readings although one is going on: write its end, if it has ended."""
        history = self._ask({"cmd": "history"})
        if history is None:
            return
        # A reading that a reader front end starts leaves the list when it ends; its fate is in `ended`.
        found = {entry.get("id"): entry.get("status")
                 for entry in list(history.get("ended") or []) + list(history.get("history") or [])
                 if isinstance(entry, dict)}
        # A reading that is not in the history any more is long since read.
        fates = [found.get(identifier, "played") for identifier in self.ids]
        if any(fate in ("queued", "playing", "replaying") for fate in fates):
            self.gone_since = None
            return  # it waits its turn, or something else is being heard over it
        played = all(fate == "played" for fate in fates) or self._read_to_its_end(fates)
        if not played:
            if state.is_disabled():
                return self._finish("stopped", "off")
            if "failed" in fates:
                problem = status.get("error") if isinstance(status.get("error"), dict) else {}
                self._error("The voice could not speak: %s" % (problem.get("message") or "no reason given"))
                return self._finish("stopped", "interrupted")
            if status.get("where") is not None or self._voice_elsewhere():
                return self._finish("stopped", "replaced")  # somebody else's reading has the voice
        # Over, and nothing says how. Wait a moment: an append may be on its way, and a reading that
        # takes the voice with `interrupt` first adds itself a moment later.
        now = time.monotonic()
        if self.gone_since is None:
            self.gone_since = now
        elif now - self.gone_since >= GRACE_SECONDS:
            # No sound for the end: the front end may send a new read at once, and only it knows that its text
            # has ended. It asks for the sound with `cue`.
            self._finish("finished") if played else self._finish("stopped", "interrupted")

    def _read_to_its_end(self, fates):
        """True when the voice read the last batch to its end, and was last in it: the text is `finished`.

        A key that moved inside the text leaves an earlier batch skipped or interrupted, and that does not
        make the end of the whole text a stop: a listener who pressed Next once in a long page still gets
        the sound of the end. A batch that failed does, and so does a text that the voice came back into
        after its last batch had been read (a key after the end) and that was then left before its end:
        its last batch was played, but the last sentence told is in another batch."""
        return (fates[-1] == "played" and "failed" not in fates
                and self.last is not None and self.last[0] == self.ids[-1])

    def _voice_elsewhere(self):
        """True when the listener's own action took the voice for the controller of another session (see
        sounding.took): that reading took the place of ours. A reading that had only waited there, and
        started a beat after ours was stopped, took nobody's place: ours was `interrupted`."""
        return sounding.took(self.session)

    # --- the loop --------------------------------------------------------
    def run(self, lines):
        next_look = time.monotonic()
        while not self.stopping:
            wait = max(0.0, next_look - time.monotonic()) if self.watching() else IDLE_SECONDS
            if self.tells_state:
                wait = min(wait, max(0.0, self.next_state - time.monotonic()))
            arrived = lines.wait(wait, self.listener)
            for raw in arrived:
                if not self.handle(raw):
                    return
            self._keys()
            if lines.eof:
                return
            if arrived or time.monotonic() >= next_look:
                self.poll()  # after a command at once, so that the first sentence is not a look late
                next_look = time.monotonic() + POLL_SECONDS
            self._state_due()

    def stop_soon(self, *_):
        self.stopping = True


def serve(stdin=None, stdout=None):
    """Run the bridge on a pair of file descriptors (standard input and output). Return the exit status.

    The status is 0 when the front end quit, closed standard input or went away, and 1 only for a
    failure, which is written to standard error.
    """
    platforms.utf8_stdio()
    client.PATIENCE = min(client.PATIENCE or PATIENCE, PATIENCE)
    bridge = Bridge(_writer(sys.stdout.fileno() if stdout is None else stdout))
    lines = _Lines(sys.stdin.fileno() if stdin is None else stdin)
    for number in (signal.SIGTERM, signal.SIGINT, getattr(signal, "SIGHUP", None)):
        if number is None:
            continue
        try:
            signal.signal(number, bridge.stop_soon)
        except (ValueError, OSError):
            pass  # not the main thread, or a signal Windows has not
    code = 0
    try:
        bridge.run(lines)
    except Closed:
        pass
    except Exception as error:
        sys.stderr.write("vc bridge: %s: %s\n" % (type(error).__name__, error))
        code = 1
    try:
        bridge.close()
    except Exception:
        pass
    bridge.stop_listening()
    return code
