# Voice Companion for Agents

Voice Companion is a Claude Code plugin that reads all your agent sessions aloud
through one voice, on macOS, Linux and Windows. You hear the session you write in, and the
others say a short line when they finish or need you, so a long task no longer
ties you to the screen. It works in the terminal, the desktop app and VS Code.

https://github.com/user-attachments/assets/76e199c6-cdfa-4b3a-90d8-bb0f252955c8

The demo, 27 seconds with sound, shows a reply as Claude wrote it next to what
you hear by default. If no player shows above, open
[the video file](docs/demo/voice-companion-demo.mp4).

```text
written   The fix is in the session file (`src/auth/session.py`). It took 350ms, down from 1.2s.
spoken    The fix is in the session file. It took 350 milliseconds, down from 1.2 seconds.
```

## Why Voice Companion

- **Several sessions, one voice.** Two never talk at once; Play reads the whole
  reply a short line announced.
- **Playback by the sentence.** The media keys pause, or go back or on by a
  sentence; two quick presses move a paragraph.
- **Free and local.** MIT license, no account of its own (Claude Code has its own
  plan). Voices run on your machine; no text goes to a speech service.
- **The agent's own words.** Fixed rules make them speakable, without spelling
  out paths, links or code; no second model retells them.
- **Any model inside Claude Code.** It hooks into Claude Code, so a session
  running DeepSeek or another model is read the same way.

## Install

For OpenAI's Codex, see [Codex](#codex). For DeepSeek's own agent, see [DeepSeek Harness](#deepseek-harness).

You need:

- [Claude Code](https://code.claude.com/docs/en/setup), on the machine you listen
  on: a cloud session cannot play sound on yours.
- Python 3.8 or newer, and git. On a Mac, `python3 --version` in a terminal shows
  whether Python is there; if macOS offers to install the Command Line Tools
  instead, accept: they bring Python and git. On Windows the engine's installer
  brings its own Python; see [On Windows](#on-windows).

In Claude Code:

```text
/plugin install voice-companion --marketplace BeardBourne/voice-companion-for-agents
```

or from a terminal:

```sh
claude plugin install voice-companion --marketplace BeardBourne/voice-companion-for-agents
```

On Claude Code older than 2.1.275 (2.1.292 for the terminal line), add the
marketplace first:

```text
/plugin marketplace add BeardBourne/voice-companion-for-agents
/plugin install voice-companion@voice-companion
```

Then start a new session, or type `/reload-plugins` in an open one. On a Mac the
next reply is read aloud; the first time, the voice also says how to stop a
reading and how to change what is read.

**On Linux, set up a voice once.** In Claude Code, type `/vc setup piper`; or,
before any session, run the plugin's own copy in a terminal (0.3.0 is the
version that `claude plugin list` shows; use the one it shows you):

```sh
~/.claude/plugins/cache/voice-companion/voice-companion/0.3.0/bin/vc setup piper
```

Voice Companion ships no engine and no voice. A setup downloads an engine with
one voice, and says what it downloads, from where and under which licence before
it starts. Piper comes with Alba, who reads English: it downloads about 188 MB
(183 MB on arm64), takes about 0.5 GB of disk, and needs x86_64 or arm64 with
glibc 2.28 or newer. `/vc voice add` brings any other voice, one at a time, such
as Davefx for Spanish (63 MB): see [More voices](#more-voices). For a small voice
that speaks every language, robotically: `sudo apt install espeak-ng`, then
`/vc setup espeak`. `/vc setup kokoro` comes with Emma, downloads about 486 MB
(480 MB on arm64) and takes about 1 GB; its voices read English, Spanish, French,
Italian, Portuguese and Hindi. The engine's
[docs/engines.md](https://github.com/BeardBourne/voice-companion-engine/blob/main/docs/engines.md)
says what each installs.

**On a Mac**, two optional steps:

- **Siri voices and the media keys.** `/vc setup`, once. The agent runs it with
  the plugin's `vc` command, which the plugin allows. It downloads PyObjC, about
  17 MB, into a private Python environment in `~/.voice-companion/venv`;
  `/vc setup --remove` deletes it. Without it the other voices work, the keys do
  not. The Siri voices themselves are downloaded in System Settings,
  Accessibility, Spoken Content, System Voice, Manage Voices.
- **A neural voice.** `/vc setup piper` installs
  [Piper](https://github.com/OHF-Voice/piper1-gpl) with one voice, Alba, for
  English (about 178 MB), and `/vc setup kokoro` installs
  [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) with one voice, Emma (about
  476 MB, macOS 14 or newer; its voices read English, Spanish, French, Italian,
  Portuguese and Hindi). `/vc voice add` brings more, one at a time (see
  [More voices](#more-voices)). Both need Apple silicon: on an Intel Mac or an
  older macOS the setup says so and installs nothing. Other languages keep the
  Mac's voices, and `--remove` deletes an engine.

The plugin carries its own copy of the speech engine, a separate project,
[voice-companion-engine](https://github.com/BeardBourne/voice-companion-engine),
so installing the plugin is enough. Claude Code is the only agent so far;
[docs/architecture.md](docs/architecture.md) shows where an adapter for another goes.

### On Windows

**Run the engine's installer once.** The plugin carries no Python: a Windows user runs `install.ps1` from a
checkout of [voice-companion-engine](https://github.com/BeardBourne/voice-companion-engine):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

It puts its own Python in `%VC_HOME%\python` (the default home is `%USERPROFILE%\.voice-companion`), the engine
in `%VC_HOME%\engine`, and the shared `vc` command in `%VC_HOME%\bin\vc.cmd`. It needs no administrator rights.
Windows's own voices read without setup. A neural voice is one command more: `/vc setup piper` adds Piper with
Alba; `/vc setup kokoro` adds Kokoro with Emma on 64-bit x86 Windows (about 437 MB to download and about 1 GB on
disk); `/vc voice add` brings any other voice, one at a time. The plugin's hooks and its `vc.cmd` use the
engine's Python (the private environment `vc setup` made, or that Python in `%VC_HOME%\python`) and never a
Store alias. Until it is there the hooks do nothing and a new session says so once; `vc doctor` names the Python
that is missing.

- **Claude Code** runs the plugin's hooks in Git Bash, which Claude Code uses on Windows when Git for Windows
  is installed; the hooks stay `sh "${CLAUDE_PLUGIN_ROOT}/bin/vc-hook" <name>`. From a terminal, run the
  plugin's `bin\vc.cmd` (or the shared `%VC_HOME%\bin\vc.cmd` once a session has recorded the plugin's folder).
- **Keys:** the hardware media keys stay with Windows's own media controls. Seven global shortcuts on
  Ctrl+Alt+Shift do the same and more: R Play/pause (twice quickly: Stop), Period Stop, Left and Right Previous
  and Next sentence (twice quickly: a paragraph), Up and Down Faster and Slower, V the voice off and on again.
  The engine's README has the table and the rules the shortcuts share with the media keys.
- **While another program uses the microphone**, speech stops and comes back about a second after it is free;
  the engine reads Windows's microphone privacy records and opens no microphone.
- **Codex:** `vc codex install` adds PowerShell hook commands (`commandWindows`) and writes the stable launcher
  `%VC_HOME%\codex\vc-hook.cmd`, which stays where it is across updates.
- **DeepSeek Harness:** `vc dsh install` writes the stable launcher `%VC_HOME%\dsh\vc-hook.cmd`, and the
  harness's plug-in starts it with `cmd.exe` (no `/bin/sh`). The plug-in's Stop answer, which Brief would use,
  travels on the same pipes.
- **Brief** is not on Windows yet: replies are read in full and `vc doctor` says so. The Quick Action is not
  on Windows yet either.

**What has been tested.** The engine's suite runs in GitHub Actions on Windows's runners (`windows-latest` with
Python 3.8 and 3.14, and Windows Server 2022 with Python 3.12). The add-on's suite (843 tests in 34 modules)
passed on a Windows 11 PC with a private home and no sound, with Git for Windows, Windows PowerShell 5.1 and
Python 3.12; the WSL tests (15) passed on WSL Ubuntu. Heard by ear on a Windows 11 and a Windows 10 PC:
Windows's own voices, in English and Japanese, and Piper. Not yet tried: a harness's reply by ear on Windows, a
signed-in Claude Code, Codex or DeepSeek Harness on Windows (their hooks were tried with a stand-in model), a real
microphone in use (on one PC a recording by a desktop program did not show in Windows's microphone privacy
records, so the pause may miss some programs), and WSL shutting down in the middle of a reading.

### Inside WSL

Claude Code or Codex can run as a Linux program inside WSL while Voice Companion is installed on Windows by
`install.ps1`. The add-on then runs its front end, state, locks, controller and voice on the Windows side, so a
WSL session shares the one voice with the Windows sessions. To set it up:

1. Install on Windows as above, so `%VC_HOME%\python\python.exe` and the engine are in the same Windows home.
2. Keep WSL interop on (it is on by default).
3. Inside WSL, install the plugin as usual (`/plugin install voice-companion --marketplace
   BeardBourne/voice-companion-for-agents`).

Each hook and each `vc` command inside WSL then starts the Windows `python.exe` directly with the Windows path
of the add-on's own script (through `wslpath`), passing the session's variables through `WSLENV`; no socket or
port is opened. `vc codex` and `vc dsh` stay in WSL, because the harnesses' hook files live in the WSL home; the
launchers they write cross to Windows at hook time. With interop off, `wslpath` or `cmd.exe` not reachable, no
Windows Python, or `VC_WSL_BRIDGE=off` in the WSL environment, the Linux add-on runs inside WSL exactly as on
Linux (with its own engine and voice setup there). [docs/wsl.md](docs/wsl.md) has the details.

**What has been tested.** The bridge's path and encoding translation and its choice of side are unit-tested
(`tests/test_wsl.py`, 15 tests, on macOS too) and ran on WSL Ubuntu. No one has yet heard a WSL session through
the Windows voice, and Brief inside WSL is not verified.

## What you hear

One ladder says how much of a turn you hear. `/vc more` and `/vc less` move one
rung, `/vc hear` with a name sets one (`/vc hear pings`, `replies`, `updates` or
`everything`, which is experimental; alone it says which is set), and `/vc` shows
where you are. Pick the rung that fits where you are, and change it whenever you
like.

| `/vc hear` | Rung (the setting `ladder`) | For | What you hear |
|---|---|---|---|
| `pings` | `ping` | being away from the screen | the first paragraph when a turn ends, and one line when something waits for you |
| `replies` | `final` | listening along now and then | the final reply |
| `updates` (the default) | `updates` | listening along, with the screen in view | the final reply, and the updates the agent writes between tool calls |
| `everything` (experimental) | `steps` | following every move | all that, and the steps the agent takes: true verbose |

No rung asks a model for anything, and the agent is told nothing. `/vc brief` is a
second setting, apart from the ladder: how a reply is read. Off, a reply is read in
full, as the agent wrote it. On, it is read in brief: the final reply you hear is a
short spoken version the agent writes of it, which costs one short extra exchange
with the agent per turn. At `ping` it waits, because a ping asks the agent for nothing.
The commands answer in those words, such as "You hear replies: the final reply of
each turn, read in full.", and the reader app's menu shows the two settings the
same way, as Agent Replies: How Much You Hear and How a Reply Is Read.
And you can turn on [Confirm](#confirm), which checks what you dictated before
the agent acts on it.

What Claude Code's own `/recap` shows is read too, as a final reply, and the voice
moves to that session, since you typed it there. Claude Code runs its own commands
without the agent and tells a plugin nothing of them, so a small process per session
watches the end of its transcript for them, and goes when the session ends. Other
commands of Claude Code itself can be read the same way: `/vc config read-commands
recap, context` adds `/context`, and `/vc config read-commands none` reads none.

### The agent's own words

The agent's own text is read as it wrote it, through the rules below, and the
conversation is what it would be without the plugin.

- **The final reply** is read whole, with no length cap; the keys skip and stop
  it. A reply that takes a minute or more to read says so first ("Final reply,
  about two minutes.") and, the first three times, adds "Press next twice to skip."
  A question in the desktop app's next-step box follows it, with the choices of
  its reply buttons (see [What waits for you](#what-waits-for-you)).
- **Updates** are what the agent writes before it runs a tool, all of it. A final
  reply drops updates that still wait.
- **Labels** say where you are: "Update." opens a run of updates, and "Final
  reply." opens a final reply that follows updates. They are said quieter and
  faster than the text, and a key never stops on one.

### Ping

When a turn ends you hear a short ping: who replied, the first paragraph of the
reply, and the question the reply ends on, if it asks one.

```text
Voice companion engine replied: the stream bug is fixed. All tests pass. Question: push it now?
```

The first sentence is always said, and the whole sentences after it in its
paragraph while the ping stays within about 50 words of it. A question at the end
comes with the sentences of its own paragraph that lead up to it, within the same
bound, so that "Want it?" says what it offers: "I can also write a short guide.
Question: Want it?". A question that is a paragraph of its own is said alone.

The name is the session's title, the one Claude Code shows (the name you gave it,
or the title Claude Code made for it), or its folder's name read as words. A turn
that ends on an error, such as a rate limit, says so: "Voice companion engine
stopped on an error." No update or step is read. Play, with nothing playing, reads
the whole reply that the last ping announced, with its question and the choices of
the reply buttons under it. The ping itself leaves the choices out: it is a short
reading between other readings, and they matter once you answer.

### Brief

The agent works as usual, and its reply stays on screen as it wrote it. When the
turn ends, Voice Companion asks the agent once for a spoken version: a few plain
sentences with no code, paths or lists, ending on one clear question when you must
decide something. That is what you hear, a few seconds after the reply. It counts
as a final reply, so Previous and Next reach it. Updates and steps are read as the
ladder says.

**Brief is not on Windows yet.** Its speak tool is a server the plugin's manifest starts with `sh`, outside the
hook shell, and there is no form of that command for all three systems yet. On Windows a reply is read in full,
and `vc doctor` says so.

- The Stop hook goes on with the turn once, and the agent hands its spoken version
  to a small speak tool and writes nothing else: one short exchange per turn stays
  in the conversation. The plugin allows that one call and changes none of your
  settings. The model has to call the tool when asked.
- A turn with no spoken version is read as written. A session connects its tool
  servers when it starts, so one that was open before the install has no speak
  tool: after two such turns in a row the voice says so once and reads replies as
  written; start a new session, or type `/vc brief on` to try again.
- A reply that is already a few plain sentences, and a reply in plan mode, are
  read as written, with nothing asked.
- When the turn ends on a question in the desktop app's next-step box with reply
  buttons, the agent is asked to end its spoken version on that question and say
  the buttons' choices in their own words. If it leaves them out, a line of them
  follows the spoken version at once, with nothing said between the two, also when
  the turn ends on an error after it (see below).

### What waits for you

On every rung, each thing that waits for you is one line, said at once and in
full: "Approval needed: stop the old controller." for a permission, "Question:
Which name?" for a question (its options stay on the screen), "A plan waits for
approval." for a plan. Such a line cuts an update or a step that is playing, after
the sentence being said, and waits for a final reply to finish. The update that led
up to the wait is not read after it, so the wait is the last thing you hear. No
setting turns prompt lines off.

The desktop app's next-step box can end a turn with a question and reply buttons
under it. That question blocks nothing, so it is read after the reply, unless the
reply asks it itself, and the buttons follow it, so you hear what a click would
answer without looking:

```text
Question: Should the voice read the button choices aloud? Choices: yes read them, or not now.
```

The choices are the buttons' words as the agent wrote them, the last after "or". A
comma inside one, or another mark the voice would say as a pause, is left out, so
that each choice sounds like one; words in brackets are said without the brackets.
A button that runs an action of the app, such as commit, is not said, and neither
is a single reply button, which would sound like the only answer, a button with
nothing to say, such as an emoji, nor buttons that would sound the same. Nor are
buttons that the voice has said already, in the reply or its question: what counts
is what you hear, so buttons written only in a table, a code block or a path, which
the voice leaves out or says as "this", are still said. With Brief on the agent
says them in its spoken version, or the line follows that at once; a ping stays
short, and Play reads them after the reply's question.

### Steps

At the rung of steps you hear what the agent is doing the moment it starts, a
little quieter than its text, at the same speed: "Running the tests." (the agent's own
description of a command), "Checking the queue rules." (the step of its task list
that began), "Reading.", "Editing.", "Searching the web for" and the query, "A
helper starts: explore the auth module.", "Finished.", "Failed.", "Still
working." after twenty quiet seconds (not after you stop a turn with Esc), and a
short, quiet sound when your message arrives. A step is said only when nothing more
important is playing and never waits: the newest wins, and the same words twice in
a row are said once. Only the main agent's steps are said. The full list is in
[docs/replies.md](docs/replies.md#steps). "Finished.", "Failed." and "Still
working." are on trial and may go.

The steps of a task list come from Claude Code's task tools, which are on by
default only for some Claude models. Other models, such as DeepSeek in the command
line and in VS Code, need them turned on: set `CLAUDE_CODE_ENABLE_TODO_TOOLS=1` in
the environment Claude Code starts in, or in the `env` of your Claude Code
settings; `/vc more` reminds you when it reaches the steps in a session that has
not. The desktop app's own task list is read without it.

### How code is read

Code is not read out character by character.

| Written | Spoken |
|---|---|
| `` `make test` `` | make test |
| `` `now_playing_title` `` | now playing title |
| `` `src/auth/session.py` `` | this |
| `https://github.com/vitest-dev/vitest/releases` | this |
| the session file (`` `src/auth/session.py` ``) | the session file |
| a code block after a sentence that introduces it | the sentence, then "Code on screen."; the code is skipped |
| a table that no sentence introduced | nothing: it is skipped |

A literal in code marks is read when it is plain words or a number; anything else
is "this", and several in a row are "these". A literal in brackets is not read.
The rules are the engine's; its
[rulebook](https://github.com/BeardBourne/voice-companion-engine/blob/main/docs/rulebook.md)
lists every kind, and [docs/replies.md](docs/replies.md) says how a reply is
picked out of a session.

### While you speak

Speech stops while a program records from your default microphone, as in a call
or the macOS dictation: what plays or is paused ends, what waits is dropped, and
nothing new is read until about a second after the microphone is free. A final
reply that came meanwhile is in the list, so Previous or Next reads it from its
start. No hold lasts longer than ten minutes, and there is no switch for it.

## Keys and commands

Type these in Claude Code. They run at once, without a model turn; only `setup`
and `voice add`, which download and take longer, run as a normal turn. Capitals and a full stop at the end do
not matter, so a dictated "/vc Less." works, and so does `vc` and one command
without the slash, such as `vc help`. A word that is no command, or a command with
words it does not take, gets one line that points to `/vc help`.

| Command | What it does |
|---|---|
| `/vc` | Show the state: what is read, and what is happening now. It says nothing aloud |
| `/vc help` | This list, and the media keys |
| `/vc more`, `/vc less` | Hear more or less of a turn, a step at a time: pings, replies, updates, everything (experimental); while the voice is off, this turns it on |
| `/vc hear [pings \| replies \| updates \| everything]` | Hear that much, by name (`everything` is experimental); alone, it says which is set and how a reply is read. Setting one turns the voice on when it is off, as `more` and `less` do. `/vc hear --json` gives both settings to a program, such as `{"hear": "updates", "brief": false}` |
| `/vc brief` | Turn Brief on or off: a reply is read in brief, the agent's short spoken version of it, or in full |
| `/vc confirm` | Turn Confirm on or off |
| `/vc on`, `/vc off` | The master switch. The first `/vc off` suggests `/vc hear pings` |
| `/vc stay` | The voice moves to this session and stays there, whatever you do elsewhere, with no turn of the agent |
| `/vc follow` | The voice follows you again: a message or an answer in a session brings it there |
| `/vc play`, `/vc pause`, `/vc stop` | Control the current reading; `stop` ends it and drops what waits, as a double press of the play/pause key does. While the voice is off, these and the two below say so |
| `/vc previous`, `/vc next` | What the keys below do, for a key of your own |
| `/vc keys [--session NAME]` | Which session the media keys act on. They act on the reading that sounds or is paused, and otherwise follow the last reading; `--session NAME` pins them to a session for whenever nothing else is read or paused, until that session has been quiet for an hour, `--last` lets them follow the last reading again, and alone it says which |
| `/vc voice [NAME]` | Use a voice; without a name, the voice each language gets |
| `/vc voice others [NAME]` | A voice of their own for other sessions' pings and lines, in that voice's language; alone, what they speak in each language that has one. `auto` gives every language the main session's voice again, `/vc voice others LANG auto` one language |
| `/vc voice catalogue [kokoro \| piper] [LANGUAGE]` | The voices you can add, with their size, page and terms, and which you have. Hear them first on [Piper's samples page](https://rhasspy.github.io/piper-samples/) and [Kokoro's demo](https://huggingface.co/spaces/hexgrad/Kokoro-TTS) |
| `/vc voice add ID` | Download one voice, and its engine first where it is missing; the agent says the size first (`--dry-run`). A voice whose terms are restricted or not known stops with its terms and its page, and is downloaded with `--yes` only after you agreed |
| `/vc voice remove ID` | Delete one voice; the settings that named it go back to automatic. The engine stays: `/vc setup NAME --remove` removes it |
| `/vc speed [NUMBER]` | How fast it speaks: `/vc speed 1.5x` is a multiple of the normal speed, `/vc speed 204` the normal speed in words a minute |
| `/vc faster`, `/vc slower` | Step the speed through 0.5, 0.6, 0.7, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75 and 2 times the normal speed |
| `/vc say TEXT` | Read any text aloud |
| `/vc test` | Speak one test sentence |
| `/vc setup [piper \| kokoro \| espeak \| quick-action]` | Add Siri voices and the media keys on a Mac (about 17 MB), an engine with one voice (Piper with Alba, about 178 MB on a Mac, 183 to 188 MB on Linux; Kokoro with Emma, about 476 MB on a Mac, 480 to 486 MB on Linux and about 437 MB on 64-bit x86 Windows; eSpeak NG on Linux, from your package manager), or the Services entry on a Mac. `/vc setup piper --remove` or `kokoro --remove` removes that engine again, sets every voice that was one of its back to automatic, and says how much disk that freed |
| `/vc doctor` | Check the installation, and list the sessions |

The speed is the speed of everything this plugin reads: replies, updates, steps, pings and
prompt lines, as well as what `/vc say` reads.

With the media keys set up, the keyboard works too.

| Media key | What it does |
|---|---|
| Play/pause | Pause or play |
| Play/pause, twice | Stop: end what plays and drop what waits |
| Previous | The sentence before this one, wherever in it you are |
| Previous, twice | Go back to the start of the paragraph before this one; from the first paragraph, to the last paragraph of the reply before it |
| Next | Skip to the next sentence; with nothing newer, say where things stand |
| Next, twice | Skip to the start of the next paragraph; from the last paragraph, to the next reply |

One press moves by a sentence, two quick presses by a paragraph, counted from where you were
before the first press. A single press acts at once: it never waits to see whether a second
one follows. To hear a sentence again from its start, press Previous once and then Next once.

Final replies (in Brief, spoken versions) make a list that Previous and Next walk
through. It is a plain playlist: the reply you go to plays, and the later ones
follow by themselves, in order, to the end of the list. Nothing remembers what was
playing when you pressed the key: it stops there, and a reply is read from its
start when the list comes to it. What was already waiting is said when the list
has played to its end, or when Next leaves its newest reply, and a reply nobody
has heard yet is read in its turn, as it would have been. Updates, steps, prompt
lines and pings play live and are never in the list: Next skips one and plays
what waits, and never goes back into a reply that was cut off before it. A
replay gives way to anything new: the sentence being
said finishes, the new reading plays, and the replay is over. Next, with nothing
playing and nothing newer, says where things stand: how long your session has
worked, its last step, what waits for you, and how the other sessions stand.
Sending a message stops whatever is still being read.

### Read anything, in any app

`~/.voice-companion/bin/vc` runs the same commands in a terminal; the first
session writes it. Before that, the plugin's own copy is
`~/.claude/plugins/cache/voice-companion/voice-companion/VERSION/bin/vc`, with the
version that `claude plugin list` shows. `vc` is not put on your `PATH`.
`vc say "text"`, `pbpaste | vc say` and `vc say --now` read any text with the same
rules and voices. To read a selection in any app, such as a reply in the desktop
app's Chat tab (which runs no hooks, so nothing reads it by itself), type
`/vc setup quick-action`. That adds "Read with Voice Companion" to the Services
menu of every app; give it a key in System Settings, Keyboard, Keyboard
Shortcuts, Services, Text. Voice Companion never sets the key for you, and
`/vc setup quick-action --remove` takes the entry away.

## Several sessions

A session's name says where it runs, so a ping tells you where to go: "Fix login bug in VS Code
replied", "in the terminal", "in the Claude app", or any other program by its own name. It is
found once a session, from the programs that started its hooks; where nothing tells, the name
is as it was.

One session has the voice, the main session: the session you last acted in. Your message moves it
there at once and silently, and the media keys follow; so does an answer you give
there to what waited for you (a permission, a question, a plan). Claude Code tells
a plugin nothing of which session is in front, so what you do there is the sign.
`/vc stay` moves the voice to its session and holds it there: messages and answers
elsewhere no longer move it, until `/vc stay` in another session moves the hold
there or `/vc follow`, typed anywhere, lets the voice follow you again. (`/vc here`
and `/vc free` are the old names of these two and still work.) A hold ends
by itself when its session ends. Messages that
Claude Code or another agent sends, such as the notice of a finished background
task, prompts that come back by themselves (a `/loop`, a timer or a scheduled task
when it fires), the first message of a session the desktop app starts or hands a
task to, and scripted runs never move it.

The other sessions ping through that one voice, so two sessions never talk over
each other: a ping when its turn ends, and the line of anything that waits for
you there, after its name ("Voice companion engine waits for you. Approval needed:
run the tests."). A ping cuts no reading: it comes at the next pause, after the
replies of the session you are in, and a reply of yours cuts a ping that is being
said, after its sentence. A session that finishes again before its ping is said is
announced once, with its newest reply, and past three pings they merge ("Two more
sessions finished."). A message you send stops what is
being read, but the line of something that still waits in another session is
said, by the session you typed in. Play, with nothing playing,
reads the reply the last ping announced, from whichever session it came from, without
adding it to this session's list. (A program that takes the Play key through the
engine's bridge is asked first, so it can read a selection instead.) When the voice comes to a session, its list
becomes that session's last ten replies, read from its transcript, so Previous and
Next go through its own replies, those it finished while you were elsewhere too.

Other sessions can speak in a voice of their own, one for each language, so you
hear at once that a line comes from elsewhere:

```text
/vc voice others piper:en_GB-cori-medium
/vc voice others
/vc voice others es auto
/vc voice others auto
```

Their pings, the lines of what waits there and the reply Play reads after a ping
then have that voice; the main session keeps yours. Any voice will do: one of
your Mac's, a Siri voice, or a Piper, Kokoro or eSpeak voice (`/vc voice en` lists
them). A voice is set for its own language, the only one it reads, and a language
with no voice of their own has the main session's. `/vc voice others` alone says
each language that has one; `auto`, the default, gives every language the main
session's voice again, and `/vc voice others es auto` gives it to one language.

`/vc doctor` lists the sessions and marks the main session. The voice is
released when its session ends, `/clear` and `/resume` keep it in the same window,
and a session that goes quiet for 24 hours loses it. While nobody has it, a session
that starts takes it, and so does your next message.

## Confirm

Confirm checks what you dictated before the agent acts on it. It is a switch, not
a rung: it works on any rung, with Brief or not, and with the voice off. It is off until you turn it
on with `/vc confirm`; type it again to turn it off.

With Confirm on, the agent restates each message you send in its own words and
ends with one short yes-or-no question of its own, such as "Shall I go ahead?",
whose yes means go ahead. It uses no tools and does no research until you answer,
and you answer as you would answer a person:

| You reply | What happens |
|---|---|
| Only words that confirm, such as `yes`, `go ahead` or `Yes, go ahead.` | The agent carries out the request it restated |
| Only words that decline, such as `no`, `cancel` or `never mind` | The request is dropped |
| Anything else | The agent judges it: a yes in other words is carried out; a change is restated again, even after a yes ("yes, but use baz"); a request about something else drops the one that waited and is a new message; a no is dropped |

The first two are settled at once by the plugin, the rest by the agent. A reply
settles at once when it is made only of the words of one list, in any order and as
often as you like, with `and` or the marks of dictation between them: capitals, a
full stop or a comma do not count. A word counts only whole, so `yesterday` is no
`yes`, and `go ahead and delete everything` is for the agent to judge. The lists are
settings, `confirm-words` and `decline-words` below; an empty one is the default
again. An empty Enter cannot answer, because an empty send does not reach the
plugin reliably; `y` can. A reply comes within the hour: a message sent later than
that after a restatement is a new message, read back in its turn.

A change that ends by saying to go ahead, such as "make it quux, all others I
agree, go ahead", is carried out as changed, with no second read-back. A new
message that says so itself, for example one that ends with "go ahead" or says
there is no need to confirm, is carried out at once. The agent passes on what it
judged with a small tool of the plugin, `unlock`, which runs without asking for
permission and lets its other tools run again. Only your own message can lead to
it: in a turn you did not start, such as a task notice or a scheduled wake-up,
the agent cannot release your request.

A plain yes or no to a question the agent asked you of its own accord is not read
back either. When the agent's last turn ended on a question for you, such as
"Shall I push the branch?" at the end of its reply, the question in the desktop
app's next-step box, or with Brief on the question its spoken version ends on, a
reply made only of the words that confirm is the answer: the agent takes it as its
answer and carries on, and asks which one if its question offered a choice. One made
only of the words that decline is a no, and the agent says so. Anything else, such
as "Yes, but use baz" or a new request, is a new message, read back as before. Only
the main agent's question from the turn just before counts, in the session where it
was asked: not a helper agent's, not one from an earlier turn, not one asked while
Confirm was off, and not the question that ends a read-back, which is answered as
above. The question must be the last sentence of the reply: after "Shall I add a
test? Let me know." a plain yes is read back. A command or a skill you type after it
passes it over, while a `/vc` line other than `/vc setup` and `/vc voice add` does not. While another
session's question that came since still waits for you, a question its turn ended
on or a permission it waits for, your plain yes may be meant for that one, so it is
read back; once you have answered that one, the plain yes counts again. It counts
however long you take, unlike a reply to a read-back, which comes within the hour:
the question stays on the screen and holds nothing back, so only the next turn,
turning Confirm off or the end of the session forgets it, or Confirm's clean-up two
weeks later. A question in a dialog is answered in the dialog.

A click on one of the reply buttons under the question in the desktop app's
next-step box answers it too. The click sends the button's words as your message,
such as "Yes, skip it" or "Keep themes later", and a message that is exactly those
words is not read back: the agent reads a short note that names the option you
picked and acts on it, whether it is a yes, a choice or a no; after a no it says so
in one short sentence. Capitals and the marks of dictation do not count, so typing
the words is the same as clicking: the plugin cannot tell the two apart, and either
way the option is your answer. Only two buttons whose words differ in marks alone,
such as "+1" and "-1", need the marks: a click sends them, and a typed "1" that
could be either is read back. A message that only starts with the words, or adds
words to them, such as "Yes, skip it and push", is a new message, read back as
before. The rest is as for a plain yes: only the main agent's question from the turn
just before, however long ago, and while a question another session asked you
since still waits, a click is read back as a plain yes is. A button that runs an
action of the app, such as commit, is no reply button.

- Confirm cannot tell dictation from typing, so it checks every message you type,
  in whichever session you type in. It leaves alone scripted runs such as
  `claude -p`, a helper agent's own work, any message that starts with a slash,
  such as a `/vc` command, and a `vc` command typed without it. A command or a
  skill you type while a request waits drops that request, so that its tools run;
  so does `/vc setup`, which the agent runs.
- While a request waits for your answer, every tool the main agent tries is
  refused, so nothing runs before you say yes; only `unlock`, and the tool search
  that loads it, run. Nothing you write is stored: only whether a request waits,
  what set it waiting, the turn, and when a turn ended on a question, with the
  words of the reply buttons under it, which the agent wrote.
- It needs the plugin's hooks. A session that was open when the plugin was
  installed or updated does not run them: type `/reload-plugins`, or start a new
  session. The `unlock` tool needs a new session: in a session that was open
  before this version, only replies the lists settle answer a restatement.

## Languages

Each reply is read by a voice of the language it is written in, found from the
text itself, on your machine. For every language Voice Companion picks the best
voice installed: a Siri voice first, then Premium, Enhanced and basic voices.
`/vc voice` shows the choice and says where a better voice would help; download
voices in System Settings, Accessibility, Spoken Content, System Voice, Manage
Voices. To choose one yourself, for every language or for one:

```text
/vc voice "Samantha (Enhanced)"
/vc config voice.ja "Kyoko (Enhanced)"
/vc voice auto
```

The words Voice Companion adds itself are English for now: the prompt lines, the
pings, the steps and the first-run line. Other languages come back in a later
round. The few phrases of the rules, such as "Table on screen.", also exist in
Japanese, Chinese, Korean, Spanish, French, German, Portuguese and Italian, and
the labels "Update." and "Final reply." in Japanese and Simplified Chinese.

### More voices

Piper and Kokoro have many more voices than the one a setup brings: Piper's
catalogue has about 190, in some 60 languages. Hear them first on
[Piper's samples page](https://rhasspy.github.io/piper-samples/) and
[Kokoro's demo](https://huggingface.co/spaces/hexgrad/Kokoro-TTS), then add the
ones you like, one at a time:

```text
/vc voice catalogue piper es
/vc voice add piper:es_ES-davefx-medium
/vc voice remove piper:es_ES-davefx-medium
```

The catalogue gives each voice's size, its page and its terms, and which you have.
`/vc voice add` downloads that voice alone, and its engine first where it is not
installed; the agent says the size before it starts. Voices are not part of Voice
Companion: you use each under its own licence, which its page gives. A voice whose
terms are restricted or not known stops with its terms and its page, and is
downloaded only after you agree. `/vc voice remove` deletes one voice and sets every
setting that named it back to automatic; the engine stays. `/vc voice` and the voice
menus list only the voices you have.

## Settings

The commands above set the ladder, Brief, Confirm, the voice and its speed. The
rest are in `~/.voice-companion/config.json`; `/vc config` lists them and
`/vc config NAME VALUE` changes one. It is not in `/vc help`, because these are for
a rare need, such as turning the media keys off.

| Setting | Default | Meaning |
|---|---|---|
| `ladder` | updates | How much of a turn is read: `ping`, `final`, `updates` or `steps` (experimental) |
| `brief` | off | How a reply is read: on, in brief (the agent gives a short spoken version of each final reply, which is what is read); off, in full |
| `confirm` | off | The agent restates each new message and waits for your answer before it acts |
| `confirm-words` | yes, y, go ahead, do it, go on, correct, right, you're right, you are right, you're correct, you are correct | With Confirm on, the replies that confirm a restated message at once, or say yes to a question the agent just asked, with commas between them: `/vc config confirm-words yes, sure, go ahead`. The list replaces the default, and `/vc config confirm-words ""` brings it back |
| `decline-words` | cancel, no, never mind | The replies that drop it at once, or say no, the same way |
| `read-commands` | recap | The commands of Claude Code itself whose output is read aloud, with commas between them: `/vc config read-commands recap, context`. `none` reads none, and `""` brings the default back |
| `voice` | auto | A voice name, an identifier or an engine voice such as `kokoro:bf_emma`, or `auto` |
| `voice.LANG` | auto | A voice for one language, for example `voice.ja` |
| `others-voice.LANG` | auto | The voice of other sessions' pings and lines in one language, for example `others-voice.es`, as `/vc voice others` sets it for its voice's language; `auto` is the main session's voice |
| `rate` | 204 | The normal speed in words per minute, 90 to 400 |
| `speed` | 1 | The multiple of the normal speed that the voice speaks at, 0.5 to 4, as `/vc speed 1.5x`, `/vc faster` and `/vc slower` set it. The voice gets the two together: 204 at 1.5 is 306 words per minute |
| `languages` | on | Read each reply with a voice of its own language |
| `media-keys` | on | The media keys control playback |
| `now-playing-title` | on | macOS Now Playing shows the first sentence being read |

Claude Code marks background and child sessions unattended, and the plugin stays
silent in them, because a scripted run has no listener. A background session a
person is actually reading can opt in: `/vc attended on` (or `VC_ATTENDED=1`)
makes this machine's sessions read from their next hook; `/vc attended off`
removes the opt-in.

Some behavior has no switch: a new message always stops what is still being read,
a typed `/vc` command always runs at once, the labels are always said, a
microphone in use always stops speech, and scripted runs such as `claude -p` are
never read, so their output stays exactly as it was. `VC_OFF=1` in the environment
Claude Code starts in keeps the plugin's hooks out of that run, as for a scripted
one; the `vc` command and the speak tool still speak.

## Privacy

- Everything happens on your machine. There is no server, account or API key,
  and nothing is downloaded unless you ask: PyObjC from pypi.org with `/vc setup`;
  with `/vc setup piper` or `/vc setup kokoro`, a Python runtime from github.com,
  speech packages from pypi.org (and github.com for Kokoro) and one voice from
  huggingface.co; with `/vc voice add`, that voice from huggingface.co. Piper's list
  of voices comes from huggingface.co when `/vc voice catalogue` or `/vc voice add`
  needs it, at most once an hour. `/vc setup espeak` downloads nothing.
- Replies are not kept. The list used for replay lives in memory and is gone
  when the session ends; when the voice comes to a session, the list is made again
  from that session's transcript. With Brief on, a reply waits on disk until its turn ends
  with the spoken version, which takes a few seconds, and goes then, at your next
  message in that session, or when the session ends.
- While a reading plays, its first sentence is its title in macOS Now Playing, as
  a song title would be. `/vc config now-playing-title off` shows only the name
  Voice Companion there.
- To stop while you dictate or talk, Voice Companion looks at whether a program is
  recording. It reads properties of the audio system, never opens a microphone,
  needs no permission and records nothing.
- `~/.voice-companion` holds your settings; which sessions exist, with their
  folder and title, and which has the voice; where each session stands (its name,
  whether it works, waits or is done, its last step and the line of what waits,
  never a reply), and the name of the program it runs in; counters and flags; a question that waits to be read at the end
  of a turn, with the words of the reply buttons under it, until your next message
  (after the turn's end it is only there to know that end if it comes twice);
  with Brief on, a reply until its spoken version comes, and whether that version
  ends on a question and leaves the reply buttons to be said after it, with the
  time of its call;
  digests of the prompts a timer, a loop or a new session was set to send, never
  their words; and, with Confirm on, which sessions wait for an answer, the id of
  the turn that asked, and when a session's last turn ended on a question, with
  the words of the reply buttons under it until your next message in that session
  or until the session ends, never what you wrote or the question the agent asked.
  For Codex and DeepSeek Harness, the first few words of a session's first prompt, to tell two sessions in
  one folder apart, until the session leaves the list; and with Brief on, a reply until its spoken version
  comes or 90 seconds pass.
  Files there are readable only by you.

## Codex

Voice Companion works with OpenAI's Codex too, as a first version tested with Codex 0.178.0: in its terminal
program, and through the app server that its desktop app and its VS Code extension run on. One install serves
Claude Code and Codex, with one voice and one list of sessions.

### Install for Codex

You need the add-on's folder and its `vc` command. With the Claude Code plugin installed you have both: `vc` is
`~/.voice-companion/bin/vc`. Without it, clone the repository and use its `bin/vc`:

```sh
git clone https://github.com/BeardBourne/voice-companion-for-agents
sh voice-companion-for-agents/bin/vc codex install
```

`vc codex install` writes Voice Companion's hooks into Codex's hooks file, `~/.codex/hooks.json`
(`$CODEX_HOME/hooks.json` if you set that), next to any hooks of your own, and says so.

**Codex runs the hooks only once you trust them.** Start `codex` in a terminal, with no `--profile`, and choose
"Trust all and continue" when it says "Hooks need review". Codex keeps that trust in the settings file the
session ran with: a session started with `--profile NAME` keeps its own, which the desktop app and VS Code do not
read, so trust them in a plain `codex` session, and once more in each profile you use.

Nothing can show whether Codex trusts the hooks before one of them runs: an entry in Codex's settings may be left
from other hooks that stood at the same place. So each hook that runs notes where its session runs, and `vc codex`,
`vc doctor` and the end of `vc codex install` say what is known, for example "Codex ran them in the terminal
(today 00:12). Not seen yet: the Codex app, VS Code." A run counts only after the hooks file was last written, and
a run in one place says nothing of another. Until one runs, they say how to trust them.

The hooks all name one launcher that stays in place, `~/.voice-companion/codex/vc-hook`, which finds the add-on
and runs it. So an update of the add-on, a `git pull` or Claude Code updating its plugin, asks for no new trust.
`vc codex install` again changes nothing that is in place; `vc codex remove` takes the hooks out and leaves yours.

Codex can also install the add-on as a plugin, since it reads Claude Code's plugin layout:

```sh
codex plugin marketplace add BeardBourne/voice-companion-for-agents
codex plugin add voice-companion@voice-companion
```

A plugin's hooks need trusting the same way, **and again after every update of the plugin**, since Codex trusts a
plugin as a whole. Where both are installed, the plugin's hooks stand down, so nothing is said twice.

### What works in Codex

- The final reply of each turn is read as in Claude Code: the same voice, the same levels (`vc hear`), keys and
  engine.
- Sessions: the voice follows the session you last wrote in, Codex or Claude Code, and the others ping. Codex gives
  a session no name, so it is called by its folder and where it runs: "Demo app, Codex in the terminal", "Demo
  app, Codex in VS Code", "Demo app in the Codex app". Two in one folder and one place are told apart by the first
  words of their first prompts: "Demo app, fix the login check, Codex in the terminal".
- A permission ("Approval needed: create the notes file.") and a question the agent puts to you ("Question:
  Which one should I keep?"), here or after the session's name elsewhere.
- The updates between tool calls, at `vc hear updates`, the default: the text Codex writes before a call. They are
  read from Codex's record of the session, whose format OpenAI does not promise to keep; when it cannot be read,
  nothing is said and nothing breaks.
- Brief (`vc brief on`): at the end of a turn Codex is asked once, through its Stop hook, for a short spoken
  version, which is read in place of the reply. No tool is needed for it. You see the request ("Blocked by hook")
  and the spoken version under the reply. A turn where no spoken version comes reads the reply in full.
- `codex exec` is a scripted run and is not read, as `claude -p` is not. `VC_ATTENDED=1` reads it.
- Codex often never says that an interactive session ended: it lives on in Codex's background server. Such a
  session reads as done, pings nothing, and leaves the list two hours after its last event, or a day after when it
  ended waiting for you. A turn you stop with Esc reads as done.

### Not yet in Codex

- The level everything (steps), Confirm, and `vc` commands typed in a Codex prompt: type `vc` in a terminal.
- The speak tool: Codex lists the plugin's tool server but does not start it.
- The first-run line, which names Claude Code's `/vc`.
- The desktop app and the VS Code extension were tried through Codex's app server on a test machine, not yet in
  the apps themselves.

## DeepSeek Harness

Voice Companion works with DeepSeek Harness too, DeepSeek's own coding agent, as a first version. It was tried
with DeepSeek Harness 0.2.1: on a test bench, in its web screen and its one-shot mode, with a stand-in model that
answers from a script, and in its desktop app with DeepSeek's own model, where the reply of a turn was read. One
install serves Claude Code, Codex and DeepSeek Harness, with one voice and one list of sessions.

### Install for DeepSeek Harness

You need the add-on's folder and its `vc` command, as [for Codex](#install-for-codex). Then:

```sh
sh voice-companion-for-agents/bin/vc dsh install
```

DeepSeek Harness runs no hook commands. So Voice Companion comes as a small plug-in that runs inside the harness
and hands its events to the add-on. `vc dsh install` puts that plug-in in the voice's folder,
`~/.voice-companion/dsh/plugin/`, and names it in the harness's own list of plug-ins for every profile,
`~/.dsh/cordis.patch.yml` (`$DSH_HOME/cordis.patch.yml` if you set that), between two marker lines, next to any
entries of your own. A file that is not a plain list is left as it is, and you are shown the lines to add. A
file of yours keeps its mode, a link is written where it points, and a file the command makes is for you alone.

The harness's desktop app and its web screen load the plug-in by themselves a few seconds later; if you hear
nothing, quit DeepSeek Harness and open it again. `vc dsh`, `vc doctor` and the end of `vc dsh install` say where
the harness has run it, for example "DeepSeek Harness ran it in the browser (today 14:20). Not seen yet: the
DeepSeek Harness app."

Two things to know before you install it:

- DeepSeek Harness asks for no trust before it loads a plug-in: the plug-in runs inside the harness, with your
  rights. It is one file you can read, `vc_agents/dsh/plugin/index.js`, and all it does is hand events to the
  add-on.
- DeepSeek Harness sends its model service the names of the plug-ins it has loaded, and this one is among them,
  as `voice-companion`. That is the harness's own doing, seen with version 0.2.1.

`vc dsh remove` takes the entry out and leaves yours. The plug-in and its launcher,
`~/.voice-companion/dsh/vc-hook`, stay where they are when the add-on updates; when an update changes the plug-in
itself, `vc doctor` says to type `vc dsh install` again.

### What works in DeepSeek Harness

- The final reply of each turn is read as in Claude Code: the same voice, the same levels (`vc hear`), keys and
  engine.
- Sessions: the voice follows the session you last wrote in, in any of the three agents, and the others ping. A
  session is called by its folder and where it runs: "Demo app in the DeepSeek Harness app", and "Demo app,
  DeepSeek Harness in the browser" for the web screen. Two in one folder and one place are told apart by the
  first words of their first prompts.
- A permission ("Approval needed: create the notes file.") when the harness shows its prompt, and a question the
  agent puts to you ("Question: Which one should I keep?"), here or after the session's name elsewhere. A
  permission that a rule decides at once is not said.
- The updates between tool calls, at `vc hear updates`, the default: the text the agent writes before a call.
- Brief (`vc brief on`): at the end of a turn the agent is asked once for a short spoken version, which is read
  in place of the reply. No tool is needed for it. On the harness's screen the finished turn then shows the
  spoken version as its answer, and the written reply is one click away, under "Completed in ...". A turn where
  no spoken version comes reads the reply in full.
- A turn you stop reads as done, and a reply Brief held for it is not read.
- Sessions of helper agents say nothing: their results come back to the session that started them, whose reply
  is read.
- The one-shot mode (`dsh headless`) and the profiles a program drives are scripted runs and are not read, as
  `claude -p` is not. `VC_ATTENDED=1` in the harness's environment reads them.

### Not yet in DeepSeek Harness

- The level everything (steps), Confirm, the speak tool, and `vc` commands typed in the harness's prompt: type
  `vc` in a terminal.
- Plan mode is not told apart, so Brief asks there too.
- With DeepSeek's own model and in the desktop app, only the reading of a turn's reply was tried so far.
  Permissions, questions, updates and Brief were tried on the test bench, whose web screen runs the same code as
  the desktop app.
- DeepSeek Harness is a preview that changes fast. Every part of the plug-in is written to say nothing rather
  than disturb the harness, so with a version that names its events differently you may hear less, or nothing,
  until the add-on follows.

## Troubleshooting

Start with `/vc doctor`. It checks Python, the voice, the state folder, whether
hooks are running in the session you are in, and which copy of the engine answers
the shared `vc` command.

- **A session is not read aloud.** `/vc` says why: another session has the voice,
  the one you last acted in, so this one only pings (`/vc stay` brings it); the master switch is
  off (`/vc on`); or hooks are not running here, as in a session that was open when
  the plugin was installed (type `/reload-plugins` or start a new session).
- **Nothing is read, and `/vc` says speech is held.** A program is using the
  microphone, and `/vc` names it. Speech comes back about a second after it stops.
- **Brief reads replies as written.** The session was open before the install,
  so it has no speak tool; `/vc` says so. Start a new session.
- **The agent calls an older speak tool, `mcp__voice-companion__speak`.** The
  Claude app still runs the speak server of an older setup for its Code tab. Voice
  Companion refuses that tool, but quit the Claude app fully (Cmd+Q) and open it
  again to remove it.
- **The agent refuses tools and asks whether to go ahead.** Confirm is on and a
  request waits for your answer. Say yes or no in your own words, or what to
  change; `/vc confirm` turns Confirm off.
- **You said yes, but the agent's tools stay refused.** The session was open
  before this version was installed, so it has no `unlock` tool: a reply made only
  of the words of the lists, such as `yes` or `go ahead`, still works, or start a
  new session.
- **A voice sounds robotic.** That language has only a basic voice. `/vc voice`
  shows it; download a better one in System Settings.
- **Kokoro is chosen but a Mac voice reads.** The engine failed and Voice Companion
  fell back, so you are never left in silence. `/vc` shows the last error.
- **The media keys do nothing.** Run `/vc setup`. Another app that is playing
  media, such as a browser tab, may hold the keys; macOS gives them to the app that
  played most recently.
- **`/vc` says another version is reading.** A controller started by another copy
  of the engine still holds this session. It leaves after the reading it is on, or
  `/vc stop` ends it at once.
- **It read something badly.** Please open an issue with the sentence as it was
  written and what you heard.

## Next to the reader

The standalone reader,
[voice-companion-engine](https://github.com/BeardBourne/voice-companion-engine), is
the same engine without Claude Code: it reads selected text in any app. It and this
plugin can be installed on one Mac, possibly at different versions of the engine.
They share `~/.voice-companion` (the settings, the voices, the private Python
environment and the Kokoro engine) and each keeps its own code. This plugin's copy
answers `~/.voice-companion/bin/vc`, the Quick Action and the media keys while the
plugin is installed, whichever of the two came first, and a Mac reader app, which
is not public yet, then talks to it too. The reader's own
copy answers on a Mac without the plugin, and again when the plugin is removed.
Inside Claude Code, `/vc`, the `vc` the agent runs and the hooks are always the
plugin's own. A copy never sends commands to a controller of another
version: it asks that one to finish its reading and leave, then starts its own
(`/vc stop` always works). `/vc doctor` says which copy answers, and removing one
leaves the other working.

## Uninstall

If you installed only this plugin, run these in a terminal. The first stops the
voice and its helpers; the second takes back the Services entry, if you added
one. Where `~/.voice-companion/bin/vc` does not exist, no session ever ran: skip
those two.

```sh
~/.voice-companion/bin/vc helpers stop
~/.voice-companion/bin/vc codex remove
~/.voice-companion/bin/vc setup quick-action --remove
claude plugin uninstall voice-companion@voice-companion
claude plugin marketplace remove voice-companion
rm -rf ~/.voice-companion
```

That stops what runs, uninstalls the plugin, removes its marketplace entry, and
deletes your settings, the private Python environment and the voices you set up.

If you also installed the standalone engine,
[voice-companion-engine](https://github.com/BeardBourne/voice-companion-engine),
it shares `~/.voice-companion`: run the first, third and fourth lines above, then
the engine's own `./install.sh --uninstall` in its folder, which its README
describes.

## Development

```sh
/usr/bin/python3 scripts/dev/run_tests.py --changed   # during work: the tests a change can affect
/usr/bin/python3 scripts/dev/run_tests.py        # before a release: every test, in parallel
/usr/bin/python3 scripts/preview.py --latest     # how your last reply renders, as text
/usr/bin/python3 scripts/dev/dry_run.py          # what the hooks read for one turn at each rung, with no sound
scripts/dev/install_local.sh                     # try the current commit as an installed plugin
claude plugin validate .
```

The runner is the engine's own `scripts/dev/run_tests.py`, the same file but for one
block that says where this repository's tests find what they import (the engine is
the copy in `vendor/`). It starts every test module in a process of its own, the
longest first by the times in `scripts/dev/test_durations.json`. `--changed` takes
the files changed since `origin/main` (or the base you name), committed or not,
picks the modules whose tests can reach one of them, and says what it picked and
why; a change it cannot map, such as a doc, a data file or the runner itself, runs
everything. A test module that starts a program or reads a file of the checkout
names what it reaches in `REACHES`. `--durations` and `--slowest N` say where the
time goes; `--save-durations` keeps the times after a module was split or grew.
Its header says the rest.

```text
vc_agents/          what this plugin adds to the engine: the ladder and Brief, the
                    prompt lines, pings, steps, Confirm, the vc command
  claude_code/      the Claude Code hooks, and the reading of a transcript
vendor/             the pinned copy of the engine; nobody edits it
hooks/  skills/vc/  hook registration, and the /vc command
tests/  docs/       unit tests and a sample corpus; how replies are read and how the pieces fit
```

The plugin reaches the engine's rules only through `voice_companion.prepare`, and
its Python package, `vc_agents`, never shadows the engine's `voice_companion`.
A plugin manager installs exactly one repository, so the engine is copied into
`vendor/` at a commit instead of being a dependency. Change the engine in its own
repository, then pin it again here:

```sh
scripts/release_engine.py ../voice-companion-engine           # pin the engine at its checkout's commit
scripts/release_engine.py --check ../voice-companion-engine   # fails when vendor/ differs from the record
```

The demo video is made by `scripts/dev/make_demo.py` and
`scripts/dev/demo_video.swift` from the real renderer and the Kokoro voice. To
release, raise `version` in `.claude-plugin/plugin.json` and describe the change in
`CHANGELOG.md`; Claude Code offers an update only when that version changes.
[docs/architecture.md](docs/architecture.md) describes the layers.

## License

[MIT](LICENSE)
