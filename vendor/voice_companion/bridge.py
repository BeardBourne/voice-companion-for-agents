#!/usr/bin/env python3
"""The reader bridge: one program that reads on its own, and is told where the voice is.

`vc bridge` is for a front end that stays connected, such as an app that finds the text
a user selected, hands over the sentences from there on and marks the sentence that is
being spoken. It talks JSON lines: one object per line on standard input and one on
standard output, each flushed at once. docs/architecture.md tells the whole story.

    {"cmd":"hello","client":"reader-mac","version":"0.1","keys":["play"]}
    {"cmd":"read","batch":1,"language":null,"rate":null,"sentences":[{"id":1,"text":"First sentence."}]}
    {"cmd":"append","batch":2,"sentences":[{"id":2,"text":"Second one."}]}
    {"cmd":"pause"}  {"cmd":"resume"}  {"cmd":"toggle"}    the voice in the reading going on
    {"cmd":"back"}  {"cmd":"forward"}       a sentence back or on, within the readings of this bridge
    {"cmd":"rate","rate":250}               a new speed (words a minute; null for the setting), at once
    {"cmd":"pass","taken":true|false}       the Play key's answer: a reading started (true) or nothing selected
    {"cmd":"stop"}   {"cmd":"quit"}

    {"event":"hello","engine":"0.1.0","protocol":6,"commands":[...],"rate":204,"rates":[90,400]}
    {"event":"sentence","id":2}     the voice has started sentence 2, also after a key moved it there
    {"event":"paused"}  {"event":"resumed"}
    {"event":"rate","rate":250}     the speed of this bridge's readings from now on
    {"event":"play"}                Play was pressed with nothing to read: read the selection, or `pass`
    {"event":"finished"}            everything handed over so far has been spoken
    {"event":"stopped","reason":"stop"|"interrupted"|"replaced"|"off"}
    {"event":"error","message":"..."}

`commands` in the hello lists the commands this bridge takes, so that a front end shows only
the controls it can use; an older bridge sends none and takes hello, read, append, stop and quit.
`rate` is the speed of the setting, and `rates` the lowest and the highest a voice is given.
`rate` in a `read` is the speed of that reading and of what is appended to it; null or none is
the speed of the setting. `back` and `forward` move as the keys do, but never out of the
readings of this bridge: back at the first sentence says it again, and forward at the last
sentence handed over goes nowhere. They and `pause`, `resume`, `toggle` and `rate` need a
reading going on; without one they are an `error`.

`keys` in a hello names the keys the front end answers when the voice has nothing to read. The
only one is "play": with it, Play pressed while nothing plays, is paused or waits writes `play`
instead of doing what it does otherwise, and the front end reads what the user selected with a
`read`, or answers `pass` when nothing is selected; then Play does what it does without a reader
(it reads the reply the last ping announced). A front end that does not answer loses that press.
A later hello changes the keys; one without `keys` answers none. readers.py tells how it works.

A `read`, with the `append`s that follow it, ends with exactly one `finished` or `stopped`.
A new `read` while one is going on ends it: the old one gets `stopped` with the reason
"replaced", and only then come the events of the new one.

The bridge adds its sentences to a playback controller, the way `vc say` does: it joins the
session that has the voice, and a `read` takes the voice as `vc say --now` does. Each sentence
goes through the rules (`prepare`) and is handed over as a segment of its own, with its id as
the `source`. The bridge learns where the voice is by asking the controller about six times a
second. The controller keeps its latest chunk starts, so a voice faster than the looks loses no
sentence, and `sentence` is written only when the sentence changes. The bridge ends only the
readings it added, never those of another front end, and starts no controller before the first
`read`.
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
from voice_companion import prepare
from voice_companion import protocol
from voice_companion import readers
from voice_companion import say
from voice_companion import state
from voice_companion import words as vc_words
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
COMMANDS = ("hello", "read", "append", "pause", "resume", "toggle", "back", "forward", "rate", "pass", "stop", "quit")
PASS_SECONDS = 10.0  # how long a `pass` may come after the `play` it answers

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

    def wait(self, seconds, also=None):
        """The whole lines that have arrived, waiting up to `seconds` for something to come.

        `also` is something more to wait for, with a fileno(): the socket keys arrive on.
        """
        if not self.eof:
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
        self.asked = None  # (session, when) of the last `play` written, which a `pass` answers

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
        """Write the end of the reading: `finished`, or `stopped` with a reason."""
        self.phase = "finished" if kind == "finished" else "stopped"
        self.gone_since = None
        self.last = None
        self.paused = False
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
                   "back": self.back, "forward": self.forward, "rate": self.set_rate, "pass": self.pass_key}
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
        self._listen(readers.wanted(command.get("keys")), command.get("client"))
        self.write({"event": "hello", "engine": __version__, "protocol": protocol.CONTROL,
                    "commands": list(COMMANDS), "rate": config.get("rate"), "rates": [state.MIN_RATE, state.MAX_RATE]})

    # --- keys pressed with nothing to read (readers.py) -------------------
    def _listen(self, keys, client_name):
        """Answer these keys from now on, and no others: listen for them, or stop listening."""
        if self.listener is not None and self.listener.keys == keys:
            return
        self.stop_listening()
        if keys:
            try:
                self.listener = readers.Listener(keys, client_name)
            except OSError as error:
                sys.stderr.write("vc bridge: cannot listen for keys: %s\n" % error)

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
        """The (id, text) pairs of a read or an append. A problem names what is wrong."""
        items = command.get("sentences")
        if not isinstance(items, list) or not items:
            raise Problem("sentences must be a list with something in it")
        if len(items) > MAX_SENTENCES:
            raise Problem("at most %d sentences at a time" % MAX_SENTENCES)
        found, size = [], 0
        for number, item in enumerate(items, 1):
            if not isinstance(item, dict) or not _is_id(item.get("id")) or not isinstance(item.get("text"), str):
                raise Problem("sentence %d needs an id (a number or text) and its text" % number)
            size += len(item["text"])
            found.append((item["id"], item["text"]))
        if size > MAX_CHARACTERS:
            raise Problem("at most %d characters at a time" % MAX_CHARACTERS)
        return found

    def _languages(self, sentences, given, config):
        """(the language the text is written in, the language of the voice that reads it), as `vc say` finds them."""
        if given is None:
            return prepare.languages_of(" ".join(text for _identifier, text in sentences), config)
        tag = _language(given) if isinstance(given, str) else None
        if tag is None:
            raise Problem("language must be null or a language code such as en or ja")
        return tag, voices.reading_language(config, tag)

    def _segments(self, sentences, language, voice_language, config):
        """A segment for each sentence the rules leave something to say of; the others are skipped."""
        segments = []
        for identifier, text in sentences:
            try:
                words = prepare.prepare(text, language, voice_language, config)
            except Exception as error:  # a sentence the rules cannot take is skipped, and the rest is read
                sys.stderr.write("vc bridge: the rules failed on a sentence: %s\n" % type(error).__name__)
                continue
            if _speakable(words):
                segments.append({"text": words, "source": identifier})
        return segments

    def _add(self, session, segments, voice, rate, voice_language, continues=None):
        """Add one reading of these segments to a session's controller. Return its id, or a line about why not.

        `continues` is the id of the reading this one goes on from: an append names the last one added.
        """
        self.count += 1
        identifier = "%s-%d" % (self.name, self.count)
        text = " ".join(segment["text"] for segment in segments)
        # A final reply: the user asked for it. It is in the list, which is how the bridge learns the fate of
        # its readings (see _settle) and where Previous and Next find them, and it cuts an update or a step
        # that plays and drops the ones that wait, as a reply does. An append says which reading it goes
        # on from: a replay of that one, which gives way to anything new, does not give way to it.
        result = client.enqueue(session, text, identifier, voice, rate, kind="final", language=voice_language,
                                segments=segments, continues=continues)
        # A controller that is alive but slow to answer has the text and will read it. One that
        # answered no did not take it, and neither did one that turned it away (a microphone in use).
        if not result.get("ok") and not (result.get("unanswered") and client.is_available(session)):
            return None, result.get("error", "unknown error")
        if result.get("ok") and not result.get("added") and not result.get("duplicate"):
            return None, say.NOT_TAKEN.get(result.get("why"), result.get("why") or "it was not taken")
        return identifier, ""

    def _focus_name(self, session):
        """The name a session is said by: "VC app" for a front end's own, else its record's name."""
        if session in ("vc-say", "vc-linux"):
            return "VC app"
        record = state.read_json(os.path.join(state.VC_HOME, "status", session + ".json"))
        name = record.get("name")
        return name.strip() if isinstance(name, str) and name.strip() else session

    def _announce(self, session, sentence, config, rate, language):
        """Say one short line in that session before its reading: the voice moves, and that is heard.

        The line is ours and English ("VC focused on VC app."), so its language is taken from the
        line itself, never from the selection: a Japanese selection must not hand this sentence to
        a Japanese voice."""
        from voice_companion import prepare
        try:
            voice_language = voices.reading_language(config, language)
            text = prepare.prepare(sentence, language, voice_language, config)
        except Exception:
            return
        self._add(session, [{"text": text, "source": None}], config.get("voice"), rate, voice_language)

    def read(self, command):
        """Start a reading, and end the one that was going on. Every read ends with one `finished` or `stopped`."""
        sentences = self._sentences(command)
        given = command.get("language")
        if given is not None and (not isinstance(given, str) or _language(given) is None):
            raise Problem("language must be null or a language code such as en or ja")
        if command.get("rate") is not None:
            self._rate(command.get("rate"), {})  # refused before the reading going on is touched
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
        segments = self._segments(sentences, language, voice_language, config)
        rate = self._rate(command.get("rate"), config)
        # The old reading is over whether or not the new one has anything to say.
        self._leave("replaced")
        self.ids, self.session = [], None
        if not segments:
            self._finish("finished")  # nothing to say: everything handed over has been spoken
            return
        say.stop()  # the voice is taken as `vc say --now` takes it, before the session to read in is chosen
        # A front end may name its own session (the app's "VC app"), so its readings never land in
        # an agent's. A takeover from another session is announced in that session's voice.
        override = command.get("session")
        if override is not None and (not isinstance(override, str) or not override.strip()):
            raise Problem("session must be null or a session name")
        before = state.current_session()
        session = override.strip() if isinstance(override, str) else say.target_session()
        if isinstance(override, str) and before and before != session:
            # The voice moves to this front end: say so in the reading's language, naming the session
            # it moved to (a Japanese selection hears it in Japanese, not English through a Japanese voice).
            line = vc_words.say("focus.session", language=language, name=self._focus_name(session))
            self._announce(session, line, config, rate, language)
        self.voice, self.rate, self.language, self.voice_language = (
            config.get("voice"), rate, language, voice_language)
        identifier, why = self._add(session, segments, self.voice, self.rate, voice_language)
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
        """The speed a front end asked for, held to the range a voice is given; the setting's for null."""
        if given is None:
            return config.get("rate")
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

    def resume(self, command):
        self._steer("resume")

    def toggle(self, command):
        self._steer("toggle")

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
        if not self.ids or self.session is None:
            return
        try:
            answer = client.command(self.session, "end", readings=list(self.ids))
        except (OSError, ValueError):
            return  # no controller, no reading
        if isinstance(answer, dict) and isinstance(answer.get("moves"), int):
            self.moves = answer["moves"]  # what the voice started before this is not to be told now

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
        found = {entry.get("id"): entry.get("status") for entry in history.get("history") or []
                 if isinstance(entry, dict)}
        # A reading that is not in the history any more is long since read.
        fates = [found.get(identifier, "played") for identifier in self.ids]
        if any(fate in ("queued", "playing", "replaying") for fate in fates):
            self.gone_since = None
            return  # it waits its turn, or something else is being heard over it
        played = all(fate == "played" for fate in fates)
        if not played:
            if state.is_disabled():
                return self._finish("stopped", "off")
            if "failed" in fates:
                problem = status.get("error") if isinstance(status.get("error"), dict) else {}
                self._error("The voice could not speak: %s" % (problem.get("message") or "no reason given"))
                return self._finish("stopped", "interrupted")
            if status.get("where") is not None:
                return self._finish("stopped", "replaced")  # somebody else's reading has the voice
        # Over, and nothing says how. Wait a moment: an append may be on its way, and a reading that
        # takes the voice with `interrupt` first adds itself a moment later.
        now = time.monotonic()
        if self.gone_since is None:
            self.gone_since = now
        elif now - self.gone_since >= GRACE_SECONDS:
            self._finish("finished") if played else self._finish("stopped", "interrupted")

    # --- the loop --------------------------------------------------------
    def run(self, lines):
        next_look = time.monotonic()
        while not self.stopping:
            wait = max(0.0, next_look - time.monotonic()) if self.watching() else IDLE_SECONDS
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

    def stop_soon(self, *_):
        self.stopping = True


def serve(stdin=None, stdout=None):
    """Run the bridge on a pair of file descriptors (standard input and output). Return the exit status.

    The status is 0 when the front end quit, closed standard input or went away, and 1 only for a
    failure, which is written to standard error.
    """
    client.PATIENCE = min(client.PATIENCE or PATIENCE, PATIENCE)
    bridge = Bridge(_writer(sys.stdout.fileno() if stdout is None else stdout))
    lines = _Lines(sys.stdin.fileno() if stdin is None else stdin)
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        try:
            signal.signal(number, bridge.stop_soon)
        except ValueError:
            pass  # not the main thread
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
