#!/usr/bin/env python3
"""Reply hook behaviour added for reliability: repeats, questions, ownership, a hook that never fails."""
import contextlib
import ctypes
import ctypes.util
import json
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the hooks and the `vc`
# command it starts by their file names, and the engine's words, which the question line is made of.
REACHES = ["vendor/voice_companion/themes"]
ENGINE = os.path.join(ROOT, "vendor")
sys.path[:0] = [ROOT, ENGINE, os.path.dirname(os.path.abspath(__file__))]
import test_hook as base  # noqa: E402
from vc_agents import prompts  # noqa: E402
from vc_agents.claude_code import reply_hook  # noqa: E402
from voice_companion import platforms, render  # noqa: E402
from voice_companion import words  # noqa: E402

START_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "start_hook.py")
SESSION_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "session_hook.py")
CLI = os.path.join(ROOT, "vc_agents", "cli.py")


def env_for(tmp, sleep="0.05"):
    env = dict(os.environ)
    # Without the session the suite may run in: inside one, `vc` writes its commands `/vc ...`.
    for name in ("CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_ENTRYPOINT", "VC_OFF", "CLAUDE_CODE_SESSION_ID"):
        env.pop(name, None)
    env.update(
        {
            "VC_HOME": os.path.join(tmp, "home"),
            "VC_SAY": base.say_stub_path(tmp),
            "VC_SAY_LOG": os.path.join(tmp, "say.log"),
            "VC_SAY_SLEEP": sleep,
            "VC_MEDIA": "0",
        }
    )
    return env


def run(tmp, event, transcript=None, session=base.SESSION, sleep="0.05", **fields):
    if not os.path.exists(os.path.join(tmp, "home", "config.json")):
        base.write_config(tmp)
    payload = {"hook_event_name": event, "transcript_path": transcript, "session_id": session}
    payload.update(fields)
    return subprocess.run([sys.executable, base.HOOK], input=json.dumps(payload), text=True,
                          capture_output=True, env=env_for(tmp, sleep), timeout=10)


def request(tmp, session, payload):
    path = os.path.join(tmp, "home", "control", session + ".sock")
    sock, token = platforms.connect(path, timeout=2)
    if token:
        payload = dict(payload, token=token)
    try:
        sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        data = b""
        while not data.endswith(b"\n"):
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
        return json.loads(data.decode("utf-8")) if data.strip() else {}
    finally:
        sock.close()


def _alive(pid):
    if os.name == "nt":
        return platforms.pid_alive(pid)
    try:
        if os.waitpid(pid, os.WNOHANG)[0]:
            return False  # a child of this test that had exited: reaped now
    except ChildProcessError:
        pass  # not a child of ours (a controller a hook started leaves its parent at once)
    except OSError:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _running(pattern, orphans=False, home=None):
    """The pids of the processes whose command line matches `pattern`, ours left out. With `orphans`, only those whose
    parent is gone: what a hook detaches (a worker) and what it starts (a controller) have lost theirs. With `home`,
    only those started with that VC_HOME, or whose start this system cannot read (see _start_home)."""
    try:
        done = subprocess.run(["pgrep"] + (["-P", "1"] if orphans else []) + ["-f", pattern],
                              capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    pids = [int(word) for word in done.stdout.split() if word.isdigit() and int(word) != os.getpid()]
    if home is None:
        return pids
    mine = os.path.realpath(home)
    return [pid for pid in pids if _start_home(pid) in (None, mine)]


_LIBC = []


def _start_home(pid):
    """The VC_HOME a process was started with, as a real path: "" when it had none, None when this system cannot tell.

    What a hook detaches and the controller it starts inherit the home the test gave the hook, so the home tells a
    test's own processes from those of a test that runs at the same time in another module, which have the same
    command lines (the same hooks, the same session name). Read from the process's starting environment, which a
    process of the same user may read: /proc on Linux, the kernel's record of its arguments on macOS.
    """
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/%d/environ" % pid, "rb") as handle:
                entries = handle.read().split(b"\0")
        except OSError:
            return None
    elif sys.platform == "darwin":
        entries = _darwin_environment(pid)
    else:
        return None
    if not entries:
        return None  # gone, or an environment this system keeps from us
    for entry in entries:
        if entry.startswith(b"VC_HOME="):
            return os.path.realpath(os.fsdecode(entry[len(b"VC_HOME="):]))
    return ""


def _darwin_environment(pid):
    """macOS: the environment a process started with (sysctl KERN_PROCARGS2), or None."""
    try:
        if not _LIBC:
            libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
            libc.sysctl.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_uint, ctypes.c_void_p,
                                    ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p, ctypes.c_size_t]
            _LIBC.append(libc)
        mib = (ctypes.c_int * 3)(1, 49, pid)  # CTL_KERN, KERN_PROCARGS2
        size = ctypes.c_size_t(0)
        if _LIBC[0].sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0:
            return None
        buffer = ctypes.create_string_buffer(size.value)
        if _LIBC[0].sysctl(mib, 3, buffer, ctypes.byref(size), None, 0) != 0:
            return None
        raw = buffer.raw[:size.value]
    except (OSError, AttributeError, TypeError, ValueError):
        return None
    # The count of arguments, the program's path and its padding, the arguments, then the environment.
    if len(raw) < 4:
        return None
    count = struct.unpack_from("i", raw)[0]
    rest = raw[4:]
    at = rest.find(b"\0")
    while 0 <= at < len(rest) and rest[at:at + 1] == b"\0":
        at += 1
    if at < 0:
        return None
    return [entry for entry in rest[at:].split(b"\0")[count:] if entry]


def _sessions_of(home):
    """The sessions a home has seen: each may have a controller."""
    found = set()
    try:
        with open(os.path.join(home, "owner.json"), encoding="utf-8") as handle:
            found.add(json.load(handle).get("session"))
    except (OSError, ValueError, AttributeError):
        pass
    for folder in ("status", "control"):
        try:
            found.update(name.rsplit(".", 1)[0] for name in os.listdir(os.path.join(home, folder)))
        except OSError:
            pass
    return {name for name in found if isinstance(name, str) and re.fullmatch(r"[\w.-]+", name)}


def _end_watchers(home):
    """End the command-output watchers of the home `home` the way command_output.stop does, by taking their markers
    away. A watcher otherwise stays until the process of its agent ends: in a test, the test runner's."""
    folder = os.path.join(home, "watchers")
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        if name.endswith(".ended"):
            continue
        marker = os.path.join(folder, name)
        try:
            os.unlink(marker)
        except FileNotFoundError:
            pass
        except OSError:  # Windows keeps a marker a watcher holds open from being taken away: a note beside it ends it
            try:
                with open(marker + ".ended", "w", encoding="utf-8") as handle:
                    handle.write("%d\n" % os.getpid())
            except OSError:
                pass


def stop_controllers(tmp):
    """Stop what a test started in its home, and wait until the processes are gone.

    That is every command-output watcher of the home `tmp`/home, which a start hook leaves until the test runner
    ends, and every controller (or stand-in for one) of that home that has a pid file. Each controller is asked to shut
    down, and one still there after a few seconds is killed by its pid. A controller can also be about to appear: a
    hook detaches a worker that starts the controller of its session when it has waited for it, and a hook that has
    just started one leaves it a moment without a pid file. The test is not over until those are in the list too,
    a little while only. Only this home's are waited for: where the system lets a test read the home a process
    started with (macOS, Linux), the workers and controllers of tests that run at the same time in other modules are
    left out, as they have the same command lines and would hold every test to the full while.

    A test that starts a controller, itself or through a hook or the `vc` command, calls this before it removes its
    folder, so a full run of the suite leaves none behind.
    """
    home = os.path.join(tmp, "home")
    control = os.path.join(home, "control")
    hooks = re.escape(os.path.join(ROOT, "vc_agents", "claude_code") + os.sep)
    patience = time.time() + 2
    deadline = time.time() + 6
    while True:
        _end_watchers(home)  # at every turn: a watcher makes its marker a moment after it starts
        try:
            names = os.listdir(control)
        except OSError:
            names = []
        listed = {}
        for name in names:
            if name.endswith(".pid"):
                try:
                    with open(os.path.join(control, name), encoding="utf-8") as handle:
                        listed[name[:-4]] = int(handle.read().strip())
                except (OSError, ValueError):
                    pass
        pids = {pid for pid in listed.values() if _alive(pid)}
        pending = time.time() < patience and (
            _running(hooks, orphans=True, home=home)
            or any(_running(r"controller\.py --session %s( |$)" % re.escape(session), home=home)
                   for session in _sessions_of(home) - set(listed)))
        if not pids and not pending:
            return
        if time.time() > deadline:
            for pid in pids:
                try:
                    if os.name == "nt":
                        platforms.terminate_pid(pid)
                    else:
                        os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
            return
        for name in names:
            if name.endswith(".sock"):
                try:
                    request(tmp, name[:-5], {"cmd": "shutdown"})
                except (OSError, ValueError):
                    pass
        time.sleep(0.1)


@contextlib.contextmanager
def temporary_home():
    """A temporary folder for one test, with the `home` its hooks run in. What the hooks start there is stopped
    before the folder goes (see stop_controllers), also when the test fails."""
    with tempfile.TemporaryDirectory() as tmp:
        try:
            yield tmp
        finally:
            stop_controllers(tmp)


def spoken(tmp):
    """The lines the stub received as text, without its argument lines."""
    try:
        log = base.read(os.path.join(tmp, "say.log"))
    except OSError:
        return []
    return [line for line in log.splitlines()
            if line and line not in ("-v", "-r", base.VOICE, "204") and not line.startswith("volume ")]


def calls(tmp, volume=False):
    """[(rate, text)] of what the stub was asked: it writes -v, the voice, -r, the rate, and then the text.

    With `volume`, [(rate, text, volume)]: a label or a step is said a little quieter, and the stub writes
    the volume the engine gives it in VC_VOLUME after the text (1.0 when there is none).

    Only whole calls count: the stub writes the text after the rest.
    """
    try:
        log = base.read(os.path.join(tmp, "say.log"))
    except OSError:
        return []
    found, lines, index = [], log.split("\n"), 0
    while index < len(lines):
        if lines[index] == "-v" and index + 4 < len(lines) and lines[index + 2] == "-r":
            loud = 1.0
            if index + 5 < len(lines) and lines[index + 5].startswith("volume "):
                loud = float(lines[index + 5].split()[1])
            found.append((int(lines[index + 3]), lines[index + 4], loud) if volume else (int(lines[index + 3]), lines[index + 4]))
            index += 5
        else:
            index += 1
    return found


def heard(tmp):
    """[(a cue, words)]: what was said, with the pauses left out. A cue is the voice's own label: it is said quieter."""
    return [(loud < 1, re.sub(r"\s+", " ", re.sub(r"\[\[slnc \d+\]\]", " ", words)).strip())
            for _rate, words, loud in calls(tmp, volume=True)]


def beats(text):
    """A prepared text with each pause of the voice written <milliseconds>: what the ear gets of it."""
    return re.sub(r"\s+", " ", re.sub(r"\[\[slnc (\d+)\]\]", r" <\1> ", text)).strip()


def ear(text):
    """A text with the pauses written by the rulebook's names, <paragraph>, <label>, <sentence> and <colon>, as the
    milliseconds that the engine gives them: the same as `beats` writes."""
    for name in ("paragraph", "label", "sentence", "colon"):
        text = text.replace("<%s>" % name, "<%d>" % getattr(render, "PAUSE_" + name.upper()))
    return text


class QuestionTest(unittest.TestCase):
    """The question that a tool puts at the end of a turn is read after the reply, unless the reply asks it."""

    def test_question_is_not_repeated(self):
        self.assertEqual(reply_hook.add_question("Which name should we use?", "Which name should we use?"),
                         "Which name should we use?")
        self.assertEqual(reply_hook.add_question("Two options exist.", "Which name?"),
                         "Two options exist.\n\nWhich name?")

    def test_a_question_inside_a_longer_sentence_is_still_asked(self):
        # The words of a short question are not enough: they must be a whole sentence of the text.
        self.assertEqual(reply_hook.unasked("I can ship it now, but first check the tests.", "Ship it now?"),
                         "Ship it now?")
        self.assertEqual(reply_hook.unasked("Good, going ahead.", "Go?"), "Go?")
        self.assertEqual(reply_hook.unasked("I already checked the file.", "Ready?"), "Ready?")
        self.assertEqual(reply_hook.unasked("Let me look at the logs.", "Ok?"), "Ok?")
        self.assertEqual(reply_hook.unasked("The branch is pushed and the tests pass.", "Push?"), "Push?")
        # A question that is a sentence of its own, or a line, is asked, whatever is around it.
        self.assertEqual(reply_hook.unasked("Done. Ship it now? Say yes.", "Ship it now?"), "")
        self.assertEqual(reply_hook.unasked("Ship it now\n\nThen wait.", "Ship it now?"), "")
        self.assertEqual(reply_hook.unasked("Ship it now? Say yes.", "Ship it now?\n\nGo?"), "Go?")

    def test_the_question_that_ends_a_turn_follows_the_reply_as_a_question_line(self):
        # What the voice reads: the label is in bold, which is how it is given a beat of its own (see _with_beat).
        self.assertEqual(reply_hook._with_question("", "Which name?"), "**Question:** Which name?")
        self.assertEqual(reply_hook._with_question("All done.", "Which name?"),
                         "All done.\n\n**Question:** Which name?")
        # A question that the reply asks itself is not added again, and nothing announces it.
        self.assertEqual(reply_hook._with_question("Which name?", "Which name?"), "Which name?")

    def test_the_choices_of_its_reply_buttons_follow_the_question(self):
        replies = ["Yes, read them", "Not now"]
        self.assertEqual(reply_hook._with_question("All done.", "Read the choices aloud?", replies),
                         "All done.\n\n**Question:** Read the choices aloud?\n\n"
                         "**Choices:** yes read them, or not now.")
        # After a reply that asks the question itself, and with no reply at all.
        self.assertEqual(reply_hook._with_question("Read the choices aloud?", "Read the choices aloud?", replies),
                         "Read the choices aloud?\n\n**Choices:** yes read them, or not now.")
        self.assertEqual(reply_hook._with_question("", "Read the choices aloud?", replies),
                         "**Question:** Read the choices aloud?\n\n**Choices:** yes read them, or not now.")
        # Named by the reply, or by the question it is followed by: not said again.
        self.assertEqual(reply_hook._with_question("Done. Shall I push it, or wait for CI?", "Push it?",
                                                   ["Push it", "Wait for CI"]),
                         "Done. Shall I push it, or wait for CI?\n\n**Question:** Push it?")
        self.assertEqual(reply_hook._with_question("Done.", "Push it, or wait for CI?", ["Push it", "Wait for CI"]),
                         "Done.\n\n**Question:** Push it, or wait for CI?")

    def test_the_label_of_the_question_and_of_the_choices_has_a_beat_of_its_own(self):
        # A colon between words is a comma and 250 ms. A label said so runs into the words after it, so the label
        # of each line gets the rulebook's pause of a label, 400 ms, instead; the 700 ms before it, the pause between
        # two paragraphs, is as it was.
        self.assertGreater(render.PAUSE_LABEL, render.PAUSE_COLON)

        def said(reply, question, replies=()):
            return beats(reply_hook.prepare_text(reply_hook._with_question(reply, question, replies), "en", "en", {}))

        replies = ["Yes, read them", "Not now"]
        both = said("All done.", "Which name?", replies)
        self.assertEqual(both, ear("All done. <paragraph> Question, <label> Which name? <paragraph> "
                                   "Choices, <label> yes read them, or not now."))
        # One beat and not two, and nothing of the way it was asked for is left to be said.
        for left in (":", "*", "[", "slnc"):
            self.assertNotIn(left, both)
        # The question alone, and the choices after a reply that asks the question itself.
        self.assertEqual(said("", "Which name?"), ear("Question, <label> Which name?"))
        self.assertEqual(said("Which name?", "Which name?", replies),
                         ear("Which name? <paragraph> Choices, <label> yes read them, or not now."))

    def test_the_beat_is_for_the_voice_and_the_lines_that_are_shown_stay_plain(self):
        # The question line and the line of choices are also what the app shows of a turn that waits for the user
        # (its `waits`): neither carries the mark that asks the voice for its beat.
        replies = ["Yes, read them", "Not now"]
        reply_hook._with_question("All done.", "Which name?", replies)
        self.assertEqual(prompts.question_line("Which name?"), "Question: Which name?")
        self.assertEqual(prompts.choices_line(replies), "Choices: yes read them, or not now.")
        self.assertEqual(prompts.dialog_line(prompts.ASK, {"questions": [{"question": "Which name?"}]}),
                         "Question: Which name?")

    def test_a_colon_in_the_reply_is_not_a_label_and_keeps_its_own_pause(self):
        reply = "He said this: it works. The call is at 12:30 on a 16:9 screen."
        spoken = reply_hook._with_question(reply, "Which name?")
        self.assertTrue(spoken.startswith(reply + "\n\n"))  # the reply goes in as it is
        self.assertEqual(beats(reply_hook.prepare_text(spoken, "en", "en", {})),
                         ear("He said this, <colon> it works. <sentence> The call is at 12:30 on a 16:9 screen. "
                             "<paragraph> Question, <label> Which name?"))

    def test_the_beat_follows_the_labels_of_every_language(self):
        # The labels are the word list's, in the language words.LANGUAGE names (the session's): found there, with
        # their own colon, the wide one of Chinese and Japanese included. Japanese asks with "質問です。", which ends in
        # a stop of its own, and that stays as the rulebook says it.
        self.addCleanup(setattr, words, "LANGUAGE", words.LANGUAGE)
        cases = (
            # the word list's language, the reply's, the reply, its question, its buttons, and what the ear gets of
            # the question line and of the line of choices
            ("es", "es", "Listo.", "¿Qué nombre?", ["Sí, léelas", "Ahora no"],
             "<paragraph> Pregunta, <label> ¿Qué nombre?", "<paragraph> Opciones, <label> sí léelas, o ahora no."),
            ("zh", "zh", "完成了。", "用哪个名字？", ["好的，读出来", "现在不用"],
             "<paragraph> 问题， <label> 用哪个名字？", "<paragraph> 选项， <label> 好的，读出来，或现在不用。"),
            ("ja", "ja", "完了しました。", "どの名前にしますか？", ["はい、読んでください", "今はいいです"],
             "<paragraph> 質問です。 <sentence> どの名前にしますか？",
             "<paragraph> 選択肢、 <label> はい、読んでください、または今はいいです。"),
            # A reply in another language that the word list does not follow: its labels are English, and the wide
            # colon that a Chinese or Japanese sentence made of their colon had no pause at all.
            ("en", "zh", "完成了。", "用哪个名字？", ["好的，读出来", "现在不用"],
             "<paragraph> Question, <label> 用哪个名字？", "<paragraph> Choices, <label> 好的，读出来，or 现在不用."),
            ("en", "ja", "完了しました。", "どの名前にしますか？", ["はい、読んでください", "今はいいです"],
             "<paragraph> Question, <label> どの名前にしますか？",
             "<paragraph> Choices, <label> はい、読んでください、or 今はいいです."),
        )
        for lines, language, reply, question, replies, asked, choices in cases:
            words.LANGUAGE = lines
            said = beats(reply_hook.prepare_text(reply_hook._with_question(reply, question, replies),
                                                 language, language, {}))
            self.assertIn(ear(asked), said, (lines, language))
            self.assertIn(ear(choices), said, (lines, language))
            for left in (":", "：", "*", "[", "slnc"):
                self.assertNotIn(left, said, (lines, language))

    def test_a_label_that_cannot_carry_the_beat_is_left_as_the_word_list_says_it(self):
        def beat(label):
            """`label` and then a question, as a line of a word list that has the label before its field."""
            with mock.patch.object(prompts.words, "say", return_value=label + "\x00"):
                return reply_hook._with_beat(label + "Which name?", "prompt.question", question="\x00")

        # No colon ends the label (the Japanese "質問です。" is one of those), or it is empty, too long, or has
        # a mark of the rulebook's bold in it: the line is said as it stands.
        for label in ("Question. ", "Question - ", "Question? ", "", ": ", "x" * 61 + ": ", "Next_step: ",
                      "Next *step*: "):
            self.assertEqual(beat(label), label + "Which name?", label)
        # A line that does not begin with its label, and no line at all.
        self.assertEqual(reply_hook._with_beat("Which name?", "prompt.question", question="\x00"), "Which name?")
        self.assertEqual(reply_hook._with_beat("", "prompt.question", question="\x00"), "")
        # More words before the colon, and a space after the wide colon, are the label as they are.
        self.assertEqual(beat("Question for you: "), "**Question for you:** Which name?")
        self.assertEqual(beat("問題： "), "**問題:** Which name?")


class HookBehaviourTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        base.write_say(self.dir)
        self.log = os.path.join(self.dir, "say.log")
        self.transcript = os.path.join(self.dir, "transcript.jsonl")
        base.own(self.dir)  # the session of these tests has the voice

    def tearDown(self):
        stop_controllers(self.dir)
        base.clean_tmp(self.tmp)

    def test_same_words_in_a_later_turn_are_spoken_again(self):
        base.append_turn(self.transcript, "1", "Done.")
        run(self.dir, "Stop", self.transcript, last_assistant_message="Done.", prompt_id="p1")
        base.wait_for(self.log, "Done.")
        base.append_turn(self.transcript, "2", "Done.")
        run(self.dir, "Stop", self.transcript, last_assistant_message="Done.", prompt_id="p2")
        self.assertTrue(self._wait_count("Done.", 2))
        # A second Stop for the very same turn is still a duplicate.
        run(self.dir, "Stop", self.transcript, last_assistant_message="Done.", prompt_id="p2")
        time.sleep(0.6)
        self.assertEqual(spoken(self.dir).count("Done."), 2)

    def _wait_count(self, line, count, timeout=6.0):
        # The pause of a sentence boundary may lead the chunk that follows it, so a
        # reading is counted in the joined text and not in whole say calls.
        deadline = time.time() + timeout
        while time.time() < deadline:
            if " ".join(spoken(self.dir)).count(line) >= count:
                return True
            time.sleep(0.05)
        return False

    def test_dialog_question_is_read_even_when_updates_are_off(self):
        base.append_turn(self.transcript, "1", "Let me check with you.")
        run(self.dir, "PreToolUse", self.transcript, tool_name="AskUserQuestion",
            tool_input={"questions": [{"question": "Which name should the project use?"}]})
        base.wait_for(self.log, "Which name should the project use?")
        self.assertNotIn("Let me check with you.", spoken(self.dir))

    def test_question_already_in_the_text_is_read_once(self):
        # The update before the dialog is not read (its line is), so the question is heard once.
        base.write_config(self.dir, ladder="updates")
        base.append_turn(self.transcript, "1", "Which name should the project use?")
        run(self.dir, "PreToolUse", self.transcript, tool_name="AskUserQuestion",
            tool_input={"questions": [{"question": "Which name should the project use?"}]})
        base.wait_for(self.log, "Which name should the project use?")
        time.sleep(0.4)
        self.assertEqual(" ".join(spoken(self.dir)).count("Which name should the project use?"), 1)

    def test_next_step_question_is_read_after_the_reply(self):
        base.append_turn(self.transcript, "1", "All done here.")
        run(self.dir, "PreToolUse", self.transcript, tool_name="mcp__ccd_turn__wrap_up",
            tool_input={"recap": "Finished.", "ask": "Which batch should I build first?"})
        # A reading reaches the voice about a second after its hook, so silence is checked for longer.
        time.sleep(2.0)
        self.assertEqual(spoken(self.dir), [])
        run(self.dir, "Stop", self.transcript, last_assistant_message="All done here.", prompt_id="p1")
        base.wait_for(self.log, "Which batch should I build first?")
        text = " ".join(spoken(self.dir))
        self.assertLess(text.index("All done here."), text.index("Which batch should I build first?"))

    def test_a_question_kept_for_a_turn_that_never_stopped_is_not_read_later(self):
        base.append_turn(self.transcript, "1", "All done here.")
        run(self.dir, "PreToolUse", self.transcript, tool_name="mcp__ccd_turn__wrap_up",
            tool_input={"recap": "Finished.", "ask": "Which batch should I build first?"})
        # Esc ends the turn with no Stop. The user's next prompt is the user moving on.
        open(os.path.join(self.dir, "home", "first-run"), "a").close()  # the first-run line is not what is tested
        subprocess.run([sys.executable, START_HOOK], text=True, capture_output=True, env=env_for(self.dir),
                       timeout=10, input=json.dumps({"hook_event_name": "UserPromptSubmit",
                                                     "session_id": base.SESSION, "prompt": "Something else."}))
        base.append_turn(self.transcript, "2", "Fixed the typo.")
        run(self.dir, "Stop", self.transcript, last_assistant_message="Fixed the typo.", prompt_id="p2")
        base.wait_for(self.log, "Fixed the typo.")
        time.sleep(0.5)
        self.assertNotIn("Which batch", " ".join(spoken(self.dir)))

    def test_a_next_step_question_is_read_only_at_the_end_of_its_own_turn(self):
        # Shown in a turn that never stopped (Esc, an error), the box's question is no question of a later turn, such
        # as one a task notice starts, which no message of the user's forgets it for. A box shown again in its turn
        # with no question asks nothing any more.
        base.append_turn(self.transcript, "1", "All done here.")
        run(self.dir, "PreToolUse", self.transcript, tool_name="mcp__ccd_turn__wrap_up", prompt_id="p1",
            tool_input={"recap": "Finished.", "ask": "Which batch should I build first?"})
        base.append_turn(self.transcript, "2", "The background build passed.")
        run(self.dir, "Stop", self.transcript, last_assistant_message="The background build passed.", prompt_id="p2")
        base.wait_for(self.log, "The background build passed.")
        base.append_turn(self.transcript, "3", "Merged.")
        for box in ({"recap": "Ready.", "ask": "Shall I merge it?"}, {"recap": "Merged after all."}):
            run(self.dir, "PreToolUse", self.transcript, tool_name="mcp__ccd_turn__wrap_up", prompt_id="p3",
                tool_input=box)
        run(self.dir, "Stop", self.transcript, last_assistant_message="Merged.", prompt_id="p3")
        base.wait_for(self.log, "Merged.")
        # The question of the turn that ends is read after its reply.
        base.append_turn(self.transcript, "4", "Tagged.")
        run(self.dir, "PreToolUse", self.transcript, tool_name="mcp__ccd_turn__wrap_up", prompt_id="p4",
            tool_input={"recap": "Done.", "ask": "Shall I push the tag?"})
        run(self.dir, "Stop", self.transcript, last_assistant_message="Tagged.", prompt_id="p4")
        base.wait_for(self.log, "Shall I push the tag?")
        said = " ".join(spoken(self.dir))
        self.assertNotIn("Which batch", said)
        self.assertNotIn("Shall I merge it?", said)

    def test_a_question_is_read_at_a_stop_with_no_reply_text(self):
        with open(self.transcript, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"type": "user", "uuid": "u-1", "message": {"content": "turn 1"}}) + "\n")
        run(self.dir, "PreToolUse", self.transcript, tool_name="mcp__ccd_turn__wrap_up",
            tool_input={"recap": "Finished.", "ask": "Which batch should I build first?"})
        run(self.dir, "Stop", self.transcript, last_assistant_message="", prompt_id="p1")
        base.wait_for(self.log, "Which batch should I build first?")

    def test_the_typed_command_is_said_as_its_words(self):
        run(self.dir, "Stop", self.transcript, last_assistant_message="Run /vc status to see the mode.",
            prompt_id="v1")
        base.wait_for(self.log, "slash V C")
        self.assertIn("Run slash V C status to see the mode.", " ".join(spoken(self.dir)))

    def test_the_same_question_asked_again_is_read_again(self):
        base.append_turn(self.transcript, "1", "Let me check with you.")
        question = {"questions": [{"question": "Shall I go on?"}]}
        run(self.dir, "PreToolUse", self.transcript, tool_name="AskUserQuestion",
            tool_input=question, tool_use_id="toolu_first")
        base.wait_for(self.log, "Shall I go on?")
        # The very same call seen twice is one asking.
        run(self.dir, "PreToolUse", self.transcript, tool_name="AskUserQuestion",
            tool_input=question, tool_use_id="toolu_first")
        time.sleep(0.5)
        self.assertEqual(" ".join(spoken(self.dir)).count("Shall I go on?"), 1)
        run(self.dir, "PreToolUse", self.transcript, tool_name="AskUserQuestion",
            tool_input=question, tool_use_id="toolu_second")
        self.assertTrue(self._wait_count("Shall I go on?", 2))

    def test_a_plan_is_announced_every_time(self):
        base.append_turn(self.transcript, "1", "Planning.")
        for call in ("toolu_plan_1", "toolu_plan_2"):
            run(self.dir, "PreToolUse", self.transcript, tool_name="ExitPlanMode",
                tool_input={"plan": "Step one. Step two."}, tool_use_id=call)
        deadline = time.time() + 6
        while time.time() < deadline and len(spoken(self.dir)) < 2:
            time.sleep(0.05)
        self.assertEqual(len(spoken(self.dir)), 2, spoken(self.dir))
        self.assertEqual(len(set(spoken(self.dir))), 1)

    def test_a_question_kept_for_the_end_is_dropped_with_the_session(self):
        base.append_turn(self.transcript, "1", "All done here.")
        run(self.dir, "PreToolUse", self.transcript, tool_name="mcp__ccd_turn__wrap_up",
            tool_input={"recap": "Finished.", "ask": "Which batch should I build first?"})
        state = os.path.join(self.dir, "home", "hook-state.json")
        self.assertIn("Which batch", base.read(state))
        subprocess.run([sys.executable, SESSION_HOOK], text=True, capture_output=True,
                       env=env_for(self.dir), timeout=10,
                       input=json.dumps({"hook_event_name": "SessionEnd", "session_id": base.SESSION,
                                         "reason": "other"}))
        self.assertNotIn("Which batch", base.read(state))

    def test_the_hook_never_fails_the_session(self):
        base.write_config(self.dir)
        env = env_for(self.dir)
        broken = b'{"hook_event_name": "Stop", "session_id": "s", "last_assistant_message": "caf\xe9 \xff"}'
        result = subprocess.run([sys.executable, base.HOOK], input=broken, capture_output=True, env=env, timeout=10)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        # A setting that is a number to JSON and to nobody else.
        with open(os.path.join(self.dir, "home", "config.json"), "w", encoding="utf-8") as handle:
            handle.write('{"rate": 1e999, "ladder": 7, "mode": ["read"], "voice": "%s"}' % base.VOICE)
        result = run(self.dir, "Stop", session="s", last_assistant_message="Still fine.", prompt_id="p9")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        base.wait_for(self.log, "Still fine.")
        # A state folder that cannot be written means silence, not an error.
        locked = dict(env, VC_HOME="/dev/null/nowhere")
        result = subprocess.run([sys.executable, base.HOOK], capture_output=True, env=locked, timeout=10,
                                input=json.dumps({"hook_event_name": "Stop", "session_id": "s",
                                                  "last_assistant_message": "Nobody hears this."}).encode())
        self.assertEqual((result.returncode, result.stderr), (0, b""))

    def test_a_transcript_with_broken_characters_is_still_read(self):
        base.write_config(self.dir, ladder="updates")
        with open(self.transcript, "wb") as handle:
            handle.write(json.dumps({"type": "user", "uuid": "u1", "message": {"content": "go"}}).encode() + b"\n")
            # A stray byte, and half of a character written as an escape.
            handle.write(b'{"type":"assistant","uuid":"a\xff1","message":{"content":'
                         b'[{"type":"text","text":"Halfway \\ud83d there."}]}}\n')
        result = run(self.dir, "PreToolUse", self.transcript, tool_name="Bash")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        base.wait_for(self.log, "Halfway")

    def test_a_reading_prepared_after_the_voice_moved_is_dropped(self):
        home = os.path.join(self.dir, "home")
        os.makedirs(home, exist_ok=True)
        base.write_config(self.dir)
        code = (
            "import sys; sys.path[:0] = [%r, %r]\n"
            "from voice_companion import ownership, state\n"
            "from vc_agents import settings\n"
            "from vc_agents.claude_code import reply_hook\n"
            "ownership.is_owner('first')\n"
            "ownership.move('second')\n"
            "reply_hook._enqueue_text('first', 'Too late to say.', 'r1', 'final', settings.load())\n"
            "reply_hook._enqueue_text('second', 'Right on time.', 'r2', 'final', settings.load())\n" % (ROOT, ENGINE)
        )
        subprocess.run([sys.executable, "-c", code], env=env_for(self.dir), timeout=20, check=True)
        base.wait_for(self.log, "Right on time.")
        self.assertNotIn("Too late to say.", spoken(self.dir))
        self.assertFalse(os.path.exists(os.path.join(home, "control", "first.pid")))

    def test_subagent_activity_is_not_spoken(self):
        base.write_config(self.dir, ladder="updates")
        base.append_turn(self.transcript, "1", "Working on it.")
        run(self.dir, "PreToolUse", self.transcript, tool_name="Bash", agent_id="agent-1",
            agent_type="Explore")
        # A reading reaches the voice about a second after its hook, so the silence is checked for longer.
        time.sleep(3.0)
        self.assertEqual(spoken(self.dir), [])
        # The main agent's own event reads the same text: the reading does come, when it should.
        run(self.dir, "PreToolUse", self.transcript, tool_name="Bash")
        base.wait_for(self.log, "Working on it.")

    def test_the_owner_reads_another_session_pings_and_a_message_moves_the_voice(self):
        open(os.path.join(self.dir, "home", "first-run"), "a").close()  # the first-run line is not what is tested
        # The user sends a message in the first session: it has the voice, and reads its reply.
        prompt = {"hook_event_name": "UserPromptSubmit", "session_id": "first", "prompt": "start"}
        subprocess.run([sys.executable, START_HOOK], input=json.dumps(prompt), text=True, capture_output=True,
                       env=env_for(self.dir), timeout=10)
        run(self.dir, "Stop", session="first", last_assistant_message="First session speaking.", prompt_id="a1",
            cwd="/work/alpha")
        base.wait_for(self.log, "First session speaking.")
        # Another session pings through the voice of the first: its first paragraph, and not the rest of its reply.
        run(self.dir, "Stop", session="second", last_assistant_message="Second session speaking.\n\nMore of it.",
            prompt_id="b1", cwd="/work/beta-app")
        base.wait_for(self.log, "Beta app replied")  # the rulebook says the colon as a short pause
        self.assertIn("Second session speaking.", [line for line in spoken(self.dir) if "Beta app" in line][0])
        time.sleep(0.5)
        self.assertNotIn("More of it.", " ".join(spoken(self.dir)))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "home", "control", "second.sock")))
        # Play reads the reply the ping announced.
        request(self.dir, "first", {"cmd": "resume"})
        base.wait_for(self.log, "More of it.")

        # `move` is no command: the voice follows the user, or `stay` pins it (test_pings.PinTest).
        for command in ("move",):
            refused = subprocess.run([sys.executable, CLI, command, "--session", "second"],
                                     capture_output=True, text=True, env=env_for(self.dir), timeout=10)
            self.assertEqual((refused.returncode, refused.stdout.strip()),
                             (1, "`%s` is not a command. Type `vc help` for the commands." % command))
        # The user sends a message in the second session: the voice follows, silently.
        prompt = {"hook_event_name": "UserPromptSubmit", "session_id": "second", "prompt": "go on"}
        subprocess.run([sys.executable, START_HOOK], input=json.dumps(prompt), text=True, capture_output=True,
                       env=env_for(self.dir), timeout=10)
        run(self.dir, "Stop", session="second", last_assistant_message="Second session again.", prompt_id="b2",
            cwd="/work/beta-app")
        base.wait_for(self.log, "Second session again.")
        run(self.dir, "Stop", session="first", last_assistant_message="First session again.\n\nAnd more.",
            prompt_id="a2", cwd="/work/alpha")
        base.wait_for(self.log, "Alpha replied")
        self.assertIn("First session again.", [line for line in spoken(self.dir) if "Alpha replied" in line][0])
        time.sleep(0.5)
        self.assertNotIn("And more.", " ".join(spoken(self.dir)))
        self.assertNotIn("Voice Companion is here.", " ".join(spoken(self.dir)))

    def test_new_prompt_hushes_the_reading(self, **settings):
        long_reply = "This reading takes a while. " * 6
        if settings:
            base.write_config(self.dir, **settings)
        run(self.dir, "Stop", sleep="3", last_assistant_message=long_reply, prompt_id="p1")
        base.wait_for(self.log, "This reading takes a while.")
        self.assertTrue(request(self.dir, base.SESSION, {"cmd": "status"})["playing"])
        payload = {"hook_event_name": "UserPromptSubmit", "session_id": base.SESSION,
                   "prompt": "Now do something else."}
        open(os.path.join(self.dir, "home", "first-run"), "a").close()  # the first-run line is not what is tested
        subprocess.run([sys.executable, START_HOOK], input=json.dumps(payload), text=True,
                       capture_output=True, env=env_for(self.dir), timeout=10)
        status = request(self.dir, base.SESSION, {"cmd": "status"})
        self.assertFalse(status["playing"])
        history = request(self.dir, base.SESSION, {"cmd": "history"})["history"]
        self.assertEqual(history[-1]["status"], "interrupted")

    def test_a_new_prompt_always_hushes_the_reading(self):
        # `hush_on_prompt` was a setting once: a file of an earlier version that turned it off changes nothing.
        self.test_new_prompt_hushes_the_reading(hush_on_prompt=False)

    WAITING = (("waiting-one", "/work/beta-app", "Beta app waits for you."),
               ("waiting-two", "/work/gamma-app", "Gamma app waits for you."))

    def wait_behind_a_reply(self, session, waiting=1):
        """The owner reads a long reply, and other sessions' prompt lines wait behind it, as they never cut one."""
        open(os.path.join(self.dir, "home", "first-run"), "a").close()  # the first-run line is not what is tested
        run(self.dir, "Stop", sleep="3", session=session, last_assistant_message="This reading takes a while. " * 6,
            prompt_id="p1")
        base.wait_for(self.log, "This reading takes a while.")
        for number, (other, cwd, _said) in enumerate(self.WAITING[:waiting], 1):
            request_for = {"hook_event_name": "PermissionRequest", "session_id": other, "cwd": cwd,
                           "tool_name": "Bash", "tool_input": {"command": "make test", "description": "Run the tests"}}
            subprocess.run([sys.executable, os.path.join(ROOT, "vc_agents", "claude_code", "prompt_hook.py")],
                           input=json.dumps(request_for), text=True, capture_output=True, env=env_for(self.dir, "3"),
                           timeout=10)
            deadline = time.time() + 10
            while time.time() < deadline and request(self.dir, session, {"cmd": "status"}).get("queue") != number:
                time.sleep(0.05)
            self.assertEqual(request(self.dir, session, {"cmd": "status"})["queue"], number)

    def answered(self, other="waiting-one"):
        """The user answered that session's wait in its own window: its call ended (PostToolUse, to the step hook)."""
        payload = {"hook_event_name": "PostToolUse", "session_id": other, "tool_name": "Bash", "tool_input": {},
                   "tool_use_id": "t1"}
        subprocess.run([sys.executable, os.path.join(ROOT, "vc_agents", "claude_code", "step_hook.py")],
                       input=json.dumps(payload), text=True, capture_output=True, env=env_for(self.dir), timeout=10)

    def message(self, session, sleep="0.05"):
        payload = {"hook_event_name": "UserPromptSubmit", "session_id": session, "prompt": "Now do something else."}
        subprocess.run([sys.executable, START_HOOK], input=json.dumps(payload), text=True, capture_output=True,
                       env=env_for(self.dir, sleep), timeout=10)

    def current(self):
        with open(os.path.join(self.dir, "home", "current"), encoding="utf-8") as handle:
            return handle.read().strip()

    def test_a_new_prompt_ends_the_reading_and_says_the_line_of_another_session_that_waited(self):
        # That session's agent is blocked until the user answers: the hush keeps its line (decision 21).
        self.wait_behind_a_reply(base.SESSION)
        self.message(base.SESSION)
        base.wait_for(self.log, "Approval needed")
        self.assertTrue(any("Beta app waits for you." in line for line in spoken(self.dir)), spoken(self.dir))
        history = request(self.dir, base.SESSION, {"cmd": "history"})["history"]
        self.assertEqual(history[-1]["status"], "interrupted")

    def test_a_message_in_another_session_says_the_line_that_waited_there_and_the_keys_stay_with_the_user(self):
        # The controller the voice left hands the line over: the session the user typed in says it, so one voice
        # speaks, and the media keys stay with that session.
        self.wait_behind_a_reply(base.SESSION)
        self.message("third", sleep="3")  # the voice follows the user: what the session it left read stops
        left = request(self.dir, base.SESSION, {"cmd": "status"})
        self.assertEqual((left["playing"], left["queue"]), (False, 0))
        base.wait_for(self.log, "Beta app waits for you.")
        status = request(self.dir, "third", {"cmd": "status"})
        self.assertEqual((status["playing"], status["current"]["kind"]), (True, "prompt"))
        self.assertEqual(self.current(), "third")
        self.assertFalse(request(self.dir, base.SESSION, {"cmd": "status"})["playing"])

    def test_every_line_that_waited_is_said_where_the_user_typed_and_the_keys_never_go_back(self):
        self.wait_behind_a_reply(base.SESSION, waiting=2)
        self.message("third")
        base.wait_for(self.log, "Gamma app waits for you.")
        deadline = time.time() + 10
        while time.time() < deadline and " ".join(spoken(self.dir)).count("Approval needed") < 2:
            time.sleep(0.05)
        said = " ".join(spoken(self.dir))
        self.assertLess(said.index("Beta app waits for you."), said.index("Gamma app waits for you."))
        self.assertEqual(said.count("Approval needed"), 2, said)
        self.assertEqual(self.current(), "third")

    def check_a_line_whose_wait_was_answered_is_dropped(self, typed_in):
        # The user answered in that session's window, so no other session waits: the line is stale, and the hush and
        # the move of the voice drop it, as every hush did before.
        self.wait_behind_a_reply(base.SESSION)
        self.answered()
        self.message(typed_in)
        status = request(self.dir, base.SESSION, {"cmd": "status"})
        self.assertEqual((status["playing"], status["queue"]), (False, 0))
        time.sleep(1.0)
        self.assertNotIn("Approval needed", " ".join(spoken(self.dir)))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "home", "control", "third.sock")))

    def test_a_line_whose_wait_was_answered_is_dropped_by_the_hush(self):
        self.check_a_line_whose_wait_was_answered_is_dropped(base.SESSION)

    def test_a_line_whose_wait_was_answered_is_dropped_when_the_voice_moves(self):
        self.check_a_line_whose_wait_was_answered_is_dropped("third")


class UnattendedTest(unittest.TestCase):
    """Scripted runs have no listener and must keep their output format."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        base.write_say(self.dir)
        self.log = os.path.join(self.dir, "say.log")

    def tearDown(self):
        stop_controllers(self.dir)
        base.clean_tmp(self.tmp)

    def hook(self, script, payload, **extra):
        if not os.path.exists(os.path.join(self.dir, "home", "config.json")):
            base.write_config(self.dir)
        env = env_for(self.dir)
        env.update(extra)
        return subprocess.run([sys.executable, script], input=json.dumps(payload), text=True,
                              capture_output=True, env=env, timeout=10)

    def test_scripted_run_is_not_spoken_and_gets_nothing(self):
        stop = {"hook_event_name": "Stop", "session_id": "script", "last_assistant_message": "Scripted output."}
        start = {"hook_event_name": "SessionStart", "session_id": "script", "source": "startup"}
        for extra in ({"CLAUDE_CODE_SESSION_ATTENDED": "0"}, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}, {"VC_OFF": "1"}):
            self.hook(base.HOOK, stop, **extra)
            self.assertEqual(self.hook(START_HOOK, start, **extra).stdout, "")
        time.sleep(0.6)
        self.assertEqual(spoken(self.dir), [])
        # It did not take the voice either.
        self.assertFalse(os.path.exists(os.path.join(self.dir, "home", "owner.json")))

    def test_attended_session_speaks(self):
        stop = {"hook_event_name": "Stop", "session_id": "person", "last_assistant_message": "Attended output."}
        self.hook(base.HOOK, stop, CLAUDE_CODE_SESSION_ATTENDED="1")
        base.wait_for(self.log, "Attended output.")

    def test_no_setting_reads_scripted_runs(self):
        # `unattended` was a setting once: a file of an earlier version that turned it on changes nothing.
        base.write_config(self.dir, unattended=True)
        stop = {"hook_event_name": "Stop", "session_id": "script", "last_assistant_message": "Not read at all."}
        start = {"hook_event_name": "SessionStart", "session_id": "script", "source": "startup"}
        for extra in ({"CLAUDE_CODE_SESSION_ATTENDED": "0"}, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}):
            self.hook(base.HOOK, stop, **extra)
            self.assertEqual(self.hook(START_HOOK, start, **extra).stdout, "")
        time.sleep(0.6)
        self.assertEqual(spoken(self.dir), [])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "home", "owner.json")))


if __name__ == "__main__":
    unittest.main()
