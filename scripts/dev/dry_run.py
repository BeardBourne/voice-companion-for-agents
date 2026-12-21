#!/usr/bin/env python3
"""Show what the hooks read for one turn, at each rung of the ladder. A stand-in voice makes no sound.

It runs the real hooks, the way Claude Code runs them, in a temporary home: the one
that runs when a session starts and when the prompt is sent, the one that runs
before each tool, and the one that runs when the reply is done. The voice is
replaced by a script that writes down what it is asked to say, and how fast.
Nothing outside the temporary folder is touched, no model is asked, and nothing
is heard.

A cue is a label said a little quieter than the text: "Update.", "Final
reply.", and "Table on screen." after a sentence that introduced a table. The
stand-in tells a cue by its speed, and the output shows it as [cue: ...].

  python3 scripts/dev/dry_run.py                    the three rungs, one turn each
  python3 scripts/dev/dry_run.py --rungs final,updates

The turn: the start of the session, where the first-run line is said, the prompt,
two updates the agent writes between tool calls, a command it runs with nothing
written before it, which is a step, and a final reply, with Brief off. A step
is said at the rung of steps only, a little quieter, so the output shows it as a
cue too.
"""
import argparse
import json
import os
import re
import select
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HOOK = os.path.join(ROOT, "bin", "vc-hook")
VC = os.path.join(ROOT, "bin", "vc")
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor")]
from vc_agents import modes  # noqa: E402

# The stand-in for the voice. It writes down the volume the engine gives it in VC_VOLUME (below 1
# for a label or a step, which `say` cannot take, and none for the text) and what it is told to say,
# one line for each sentence.
STAND_IN = """#!/bin/sh
printf '@%s ' "${VC_VOLUME:-1}" >> "$VC_SAY_LOG"
cat >> "$VC_SAY_LOG"
printf '\\n' >> "$VC_SAY_LOG"
sleep 0.05
"""

PROMPT = "Fix the login bug."
COMMAND = {"command": "make test", "description": "Run the tests"}
UPDATES = (
    ("I will read the session code first. The bug is probably in how the cookie is compared.",
     "Read", {"file_path": "src/auth/session.py"}),
    ("Found it: the session file (`src/auth/session.py`) compares the cookie name and never its expiry. "
     "I am changing the check, then I run the tests.",
     "Edit", {"file_path": "src/auth/session.py"}),
)
REPLY = """I fixed the login bug and all 212 tests pass. The cause was a stale session cookie that the server \
kept accepting. Nothing is deployed yet; you decide when to ship.

The fix is in the session file (`src/auth/session.py`). The server compared only the cookie name, not its expiry.

- **Cause:** the session check (`validate_session()`) ignored the expiry (`expires_at`).
- **Fix:** the check now rejects cookies older than 24h.
- **Tests:** 212/212 passed in 48s.

The checks that ran are in this table.

| Check | Result |
|---|---|
| unit | 212 passed |
| lint | clean |

Run `make test` to confirm, then push the branch (`git push origin fix/login-expiry`) when you are ready."""


class Run:
    """One temporary home, one session, and the hooks run in it."""

    def __init__(self, scratch, name):
        self.home = os.path.join(scratch, name)
        for folder in ("home", "vc", "claude"):
            os.makedirs(os.path.join(self.home, folder))
        self.voice = os.path.join(self.home, "voice")
        with open(self.voice, "w", encoding="utf-8") as handle:
            handle.write(STAND_IN)
        os.chmod(self.voice, 0o755)
        self.log = os.path.join(self.home, "said.log")
        self.session = "dry-run-" + name
        self.transcript = os.path.join(self.home, "transcript.jsonl")
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("CLAUDE_", "VC_"))}
        self.env.update(HOME=os.path.join(self.home, "home"), VC_HOME=os.path.join(self.home, "vc"),
                        CLAUDE_CONFIG_DIR=os.path.join(self.home, "claude"), VC_SAY=self.voice,
                        VC_SAY_LOG=self.log, VC_MEDIA="0", CLAUDE_CODE_SESSION_ATTENDED="1",
                        # A socket whose path would be too long goes to the temporary folder (state.socket_file),
                        # with a lock file that stays: this run's folder, removed at the end.
                        TMPDIR=scratch)
        if sys.platform != "darwin" and os.name != "nt":
            # On Linux a voice is there only once a speech engine is installed, and the first-run line waits for one
            # (start_hook._has_voice): a stand-in eSpeak NG, the stand-in voice, is what this home has installed.
            engine = os.path.join(self.home, "vc", "engines", "espeak")
            os.makedirs(engine)
            with open(os.path.join(engine, "installed.json"), "w", encoding="utf-8") as handle:
                json.dump({"engine": "espeak"}, handle)
            self.env["VC_ESPEAK"] = self.voice
        self.steps = 0
        self.working = []  # the read ends of the pipes of the hooks run since the voice last went quiet

    def vc(self, *args):
        done = subprocess.run(["sh", VC, "--session", self.session] + list(args), capture_output=True, text=True,
                              env=self.env, timeout=60)
        return done.stdout

    def hook(self, name, payload):
        payload = dict(payload, session_id=self.session, cwd=self.home, transcript_path=self.transcript)
        # The hook hands its work to processes in the background (reply_hook.detach), which keep every handle of
        # the hook but the standard ones: the end of this pipe that it is given closes once the hook and all of
        # them are gone. What they start to stay, a controller, gets none of their handles (platforms.spawn_detached).
        read, write = os.pipe()
        self.working.append(read)
        try:
            done = subprocess.run(["sh", HOOK, name], input=json.dumps(payload), capture_output=True, text=True,
                                  env=self.env, timeout=60, pass_fds=(write,))
        finally:
            os.close(write)
        return done.stdout

    def stop(self):
        """Ask the helpers of this home, the playback controller, to leave, so none is left running."""
        self.vc("helpers", "stop")
        self.forget()

    def forget(self):
        while self.working:
            os.close(self.working.pop())

    def quiet(self):
        """Wait until the voice has said what it was given."""
        # First until the hooks and the processes they handed their work to are gone: all of it is with the
        # controller then, or was dropped.
        deadline = time.time() + 30
        while self.working and time.time() < deadline:
            for end in select.select(self.working, [], [], max(0, deadline - time.time()))[0]:
                if not os.read(end, 1):  # nothing writes to it: readable means closed
                    os.close(end)
                    self.working.remove(end)
        self.forget()
        # Then until the controller has said it: nothing plays and nothing waits, twice in a row.
        calm = 0
        deadline = time.time() + 30
        while time.time() < deadline and calm < 2:
            status = self.vc()  # the state
            calm = calm + 1 if re.search(r"playing=False paused=False queue=0", status) or "No playback" in status else 0

    def said(self):
        """What the voice was asked to say since the last time, as a reader would hear it. A cue is marked."""
        self.quiet()
        try:
            with open(self.log, encoding="utf-8") as handle:
                log = handle.read()
            os.unlink(self.log)
        except OSError:
            return ""
        parts = []
        for loud, words in re.findall(r"(?ms)^@([\d.]+) (.*?)(?=^@[\d.]+ |\Z)", log):
            words = re.sub(r"\s+", " ", re.sub(r"\[\[slnc \d+\]\]", " ", words)).strip()
            if words:
                parts.append(words if float(loud) >= 1 else "[cue: %s]" % words)
        return " ".join(parts)

    def write(self, events):
        with open(self.transcript, "a", encoding="utf-8") as handle:
            for event in events:
                handle.write(json.dumps(event) + "\n")

    def step(self, blocks, tool, tool_input):
        """The agent writes `blocks`, calls a tool, and the hook that runs before the tool is run."""
        self.steps += 1
        events = []
        if self.steps == 1:
            events.append({"type": "user", "uuid": "u-1", "message": {"role": "user", "content": PROMPT}})
        key = "m%d" % self.steps
        for number, (kind, text) in enumerate(blocks):
            block = {"type": "thinking", "thinking": text, "signature": "x"} if kind == "thinking" \
                else {"type": "text", "text": text}
            events.append({"type": "assistant", "uuid": "b-%d-%d" % (self.steps, number),
                           "message": {"id": key, "role": "assistant", "content": [block]}})
        call = "toolu_%d" % self.steps
        events.append({"type": "assistant", "uuid": "c-%d" % self.steps, "message": {"id": key, "role": "assistant",
                       "content": [{"type": "tool_use", "id": call, "name": tool, "input": tool_input}]}})
        self.write(events)
        self.hook("reply", {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input,
                            "tool_use_id": call})
        return self.said()

    def final(self, reply):
        self.hook("reply", {"hook_event_name": "Stop", "last_assistant_message": reply, "prompt_id": "p1"})
        return self.said()


def show(label, text):
    wrapped = textwrap.fill(text, width=100, subsequent_indent=" " * 12) if text else "(nothing is read)"
    print("  %-10s %s" % (label, wrapped.replace("\n" + " " * 12, "\n" + " " * 13)))


def start(run):
    """The start hook at the start of the session and at the prompt.

    Returns what it adds to the conversation, which is nothing with Brief off, and
    what the voice said at the start: the first-run line.
    """
    given = ""
    for number, payload in enumerate(({"hook_event_name": "SessionStart", "source": "startup"},
                                       {"hook_event_name": "UserPromptSubmit", "prompt": PROMPT})):
        output = run.hook("start", payload)
        if output.strip():
            given += json.loads(output).get("hookSpecificOutput", {}).get("additionalContext", "")
        if number == 0:
            first = run.said()  # before the prompt, which stops what is still being read
    if given:
        return "%d characters for the agent" % len(given), first
    return "nothing for the agent: the conversation is what it would be without the plugin", first


def rung_run(scratch, rung):
    run = Run(scratch, rung)
    run.vc("config", "ladder", rung)
    print("\n== ladder=%s ==" % rung)
    print("  %-10s %s" % ("", run.vc().splitlines()[1]))
    told, first = start(run)
    show("first run", first)
    print("  %-10s %s" % ("prompt", told))
    for number, (said, tool, tool_input) in enumerate(UPDATES, 1):
        show("update %d" % number, run.step([("text", said)], tool, tool_input))
    # A command with nothing written before it, which runs for 48 seconds: its start and its end are steps.
    started = run.step([], "Bash", COMMAND)
    run.hook("step", {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": COMMAND,
                      "tool_use_id": "toolu_%d" % run.steps, "duration_ms": 48000, "prompt_id": "p1"})
    show("steps", " ".join(part for part in (started, run.said()) if part))
    show("final", run.final(REPLY))
    run.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rungs", default=",".join(modes.LADDER), help="which rungs to show, separated by commas")
    args = parser.parse_args()
    scratch = tempfile.mkdtemp(prefix="vc-dry-run-")
    try:
        for rung in args.rungs.split(","):
            if rung.strip() not in modes.LADDER:
                print("Unknown rung %r. The rungs are %s." % (rung, ", ".join(modes.LADDER)))
                return 1
            rung_run(scratch, rung.strip())
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
