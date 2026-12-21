#!/usr/bin/env python3
"""Brief mode: the Stop hook asks the agent once for a spoken version, the speak tool is allowed for that call
only, and nothing else of the turn is read.

Stand-ins take every reading and the speak server is only asked who it is and what it offers (`initialize` and
`tools/list`, never `tools/call`): nothing in this file can be heard.
"""
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

_WINDOWS_SKIP = "Brief is not available on Windows yet (modes.BRIEF_NOT_WINDOWS)"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the hooks and the `vc`
# command, started by their file names, and the manifest it reads.
REACHES = [".claude-plugin/plugin.json"]
ENGINE = os.path.join(ROOT, "vendor")
sys.path[:0] = [ROOT, ENGINE, os.path.dirname(os.path.abspath(__file__))]
import recorder  # noqa: E402
import test_hook as base  # noqa: E402
import transcript_events as notes  # noqa: E402
import test_reliability as helpers  # noqa: E402
from voice_companion import words  # noqa: E402
from vc_agents import kinds  # noqa: E402
from vc_agents import modes  # noqa: E402
from vc_agents.claude_code import brief  # noqa: E402

SESSION = base.SESSION
SPEAK = "mcp__plugin_voice-companion_voice-companion__speak"
# The speak tool the Claude app's own server gave Code-tab sessions before the plugin had one.
OLD_SPEAK = "mcp__voice-companion__speak"
START_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "start_hook.py")
STEP_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "step_hook.py")
CONFIRM_HOOK = os.path.join(ROOT, "vc_agents", "claude_code", "confirm_hook.py")
CLI = os.path.join(ROOT, "vc_agents", "cli.py")
# The desktop app's next-step box: a question at the end of a turn, with reply buttons under it.
WRAP_UP = "mcp__ccd_turn__wrap_up"
# A reply worth a spoken version: code marks, a path and a list are for the eye.
REPLY = ("The parser keeps blank lines now. I changed `parse()` in `src/parse.py` and added a test.\n\n"
         "- The old code dropped them.\n- The new code keeps them.\n\nShall I push it?")
SHORT = "The tests pass now. Shall I push it?"


def heard(text):
    """A reading's text without the voice's commands, such as its pauses."""
    return " ".join(re.sub(r"\[\[[^\]]*\]\]", " ", text).split())


def stop(reply, prompt="p1", active=False, **more):
    """A Stop payload as Claude Code sends it."""
    payload = {"hook_event_name": "Stop", "session_id": SESSION, "prompt_id": prompt, "stop_hook_active": active,
               "last_assistant_message": reply, "permission_mode": "default"}
    payload.update(more)
    return payload


class NamesTest(unittest.TestCase):
    def test_the_tool_is_named_as_claude_code_names_a_tool_of_a_plugins_server(self):
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as handle:
            plugin = json.load(handle)
        self.assertEqual(plugin["name"], brief.PLUGIN)
        self.assertEqual(list(plugin["mcpServers"]), [brief.SERVER])
        self.assertEqual(brief.SPEAK_TOOL, SPEAK)
        # Every character outside letters, digits, _ and - becomes _.
        self.assertEqual(brief.tool_name("my plugin", "a.b", "speak"), "mcp__plugin_my_plugin_a_b__speak")

    def test_the_request_asks_for_what_the_plan_asks_and_names_the_tool_exactly(self):
        request = brief.REQUEST
        # The tool as the agent sees it, and the query that loads it when Claude Code holds it back.
        self.assertIn("Call `%s` once" % SPEAK, request)
        self.assertIn("load it with ToolSearch `select:%s`" % SPEAK, request)
        for asked in ("heard, not read", "at most six short sentences", "outcome first, one idea each",
                      "never by path, code or link", "end on that one question", "Write nothing else",
                      "If missing, end the turn"):
            self.assertIn(asked, request)
        self.assertNotIn("{", request)
        # The user sees it in the transcript at every turn: it stays short, well inside the 10,000
        # characters of context Claude Code hands the agent for a hook.
        self.assertLess(len(request), 500)

    def test_a_turn_that_ends_on_reply_buttons_asks_for_their_choices_in_the_spoken_version(self):
        # The contract first: the agent says the choices after the box's question, in the buttons' own words, so the
        # listener hears them in its voice, right after the question. The reply hook's own line is the fallback.
        asked = brief.request(["Yes, read them", "Not now"])
        self.assertTrue(asked.startswith(brief.REQUEST + " "), asked)
        self.assertIn("the reply buttons \u201cYes, read them\u201d and \u201cNot now\u201d: end the spoken "
                      "version on that question, then say its choices in the buttons' own words, the last after "
                      "your language's word for \"or\", with no comma inside a choice", asked)
        self.assertIn("Say nothing after the last choice", asked)
        self.assertIn("\u201cA\u201d, \u201cB\u201d and \u201cC\u201d", brief.request(["A", "B", "C"]))
        self.assertLess(len(brief.request(["x" * 60, "y" * 60])), 2000)
        # Only when there is a line of choices to say: two buttons or more, each with something a voice says.
        for replies in ([], ["Not now"], ["Not now", "\U0001F44D"], None):
            self.assertEqual(brief.request(replies), brief.REQUEST, replies)
        self.assertEqual(brief.stop_output(["Push it", "Wait for CI"])["hookSpecificOutput"]["additionalContext"],
                         brief.request(["Push it", "Wait for CI"]))

    def test_a_reading_that_fell_back_to_the_system_voice_is_told_to_the_agent_once(self):
        # The controller writes last-fallback.json when a voice fails (controller._note_fallback).
        # The next Stop tells the agent, who tells the user; the note is taken once.
        with tempfile.TemporaryDirectory() as home:
            with mock.patch.object(brief.vc_state, "VC_HOME", home):
                with open(os.path.join(home, "last-fallback.json"), "w", encoding="utf-8") as handle:
                    json.dump({"voice": "piper:en_GB-alba-medium", "fallback": "Samantha", "code": 3,
                               "message": "Voice not found.", "at": time.time()}, handle)
                text = brief.stop_output()["hookSpecificOutput"]["additionalContext"]
                self.assertTrue(text.startswith(brief.REQUEST))
                self.assertIn("read by Samantha, not piper:en_GB-alba-medium", text)
                self.assertIn("Voice not found.", text)
                self.assertIn("Tell the user", text)
                self.assertEqual(brief.stop_output()["hookSpecificOutput"]["additionalContext"], brief.REQUEST)
                # A note that is not readable changes nothing.
                with open(os.path.join(home, "last-fallback.json"), "w", encoding="utf-8") as handle:
                    handle.write("not json")
                self.assertEqual(brief.stop_output()["hookSpecificOutput"]["additionalContext"], brief.REQUEST)

    def test_what_the_hooks_write_for_claude_code(self):
        # Added context goes on with the turn quietly; a block would show as a hook error.
        self.assertEqual(brief.stop_output(),
                         {"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": brief.REQUEST}})
        self.assertEqual(brief.permission_output("allow"),
                         {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                                 "additionalContext": brief.SAID}})
        denied = brief.permission_output("deny")["hookSpecificOutput"]
        self.assertEqual((denied["permissionDecision"], denied["permissionDecisionReason"]), ("deny", brief.ONCE))
        self.assertNotIn("additionalContext", denied)
        for refusal, reason in (("moved", brief.MOVED), ("retired", brief.RETIRED)):
            denied = brief.permission_output(refusal)["hookSpecificOutput"]
            self.assertEqual((denied["permissionDecision"], denied["permissionDecisionReason"]), ("deny", reason))

    def test_the_speak_tool_of_an_older_setup_is_retired(self):
        # The Claude app ran a speak server of its own for its Code tab, which told the agent to speak after
        # every reply; it stays until the app is quit and opened again.
        self.assertTrue(brief.retired("mcp__voice-companion__speak"))
        self.assertTrue(brief.retired("mcp__voice_companion__speak"))
        for name in (SPEAK, "mcp__voice-companion__stop_speaking", "mcp__other__speak", "speak", None, 7):
            self.assertFalse(brief.retired(name), name)
        # The reason tells the agent that the replies are read anyway, to leave the tool and to say nothing of it.
        self.assertIn("reads your replies aloud by itself", brief.RETIRED)
        self.assertIn("Do not call it again and do not mention it; go on as if it had run.", brief.RETIRED)
        # It is right in the middle of the agent's work too, where a call may come: no order to end the turn.
        self.assertNotIn("end your turn", brief.RETIRED.lower())

    def test_a_short_plain_reply_is_its_own_spoken_version(self):
        for reply in (SHORT, "Done.", "Yes, it is pushed. The build is green, and nothing waits for you."):
            self.assertTrue(brief.plain_enough(reply), reply)
        for reply in (REPLY, "", "   ", "It is in `vc_agents`.", "See https://example.com now.",
                      "Two things:\n- one\n- two", "1. First\n2. Second", "| a | b |", "## Done",
                      "It took **long**.", "The file is src/x.py.", " ".join(["word"] * 41),
                      "これは短い文です。" * 12):
            self.assertFalse(brief.plain_enough(reply), reply)


class DecisionTest(unittest.TestCase):
    """What Brief decides at each Stop and each call of the speak tool, on records in a folder of the test's own."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(base.clean_tmp, self.tmp)
        state = os.path.join(self.tmp.name, "brief-state.json")
        for patch in (mock.patch.object(brief, "STATE", state),
                      mock.patch.object(brief, "LOCK", state[:-5] + ".lock"),
                      mock.patch.object(brief.vc_state, "ensure_dirs"),
                      mock.patch.object(brief.vc_state, "is_disabled", return_value=False)):
            patch.start()
            self.addCleanup(patch.stop)
        self.config = {"brief": True, "ladder": "updates"}

    def speak(self, prompt="p1", session=SESSION, owns=True, text=None, replies=()):
        call = {"session_id": session, "prompt_id": prompt, "tool_name": SPEAK}
        if text is not None:
            call["tool_input"] = {"text": text}
        return brief.before_speak(call, owns=owns, replies=replies)

    def record(self):
        with open(brief.STATE, encoding="utf-8") as handle:
            return json.load(handle)[SESSION]

    def test_a_turn_is_asked_once_and_its_speak_call_allowed_once(self):
        self.assertEqual(brief.at_stop(stop(REPLY), self.config), "asked")
        self.assertEqual(self.record()["reply"], REPLY)  # held, in case no spoken version comes
        self.assertTrue(brief.continuing(SESSION, "p1"))
        # The same Stop again never asks twice, and changes nothing: the request runs.
        self.assertEqual(brief.at_stop(stop(REPLY), self.config), "again")
        self.assertEqual(self.speak(), "allow")
        self.assertEqual(self.record()["reply"], REPLY)  # held until the turn ends: a turn may still go wrong
        self.assertEqual(self.speak(), "deny")  # a second call in the same turn
        self.assertIsNone(self.speak(prompt="p0"))  # a call in another turn is the user's to allow
        self.assertIsNone(self.speak(session="another"))
        # The Stop that ends the turn Brief went on with ended on the reply, not on what the agent wrote after it.
        self.assertEqual(brief.held_reply(stop("I said it aloud.", active=True)), REPLY)
        self.assertIsNone(brief.held_reply(stop("I said it aloud.")))  # a first Stop is no end of Brief's turn
        # That Stop: what the agent wrote after the request is not read, and the reply goes.
        self.assertEqual(brief.at_stop(stop("I said it aloud.", active=True), self.config), "spoken")
        self.assertNotIn("reply", self.record())
        self.assertIsNone(brief.held_reply(stop("I said it aloud.", active=True)))
        self.assertFalse(brief.continuing(SESSION, "p1"))
        self.assertIsNone(self.speak())  # the turn is over: no more calls are Brief's
        # That Stop once more is still nothing to read; another hook that went on with the turn is read as written.
        self.assertEqual(brief.at_stop(stop("I said it aloud.", active=True), self.config), "spoken")
        self.assertEqual(brief.at_stop(stop(REPLY), self.config), "again")  # the first Stop, sent again even now
        self.assertIsNone(brief.at_stop(stop("Another hook asked for this.", active=True), self.config))
        # The next turn is asked again.
        self.assertEqual(brief.at_stop(stop(REPLY, prompt="p2"), self.config), "asked")

    def test_a_spoken_version_that_ends_on_a_question_is_kept_as_a_flag(self):
        # The request asks for one clear question at the end when the user must decide something, so the spoken
        # version the user hears may ask what the reply on screen does not. Confirm takes a plain yes after it as the
        # question's answer, and reads only this flag at the Stop that ends the turn.
        reply = REPLY.rsplit("\n\n", 1)[0]  # the same reply without its question
        ending = stop("I said it aloud.", active=True)
        self.assertEqual(brief.at_stop(stop(reply), self.config), "asked")
        self.assertFalse(brief.asked_aloud(ending))  # no spoken version yet
        self.assertEqual(self.speak(text="The parser keeps blank lines now. Shall I push it?"), "allow")
        self.assertIs(self.record()["asks"], True)
        self.assertNotIn("push", json.dumps(self.record()))  # a flag, never the words
        self.assertTrue(brief.asked_aloud(ending))
        self.assertFalse(brief.asked_aloud(stop("I said it aloud.")))  # a first Stop is no end of Brief's turn
        self.assertFalse(brief.asked_aloud(stop("I said it aloud.", prompt="p0", active=True)))  # nor another turn's
        self.assertEqual(brief.at_stop(ending, self.config), "spoken")
        self.assertFalse(brief.asked_aloud(ending))  # that turn is over
        # A spoken version that asks nothing keeps no flag, and neither does a call refused because the user moved on.
        self.assertEqual(brief.at_stop(stop(reply, prompt="p2"), self.config), "asked")
        self.assertEqual(self.speak(prompt="p2", text="The parser keeps blank lines now."), "allow")
        self.assertNotIn("asks", self.record())
        self.assertFalse(brief.asked_aloud(stop("I said it aloud.", prompt="p2", active=True)))
        self.assertEqual(brief.at_stop(stop(reply, prompt="p3"), self.config), "asked")
        self.assertEqual(self.speak(prompt="p3", owns=False, text="Shall I push it?"), "moved")
        self.assertNotIn("asks", self.record())
        self.assertFalse(brief.asked_aloud(stop("I said it aloud.", prompt="p3", active=True)))

    def test_a_spoken_version_that_leaves_the_buttons_unnamed_has_their_choices_said_once_after_it(self):
        # The turn ended on the next-step box with reply buttons: the listener hears their choices after the spoken
        # version, at the Stop that ends the turn, unless the spoken version named them all. Kept as a flag.
        replies = ["Yes, read them", "Not now"]
        ending = stop("Said it aloud.", active=True)
        self.assertEqual(brief.at_stop(stop(REPLY), self.config), "asked")
        self.assertEqual(self.speak(text="The parser keeps blank lines now. Shall I read the choices?",
                                    replies=replies), "allow")
        # The flag is the time of the call: the spoken version is the first final reply of the list after it.
        called = self.record()["choices"]
        self.assertAlmostEqual(called, time.time(), delta=5)
        self.assertNotIn("read them", json.dumps(self.record()))  # a flag, never the words
        self.assertIsNone(brief.take_choices(stop("Said it aloud.")))  # a first Stop is no end of Brief's turn
        self.assertIsNone(brief.take_choices(stop("Said it aloud.", prompt="p0", active=True)))  # nor another turn's
        self.assertEqual(brief.at_stop(ending, self.config), "spoken")
        self.assertEqual(brief.take_choices(ending), called)
        self.assertIsNone(brief.take_choices(ending))  # once: the same Stop again says no second line
        # A turn that ends on an error after the call says the line too, once.
        self.assertEqual(brief.at_stop(stop(REPLY, prompt="p1b"), self.config), "asked")
        self.assertEqual(self.speak(prompt="p1b", text="Shall I read the choices?", replies=replies), "allow")
        failed = {"hook_event_name": "StopFailure", "session_id": SESSION, "error": "rate_limit"}  # no prompt_id
        flagged = self.record()["choices"]
        self.assertIsNone(brief.at_failure(failed))  # the spoken version came: nothing held to read
        self.assertEqual(brief.take_choices(failed), flagged)
        self.assertIsNone(brief.take_choices(failed))
        # A spoken version that names them all, a box with one button or none, and a call refused because the user
        # moved on keep no flag.
        for prompt, text, given, owns in (("p2", "Shall I read them? Yes, read them, or not now?", replies, True),
                                          ("p3", "Shall I read the choices?", ["Not now"], True),
                                          ("p4", "Shall I read the choices?", [], True),
                                          ("p5", "Shall I read the choices?", replies, False)):
            self.assertEqual(brief.at_stop(stop(REPLY, prompt=prompt), self.config), "asked")
            self.assertEqual(self.speak(prompt=prompt, text=text, replies=given, owns=owns),
                             "allow" if owns else "moved")
            self.assertNotIn("choices", self.record(), prompt)
            self.assertFalse(brief.take_choices(stop("Said it aloud.", prompt=prompt, active=True)), prompt)

    def test_a_turn_with_no_spoken_version_hands_the_reply_back_and_two_in_a_row_set_brief_aside(self):
        self.assertEqual(brief.at_stop(stop(REPLY), self.config), "asked")
        self.assertEqual(brief.at_stop(stop("", active=True), self.config), ("missed", REPLY))
        self.assertNotIn("reply", self.record())
        # One turn alone is no sign that Brief cannot work here: a model may answer in text once.
        self.assertFalse(brief.cannot_brief(SESSION))
        self.assertEqual(brief.at_stop(stop(REPLY, prompt="p2"), self.config), "asked")
        self.assertEqual(brief.at_stop(stop("", prompt="p2", active=True), self.config), ("off", REPLY))
        self.assertTrue(brief.cannot_brief(SESSION))
        self.assertIsNone(brief.at_stop(stop(REPLY, prompt="p3"), self.config))  # read as written from now on
        brief.retry(SESSION)  # `vc brief` in the session
        self.assertFalse(brief.cannot_brief(SESSION))
        self.assertEqual(brief.at_stop(stop(REPLY, prompt="p4"), self.config), "asked")
        # Tried again, the count starts from none: one more miss alone does not set Brief aside at once.
        self.assertEqual(brief.at_stop(stop("", prompt="p4", active=True), self.config), ("missed", REPLY))
        self.assertFalse(brief.cannot_brief(SESSION))

    def test_choosing_brief_again_counts_the_turns_with_no_spoken_version_from_none(self):
        self.assertEqual(brief.at_stop(stop(REPLY), self.config), "asked")
        self.assertEqual(brief.at_stop(stop("", active=True), self.config), ("missed", REPLY))
        self.assertEqual(self.record()["misses"], 1)
        brief.retry(SESSION)  # `vc brief` in the session, after one miss: Brief is tried as if new
        self.assertNotIn("misses", self.record())
        self.assertEqual(brief.at_stop(stop(REPLY, prompt="p2"), self.config), "asked")
        self.assertEqual(brief.at_stop(stop("", prompt="p2", active=True), self.config), ("missed", REPLY))
        self.assertFalse(brief.cannot_brief(SESSION))
        # A miss before Read, and Brief chosen again: the miss says nothing of the turns after it.
        read = {"ladder": "updates"}
        self.assertIsNone(brief.at_stop(stop(REPLY, prompt="p3"), read))
        brief.retry(SESSION)
        self.assertEqual(brief.at_stop(stop(REPLY, prompt="p4"), self.config), "asked")
        self.assertEqual(brief.at_stop(stop("", prompt="p4", active=True), self.config), ("missed", REPLY))
        self.assertFalse(brief.cannot_brief(SESSION))
        brief.retry("a-session-with-no-record")  # nothing to count again: nothing is written
        with open(brief.STATE, encoding="utf-8") as handle:
            self.assertEqual(sorted(json.load(handle)), [SESSION])

    def test_a_spoken_version_between_two_misses_starts_the_count_again(self):
        for prompt, spoken in (("p1", False), ("p2", True), ("p3", False), ("p4", True)):
            self.assertEqual(brief.at_stop(stop(REPLY, prompt=prompt), self.config), "asked")
            if spoken:
                self.assertEqual(self.speak(prompt=prompt), "allow")
            outcome = brief.at_stop(stop("", prompt=prompt, active=True), self.config)
            self.assertEqual(outcome, "spoken" if spoken else ("missed", REPLY), prompt)
        self.assertFalse(brief.cannot_brief(SESSION))

    def test_a_call_after_the_user_moved_on_is_refused_and_its_turn_ends_elsewhere_with_the_reply(self):
        self.assertEqual(brief.at_stop(stop(REPLY), self.config), "asked")
        self.assertEqual(self.speak(owns=False), "moved")  # the spoken version would be read in the other session
        self.assertEqual(self.record()["reply"], REPLY)
        self.assertIsNone(brief.ends_elsewhere(stop("Done.", prompt="p0", active=True)))  # not Brief's turn
        self.assertIsNone(brief.ends_elsewhere(stop("Done.")))  # a first Stop is no end of Brief's turn
        # The Stop that ends the turn, in a session without the voice: the reply is handed back for a ping.
        self.assertEqual(brief.ends_elsewhere(stop("Done.", active=True)), REPLY)
        self.assertNotIn("reply", self.record())
        self.assertFalse(brief.continuing(SESSION, "p1"))
        self.assertEqual(brief.ends_elsewhere(stop("Done.", active=True)), "")  # that Stop once more: nothing
        self.assertIsNone(brief.ends_elsewhere(stop("Another hook asked for this.", active=True)))
        self.assertFalse(brief.cannot_brief(SESSION))

    def test_moving_away_and_back_before_the_turn_ends_is_no_miss(self):
        for prompt in ("p1", "p2"):
            self.assertEqual(brief.at_stop(stop(REPLY, prompt=prompt), self.config), "asked")
            self.assertEqual(self.speak(prompt=prompt, owns=False), "moved")
            self.assertEqual(brief.at_stop(stop("", prompt=prompt, active=True), self.config), ("missed", REPLY))
        self.assertFalse(brief.cannot_brief(SESSION))

    def test_a_spoken_version_handed_over_before_the_user_moved_still_has_its_reply_pinged(self):
        # The user's message in the other session stopped the reading of the spoken version, which takes longer
        # than the few seconds to the end of the turn: the ping names the reply, and Play reads it.
        self.assertEqual(brief.at_stop(stop(REPLY), self.config), "asked")
        self.assertEqual(brief.at_stop(stop("", active=True), self.config), ("missed", REPLY))  # one miss before
        self.assertEqual(brief.at_stop(stop(REPLY, prompt="p2"), self.config), "asked")
        self.assertEqual(self.speak(prompt="p2"), "allow")
        self.assertEqual(brief.ends_elsewhere(stop("Done.", prompt="p2", active=True)), REPLY)
        self.assertNotIn("reply", self.record())
        self.assertNotIn("misses", self.record())  # the agent gave its spoken version: Brief works here
        self.assertEqual(brief.ends_elsewhere(stop("Done.", prompt="p2", active=True)), "")  # that Stop once more

    def test_a_request_that_ends_on_an_error_hands_the_reply_back_once_and_is_no_miss(self):
        failure = {"hook_event_name": "StopFailure", "session_id": SESSION, "prompt_id": "p1", "error": "rate_limit"}
        self.assertIsNone(brief.at_failure(failure))  # no request runs: nothing was held
        self.assertEqual(brief.at_stop(stop(REPLY), self.config), "asked")
        self.assertIsNone(brief.at_failure(dict(failure, prompt_id="p0")))  # another turn's
        self.assertEqual(brief.at_failure(failure), REPLY)
        self.assertNotIn("reply", self.record())
        self.assertFalse(brief.continuing(SESSION, "p1"))
        self.assertIsNone(brief.at_failure(failure))  # once
        self.assertFalse(brief.cannot_brief(SESSION))
        # A failure without a prompt id is the running turn's; one after the spoken version came hands back nothing.
        self.assertEqual(brief.at_stop(stop(REPLY, prompt="p2"), self.config), "asked")
        self.assertEqual(brief.at_failure(dict(failure, prompt_id=None)), REPLY)
        self.assertEqual(brief.at_stop(stop(REPLY, prompt="p3"), self.config), "asked")
        self.assertEqual(self.speak(prompt="p3"), "allow")
        self.assertIsNone(brief.at_failure(dict(failure, prompt_id="p3")))
        self.assertFalse(brief.continuing(SESSION, "p3"))

    def test_read_reads_as_written_when_there_is_nothing_to_ask_for(self):
        cases = (
            ("no prompt id: no guard against asking twice", stop(REPLY, prompt=None), self.config),
            ("a short plain reply", stop(SHORT), self.config),
            ("an empty reply", stop("  "), self.config),
            ("plan mode", stop(REPLY, permission_mode="plan"), self.config),
            ("Brief off", stop(REPLY), {}),
            ("another hook went on with the turn", stop(REPLY, active=True), self.config),
        )
        for name, payload, config in cases:
            self.assertIsNone(brief.at_stop(payload, config), name)
        self.assertFalse(os.path.exists(brief.STATE))  # nothing was asked, so nothing is kept
        with mock.patch.object(brief.vc_state, "is_disabled", return_value=True):
            self.assertIsNone(brief.at_stop(stop(REPLY), self.config))  # the voice is off: nobody would hear it

    def test_a_request_long_gone_is_not_running(self):
        self.assertEqual(brief.at_stop(stop(REPLY), self.config), "asked")
        with mock.patch.object(brief.time, "time", return_value=time.time() + brief.RUNNING_FOR + 1):
            self.assertFalse(brief.continuing(SESSION, "p1"))
            self.assertIsNone(self.speak())

    def test_a_reply_held_for_an_interrupted_turn_goes_with_the_next_message(self):
        # Esc ends a turn with no Stop: the reply held for a miss would otherwise stay in the record.
        self.assertEqual(brief.at_stop(stop(REPLY), self.config), "asked")
        brief.drop_held(SESSION)
        self.assertNotIn("reply", self.record())
        self.assertEqual(self.record()["turn"], "p1")
        brief.drop_held("another")  # a session with no record: nothing to do

    def test_a_session_that_starts_again_is_forgotten_and_old_records_go(self):
        self.assertEqual(brief.at_stop(stop(REPLY), self.config), "asked")
        brief.forget(SESSION)
        self.assertFalse(brief.continuing(SESSION, "p1"))
        for number in range(brief.MAX_SESSIONS + 5):
            brief.at_stop(dict(stop(REPLY), session_id="s%d" % number), self.config)
        with open(brief.STATE, encoding="utf-8") as handle:
            kept = json.load(handle)
        self.assertEqual(len(kept), brief.MAX_SESSIONS)
        self.assertIn("s%d" % (brief.MAX_SESSIONS + 4), kept)


class ModeTest(unittest.TestCase):
    def test_brief_is_a_switch_that_waits_at_ping(self):
        self.assertEqual(modes.describe({"brief": True, "ladder": "final"}),
                         "You hear replies: the final reply of each turn, read in brief.")
        self.assertEqual(modes.describe({"brief": True, "ladder": "updates"}),
                         "You hear replies and updates: the updates between tool calls and the final reply, read in "
                         "brief.")
        self.assertFalse(modes.briefs({"brief": True, "ladder": "ping"}))  # pings ask the agent for nothing
        self.assertIn("Above pings, a reply is read in brief.", modes.describe({"brief": True, "ladder": "ping"}))

    def test_vc_brief_turns_it_on_and_tries_again_in_a_session_where_it_did_not_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.join(tmp, "home")
            os.makedirs(home)
            with open(os.path.join(home, "brief-state.json"), "w", encoding="utf-8") as handle:
                json.dump({SESSION: {"turn": "p1", "ended": True, "off": True, "at": time.time()}}, handle)
            env = helpers.env_for(tmp)
            env.pop("CLAUDE_CODE_SESSION_ID", None)
            done = subprocess.run([sys.executable, CLI, "--session", SESSION, "brief"], capture_output=True,
                                  text=True, env=env, timeout=20)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(done.stdout.splitlines(),
                             ["You hear replies and updates: the updates between tool calls and the final reply, "
                              "read in brief.", brief.CHOSEN])
            with open(os.path.join(home, "config.json"), encoding="utf-8") as handle:
                self.assertIs(json.load(handle)["brief"], True)
            with open(os.path.join(home, "brief-state.json"), encoding="utf-8") as handle:
                self.assertNotIn("off", json.load(handle)[SESSION])

    def test_status_says_so_in_a_session_where_brief_did_not_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.join(tmp, "home")
            os.makedirs(home)
            with open(os.path.join(home, "config.json"), "w", encoding="utf-8") as handle:
                json.dump({"mode": "brief"}, handle)
            env = helpers.env_for(tmp)
            env.pop("CLAUDE_CODE_SESSION_ID", None)

            def status():
                done = subprocess.run([sys.executable, CLI, "--session", SESSION], capture_output=True,
                                      text=True, env=env, timeout=20)  # `vc` alone shows the state
                self.assertEqual(done.returncode, 0, done.stderr)
                return done.stdout

            self.assertNotIn(brief.NOT_HERE, status())
            with open(os.path.join(home, "brief-state.json"), "w", encoding="utf-8") as handle:
                json.dump({SESSION: {"turn": "p1", "ended": True, "off": True, "at": time.time()}}, handle)
            self.assertIn(brief.NOT_HERE, status())


class ServerTest(unittest.TestCase):
    """The speak server the plugin declares, started as Claude Code starts it. It is asked nothing that speaks."""

    def test_the_declared_server_answers_the_handshake_and_lists_the_speak_tool(self):
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as handle:
            server = json.load(handle)["mcpServers"][brief.SERVER]
        command = [server["command"]] + [arg.replace("${CLAUDE_PLUGIN_ROOT}", ROOT) for arg in server["args"]]
        self.assertTrue(os.path.exists(command[1]), command)
        messages = [
            {"jsonrpc": "2.0", "id": "discover", "method": "server/discover", "params": {}},
            {"jsonrpc": "2.0", "id": 0, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            done = subprocess.run(command, input="".join(json.dumps(m) + "\n" for m in messages), text=True,
                                  capture_output=True, env=helpers.env_for(tmp), timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(os.listdir(tmp), [])  # nothing was written: no home, no controller
        # Standard output is the protocol and nothing else: one message per line.
        answers = [json.loads(line) for line in done.stdout.splitlines()]
        self.assertEqual([answer["id"] for answer in answers], ["discover", 0, 1])
        self.assertEqual(answers[0]["error"]["code"], -32601)  # Claude Code connects all the same
        self.assertNotIn("instructions", answers[1]["result"])  # nothing goes into the session's system prompt
        tools = answers[2]["result"]["tools"]
        # The unlock tool of Confirm is on the same server: no second one is declared (confirm_hook.py).
        self.assertEqual([tool["name"] for tool in tools], ["speak", "stop_speaking", "unlock"])
        self.assertIn("only when the user or Voice Companion asks you to", tools[0]["description"])


class HookTest(unittest.TestCase):
    """The hooks of a session in Brief mode, end to end, with a stand-in controller that writes down what it gets."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.recorder = recorder.Recorder(self.dir, SESSION)
        self.addCleanup(base.clean_tmp, self.tmp)
        self.addCleanup(self.recorder.stop)
        # First of all: a hook's worker still under way once the stand-in is gone would start a real controller,
        # which would make the folder again after it is removed and stay two minutes.
        self.addCleanup(helpers.stop_controllers, self.dir)
        base.write_config(self.dir, mode="brief", ladder="updates")
        base.own(self.dir, SESSION)  # Brief is the owner's: a session without the voice pings (build item 4)
        self.transcript = os.path.join(self.dir, "transcript.jsonl")
        self.turn("u-1", "a-1", REPLY)

    def turn(self, user, uuid, said):
        notes.write(self.transcript, [{"type": "user", "uuid": user, "message": {"role": "user", "content": "go"}},
                                      notes.event(uuid, "m-" + uuid, notes.text(said))])

    def run_hook(self, payload):
        payload = dict(payload, transcript_path=self.transcript)
        done = subprocess.run([sys.executable, base.HOOK], input=json.dumps(payload), text=True,
                              capture_output=True, env=helpers.env_for(self.dir), timeout=15)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return json.loads(done.stdout) if done.stdout.strip() else None

    def pre(self, tool, prompt="p1"):
        return self.run_hook({"hook_event_name": "PreToolUse", "session_id": SESSION, "prompt_id": prompt,
                              "tool_name": tool, "tool_input": {}, "tool_use_id": "call-%s" % tool})

    def spoken_ids(self):
        state = os.path.join(self.dir, "home", "hook-state.json")
        if not os.path.exists(state):
            return []
        with open(state, encoding="utf-8") as handle:
            return json.load(handle).get("spoken", [])

    def wait_spoken(self, uuid):
        deadline = time.time() + 5
        while time.time() < deadline and uuid not in self.spoken_ids():
            time.sleep(0.05)
        self.assertIn(uuid, self.spoken_ids())

    def test_the_first_stop_asks_and_the_turn_ends_with_nothing_read(self):
        self.assertEqual(self.run_hook(stop(REPLY)), brief.stop_output())
        self.assertIn("a-1", self.spoken_ids())  # marked as read before the turn goes on: nothing reads it later
        self.assertIsNone(self.run_hook(stop(REPLY)))  # the same Stop again asks nothing
        # The agent loads the tool, and calls it: only that call is allowed, a second one refused.
        notes.write(self.transcript, [notes.event("a-2", "m-2", notes.text("Here is the spoken version.")),
                                      notes.event("t-2", "m-2", notes.tool("ToolSearch"))])
        self.assertIsNone(self.pre("ToolSearch"))
        self.assertEqual(self.pre(SPEAK), brief.permission_output("allow"))
        self.assertEqual(self.pre(SPEAK), brief.permission_output("deny"))
        notes.write(self.transcript, [notes.event("a-3", "m-3", notes.text("I said it aloud."))])
        self.assertIsNone(self.run_hook(stop("I said it aloud.", active=True)))
        self.wait_spoken("a-3")
        # Nothing of the turn was read: not the reply, not what the agent wrote for the request.
        self.assertTrue(self.recorder.no_more_readings(0, wait=1.5))

    def test_a_turn_with_no_spoken_version_is_read_as_written_and_two_in_a_row_say_why(self):
        self.assertEqual(self.run_hook(stop(REPLY)), brief.stop_output())
        self.assertIsNone(self.run_hook(stop("", active=True)))  # the agent answered in text, or found no tool
        reply = self.recorder.readings(1)[0]
        self.assertEqual(reply["kind"], kinds.FINAL)
        self.assertTrue(heard(reply["text"]).startswith("The parser keeps blank lines now."), reply["text"])
        self.assertTrue(heard(reply["text"]).endswith("Shall I push it?"), reply["text"])
        self.assertTrue(self.recorder.no_more_readings(1, wait=0.5))  # one such turn says nothing of Brief
        # The next turn is asked again. A second turn in a row with no spoken version sets Brief aside, and says so.
        self.turn("u-2", "a-8", REPLY.replace("parser", "lexer"))
        self.assertEqual(self.run_hook(stop(REPLY.replace("parser", "lexer"), prompt="p2")), brief.stop_output())
        self.assertIsNone(self.run_hook(stop("", prompt="p2", active=True)))
        line, reply = self.recorder.readings(3)[1:]
        self.assertEqual((line["kind"], heard(line["text"])), (kinds.PROMPT, words.say("brief.unavailable")))
        self.assertEqual(reply["kind"], kinds.FINAL)
        self.assertTrue(heard(reply["text"]).startswith("The lexer keeps blank lines now."), reply["text"])
        # From now on this session reads its replies as written, and asks the agent for nothing.
        self.turn("u-3", "a-9", REPLY.replace("parser", "printer"))
        self.assertIsNone(self.run_hook(stop(REPLY.replace("parser", "printer"), prompt="p3")))
        self.assertIn("The printer keeps blank lines now.", heard(self.recorder.readings(4)[3]["text"]))
        self.assertTrue(self.recorder.no_more_readings(4, wait=0.5))  # the line that says why came only once

    def test_the_speak_tool_of_an_older_setup_is_refused_in_every_mode_and_the_reply_stays_a_final_one(self):
        old = {"hook_event_name": "PreToolUse", "session_id": SESSION, "prompt_id": "p1", "tool_name": OLD_SPEAK,
               "tool_input": {"text": "The parser keeps blank lines now."}, "tool_use_id": "call-old"}
        for mode in ("brief", "ping", "read"):
            base.write_config(self.dir, mode=mode, ladder="steps")
            self.assertEqual(self.run_hook(old), brief.permission_output("retired"), mode)
        # A helper's call too: the older engine behind that tool retires the controllers of this one.
        self.assertEqual(self.run_hook(dict(old, agent_id="a46b0630dc7552866")), brief.permission_output("retired"))
        # The reply written before the call was not read as an update, nor its step said: it is the final reply.
        self.assertTrue(self.recorder.no_more_readings(0, wait=1.0))
        self.assertIsNone(self.run_hook(stop(REPLY)))
        reading = self.recorder.readings(1)[0]
        self.assertEqual(reading["kind"], kinds.FINAL)
        self.assertTrue(heard(reading["text"]).startswith("The parser keeps blank lines now."), reading["text"])
        # Read once, and the Stop's worker is done before the folder goes.
        self.assertTrue(self.recorder.no_more_readings(1, wait=1.0))

    def old_speak(self, message, prompt="p1", call="call-old"):
        """The agent calls the speak tool of an older setup in `message` of its turn, and the hook refuses it."""
        said = {"text": "The parser keeps blank lines now."}
        notes.write(self.transcript, [notes.event("t-" + call, message,
                                                  {"type": "tool_use", "id": call, "name": OLD_SPEAK, "input": said})])
        self.assertEqual(self.run_hook({"hook_event_name": "PreToolUse", "session_id": SESSION, "prompt_id": prompt,
                                        "tool_name": OLD_SPEAK, "tool_input": said, "tool_use_id": call}),
                         brief.permission_output("retired"))

    def comment(self, uuid, said):
        """What the agent writes in a message of its own: after a refusal, its comment on it."""
        notes.write(self.transcript, [notes.event(uuid, "m-" + uuid, notes.text(said))])

    def test_a_comment_on_the_refusal_of_the_older_speak_tool_is_not_read_as_the_reply(self):
        comment = "Understood, the replies are read aloud already."
        for prompt, ladder, word in (("p1", "updates", "parser"), ("p2", "final", "lexer")):
            base.write_config(self.dir, mode="read", ladder=ladder)
            if prompt != "p1":
                self.turn("u-" + prompt, "a-" + prompt, REPLY.replace("parser", word))
            self.old_speak("m-a-1" if prompt == "p1" else "m-a-" + prompt, prompt=prompt, call="call-" + prompt)
            self.comment("c-" + prompt, comment)
            self.assertIsNone(self.run_hook(stop(comment, prompt=prompt)))
        first, second = self.recorder.readings(2)
        for reading, word in ((first, "parser"), (second, "lexer")):
            self.assertEqual(reading["kind"], kinds.FINAL)
            self.assertTrue(heard(reading["text"]).startswith("The %s keeps blank lines now." % word), reading["text"])
            self.assertTrue(heard(reading["text"]).endswith("Shall I push it?"), reading["text"])
            self.assertNotIn("Understood", heard(reading["text"]))
        self.assertTrue(self.recorder.no_more_readings(2, wait=1.0))  # the comment is never read, then or later

    def test_after_the_older_speak_tool_a_turn_that_goes_on_ends_on_its_own_final_reply(self):
        base.write_config(self.dir, mode="read", ladder="updates")
        self.turn("u-2", "a-2", "First I look at the parser.")
        self.old_speak("m-a-2")  # called in the middle of the work, where the refusal says to go on
        notes.write(self.transcript, [notes.event("a-3", "m-3", notes.text("Now the tests.")),
                                      notes.event("t-3", "m-3", notes.tool("Bash"))])
        self.assertIsNone(self.pre("Bash"))
        update = self.recorder.readings(1)[0]
        self.assertEqual(update["kind"], kinds.UPDATE)  # the text with the older call is an update, read late
        self.assertIn("First I look at the parser.", heard(update["text"]))
        self.comment("a-4", "The parser is fixed.")
        self.assertIsNone(self.run_hook(stop("The parser is fixed.")))
        final = self.recorder.readings(2)[1]
        self.assertEqual((final["kind"], heard(final["text"])), (kinds.FINAL, "The parser is fixed."))
        self.assertTrue(self.recorder.no_more_readings(2, wait=1.0))

    def test_brief_asks_for_the_reply_written_with_the_older_speak_tool_not_for_a_comment_on_its_refusal(self):
        comment = "Understood, the replies are read aloud already."
        self.old_speak("m-a-1")
        self.comment("c-1", comment)
        self.assertEqual(self.run_hook(stop(comment)), brief.stop_output())  # a plain comment would be read as written
        self.assertEqual(self.records()[SESSION]["reply"], REPLY)
        self.assertEqual(self.pre(SPEAK), brief.permission_output("allow"))
        self.comment("a-3", "I said it aloud.")
        self.assertIsNone(self.run_hook(stop("I said it aloud.", active=True)))
        self.wait_spoken("a-3")
        self.assertTrue(self.recorder.no_more_readings(0, wait=1.0))  # the spoken version is the tool's to read

    def test_a_spoken_version_handed_over_before_the_user_moved_on_still_pings_the_reply(self):
        other = recorder.Recorder(self.dir, "sess-b", log="other.log")
        self.addCleanup(other.stop)
        self.assertEqual(self.run_hook(stop(REPLY)), brief.stop_output())
        self.assertEqual(self.pre(SPEAK), brief.permission_output("allow"))
        base.own(self.dir, "sess-b")  # the user's message there stopped the spoken version here
        self.comment("a-3", "Hello! The speak call went through.")
        self.assertIsNone(self.run_hook(stop("Hello! The speak call went through.", active=True)))
        ping = other.readings(1)[0]
        self.assertEqual(ping["kind"], kinds.PING)
        self.assertIn("The parser keeps blank lines now.", heard(ping["text"]))
        self.assertNotIn("Hello", heard(ping["text"]))
        self.assertTrue(heard(ping["reply"]["text"]).startswith("The parser keeps blank lines now."), ping["reply"])
        self.assertIsNone(self.run_hook(stop("Hello! The speak call went through.", active=True)))  # once more
        self.assertTrue(other.no_more_readings(1, wait=1.0))
        self.assertTrue(self.recorder.no_more_readings(0, wait=0.1))

    def test_a_call_after_the_user_moved_on_is_refused_and_the_turn_is_pinged_with_its_reply(self):
        other = recorder.Recorder(self.dir, "sess-b", log="other.log")
        self.addCleanup(other.stop)
        self.assertEqual(self.run_hook(stop(REPLY)), brief.stop_output())
        base.own(self.dir, "sess-b")  # the user sent a message in another session while the request ran
        self.assertEqual(self.pre(SPEAK), brief.permission_output("moved"))
        notes.write(self.transcript, [notes.event("a-3", "m-3", notes.text("Hello! Nothing more to say."))])
        self.assertIsNone(self.run_hook(stop("Hello! Nothing more to say.", active=True)))
        ping = other.readings(1)[0]
        self.assertEqual(ping["kind"], kinds.PING)
        self.assertIn("The parser keeps blank lines now.", heard(ping["text"]))
        self.assertNotIn("Hello", heard(ping["text"]))  # what the agent wrote after the request is no reply
        self.assertTrue(heard(ping["reply"]["text"]).startswith("The parser keeps blank lines now."), ping["reply"])
        self.assertTrue(other.no_more_readings(1, wait=0.5))
        self.assertTrue(self.recorder.no_more_readings(0, wait=0.1))  # nothing in the session the user left

    def standing(self):
        with open(os.path.join(self.dir, "home", "status", SESSION + ".json"), encoding="utf-8") as handle:
            record = json.load(handle)
        return record.get("state"), record.get("waits")

    def test_a_reply_that_ends_on_a_question_leaves_the_session_waiting_on_it(self):
        from vc_agents import prompts
        waiting = ("waiting", prompts.question_line("Shall I push it?"))
        self.assertEqual(self.run_hook(stop(REPLY)), brief.stop_output())
        self.assertEqual(self.standing(), waiting)
        notes.write(self.transcript, [notes.event("a-2", "m-2", notes.tool("ToolSearch"))])
        self.assertIsNone(self.pre("ToolSearch"))  # the tool search for the request is no work of the session's
        self.assertEqual(self.standing(), waiting)
        self.assertEqual(self.pre(SPEAK), brief.permission_output("allow"))
        notes.write(self.transcript, [notes.event("a-3", "m-3", notes.text("Hello! The speak call went through."))])
        self.assertIsNone(self.run_hook(stop("Hello! The speak call went through.", active=True)))
        self.assertEqual(self.standing(), waiting)  # Next says what waits, not "done"
        self.wait_spoken("a-3")  # the Stop's worker is done: nothing of the turn was read by the hooks
        self.assertTrue(self.recorder.no_more_readings(0, wait=0.5))

    def test_a_request_that_ends_on_an_error_reads_the_reply_as_written(self):
        self.assertEqual(self.run_hook(stop(REPLY)), brief.stop_output())
        failure = {"hook_event_name": "StopFailure", "session_id": SESSION, "prompt_id": "p1",
                   "transcript_path": self.transcript, "error": "rate_limit", "last_assistant_message": ""}
        done = subprocess.run([sys.executable, STEP_HOOK], input=json.dumps(failure), text=True, capture_output=True,
                              env=helpers.env_for(self.dir), timeout=15)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
        reading = self.recorder.readings(1)[0]
        self.assertEqual(reading["kind"], kinds.FINAL)
        self.assertTrue(heard(reading["text"]).startswith("The parser keeps blank lines now."), reading["text"])
        self.assertTrue(self.recorder.no_more_readings(1, wait=0.5))
        self.assertNotIn("reply", self.records()[SESSION])
        self.assertNotIn("off", self.records()[SESSION])  # an error is no sign that Brief cannot work here

    def test_the_agents_text_for_the_request_is_not_an_update_but_the_next_turns_is(self):
        self.assertEqual(self.run_hook(stop(REPLY)), brief.stop_output())
        notes.write(self.transcript, [notes.event("a-2", "m-2", notes.text("Let me say that aloud.")),
                                      notes.event("t-2", "m-2", notes.tool("ToolSearch"))])
        self.assertIsNone(self.pre("ToolSearch"))
        self.assertTrue(self.recorder.no_more_readings(0, wait=1.5))
        self.turn("u-2", "a-4", "I am looking at the tests.")
        notes.write(self.transcript, [notes.event("t-4", "m-a-4", notes.tool("Read"))])
        self.assertIsNone(self.pre("Read", prompt="p2"))
        update = self.recorder.readings(1)[0]
        self.assertEqual(update["kind"], kinds.UPDATE)
        self.assertIn("I am looking at the tests.", heard(update["text"]))

    def test_a_restatement_that_confirm_waits_on_is_read_as_written(self):
        # With Confirm on, the agent restates the user's message and waits for the answer: that read-back is heard
        # as the agent wrote it, and the agent is asked for no spoken version of it.
        base.write_config(self.dir, mode="brief", ladder="updates", confirm=True)
        with open(os.path.join(self.dir, "home", "confirm-state.json"), "w", encoding="utf-8") as handle:
            json.dump({"sessions": {SESSION: {"pending": True, "told": True, "at": time.time()}}}, handle)
        self.assertIsNone(self.run_hook(stop(REPLY)))
        reading = self.recorder.readings(1)[0]
        self.assertEqual(reading["kind"], kinds.FINAL)
        self.assertTrue(heard(reading["text"]).startswith("The parser keeps blank lines now."), reading["text"])

    def confirm_note(self, message, prompt):
        """What Confirm's hook tells the agent about the user's next message."""
        done = subprocess.run([sys.executable, CONFIRM_HOOK], text=True, capture_output=True,
                              env=helpers.env_for(self.dir), timeout=15, input=json.dumps({
                                  "hook_event_name": "UserPromptSubmit", "session_id": SESSION, "prompt": message,
                                  "prompt_id": prompt}))
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"]

    def test_a_plain_yes_to_the_question_only_the_spoken_version_asks_is_its_answer(self):
        # With Confirm on, the reply on screen asks nothing, but the spoken version the user hears ends on a question:
        # "Yes." after it answers that question, and is not read back. A spoken version that asks nothing leaves it to
        # be read back, and so does one whose reading stopped because the user moved to another session.
        base.write_config(self.dir, mode="brief", ladder="updates", confirm=True)
        other = recorder.Recorder(self.dir, "sess-b", log="other.log")
        self.addCleanup(other.stop)
        reply = REPLY.rsplit("\n\n", 1)[0]  # the same reply without its question
        asks, tells = "The parser keeps blank lines now. Shall I push it?", "The parser keeps blank lines now."
        for prompt, spoken, moved, answered in (("p1", asks, False, True), ("p2", tells, False, False),
                                                ("p3", asks, True, False)):
            self.assertEqual(self.run_hook(stop(reply, prompt=prompt)), brief.stop_output())
            call = {"hook_event_name": "PreToolUse", "session_id": SESSION, "prompt_id": prompt, "tool_name": SPEAK,
                    "tool_input": {"text": spoken}, "tool_use_id": "call-" + prompt}
            self.assertEqual(self.run_hook(call), brief.permission_output("allow"))
            if moved:
                base.own(self.dir, "sess-b")  # the user's message there stopped the spoken version here
            notes.write(self.transcript, [notes.event("a-" + prompt, "m-" + prompt, notes.text("I said it aloud."))])
            self.assertIsNone(self.run_hook(stop("I said it aloud.", prompt=prompt, active=True)))
            if moved:
                self.assertEqual(other.readings(1)[0]["kind"], kinds.PING)  # the Stop's worker is done
            else:
                self.wait_spoken("a-" + prompt)  # the Stop's worker is done
            said = self.confirm_note("Yes.", "next-" + prompt)
            self.assertIn("plain yes to the question the agent asked at the end of its last turn" if answered else
                          "restates the user's latest message in its own words", said)
            if not answered:
                self.confirm_note("Never mind.", "drop-" + prompt)  # the read-back is answered: nothing waits
        self.assertTrue(self.recorder.no_more_readings(0, wait=0.5))  # nothing of the turns was read here

    def both_hooks(self, payload):
        """An event that Claude Code hands the reply hook and Confirm's hook at once: what the reply hook wrote, and
        Confirm's hook writes nothing (it holds no tool while nothing waits)."""
        done = subprocess.run([sys.executable, CONFIRM_HOOK], text=True, capture_output=True,
                              env=helpers.env_for(self.dir), timeout=15, input=json.dumps(payload))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
        return self.run_hook(payload)

    def speak_tool(self, text, reading_id="say-spoken"):
        """What the speak tool does once its call is allowed: the spoken version goes to this session's controller as a
        final reply (here the stand-in, which only lists it: no server runs)."""
        answer = self.recorder.send({"cmd": "enqueue", "text": text, "reading_id": reading_id, "voice": "Test Voice",
                                     "rate": 200, "kind": "final", "language": "en"})
        self.assertTrue(answer.get("added"), answer)

    def hours_pass(self, hours):
        """The user comes back `hours` later: Confirm's record of the question is that much older."""
        path = os.path.join(self.dir, "home", "confirm-state.json")
        with open(path, encoding="utf-8") as handle:
            kept = json.load(handle)
        entry = kept["sessions"][SESSION]
        for field in ("question", "at"):
            entry[field] -= hours * 3600
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(kept, handle)

    def test_todays_turn_a_click_hours_after_brief_ended_it_answers_the_box(self):
        # The live test of 2026-11-29, as it ran: Brief mode and Confirm on. The agent ends its turn with the next-step
        # box, a question with two reply buttons; Brief asks for a spoken version at the first Stop, the agent gives
        # it and writes a short text after the call, and the turn ends with a second Stop. More than three hours
        # later the owner clicks a button: the box's question is still the last one this session asked, so the click
        # is its answer, with no read-back.
        self.todays_turn_until_the_speak_call()
        self.speak_tool("The parser keeps blank lines now. Should the voice read the button choices aloud?")
        notes.write(self.transcript, [notes.event("a-3", "m-3", notes.text("Said it aloud."))])
        self.assertIsNone(self.run_hook(stop("Said it aloud.", active=True)))
        self.wait_spoken("a-3")  # the second Stop's worker is done
        # The request asked for the choices in the spoken version, which did not name them after all: the hooks hand
        # over one line, the choices of the box's buttons, as a final reply that follows the spoken version, so that
        # nothing comes between the two (the engine's controller._place).
        line = self.recorder.readings(2)[1]
        self.assertEqual((line["kind"], heard(line["text"]), line["follows"]),
                         (kinds.FINAL, "Choices, yes read them, or not now.", "say-spoken"))
        self.assertTrue(self.recorder.no_more_readings(2, wait=0.5))
        self.click_hours_later("Yes, read them")

    def todays_turn_until_the_speak_call(self, again=False, spoken=None):
        """The live test of 2026-11-29 up to Brief's speak call: Confirm on, the box with a question and two reply
        buttons, the first Stop, where Brief asks for a spoken version that names them, the tool search, the call
        with `spoken`, which by default names them not. With `again`, Claude Code sends the first Stop twice."""
        base.write_config(self.dir, mode="brief", ladder="updates", confirm=True)
        labels = ["Yes, read them", "Not now"]
        box = {"recap": "The spoken choices are planned.", "ask": "Should the voice read the button choices aloud?",
               "actions": [{"label": label} for label in labels]}
        notes.write(self.transcript, [notes.event("t-w", "m-w", dict(notes.tool(WRAP_UP), input=box))])
        self.assertIsNone(self.both_hooks({"hook_event_name": "PreToolUse", "session_id": SESSION, "prompt_id": "p1",
                                           "tool_name": WRAP_UP, "tool_input": box, "tool_use_id": "toolu_w"}))
        self.assertEqual(self.run_hook(stop(REPLY)), brief.stop_output(labels))
        if again:
            self.assertIsNone(self.run_hook(stop(REPLY)))  # the same Stop again: nothing more is asked or done
        notes.write(self.transcript, [notes.event("t-2", "m-2", notes.tool("ToolSearch"))])
        self.assertIsNone(self.both_hooks({"hook_event_name": "PreToolUse", "session_id": SESSION, "prompt_id": "p1",
                                           "tool_name": "ToolSearch", "tool_input": {"query": "select:" + SPEAK},
                                           "tool_use_id": "toolu_s"}))
        spoken = spoken or "The parser keeps blank lines now. Should the voice read the button choices aloud?"
        self.assertEqual(self.both_hooks({"hook_event_name": "PreToolUse", "session_id": SESSION, "prompt_id": "p1",
                                          "tool_name": SPEAK, "tool_input": {"text": spoken},
                                          "tool_use_id": "toolu_speak"}), brief.permission_output("allow"))

    def click_hours_later(self, label):
        """Three and a half hours later the owner clicks a button: the click is the box's answer, with no read-back."""
        self.hours_pass(3.5)
        self.start_hook({"hook_event_name": "UserPromptSubmit", "prompt": label, "prompt_id": "p2"})
        said = self.confirm_note(label, "p2")
        self.assertIn('picks "%s", a reply button under the question' % label, said)
        # Answered: the same words again are a new message, read back.
        self.assertIn("restates the user's latest message in its own words", self.confirm_note(label, "p3"))

    def test_the_first_stop_sent_twice_leaves_the_box_to_the_turns_end(self):
        # Claude Code may send a Stop twice. The second, at which Brief asked already, does nothing: before, it ended
        # the turn there and then, took the box and its buttons before the speak call, and the click was read back.
        self.todays_turn_until_the_speak_call(again=True)
        self.speak_tool("The parser keeps blank lines now. Should the voice read the button choices aloud?")
        notes.write(self.transcript, [notes.event("a-3", "m-3", notes.text("Said it aloud."))])
        self.assertIsNone(self.run_hook(stop("Said it aloud.", active=True)))
        line = self.recorder.readings(2)[1]
        self.assertEqual((heard(line["text"]), line["follows"]), ("Choices, yes read them, or not now.", "say-spoken"))
        self.assertTrue(self.recorder.no_more_readings(2, wait=0.5))
        self.click_hours_later("Yes, read them")

    def test_a_spoken_version_that_says_the_choices_as_asked_needs_no_line(self):
        spoken = "The parser keeps blank lines now. Should the voice read the choices aloud? Yes read them, or not now?"
        self.todays_turn_until_the_speak_call(spoken=spoken)
        self.speak_tool(spoken)
        notes.write(self.transcript, [notes.event("a-3", "m-3", notes.text("Said it aloud."))])
        self.assertIsNone(self.run_hook(stop("Said it aloud.", active=True)))
        self.wait_spoken("a-3")  # the second Stop's worker is done
        self.assertTrue(self.recorder.no_more_readings(1, wait=1.0))  # the spoken version alone
        self.click_hours_later("Not now")

    def box_turn(self, prompt, spoken=None, after="Said it aloud.", slow=False, failed=False):
        """A turn of Brief that ends on the next-step box with two reply buttons: the box, the first Stop, the speak
        call with `spoken`, or none, the agent's text `after` it, then the Stop that ends the turn. `slow`: the box
        is more than ten minutes old at the call, as when Brief's continuation waits on retries. `failed`: the turn
        ends on an error after the call, and no Stop comes."""
        box = {"recap": "Ready.", "ask": "Push it now?", "actions": [{"label": "Push it"}, {"label": "Wait for CI"}]}
        # What is in the transcript already was read when its own turn ended; then the box's hook worker takes
        # its look at the transcript, and only after that does the agent write its reply, which the Stop reads.
        self.mark_transcript_read()
        looked = self.hook_state_sessions_at()
        self.assertIsNone(self.run_hook({"hook_event_name": "PreToolUse", "session_id": SESSION, "prompt_id": prompt,
                                         "tool_name": WRAP_UP, "tool_input": box, "tool_use_id": "w-" + prompt}))
        self.wait_update_worker(looked)
        self.turn("u-" + prompt, "a-" + prompt, REPLY)
        self.assertEqual(self.run_hook(stop(REPLY, prompt=prompt)), brief.stop_output(["Push it", "Wait for CI"]))
        if slow:
            self.box_ages(601)
        if spoken is not None:
            self.assertEqual(self.run_hook({"hook_event_name": "PreToolUse", "session_id": SESSION,
                                            "prompt_id": prompt, "tool_name": SPEAK, "tool_input": {"text": spoken},
                                            "tool_use_id": "s-" + prompt}), brief.permission_output("allow"))
            self.speak_tool(spoken, "say-" + prompt)
        if failed:
            return
        notes.write(self.transcript, [notes.event("e-" + prompt, "m-e-" + prompt, notes.text(after))])
        self.assertIsNone(self.run_hook(stop(after if spoken is not None else "", prompt=prompt, active=True)))

    def mark_transcript_read(self):
        """Mark the turn already in the transcript as read, as the Stop that ended it did; the setup turn had none."""
        code = ("import sys; sys.path[:0] = [%r, %r]; from vc_agents.claude_code import reply_hook; "
                "reply_hook.mark_turn_read(%r, %r)" % (ROOT, ENGINE, SESSION, self.transcript))
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                              env=helpers.env_for(self.dir), timeout=15)
        self.assertEqual(done.returncode, 0, done.stderr)

    def hook_state_sessions_at(self):
        """When an update worker of the reply hook last wrote the session's entry in the hook state, or 0.0."""
        from voice_companion import state as vc_state
        try:
            with open(os.path.join(self.dir, "home", "hook-state.json"), encoding="utf-8") as handle:
                entry = (json.load(handle).get("sessions") or {}).get(vc_state.session_key(SESSION)) or {}
            return float(entry.get("at") or 0.0)
        except (OSError, ValueError, TypeError, AttributeError):
            return 0.0

    def wait_update_worker(self, after, timeout=8.0):
        """Wait for the update worker a PreToolUse hook leaves behind to have looked at the transcript.

        The worker waits for the transcript to be quiet, then writes the hook state. Only after that is the
        agent's reply written to the transcript: written before, the box's worker would take it for an update.
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.hook_state_sessions_at() > after:
                return
            time.sleep(0.02)
        self.fail("the PreToolUse hook's update worker did not look at the transcript")

    def box_ages(self, seconds):
        """The box kept for the end of the turn was shown `seconds` ago."""
        path = os.path.join(self.dir, "home", "hook-state.json")
        with open(path, encoding="utf-8") as handle:
            kept = json.load(handle)
        for entry in kept["questions"].values():
            entry["at"] -= seconds
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(kept, handle)

    def test_a_question_the_agent_writes_after_the_speak_call_leaves_the_box_its_buttons(self):
        # Brief's request asks for the call and nothing else, but a model may still write a line after it, even one
        # that asks something. That line is no reply: the turn ended on the box, and a click on a button answers it.
        base.write_config(self.dir, mode="brief", ladder="updates", confirm=True)
        self.box_turn("p1", spoken="The parser keeps blank lines now. Shall I push it now?",
                      after="Said it aloud. Anything else before I stop?")
        self.recorder.readings(2)  # the Stop's worker is done: it said the choices
        self.start_hook({"hook_event_name": "UserPromptSubmit", "prompt": "Wait for CI", "prompt_id": "p2"})
        self.assertIn('picks "Wait for CI", a reply button under the question', self.confirm_note("Wait for CI", "p2"))

    def test_a_spoken_version_that_names_the_choices_is_not_followed_by_them(self):
        self.box_turn("p1", spoken="The parser keeps blank lines now. Shall I push it, or wait for CI?")
        self.wait_spoken("e-p1")  # the Stop's worker is done
        self.assertTrue(self.recorder.no_more_readings(1, wait=1.0))  # the spoken version alone
        # The same Stop again says nothing either, after a spoken version that left them out: one line, once.
        self.box_turn("p2", spoken="The parser keeps blank lines now. Shall I push it?")
        line = self.recorder.readings(3)[2]
        self.assertEqual((line["kind"], heard(line["text"]), line["follows"]),
                         (kinds.FINAL, "Choices, push it, or wait for C I.", "say-p2"))
        self.assertIsNone(self.run_hook(stop("Said it aloud.", prompt="p2", active=True)))
        self.assertTrue(self.recorder.no_more_readings(3, wait=1.0))

    def check_read_mode_stop_sent_twice(self, reply):
        """Read mode with Confirm on: the box, then the same Stop twice, as Claude Code may send it. The reply is read
        once, with the question and its choices, and a click hours later answers the box."""
        base.write_config(self.dir, mode="read", ladder="updates", confirm=True)
        box = {"recap": "Planned.", "ask": "Should the voice read the button choices aloud?",
               "actions": [{"label": "Yes, read them"}, {"label": "Not now"}]}
        self.assertIsNone(self.both_hooks({"hook_event_name": "PreToolUse", "session_id": SESSION, "prompt_id": "p1",
                                           "tool_name": WRAP_UP, "tool_input": box, "tool_use_id": "toolu_w"}))
        self.turn("u-1", "a-1", reply)
        self.assertIsNone(self.run_hook(stop(reply)))
        self.wait_spoken("a-1")  # the first Stop's worker took the box to read its question
        self.assertIsNone(self.run_hook(stop(reply)))
        reading = self.recorder.readings(1)[0]
        self.assertTrue(heard(reading["text"]).endswith("Question, Should the voice read the button choices aloud? "
                                                        "Choices, yes read them, or not now."), reading["text"])
        self.assertTrue(self.recorder.no_more_readings(1, wait=1.0))  # not read again without its question
        self.click_hours_later("Yes, read them")

    def test_read_mode_the_same_stop_twice_reads_once_and_leaves_confirm_the_box(self):
        # Before, the second Stop found no box: the reply was read again, without its question, and Confirm forgot
        # the question, so the click was read back.
        self.check_read_mode_stop_sent_twice("The spoken choices are planned.")

    def test_read_mode_the_same_stop_twice_keeps_the_boxs_buttons_when_the_reply_asks_too(self):
        # Before, Confirm kept the reply's own question without the box's buttons, so the click was read back.
        self.check_read_mode_stop_sent_twice("The spoken choices are planned. Shall I go on?")

    def test_a_slow_continuation_keeps_the_box_its_choices_and_its_buttons(self):
        # The box is kept for its turn however long the turn takes: Brief's continuation may wait on retries for more
        # than the ten minutes after which a box of a turn that is not known is dropped.
        base.write_config(self.dir, mode="brief", ladder="updates", confirm=True)
        self.box_turn("p1", spoken="The parser keeps blank lines now. Shall I push it?", slow=True)
        line = self.recorder.readings(2)[1]
        self.assertEqual((heard(line["text"]), line["follows"]), ("Choices, push it, or wait for C I.", "say-p1"))
        self.start_hook({"hook_event_name": "UserPromptSubmit", "prompt": "Wait for CI", "prompt_id": "p2"})
        self.assertIn('picks "Wait for CI", a reply button under the question', self.confirm_note("Wait for CI", "p2"))

    def test_a_turn_that_ends_on_an_error_after_the_speak_call_still_says_the_choices(self):
        # No Stop comes: the line follows the spoken version all the same, before the line that the turn stopped on an
        # error, which a prompt line would otherwise say first.
        self.box_turn("p1", spoken="The parser keeps blank lines now. Shall I push it?", failed=True)
        failure = {"hook_event_name": "StopFailure", "session_id": SESSION, "prompt_id": "p1", "error": "server_error",
                   "transcript_path": self.transcript}
        done = subprocess.run([sys.executable, STEP_HOOK], input=json.dumps(failure), text=True, capture_output=True,
                              env=helpers.env_for(self.dir), timeout=15)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
        spoken, line, stopped = self.recorder.readings(3)
        self.assertEqual((line["kind"], heard(line["text"]), line["follows"]),
                         (kinds.FINAL, "Choices, push it, or wait for C I.", "say-p1"))
        self.assertEqual(stopped["kind"], kinds.PROMPT)
        self.assertTrue(self.recorder.no_more_readings(3, wait=0.5))

    def test_with_no_spoken_version_the_reply_is_read_with_the_question_and_its_choices(self):
        self.box_turn("p1")
        reading = self.recorder.readings(1)[0]
        self.assertEqual(reading["kind"], kinds.FINAL)
        self.assertTrue(heard(reading["text"]).startswith("The parser keeps blank lines now."), reading["text"])
        self.assertTrue(heard(reading["text"]).endswith("Shall I push it? Question, Push it now? Choices, push it, or "
                                                        "wait for C I."), reading["text"])
        self.assertTrue(self.recorder.no_more_readings(1, wait=0.5))

    def test_a_turn_brief_does_not_ask_in_is_read_as_written(self):
        for name, payload in (("no prompt id", stop(REPLY, prompt=None)),
                              ("another hook went on with it", stop(REPLY, prompt="p7", active=True)),
                              ("a short plain reply", stop(SHORT, prompt="p8"))):
            self.assertIsNone(self.run_hook(payload), name)
        texts = [heard(reading["text"]) for reading in self.recorder.readings(3)]
        self.assertTrue(all(reading["kind"] == kinds.FINAL for reading in self.recorder.readings(3)))
        self.assertIn(SHORT, texts)
        # A call of the speak tool that Brief did not ask for is left to the user's permissions.
        self.assertIsNone(self.pre(SPEAK, prompt="p9"))

    def test_a_reply_is_read_as_written_when_brief_cannot_keep_its_records(self):
        os.makedirs(os.path.join(self.dir, "home", "brief-state.json"))  # a folder where the file should be
        self.assertIsNone(self.run_hook(stop(REPLY)))
        self.assertEqual(self.recorder.readings(1)[0]["kind"], kinds.FINAL)
        self.assertIsNone(self.pre(SPEAK))  # and no call of the speak tool is allowed

    def test_read_mode_keeps_nothing_of_brief(self):
        base.write_config(self.dir, mode="read", ladder="updates")
        self.assertIsNone(self.run_hook(stop(REPLY)))
        self.assertEqual(self.recorder.readings(1)[0]["kind"], kinds.FINAL)
        self.assertFalse([name for name in os.listdir(os.path.join(self.dir, "home")) if name.startswith("brief")])

    def start_hook(self, payload):
        open(os.path.join(self.dir, "home", "first-run"), "a").close()  # the first-run line is not this file's
        done = subprocess.run([sys.executable, START_HOOK], input=json.dumps(dict(payload, session_id=SESSION)),
                              text=True, capture_output=True, env=helpers.env_for(self.dir), timeout=15)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))

    def records(self):
        with open(os.path.join(self.dir, "home", "brief-state.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def test_a_session_that_comes_back_tries_brief_again(self):
        self.assertEqual(self.run_hook(stop(REPLY)), brief.stop_output())
        self.assertIsNone(self.run_hook(stop("", active=True)))
        self.recorder.readings(1)
        self.start_hook({"hook_event_name": "SessionStart", "source": "resume"})
        self.assertNotIn(SESSION, self.records())
        self.turn("u-2", "a-5", REPLY)
        self.assertEqual(self.run_hook(stop(REPLY, prompt="p2")), brief.stop_output())

    def test_the_next_message_drops_a_reply_held_for_an_interrupted_turn(self):
        self.assertEqual(self.run_hook(stop(REPLY)), brief.stop_output())
        self.assertEqual(self.records()[SESSION]["reply"], REPLY)
        # The reply's words are there for a few seconds, in a file only the user can read.
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.dir, "home", "brief-state.json")).st_mode), 0o600)
        self.start_hook({"hook_event_name": "UserPromptSubmit", "prompt": "Now the next thing."})
        self.assertNotIn("reply", self.records()[SESSION])


if __name__ == "__main__":
    unittest.main()


# The legacy fixtures above are POSIX-only; on Windows every test in this module is reported as
# skipped with its reason, rather than failing at import. Windows-specific coverage lives in
# test_windows.py and the engine's Windows suites.
if os.name == "nt":
    for _name, _value in list(globals().items()):
        if isinstance(_value, type) and issubclass(_value, unittest.TestCase):
            globals()[_name] = unittest.skip(_WINDOWS_SKIP)(_value)
