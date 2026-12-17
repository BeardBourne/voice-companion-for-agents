#!/usr/bin/env python3
"""Voice Companion in DeepSeek Harness: what each event of the harness does.

DeepSeek Harness runs no hook commands. A small plug-in of ours runs inside it (plugin/index.js, put there by
`vc dsh install`, see install.py), listens to its events and hands each one that matters to the add-on's hook
entry, `vc-hook dsh` (vc_agents/claude_code/dsh_hook.py), which hands it here. The plug-in gives the events the
names and the shape Codex gives its hooks, so what is said is what Codex's hooks say, through the same functions
(vc_agents/codex/hooks.py): the voice, the levels of `vc hear`, the keys and the engine behave the same.

  SessionStart        the session is named and noted (a session's first prompt in this run of the harness)
  UserPromptSubmit    the voice comes to the session, silently, and what it still reads stops
  PreToolUse          a question to the user is said at once ("Question: ..."); the text the agent wrote before
                      the call, its update, is read when the level is updates or above. The plug-in sends the text
                      itself (`update`), so no record of the session is read
  PermissionRequest   "Approval needed: ...", here or after the session's name elsewhere
  PostToolUse         what waited for the user was answered here: the voice comes here
  Stop                the final reply (`last_assistant_message`) is read in the session that has the voice, and
                      pinged elsewhere. With Brief on the agent is asked once for a spoken version, which is read
                      in its place: the hook answers {"decision": "block", "reason": ...}, and the plug-in keeps
                      the turn open with that reason as a message to the agent (vc_agents/codex/brief.py)
  Interrupt           the user stopped the turn, or it failed: it is done, and a reply Brief held is not read
  SessionEnd          the session gives the voice up, and its records go

A session is called by its folder, the agent and where it runs, as a Codex session is (codex/sessions.py): "Demo
app in the DeepSeek Harness app" in the desktop app, "Demo app, DeepSeek Harness in the browser" for its web
screen. The plug-in says which profile of the harness runs (`profile`), and PLACES says where the user sees that
one. Sessions of helper agents never reach this file: the plug-in leaves them out.

The one-shot profile and the programmatic ones are scripted runs, as `codex exec` and `claude -p` are, and are not
read unless VC_ATTENDED says otherwise: the plug-in starts no hook for them, and `scripted` says so here too.

What the harness does not tell: whether a session is in plan mode, and the steps of a turn in the words Claude
Code's steps have. So Brief asks in plan mode too, and the level "steps" reads what "updates" reads.
"""
import os
import time

from voice_companion import ownership
from voice_companion import state as vc_state
from vc_agents import modes
from vc_agents import prompts
from vc_agents import settings
from vc_agents.codex import hooks as codex_hooks
from vc_agents.codex import sessions as codex_sessions

AGENT = codex_sessions.AGENTS["dsh"]
# Where the user sees a profile of the harness. Any other profile has the place its programs tell (places.py).
PLACES = {"desktop": "the DeepSeek Harness app", "web": "the browser"}
# The harness's tool for a question to the user. Its input has AskUserQuestion's shape: questions, with options.
QUESTION_TOOLS = ("ask_user_question",)
# The harness's tools that are Claude Code's under another spelling: a line that names a call says it the same.
TOOLS = {"bash": "Bash", "read": "Read", "write": "Write", "edit": "Edit", "glob": "Glob", "grep": "Grep",
         "web_fetch": "WebFetch", "web_search": "WebSearch"}
_OFF = {"0", "false", "no", "off", ""}
_ON = {"1", "true", "yes", "on"}


def _text(value):
    return value if isinstance(value, str) else ""


def attended(data, environ=None):
    """True for a session a person is using; False for a scripted run of the harness (see the module's docstring).

    VC_OFF keeps the hooks out, and VC_ATTENDED says yes or no whatever the session is, as for the other agents.
    """
    environ = os.environ if environ is None else environ
    if environ.get("VC_OFF", "").strip().lower() in _ON:
        return False
    forced = environ.get("VC_ATTENDED")
    if forced is not None:
        return forced.strip().lower() not in _OFF
    return not data.get("scripted")


def question_line(tool_name, tool_input):
    """The line of a question the call puts to the user ("Question: Which one?"), or None for any other call."""
    if tool_name in QUESTION_TOOLS:
        return prompts.dialog_line(prompts.ASK, tool_input)
    return None


def _before_tool(data, session_id, line, seed, updates, config):
    if line:
        from vc_agents.claude_code import prompt_hook
        prompt_hook.say_line(session_id, line, seed, config)
    note = _text(data.get("update")).strip()
    if note:
        # The update that leads up to a question is not read: the question is the last thing heard.
        key = _text(data.get("update_id")) or _text(data.get("tool_use_id")) or "note"
        codex_hooks.read_notes([(key, note)], session_id, _text(data.get("turn_id")), config,
                               updates=updates and not line, agent="dsh")


def on_tool(data, session_id):
    """PreToolUse: a question to the user is said at once; the update before the call is read at its level."""
    from vc_agents.codex import brief
    turn = _text(data.get("turn_id"))
    if brief.continuing(session_id, turn):
        return  # Brief's request runs: nothing of it is the session's work
    cwd = data.get("cwd")
    config = settings.load()
    codex_sessions.remember(session_id, data)
    ownership.touch(session_id, cwd, codex_sessions.name(session_id))
    tool_name, tool_input = data.get("tool_name"), data.get("tool_input")
    line = question_line(tool_name, tool_input)
    codex_sessions.note_tool(session_id, TOOLS.get(tool_name, tool_name), tool_input, line)
    seed = data.get("tool_use_id") or int(time.time() // 20)
    if vc_state.is_disabled():
        return
    if not ownership.is_owner(session_id, cwd, claim=False):
        if line:
            codex_hooks._background(codex_hooks.say_elsewhere, session_id, line, seed, config)
        return
    updates = modes.reads_updates(config)
    if line or (updates and _text(data.get("update")).strip()):
        codex_hooks._background(_before_tool, data, session_id, line, seed, updates, config)


def on_interrupt(data, session_id):
    """Interrupt: the user stopped the turn (`reason` "aborted"), or it failed: done, and Brief's held reply goes."""
    from vc_agents.codex import brief
    brief.stopped(session_id, _text(data.get("turn_id")))
    if data.get("reason") == "aborted":
        codex_sessions.note_interrupt(session_id)
    else:
        codex_sessions.note_stop(session_id)


def on_permission(data, session_id):
    """PermissionRequest: "Approval needed: ...", worded as for a call of Claude Code's tool of that kind."""
    named = dict(data)
    named["tool_name"] = TOOLS.get(data.get("tool_name"), data.get("tool_name"))
    codex_hooks.on_permission(named, session_id)


HANDLERS = {
    "SessionStart": codex_hooks.on_start,
    "UserPromptSubmit": codex_hooks.on_prompt,
    "PreToolUse": on_tool,
    "PermissionRequest": on_permission,
    "PostToolUse": codex_hooks.on_tool_done,
    "Stop": codex_hooks.on_stop,
    "Interrupt": on_interrupt,
    "SessionEnd": codex_hooks.on_end,
}


def run(data, environ=None):
    """Do what this event of DeepSeek Harness asks. Never fails: a hook that fails helps nobody.

    Every event that arrives is also the proof that the harness runs the plug-in, where its session runs
    (install.note_run).
    """
    environ = os.environ if environ is None else environ
    try:
        handler = HANDLERS.get(data.get("hook_event_name"))
        if handler is None:
            return 0
        environ["VC_AGENT"] = "dsh"  # the sessions of this process are DeepSeek Harness's (codex/sessions.py)
        profile = _text(data.get("profile"))
        if "VC_PLACE" not in environ and profile in PLACES:
            environ["VC_PLACE"] = PLACES[profile]
        if not attended(data, environ):
            return 0  # a scripted run: nobody is listening
        from vc_agents.dsh import install
        session_id = str(data.get("session_id") or "unknown")
        from vc_agents.claude_code import sessions
        sessions.use_language(session_id)  # the lines of this process, in the session's language
        handler(data, session_id)
        entry = codex_sessions._load().get(vc_state.session_key(session_id)) or {}
        install.note_run(entry.get("place") if isinstance(entry.get("place"), str) else environ.get("VC_PLACE", ""))
    except SystemExit:
        raise
    except Exception:
        pass
    return 0
