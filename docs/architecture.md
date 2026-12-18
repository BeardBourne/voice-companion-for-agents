# Architecture

Voice Companion turns text into speech you want to listen to. This repository
is the part for coding agents: the Claude Code plugin, which Codex runs too, and a plug-in for DeepSeek
Harness. It picks an agent's
replies out of a session and hands them to the engine, which lives in a
repository of its own,
[voice-companion](https://github.com/BeardBourne/voice-companion-engine). The plugin
carries a pinned copy of that engine.

## Three layers

```text
front-ends     Claude Code and Codex hooks              vc say, the Quick Action
                         |                      |                   |
                  vc_agents/ (this repository)  |        voice_companion/ (the engine)
                         |
core              prepare -> rules -> queue and playback -> one voice at a time
                         |
engines           say        AVFoundation (Siri)        Kokoro
```

**Front-ends** know one host. For Claude Code that is
`vc_agents/claude_code/`: small hooks that pick the text out of the
session (`transcript.py` reads the turn), decide whether this session has the
voice, and hand the text to the core. They hold no speech logic. `brief.py`
holds Brief's part of them: the request the Stop hook gives the agent once
a turn, its guard, and the permission for the speak tool, the engine's `vc mcp`,
which `.claude-plugin/plugin.json` declares as the plugin's tool server.

**Codex** runs the same hook scripts: from the plugin's `hooks/hooks.json`, which it reads as Claude Code
does, or from its own hooks file, which `vc codex install` (`vc_agents/codex/install.py`) fills with hooks that
name one launcher in the voice's folder, so that an update of the add-on asks Codex for no new trust.
`vc_agents/harness.py` tells which agent ran a hook, from its input and environment: Codex's record of the
session (`rollout-*.jsonl`), its `turn_id`, or `VC_AGENT` from that launcher. Each script of
`vc_agents/claude_code/` hands a Codex event to `vc_agents/codex/hooks.py`, which says what Claude Code's hooks
say through the same functions (`reply_hook.read_final`, `ping_final`, `prompt_hook.say_line`, the session rule
of `sessions.py`), so the voice, the levels, the keys and the engine behave the same. `codex/sessions.py` names
a Codex session by its folder and place, keeps its record (`agent` "Codex") and takes it out of the lists by
age, since Codex may never say that a session ended; `codex/rollout.py` reads the updates from Codex's record of
the session, whose format is no stable interface, with care; `codex/brief.py` asks for the spoken version
through the Stop hook's `decision: block`, which needs no tool.

**DeepSeek Harness** runs no hook commands, so a plug-in of ours runs inside it
(`vc_agents/dsh/plugin/index.js`, plain JavaScript with no dependency): it listens to the harness's events and
hands each one that matters to `vc-hook dsh` (`vc_agents/claude_code/dsh_hook.py`), in the names and the shape
Codex gives its hooks. `vc_agents/dsh/hooks.py` therefore does little of its own: it runs Codex's handlers, with
the text of an update taken from the event itself, since there is no record of the session to read. The end of
a turn is the one event the harness waits for: when the hook answers `decision: block`, as Brief does, the
plug-in keeps the turn open with the reason as a message to the agent (`agent.steer`). The sessions are kept
with Codex's (`codex/sessions.py`), each under its own agent's name. `vc dsh install`
(`vc_agents/dsh/install.py`) copies the plug-in to the voice's folder, writes a launcher beside it, and names
the plug-in in the harness's patch file for every profile, as text between two marker lines.

**Where a session runs** is `vc_agents/places.py`'s, for the agents whose hooks a program starts: found once a session from the programs
that started its hooks (on macOS the nearest application, on Linux the first program past the shells), with
the environment as a help, kept in the session's record (`place`) and said after its name: "Fix login bug in
VS Code". Only program names are read.

**What the plugin adds** sits between the hooks and the core, in `vc_agents/`:

- `modes.py` names the ladder and the brief switch and words them: the rungs
  ping, final, updates (the default) and steps, which is experimental. A rung is
  one line of its table, and its setting, help and status come from it. The lines
  use the words of the reader app's menu, Agent Replies: how much you hear (pings
  only, replies, replies and updates, everything) and how a reply is read (in full
  with Brief off, in brief with it on); `state` is both settings as data.
- `settings.py` holds the settings only an agent's replies need, with their
  defaults and the words they take. The engine reads, checks and saves them.
- `cues.py` makes the labels said before a run of updates and before a final
  reply that needs one ("Update.", "Final reply, about two minutes.") from this
  plugin's words, and the segments of a reading: its text, and a cue after each
  block that a sentence introduced.
- `kinds.py` names the kinds of reading handed to the engine, which ranks them:
  a final reply, an update, a prompt line, a ping, a step.
- `prompts.py` is what waits for the user and the one line that says so: a
  permission ("Approval needed: stop the old controller."), a question, a plan, a
  form. It fills the engine's word list from a tool call, and
  `prompt_line(tool_name, tool_input)` gives the line for any call. The hooks
  that say the lines are `claude_code/prompt_hook.py` (a permission, a form) and
  `claude_code/reply_hook.py` (a question and a plan, when their call starts; the
  question of the desktop app's next-step box after the reply, and the choices of
  its reply buttons after that, `choices_line`, judged on what the voice says of
  the text before them, `reply_hook.hearing`). With Brief on the request asks the
  agent to say those choices itself, and the line that follows a spoken version
  that left them out names it in the engine's `follows`, so that nothing is said
  between the two.
- `steps.py` finds the words of a step: the description of a shell command in
  the "-ing" form, the started step of a task list, the kind of work a tool
  does, each a key of the engine's word list. It is for the rung of steps;
  `claude_code/step_hook.py` says them and arms the heartbeat of a turn.
- `claude_code/command_output.py` reads what Claude Code's own commands show, such
  as /recap, which run no hook: the start hook starts one process per session that
  watches the end of its transcript for a command named in the setting
  `read_commands` and the `local_command` entry after it, and reads that output as a
  final reply in its session. It holds a lock on its marker in `watchers/`, and goes
  when the session hook takes the marker away, when Claude Code's process is gone,
  or when the transcript is.
- `confirm.py` is Confirm, the dictation check, which is off until the user
  turns it on: the replies it settles at once (two lists, the settings
  `confirm_words` and `decline_words`, whose defaults are lines of the engine's
  word list), what the agent is told, and which sessions wait for an answer.
  `claude_code/confirm_hook.py` applies it: it adds a note to each message of the
  user, refuses a tool call while a request waits for its answer, and releases the
  request when the agent calls the `unlock` tool of the plugin's server, the
  engine's `vc mcp`, with its judgment of the user's message, in the turn of that
  message: an answer the lists do not settle, or a new message that says to act
  without a read-back. `claude_code/reply_hook.py` tells it at each `Stop` whether
  the main agent's turn ended on a question for the user, read as for the session's
  record (with Brief on, also whether the spoken version ends on one), with the
  labels of the reply buttons the desktop app showed under it, so that a plain yes
  or no after it, or one of those labels, which a click sends, is that question's
  answer, with no read-back, unless the records of the sessions
  (`claude_code/sessions.py`) say that another session asked the user something
  since; `claude_code/session_hook.py` has it forget that question when the
  session ends. `vc config confirm off` drops what waits, as
  `vc confirm off` does, through the engine's `Profile.changed`. It works on any
  rung.
- `cli.py` is the `vc` command: the engine's, with `more`, `less` and `hear`, `brief`,
  `confirm`, `stay` and `follow`, and the notes about what is read and about hooks
  in the state that `vc` shows, and the sessions in `vc doctor`. `vc hear --json`
  prints `modes.state`, one object such as `{"hear": "updates", "brief": false}`,
  which the reader apps read for their menu.

None of it adds anything to the conversation with Brief off: the agent is told
nothing. Brief asks it for one thing, once a turn, after its reply. Confirm,
while the user has it on, adds a note to each message of the user.

[docs/replies.md](replies.md) describes how a reply is read.

**The core and the engines** are the engine's. The core knows nothing of any
host: the rulebook, the voice choice, and playback, one controller per session
that queues readings, speaks them sentence by sentence and takes pause, resume,
interrupt, previous and next. `ownership.py` keeps one session speaking at a
time. The engines make sound: the voices of macOS through `say` and
AVFoundation, and an optional engine such as Kokoro. The engine's own
[architecture page](https://github.com/BeardBourne/voice-companion-engine/blob/main/docs/architecture.md)
describes them.

## The pinned copy

A plugin manager installs exactly one repository, so the engine cannot be a
dependency of the plugin. It is copied into `vendor/` at a commit by
`scripts/release_engine.py`, and nobody edits the copy.

```text
vendor/
  voice_companion/   the engine package
  bin/               its launchers
  native/            the media-key app
  LICENSE
  ENGINE.json        the engine commit, its version, its protocol number,
                     the number of files, and a SHA-256 over all of them
```

- `scripts/release_engine.py ../voice-companion-engine` copies what is committed in an
  engine checkout, replaces `vendor/` and writes the record.
- `scripts/release_engine.py --check` fails when anything in `vendor/` differs
  from the record. A test runs it, so an edit to the copy fails the suite.
- With a checkout, `--check` also says whether the record's commit is in it and
  how far the engine has moved on.

The plugin's Python package has a name of its own, `vc_agents`, so nothing of
the plugin is called `voice_companion` and shadows the engine's package. Each
hook puts the plugin's folder and `vendor/` on its path. Two tests keep the
layers apart: the engine copy may not mention the plugin, and the plugin may
reach the rulebook only through `voice_companion.prepare`.

## The door to the rulebook

`prepare.prepare(text, language, voice_language, config)` is the one function
that turns text into what a voice says, and `prepare.languages_of` finds the
language. Today `prepare` runs the engine's local rules. The hooks, the `vc`
command and the demo scripts call it and never the rulebook. A different way of
preparing text can be chosen there later, with the rules as the fallback,
without any hook changing.

## Settings and commands

The plugin passes `cli.Profile` to the engine's `cli.main`. Its settings are
saved in the engine's settings file and are read back once `settings.register`
has told the engine about them; a copy of the engine that does not know them
keeps them when it saves another. Its commands, the notes in the state that `vc`
shows and the checks in `vc doctor` appear beside the engine's, and its lines for
`vc help` come from the ladder and the brief switch.

What the plugin always does has no setting: a new message stops what is still
being read, a typed `/vc` command runs at once in the start hook without a model
turn, and scripted runs are never read (`claude_code/context.py`). Which prompts
are typed commands is `claude_code/commands.py`'s, which the start hook, Confirm
and the session rule all ask: capitals and the closing marks of dictation do not
count, and neither does the slash for `vc` and one command. The start hook runs a command
with the engine's `cli.TYPED` set to `/vc`, so its help and its messages name the
commands as they are typed in a session; `vc` run by the agent's Bash does the
same when `CLAUDE_CODE_SESSION_ID` is set.

Every hook starts as `bin/vc-hook NAME`, which hands its process on to the
engine's launcher and from there to Python, so that a hook Claude Code ends on
its timeout leaves nothing running. On a Mac without Python 3 the launcher runs
`claude_code/no_python.sh` in Python's place, named in `VC_NO_PYTHON`: at a
session's start or a prompt it shows once that Voice Companion needs Python 3,
and every other event is silent.

## Next to the standalone reader

The reader and the plugin can share `~/.voice-companion` at different versions
of the engine. The plugin's part of the rules:

- A hook writes `~/.voice-companion/bin/vc`, unless one with a higher number is
  there, and records this plugin's folder in `~/.voice-companion/plugin-root`.
  That script runs the plugin's copy while its folder is there, and the
  standalone reader's own copy otherwise (the other way round before 0.2.0), so
  the reader app talks to the plugin's copy where both are installed. Inside
  Claude Code the plugin's own `vc` is always used.
- A hook sends commands only to a playback controller of its own protocol
  number. One of another number is asked to retire. The hook that reads a reply
  runs in the background, so it waits for the controller, up to two minutes,
  and then starts its own. A hook that Claude Code waits for, such as a typed
  `/vc` line, waits a couple of seconds at most. `shutdown`, and `interrupt`
  which turns into it, need no wait.
- When the plugin moves to a new folder after an update, the hook asks the
  helpers of the old folder's engine copy to leave. The reader's are left alone.

The full rules, and the table of what each copy writes, are in the engine's
architecture page.

## Adding an agent

An agent harness needs two things to be read aloud:

1. **A moment when a reply ends**, with its text. Claude Code's `Stop` hook
   gives `last_assistant_message`.
2. Optionally, **a moment before a tool runs**, to read what the agent wrote
   in between.

Codex's adapter is `vc_agents/codex/`. An adapter is a folder beside `vc_agents/claude_code/` with one small script
per event. Each script reads the event, calls `ownership.is_owner` and then
`client.enqueue`. `modes.py`, `cues.py` and `steps.py` are plain functions that
another adapter can use as they are.

## The family

One focused repository per front-end, so each has a page for its own users:

| Repository | For | State |
|---|---|---|
| [`voice-companion-engine`](https://github.com/BeardBourne/voice-companion-engine) | text read from any app, and the engine | works |
| `voice-companion-for-agents` (this one) | people who code with agents | Claude Code works, Codex and DeepSeek Harness in a first version; carries a pinned copy of the engine |
| `voice-companion-desktop-app` | the desktop reader app | works on macOS; Linux and Windows planned |
| a browser extension | reading chat and web pages | planned |

Kokoro was chosen with this in mind: it runs on macOS, Linux and Windows
through ONNX Runtime, and in a browser through WebAssembly, so one voice can
follow the user across every front-end.
