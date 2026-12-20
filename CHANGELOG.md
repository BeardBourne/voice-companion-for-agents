# Changelog

## 0.3.0

2026-12-20. To update: `claude plugin marketplace update voice-companion`, then `claude plugin update
voice-companion@voice-companion`, and start a new session.

### Voice Companion on Windows, and inside WSL

Engine f8e707c, protocol 12, as before.

- The add-on runs on Windows. The engine's installer (`install.ps1`) brings Python 3.12 and the engine, and the
  plugin's launchers, hooks and `vc` command use that Python and never the Microsoft Store alias. Claude Code
  runs the hooks in Git Bash; `vc codex install` writes PowerShell hook commands (`commandWindows`) and a stable
  launcher, and `vc dsh install` a stable launcher that DeepSeek Harness starts with `cmd.exe`. A harness hook
  that times out ends its whole process tree.
- Reading on Windows works as on the Mac: Windows's own voices read by default, one PowerShell voice worker
  makes the next sentence while the current one plays, and a reading follows the default playback output.
  `/vc setup piper` and `/vc setup kokoro` work on 64-bit x86 Windows. Seven global shortcuts on Ctrl+Alt+Shift
  take the place of the media keys, which stay with Windows's own media controls; speech pauses while another
  program uses the microphone, read from Windows's microphone privacy records.
- Inside WSL, a hook or `vc` command hands off to the Windows install (the Windows Python and home, found through
  WSL's interop), so a WSL session shares the one voice with the Windows sessions; the state, locks, controller
  and voice stay on the Windows side. `vc codex` and `vc dsh` stay in WSL, where the harnesses' hook files are.
  With interop off or no Windows Python, the Linux add-on runs inside WSL as before. See `docs/wsl.md`.
- Not on Windows yet: Brief (replies are read in full) and the Quick Action.
- Heard by ear on a Windows 11 and a Windows 10 PC: Windows's own voices, in English and Japanese, and Piper.
  Not yet tried on Windows: a harness's reply by ear (each harness's hooks handed one to a stand-in voice, with a
  stand-in model and no sign-in), signing in to Claude Code, Codex and DeepSeek Harness, and a real microphone in
  use. On one PC a recording by a desktop program did not show in Windows's microphone privacy records, so the
  pause may miss some programs.

### A microphone you overrode does not stop speech again

- When you start speech with a key while a microphone is in use (Previous, or Play on a reply kept unheard),
  speech wins as before, and now that use of the microphone does not stop speech again while it goes on. Before,
  a busy machine could take it for a new use and cut off the reading you had started. A use that begins after the
  microphone is free stops speech as ever.

## 0.2.12

2026-12-18. To update: `claude plugin marketplace update voice-companion`, then `claude plugin update
voice-companion@voice-companion`, and start a new session.

### /recap is read aloud

Engine f89347d, protocol 12, as before.

- What Claude Code's own `/recap` shows is read as a final reply, in the session where it was typed, which the voice
  moves to. Claude Code runs its own commands without a hook, so a small process per session watches the end of its
  transcript for them; it starts with the session or its next prompt, and goes when the session ends.
- The setting `read-commands` names the commands read this way, `recap` by default: `/vc config read-commands
  recap, context` adds `/context`, and `none` reads none.

## 0.2.11

2026-12-18. To update: `claude plugin marketplace update voice-companion`, then `claude plugin update
voice-companion@voice-companion`, and start a new session.

### A page read aloud no longer swallows a reply

Engine f89347d, protocol 12: a reading that a reader app starts leaves the list when it ends, and the reader apps of
this release refuse an older engine and say to update it.

- A page, a selection or a `vc say` text that is read aloud used to sit in the queue of the session that has the
  voice. A reply of that session that came meanwhile waited behind it without a sound, and stopping the page dropped
  the reply with it: Previous then went to the reply before. Such a reading now plays in a session of its own.
- What comes while it sounds gives the arrival sound, once, and is read when the page finishes, is paused or is
  stopped. It is in its own session's list, where Previous reaches it.
- A page, a selection or a `vc say` text is one-time. When it has finished or was stopped it is gone from the list:
  to hear it again, select it and play again. While it sounds the keys act on it, and afterwards they are with the
  session they were with before.

## 0.2.10

2026-12-18. To update: `claude plugin marketplace update voice-companion`, then `claude plugin update
voice-companion@voice-companion`, and start a new session.

### Reading tweaks: a dash pauses, and the end-of-turn question and choices announce clearly

Engine 846506a, protocol 11 as before.

- A dash with spaces around it, between two parts of a sentence (an em or en dash, or `--`), is read with a clear
  pause of its own, not only the comma it also becomes. A dash that is a range, a hyphen before a figure, or an
  attribution after a stop is unchanged.
- The label of the wrap-up question and of its choices ("Question:", "Choices:") is said with a longer beat after it,
  so the announcement stands clear of the words that follow. The lines shown on screen are unchanged.

## 0.2.9

2026-12-17. To update: `claude plugin marketplace update voice-companion`, then `claude plugin update
voice-companion@voice-companion`, and start a new session.

### Kokoro's voices load again

Engine 0fcd9a7, protocol 11 as before.

- In 0.2.7 and 0.2.8 no Kokoro voice loaded. A reading that should have had one was given in another voice, the
  log said `module 'catalogue' has no attribute 'create'`, and a new install of Kokoro (`vc setup kokoro`, or
  `vc voice add` where Kokoro is not there yet) failed at the engine's first test. The engine's own list of the
  voices that can be added, a file named `catalogue.py` beside the voice's server, was taken for a package of the
  same name that Kokoro's English needs. A voice's server no longer looks for modules in its own folder, whatever
  a model's packages are called.
- Nothing else is needed after the update: the next reading in a Kokoro voice has that voice again. Piper, the
  Mac's voices and eSpeak were not affected.

### DeepSeek Harness, a first version

- `vc dsh install` sets Voice Companion up in DeepSeek Harness, DeepSeek's own coding agent. The harness runs no
  hook commands, so a small plug-in runs inside it and hands its events to the add-on: the command puts the
  plug-in in `~/.voice-companion/dsh/plugin/` and names it in the harness's list of plug-ins for every profile,
  `~/.dsh/cordis.patch.yml`, between two marker lines, next to your own entries. `vc dsh remove` takes it out,
  and `vc dsh` and `vc doctor` say where the harness has run it.
- What is heard is what Codex's version gives: the final reply of each turn, the updates between tool calls, a
  permission when the harness shows its prompt, a question the agent puts to you, pings from sessions that do not
  have the voice, and Brief, for which the agent is asked once at the end of a turn for a spoken version. A
  session is called by its folder and where it runs: "Demo app in the DeepSeek Harness app", "Demo app, DeepSeek
  Harness in the browser".
- With Brief on, the harness's screen shows the spoken version as the turn's answer, and the written reply is
  one click away, under "Completed in ...".
- A patch file the command makes is for you alone; a file of yours keeps its mode, and one that is a link is
  written where it points. A file that cannot be written is said and left as it is.
- Tried with DeepSeek Harness 0.2.1: on a test bench, in its web screen and its one-shot mode, with a stand-in
  model, and in its desktop app with DeepSeek's own model, where the reply of a turn was read and the running app
  loaded the plug-in by itself. Permissions, questions, updates and Brief were tried on the bench only.

## 0.2.8

2026-12-17. To update: `claude plugin marketplace update voice-companion`, then `claude plugin update
voice-companion@voice-companion`, and start a new session.

### `/vc on` always answers, and the voice menu opens sooner

Engine 1befd2f, protocol 11 as before.

- `/vc on`, and `/vc more` and `/vc less` where they turn the voice on, always say what they did and never leave the
  voice off. Where playback was slow to answer, as a new controller is while it lists the voices on a busy machine,
  the command could end with nothing printed. It now waits up to 6 seconds, then turns the switch on itself and says
  `Voice Companion is on. Playback did not answer in time, so you may not hear "VC on."`.
- `/vc play`, `pause`, `stop`, `previous` and `next` say `Playback did not answer in time. Try again in a moment.`
  where they ended with an error, and `/vc next` that has to start a controller waits for its first answer.
- The lists of the Mac's voices are kept between starts, in `~/.voice-companion/system-voices.json`: the list a
  voice menu reads (`vc voice --json`) takes 0.14 s where it took 1.0 s, and a new session's first reading begins
  about 0.6 s sooner. A voice downloaded or removed in System Settings is still seen by the next command at once
  and by a session that is reading within 15 seconds. No list is kept longer than ten minutes.
- A dictation that was in use before a session's first reading no longer holds that reading as if a person were
  dictating when the controller took seconds to prepare it: the microphone's first look counts the time spent
  looking.

### For development

- The tests run with the engine's runner: a pool of processes that takes the modules the longest first,
  `--durations`, `--slowest N`, and `--changed [BASE]`, which runs only the modules a change can affect.

## 0.2.7

2026-12-17. To update: `claude plugin marketplace update voice-companion`, then `claude plugin update
voice-companion@voice-companion`, and start a new session.

### Voices one at a time

Engine 32b2d39, protocol 11: the list of voices a menu reads changed, and the reader apps of this release refuse
an older engine and say to update it.

- Voice Companion ships no engine and no voice. `/vc setup piper` downloads Piper with one voice, Alba, for
  English: about 178 MB on a Mac and 183 to 188 MB on Linux, where it was about 309 MB with three voices.
  `/vc setup kokoro` downloads Kokoro with one voice, Emma: about 476 MB on a Mac and 480 to 486 MB on Linux.
- `/vc voice catalogue [kokoro|piper] [LANGUAGE]` lists the voices you can add, with their size, page and terms,
  and which you have. Hear them first on Piper's samples page and Kokoro's demo; the README links both.
- `/vc voice add ID` downloads one voice, and its engine first where it is missing. Like `/vc setup` it runs as
  a turn of the agent, which says the size first; a voice whose terms are restricted or not known stops with its
  terms and its page, and is downloaded only after you agree. `/vc voice remove ID` deletes one voice and sets
  every setting that named it back to automatic; the engine stays.
- `/vc voice` and the reader app's menus list only the voices you have. An engine installed before keeps the voices
  it has; on an installed engine `/vc setup` adds no voice, `/vc voice add` does. On a new Piper, Spanish needs
  `/vc voice add piper:es_ES-davefx-medium` (63 MB).

### The other sessions' voice, per language

- The other sessions have a voice per language, as the main session has. `/vc voice others NAME` sets it for that
  voice's language; `/vc voice others` alone says each language that has one; `/vc voice others auto` gives every
  language the main session's voice again, and `/vc voice others LANG auto` one language. Before, one voice read
  the lines of its own language, and every other language had the main session's voice. A voice set before
  becomes the entry of its language, and the setting is `others-voice.LANG`.

### Codex: what ran, not what the settings seem to say

- `vc codex`, `vc doctor` and `vc codex install` no longer say that Codex trusts the hooks because its settings
  hold trust entries at their places: those may be left from other hooks, as on a first real install, where
  `vc codex install` said "Codex trusts them already." and Codex had not. Each hook that runs now notes where its
  session runs, at most once a minute for each place, and the three commands say what is known: "Codex ran them in
  the terminal (today 00:12). Not seen yet: the Codex app, VS Code." A run counts only after the hooks file was
  last written. Until one runs, they say how to trust the hooks (in a plain `codex`, then once more in each
  profile) and that nothing can be seen before.
- For a Codex plugin of the add-on they say the same of its hooks at the plugin's version.

## 0.2.6

2026-12-17. To update: `claude plugin marketplace update voice-companion`, then `claude plugin update
voice-companion@voice-companion`, and start a new session.

### Codex, and where a session runs

- OpenAI's Codex is read aloud too, as a first version tested with Codex 0.178.0: the final reply of each turn,
  a permission or a question as it opens, the updates between tool calls, and Brief, for which Codex is asked
  through its Stop hook. The voice follows the Codex or Claude Code session you last wrote in, and the others ping.
- `vc codex install` writes the hooks into Codex's hooks file through a launcher that stays in place, so an update
  of the add-on asks Codex for no new trust; `vc codex remove` takes them out, and `vc codex` and `vc doctor` say
  whether Codex trusts them. Codex can also install the add-on as a plugin, whose hooks need trusting again after
  every update; where both are installed, the plugin's hooks stand down.
- A session's name says where it runs: "Fix login bug in VS Code", "in the terminal", "in the Claude app", or a
  program's own name. A Codex session is called by its folder and the place: "Demo app, Codex in the terminal".
- `codex exec` is a scripted run and is not read, as `claude -p` is not.

## 0.2.5

2026-12-17. To update: `claude plugin marketplace update voice-companion`, then `claude plugin update
voice-companion@voice-companion`, and start a new session.

### How much you hear and how a reply is read, named apart

Engine 1c78141, protocol 10 as before.

- `/vc hear` and `/vc` name the two settings apart, in the words of the reader app's menu: how much you hear
  (pings only, replies, replies and updates, everything) and how a reply is read (in full, or in brief, which
  is the agent's short spoken version of it). The commands are the ones you know: `hear`, `more`, `less` and
  `brief`.
- The level `everything` is marked experimental wherever it is named.
- `vc hear --json` gives both settings to a program. The reader apps use it for their Agent Replies menu.

## 0.2.4

2026-12-16. To update: `claude plugin marketplace update voice-companion`, then `claude plugin update
voice-companion@voice-companion`, and start a new session.

### The main session, the licences before a download, and a voice removed again

Engine 1c78141, protocol 10 as before.

- The session the voice is with is the main session; every other one is one of the other sessions. `/vc doctor`
  marks the main session and names it on a line of its own, where it said "voice owner". `/vc voice` and
  `/vc voice others` say "the main session's voice" where they said "the same voice", and `/vc voice others
  auto` gives the other sessions the main session's voice.
- `/vc setup piper` and `/vc setup kokoro` say, before they download anything, that the voice is not part of
  Voice Companion and that you use it under its own licences, then what is downloaded, from where and under
  which licence, with the address of the full list.
- `/vc setup piper --remove` and `/vc setup kokoro --remove` remove that voice and nothing else: a reading in
  it ends as a skip ends it, its server stops, its folder goes, every setting that named one of its voices goes
  back to automatic, and it says how much disk that freed.
- `vc voice --json` also gives the voice of the other sessions, for a menu such as the reader app's.

### Piper offers Alba, Cori and Davefx

- `/vc setup piper` downloads three voices, about 309 MB instead of 435 MB, and Piper takes about 0.6 GB of
  disk instead of 0.7 GB. Lessac is offered no more, because its recordings are licensed for research only, and
  neither is Claude, whose recordings cannot be traced to their source.
- Alba reads an English text when Piper chooses the voice; it was Lessac. Davefx reads a Spanish text; it was
  Claude. Where Lessac or Claude is already on the machine and a setting names it, it reads on as before, and
  nothing deletes their files.

### On Linux, a screen recorder no longer stops the voice

- A program that records what plays, such as GNOME's screen recorder with the system's sound or `parec` on
  the monitor, no longer holds the voice back as a microphone in use does: a reading stopped the moment such a
  recording began. A program that records from a microphone holds the voice as before.

## 0.2.3

2026-12-16. To update: `claude plugin marketplace update voice-companion`, then `claude plugin update
voice-companion@voice-companion`, and start a new session.

### Hear and Sessions after a move, and a menu of voices

Engine 168f37a, protocol 10 as before.

- The plugin records its folder on the first prompt as well, when the folder it had recorded is gone.
  It was recorded only when a session started, so after an update or a move, until the next session,
  `vc hear` was not a command and the reader app showed no Hear or Sessions menu.
- `vc voice --json` lists the voices of each language for a menu: the one in use, the setting that
  chose it, the installed voices, and the Kokoro and Piper voices that are installed or could be.
- A voice downloaded while the voice runs is used from the next reading, with no restart.
- Slow speeds are as slow as they ask. Apple's voices had read 0.75× at about 0.9×.
- `vc faster` and `vc slower` step through 0.5, 0.6, 0.7, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75 and 2.

## 0.2.2

2026-12-15. To update: `claude plugin marketplace update voice-companion`, then `claude plugin update
voice-companion@voice-companion`, and start a new session.

### What a newcomer meets on Linux

Engine d68cfe6. A stranger installed the plugin on a plain Ubuntu, following only the README, and
wrote down where they tripped.

- The first session's line is chosen by platform. On Linux it names no Siri voices and no
  `xcode-select`, and with no voice installed it says so and names the command that installs one.
- A voice setup checks that sound can be played before it downloads anything, says what to install
  where it cannot, and a try that failed keeps what it had downloaded.
- `vc say`, `vc test` and `vc doctor` say so when nothing can be read. `vc doctor` shows a speech
  that failed as a problem, and says which version is the plugin's and which the engine copy's.
- Where `vc` is on no PATH, a message that names a `vc` command gives its full path.
- `vc setup reader` says that the reader app is not public yet, and prints no address.
- `vc helpers stop` stops everything that runs, for an uninstall.

### The keys of a reader app

The engine's bridge has protocol number 10. A Play that a reader app sends is not asked back to it;
a sentence the app hands over may begin a paragraph, with the pause a reply has there; and no press
of Previous or Next leaves a text the app is reading. The reader app needs this version of the voice.
Nothing changes in how this plugin reads an agent's replies.

## 0.2.1

2026-12-14. To update: `claude plugin marketplace update voice-companion`, then `claude plugin update
voice-companion@voice-companion`, and start a new session.

### The reader app names a table instead of reading it

Engine 17c0736. In a reply the voice says "Table on screen." where a table stands and reads none of
its cells. The reader app read every cell of every table it met. The engine's bridge now takes a
label in place of a sentence's text and says it as it does in a reply, and tells the app when the
voice comes to it, so that the app can show which table is meant. The bridge's protocol number is 9;
the app goes on working with number 8 and reads a table by its rows there. Nothing changes in how
this plugin reads an agent's replies.

## 0.2.0

The second release, 2026-12-14. Claude Code keeps the copy of a plugin it has for as long as the
version is the same, so nothing below reached a Mac that had 0.1.0 until this number changed. To
update: `claude plugin marketplace update voice-companion`, then `claude plugin update
voice-companion@voice-companion`, and start a new session.

### This plugin's copy of the engine answers beside the standalone reader's

Engine 0bad852. Where the reader app was installed before the plugin, the shared command
`~/.voice-companion/bin/vc` ran the reader's own copy of the engine, so the app saw none of the
plugin's commands: no Hear, no Sessions, and two copies doing the speaking. Now the plugin's copy
answers while the plugin is installed, whichever of the two came first, and the reader's own copy
only on a Mac without the plugin (the owner's decision, 2026-12-14). The script's number is 2.

### The engine copy: what a review of one voice at a time found

- A paused reading stays within reach of the keys. A pause lets the voice go, and when another
  session had spoken meanwhile, Play no longer found the paused reading and the state said "Ready."
  With nothing sounding the keys now act on the reading that was paused last.
- A reply that waited for the voice no longer starts in the moment in which you take the voice
  (reading a selection, `vc say --now`), to be cut off after a word and lost. It is said after
  your reading.
- The sound for the end of a text is not played over another session's voice.
- `/vc on` while the voice is on interrupts nothing, and `/vc on` said while "VC off." is still
  heard leaves the voice on.
- The state is told to a front end whenever any part of it changes, and a reply that is about to
  start is no longer shown as waiting for a moment.
- On Linux the keys follow the same rule as on the Mac. `/vc keys` says what the keys act on.
- `/vc speed 1.5` and `/vc speed 1,5x` work, and a broken `speed` in the settings file reads as 1.

### `/vc hear` takes its four words in any case, and says them when it refuses

`/vc hear Pings` works. A word it does not take, such as `final` or `steps` (the names the setting
`ladder` has), is answered with the four it takes: pings, replies, updates or everything.

### The README and the skill say what a pin of the keys is, and the speed is in the table of settings

The keys act on the reading that sounds or is paused, whichever session it is in. `/vc keys --session`
pins them to a session for whenever nothing else is read or paused, until that session has been quiet
for an hour. The table of settings has `speed`, the multiple that `/vc faster` and `/vc slower` move,
beside `rate`, the normal speed.

### The tests stop what they start

A full run of the tests left controllers behind, one for each session a test had started through a
hook or the command. Each test now stops them, and the stand-in for a controller leaves when its
test is gone.

### The skill and the README list `/vc setup reader`

`/vc setup reader` is in the skill's argument hint and its list of setup commands and in the README's
table of commands, beside `quick-action`: on a Mac it installs the app that reads what you select,
from a repository that is private for now, so it needs your own git access.

### The engine copy plays the end sound when asked, starts the key helper at a hello, and installs the Mac app

Engine 7100682: the reader bridge no longer plays the sound for the end of a text when it
writes `finished`, since a front end may send the next `read` at once; the front end asks
for it with `cue` and the name `end`, and the bridge's `hello` lists the cue names it takes.
A `hello` that names `keys` starts the key helper, which only the first reading started
before, so the keys are caught after a login too; on Linux the shared MPRIS player stays
without a controller. `vc setup reader` installs the Mac app that reads what you select.
The protocol number is 8, so a controller of the copy before is asked to retire at the
next reading.

### The engine copy says "these files", not "this files"

Engine c9b7f4a: a run of literals beside a plural noun — "the files `a`
and `b`" — is said with "these", as the singular says "this file".

### The demonstrative takes the noun in every language

Engine a2cb994: "the file `x`" is "this file", ファイル `x` is このファイル,
and Spanish and Chinese keep their este archivo and 这个文件, each language
with its own word from the rulebook.

### A reply too short to tell is read in the session's language

Engine d5d6199: text with no word or letter of any language — "Listo.",
"3.5" — is read in the language the session was last in, instead of English.
A reply that holds any evidence of its own keeps it; English never moves.

### A hash with one letter-figure change is left out too

The engine pinned at 29a45e1 reads a token of seven or more hex characters
with both a letter and a figure as an address is read: left out, "this".

### The engine copy keeps Japanese on the basic Kyoko

The engine pinned at 652a8da puts the basic Kyoko ahead of the Siri and
Enhanced voices for Japanese, chosen by the owner's ear: by ear they say
English words less clearly, and agent replies are full of them.

### The skill and the README say what the keys do now

One press of Previous or Next moves a sentence, and two quick presses move a paragraph, as the engine says: the
skill said a reply, and the README's table said the next reply for Next twice. The skill also has a line for
`vc keys`, which pins the media keys to a session.

### `vc hear`: what you hear, by name

`vc more` and `vc less` move along four rungs one at a time. `vc hear` says which is set, and
`vc hear pings`, `replies`, `updates` or `everything` sets it by name: the four words are the four rungs in
that order (the setting `ladder` keeps its values, ping, final, updates and steps). The lines that `vc`, `vc more`,
`vc less` and `vc doctor` print use the four names, such as "Hear replies: only the final reply is read.", and
`vc off` suggests `vc hear pings`. `more` and `less` work as before, and so does a `hear` that sets a rung while the
voice is off: it turns the voice on, as they do.

### `vc stay` and `vc follow`

`vc here` (the voice moves to this session and stays) and `vc free` (the voice follows the user again) are
named `vc stay` and `vc follow`, in the help, the messages and hints that name them, the README, the skill
and the docs. The old words keep working, typed or dictated, and are no longer listed in `vc help`. The
skill's hint names `vc keys`, which the engine copy lists now.

### Faster and slower reach the agent's replies

The hooks gave every voice the plain setting `rate`, so `vc speed 1.5x`, `vc faster` and `vc slower` changed
what `vc say` reads and nothing an agent says. Every place that chooses the speed of something spoken takes it
from the engine's `state.speech_rate(config)` now, the normal speed times the multiple: the final replies,
updates, steps, pings and prompt lines, the heartbeat, the controller a hook starts, the line handed over when
the voice moves, the list of a session's replies, the preview script, and the estimate of how long a reply
takes that its label says. A language's own speed (`rate.es`) still applies on top of it.

### The engine copy reads plain literals as they stand in every language

The engine copy is the engine's version where "make test" is said as it stands in
a Spanish, Japanese or Chinese reply, the voice lending its accent; only what a
voice cannot say is "this". The Japanese katakana table left.

### The engine copy says 这里 and 这两个目录

The engine copy is the engine's version where a place or a number after a
Chinese placeholder is said naturally (这个里 is 这里, 这些两个目录 is 这两个目录),
spaces between Chinese characters left by a Latin literal go, and これ内の is
ここの in Japanese.

### The engine copy cuts long sentences the engine's own way

The engine copy is the engine's version where Piper and eSpeak NG make parts
of 400 characters and Kokoro parts of 220 (was 220 for every engine), and a
part under 40 rides with its neighbour: fewer audible joins.

### The engine copy keeps the short pauses as commas

The engine copy is the engine's version where a pause under 400 ms with no mark
beside it becomes a comma for Piper and Kokoro, so the pause after a left-out
piece is heard on every engine; 400 ms and up stays inserted silence.

### The engine copy says "minus" in English, and its checks run

The engine copy is the engine's version where English prose says "minus" before
a negative figure ("minus 6.4 percent"), as the other languages already did;
its invariants run in its own tests on every push.

### The plugin's own words follow the session's language

- Every fixed line Voice Companion says — "Approval needed:", "Question:",
  the step words, "Still working.", the ping lines — was English in every
  session. The reply hook remembers the language of what it reads, and each
  hook adopts it at its start, so a Japanese session hears 許可が必要です and a
  Spanish one Aprobación necesaria... (the word lists of the engine's default
  theme, shipped as data earlier and now used). A language without a list
  keeps English, as before.
- The engine at the new pin checks the module language against the lists, so
  an untranslated language never raises.

### Brief asks for sentences, a reason and one closing question

- The request to the agent said "a few conversational sentences... about 100
  words" at once, which pulls against itself: 100 words in a few sentences makes
  sentences of 20 to 33 words, and Japanese and Chinese have no word count. It
  asks now for the reply's language, at most six short sentences, outcome first,
  one idea each, things named by what they do, and the one closing question. It
  is 11 characters longer than before, still under 500 in all.
- The choices line says the reply language's own word for "or" and to say
  nothing after the last choice.

### The engine copy says a bracket with a figure and a word

The engine copy is the engine's version where "(48 of 50)" is said as a comma
clause instead of being left out; a bare figure or words alone still go.

### The engine copy says "este archivo" in Spanish

The engine copy is the engine's version where a Spanish article and its noun
before a left-out literal say the demonstrative, with no "esto": «Edita el
archivo `config.json`» is "Edita este archivo". Without an article nothing
changes.

### The keys move by a paragraph with two presses

The engine copy is the engine's version where Previous is always the sentence
before this one, and two quick presses of Previous or Next move by a paragraph
(from its start, across replies). Only the 0.25 s double press is timing.

### Walking back with the Previous key is a sentence at a time again

The engine copy is the engine's version where two presses within 0.25 s (was 0.45)
are the double press that moves by a reply; ordinary walking-tempo taps each move
a sentence, across paragraphs included.

### The engine copy says Spanish ranges with "a"

The engine copy is the engine's version where "Tarda 3-5 minutos" is heard as
"tres a cinco minutos" (the Spanish voice skips a hyphen between figures); a
falling pair and a phone number keep theirs, and after "entre" the word is "y".

### A run of literals joins with each language's own words

The engine copy is the engine's version where "Revisa `src/`, `tests/` y `docs/`" is
heard as "estos" once: the joining words of every language (y, o in Spanish; と, か;
和, 或; and so on) now join a run of left-out pieces as "and" and "or" do in English.

### A speed for one language

The engine copy is the engine's version with `rate.LANG`: `vc config rate.es 140`
says Spanish readings (and their labels) at 140 words a minute while every other
language keeps `rate`. For a listener learning a language. A reading a front end
gives a speed of its own keeps it.

### The engine copy offers a high quality Spanish voice

The engine copy is the engine's version where Piper's Spanish voice is Claude
(es_MX-claude-high, high quality, Apache-2.0, 0 dB measured), the default for
Spanish texts; Davefx (es-ES, CC0) stays as the second. Sharvard is taken out:
its dataset mixes a male and a female talker. `vc setup piper` adds Claude alone,
about 63 MB.

### The engine copy reads round 2

The engine copy is the engine's version that reads seven things better: a tilde
right before a figure says the language's word for "about" (about, 約, 约,
aproximadamente); Spanish numbers and units are said in words (3,5 is "3 coma 5",
12 % is "12 por ciento", 3,5 s is "3 coma 5 segundos"); Chinese figures say their
ranges with 到, join thousands and say their units; the Japanese pack's IT words
are said in katakana in the prose ("deploy します" is デプロイ します); Spanish gets
the reader's block labels and hints ("Tabla en pantalla."); Piper learns a Spanish
voice, Davefx (es_ES-davefx-medium, CC0, -3 dB measured); and the default theme
carries Japanese, Simplified Chinese and Spanish word lists as data, for a later
plugin change to pass a language. The Japanese, Chinese and Spanish words are
pending a native listener. This plugin now says its reading labels in Spanish too.

### The engine copy follows the Mac's default output in the middle of a reading

The engine copy now checks the Mac's default sound output between two pieces of a
reading, and moves when it has changed, reading the device list again at once so a
headset that has just appeared is known. Headphones turned on after a reading began
are heard from the next sentence instead of at the end of the reading, and nothing
moves while the default stays.

### The engine copy reads the five reading fixes

The engine copy is the engine's version that reads five things better: a short text
in the Latin script takes another language when two different common words of it and
none of English's are in it ("Edita el archivo ... y ejecuta npm test." is Spanish);
a dash with spaces beside a figure is a comma, unless it is a range, a subtraction or
a minus; a number with two or more points says "point" in the prose (v2.4.1); a hash
or a long id in the prose is "this"; and the engine server cuts a long Japanese or
Chinese sentence at its full-width commas. The engine's changelog tells each.

### No gap every half second on Bluetooth headphones

The owner's report: on Bluetooth headphones the Piper voice stopped for a moment
every half second, while the MacBook's speakers played it smoothly.

The engine copy is the engine's version whose sound output on macOS lets the device
choose how much it takes from PortAudio's ring at a time, and asks for a latency of
0.1 s, which sizes that ring at about a third of a second. The old half-second bite
was more than the headphones' ring could hold, so every bite ended in silence. The
voice also starts sooner on the speakers, and the next sentence follows the voice's
own pause rather than up to half a second after it. Other systems keep their
settings.

### The engine copy takes the reader app's controls

The engine copy is the engine's version with protocol 6. Its `vc bridge`, which the
reader app talks to, takes pause, resume, toggle, back, forward and a speed, so that
the app's small floating controller can steer a reading: back and forward stay
within the app's own reading, and its speed is the app's alone, so replies keep the
speed set with `/vc speed`. Nothing changes for the hooks. A controller of protocol
5 that is still running is asked to retire at the next reading, as with every new
number.

### Cori, a second British voice for Piper

The owner's request: a woman's British English voice on the same engine as
Alba, a little different from it, for the voice of other sessions. The engine
copy offers Cori (`piper:en_GB-cori-medium`), an English speaker beside Alba's
Scottish one, at a gain measured to sit between Lessac and Alba. On a Mac
where Piper is installed, `/vc setup piper` adds her 63 MB and nothing else;
then `/vc voice others piper:en_GB-cori-medium`.

### Other sessions can speak in a voice of their own

The owner's request: one voice for the session you are in, another for every
other session, with every engine. `/vc voice others NAME` sets it; the pings of
other sessions, the lines of what waits there, and the reply Play reads after a
ping then have that voice, and `/vc voice others auto` gives them the same voice
again (the default). Any voice will do, of the Mac, Siri, Piper, Kokoro or
eSpeak; it reads the lines of its own language. The line of what waits in
another session now names that session in `sender`, as a ping did, and a line
handed over when the voice moves keeps it. The engine copy is the engine's
version with protocol 5, which reads those lines in that voice.

### A fall back to the plainest voice is not silent

The owner's report: the engine fell back to the system voice and the
degradation went unnoticed. The controller leaves `last-fallback.json` when a
voice fails and the plainest voice of the language reads instead; the Stop
hook takes the note once and tells the agent, whose next reply tells the user.

### Thinking notes are not read

The owner's request of 2026-12-02: the ladder is about the final reply, the updates
the agent writes and the steps it takes. A thinking note is none of them. It is no
longer read in place of an update when the agent writes nothing before a tool call:
a backend that returns its reasoning as plain text (an API model, for one) made the
fallback read aloud what a model with signed thinking never showed.

### One ladder, and Brief is a switch

The owner's request of 2026-12-01: fewer commands. Ping is now the bottom rung of
the ladder, under the final reply, the updates and the steps, and `/vc more` and
`/vc less` move along all four; either one turns the voice on when it is off.
Brief is a switch, `/vc brief` (or `/vc brief on|off`): while it is on, the final
reply you hear is the agent's spoken version of it, at every rung above Ping.
`/vc read` and `/vc ping` are gone as commands. The setting `mode` is gone: a
config that names it becomes the rung of ping or Brief on the first time it is
read, and the key is dropped. The first `/vc off` suggests `/vc less`.

### The voice follows where you act, and /vc here

The owner's request of 2026-12-01: the voice should follow the session in front of
you, in a terminal, VS Code or the desktop app. Claude Code tells a plugin nothing
of which session is in front, so what you do is the sign: an answer to what waited
for you in a session (a permission, a question, a plan) now moves the voice there,
as a message does. Each move makes the session's list its own replies.

`/vc here` moves the voice to its session and holds it there: a message or an
answer elsewhere no longer moves it. `/vc here` in another session moves the
hold, and `/vc free`, typed anywhere, ends it. A hold ends with its session, so
one left behind never keeps the voice from you. `here` came back at the owner's
word: it went with `move` when messages began to move the voice, and messages
alone do not follow where you look.

### Structure you can hear

The owner's request of 2026-12-01. The engine is pinned at its merged main, which
reads Markdown with a ladder of pauses: list items 450 ms, paragraphs 700, a
heading 900 before and 450 after, a bold line standing alone as a heading, a colon
between words a comma and 250 ms, a bold label that opens an item 400 ms, and 600
before and 1200 after "Table on screen.". Numbered items say their number again.
Replies take about 4% longer to read.

### Each session's list is its own replies

The owner's request of 2026-12-01: after moving to another session, the keys
should go through that session's replies. When the voice comes to a session now,
its list becomes its last ten replies, read from its transcript and not played,
so Previous and Next go through them, those it finished while another session
had the voice included. Play after a ping reads the reply without adding it to
the list of the session that has the voice. The engine is pinned at
work/session-tracks for its `list` command.

### Your reply before other sessions' pings

The owner's request of 2026-12-01, with pings of a paragraph: three pings that
waited ahead of your own session's reply could hold it back for a minute. The
engine is pinned at work/queue-order, which changes what waits for what:

- Your session's reply is said before the pings of other sessions that wait,
  and cuts a ping that is being said, after its sentence. Play still reads the
  reply that ping announced. Pings still go before updates.
- An update no longer cuts the update that is being said: that one is said to
  its end, and only the newest of those that come meanwhile waits.
- A ping names its session, so a session that finishes again before its ping is
  said is announced once, with its newest reply.

### A ping says the first paragraph of the reply

The owner's request of 2026-12-01. A ping said only the first sentence of a
reply, which often said little ("Yes, five things, in order of how much they
could cost you."), and a question at the end could be said alone, with nothing
to tell what it asks ("Question: Want me to?"). Now:

- A ping says the first paragraph: the first sentence always, cut at 40 words
  as before, and the whole sentences after it in its paragraph while the whole
  stays within 50 words (`PARAGRAPH_WORDS`). A lead-in at the end of the
  paragraph says nothing alone and ends it. A first sentence that was cut has
  nothing after it. Over 842 recent replies the first paragraph had a median of
  21 words, and 35 % of them were one sentence, which is said as before.
- The question the reply ends on comes with the sentences of its own paragraph
  that lead up to it, from the paragraph's start and whole, within the same 50
  words with the question: "I can also write a short guide. Question: Want it?".
  A question that is a paragraph of its own is said alone, as before. The first
  paragraph never takes in the question, so a reply of one paragraph says its
  question once, after "Question:".
- `pings.first_sentence` is `pings.first_paragraph`.
- Still asks no model for anything. Play still reads the whole reply.

### The choices of the reply buttons are said after the question

The owner's request of 2026-11-29 ("Yes, read them" to "Should the voice read the
button choices aloud after my question?"). A listener who does not look heard the
next-step box's question but not what its buttons answer. Now:

- After the question, one line of the engine's word list says the labels of the
  reply buttons, the entries of the box's `actions` that have a `label` and no app
  `action`, in their order, the last after "or" (`prompt.choices`): "Question:
  Should the voice read the button choices aloud? Choices: yes read them, or not
  now." An app action, such as commit, is never said.
- The labels are the agent's words, each with a small first letter as in the
  words of an approval line (a first word of one letter, "A first", keeps its
  capital), without the mark it ends with, and without a comma of its own or
  another mark the rulebook says as a pause (a semicolon or a colon before a
  space, a dash between spaces, an em dash, the commas of Japanese, Chinese and
  Arabic, a mark that ends a sentence inside it, as in "Fix it. Then push"). The
  commas between the choices tell them apart: "Yes, read them" said with its comma
  sounded like two choices. Brackets go and their words stay: the rulebook leaves
  out what brackets hold, which in a label is often what tells two choices apart
  ("Merge (squash)", "Merge (rebase)"). The line's own marks are a colon, commas
  and a full stop, which the rulebook says as pauses; no quotes and no semicolon,
  which a voice may say as words.
- Only for two buttons or more: one alone would sound like the only answer,
  while the user may answer anything and an app action may stand beside it. A
  label with nothing a voice says, such as an emoji, is left out, and no line is
  said when two would sound the same. Not when what is heard before the line names
  every label already, its words in a row: in Read mode the reply with its
  question line ("Shall I push it, or wait for CI?" names "Push it" and "Wait for
  CI"), in Brief mode the spoken version. That is judged on what the voice says,
  after the rulebook: labels written only in a table, a code block or a path,
  which the voice leaves out or says as "this", were never heard, and the line
  is said.
- Read mode: the line follows the question line, in the same reading, also when
  the reply asked the question itself and so has no question line.
- Brief mode: the spoken version comes from the agent through the speak tool.
  When the turn ends on the box with labels, Brief's request asks the agent to
  end its spoken version on the box's question and then say the choices in the
  buttons' own words, the last after "or", with no comma inside a choice
  (`brief.CHOICES`, with the labels quoted). When it leaves them out after all,
  the reply hook, which compares the text of Brief's speak call with the labels
  at `PreToolUse`, has Brief keep a flag with the time of the call; the `Stop`
  that ends the turn takes it once and hands the line over as a final reply that
  names the spoken version, the first final reply of the session's list after
  that time, in the engine's new `follows`: it is said right after it, with no
  prompt line or ping of another session between them, which would make the
  choices sound like the answers to that session's question, and not at all once
  something else was said after it, nor when the spoken version is not in the
  list. It goes into the list after the spoken version. A turn that ends on an
  error after the speak call (`StopFailure`) says the line the same way, before
  the line that it stopped. A turn with no spoken version reads the reply as
  written, with the question and the line, as Read does.
- Ping mode: the ping stays one short line, who replied, the first sentence and
  the question, with no choices. A ping is for a listener away from the screen,
  said between other readings, and past three they merge into one; the choices
  matter once the user answers. The reply that goes with the ping has them after
  its question, so Play reads them. A session without the voice pings the same
  way.
- Kept: nothing new but Brief's flag, which holds the time of the speak call.
  The labels were kept for the end of the turn already.
- The engine is pinned at the commit that adds `follows` to an `enqueue`.
- The README (Read, Ping, Brief, What waits for you, Privacy), docs/replies.md
  and docs/architecture.md say what is read after a question.

### Confirm: the agent's own question counts until the next turn

Found in the owner's live test of 2026-11-29: a click on "Yes, read them" more
than three hours after the agent's question was read back, because a kept
question counted only within the hour (`ANSWER_WITHIN`). Now the agent's own
question, for a plain yes or no and for its reply buttons alike, counts until the
session's next turn starts, Confirm is turned off, or the session ends, as before,
and no longer within the hour: it stays on the screen and holds nothing back. Only
Confirm's clean-up of records two weeks old still goes by the clock. While a
question of another session that came since still waits for the user, a plain yes
or no is read back, as before; once that one is answered, the agent's own
question counts again. A request that waits for its read-back keeps its hour,
which guards a request nobody confirmed: a message later than that is a new one,
as before. `vc confirm` says that the answer counts however long you take, as do
the README's Confirm section and docs/replies.md.

- The flow of that turn is a test: in Brief mode with Confirm on, the box with a
  question and two labels, the first `Stop` where Brief asks, the speak call, a
  short text after it, the second `Stop`, then a click on a label three and a
  half hours later, which the agent reads as the option picked. The box's
  question and its labels went through the second `Stop` and the text after the
  speak call already: what the agent writes after the speak call is no reply,
  and that `Stop` still finds the box, which the first one leaves in Brief. Only
  the hour read the click back.

### The same Stop sent twice reads nothing twice and keeps the box

Found in the review of the line of choices. Claude Code may send a turn's `Stop`
twice. The second found no next-step box, which the first had taken to read its
question: in Read mode it read the reply again without the question, and told
Confirm that the turn asked nothing, or kept the reply's own question without the
box's buttons, so that a click was read back. In Brief mode the first `Stop` sent
again ended the turn there and then: it took the box before the speak call, so no
line of choices came and the buttons were lost, and it ended the turn's heartbeat.
Now:

- The `Stop` that reads the box's question keeps it, marked with a digest of the
  words that `Stop` ended on, until the next message: the same `Stop` again, the
  same turn ending on the same words, finds the same question and labels, reads
  nothing twice and tells Confirm the same. Any other `Stop` finds nothing, as
  before.
- In Brief, the `Stop` at which Brief asked, sent again, does nothing at all
  (`at_stop` answers "again"), also once the turn has ended: Brief keeps a digest
  of the reply it asked on.
- A box kept for its own turn counts however long the turn takes; the ten minutes
  after which a box is dropped apply only to one whose turn is not known. A Brief
  continuation slowed by retries lost the box, its line of choices and its
  buttons before.

### Confirm: a click on a reply button answers the agent's question

The owner's request of 2026-11-29. The desktop app's next-step box shows the
agent's question with up to two buttons, and a click on a reply button sends its
label as the user's message ("Yes, skip it", "Done, check it", "Keep themes
later"). Such a message was read back unless it happened to be a plain list
phrase. Now:

- The labels of the reply buttons, the entries of the `mcp__ccd_turn__wrap_up`
  call's `actions` that have a `label` and no app `action`, are kept with its
  `ask` by the path that keeps the question: the reply hook keeps them at
  `PreToolUse`, and at `Stop` passes them on to Confirm with the question, which
  keeps them beside the question's time. They go whenever the question goes: a
  message, another prompt that starts a turn, a later turn that ends, the box
  shown again with no question, Confirm turned off, a cleared session, the end
  of the session (`SessionEnd` now forgets Confirm's question too, and leaves a
  request that waits).
- With Confirm on and nothing waiting, a message that is one of those labels
  answers that question, under the same conditions as a plain yes or no: the
  main agent's question of the last turn, however long ago (see "Confirm: the
  agent's own question counts until the next turn" above). A message is a label
  when it is the label as written, spaces aside, or else the only label it
  matches as the lists compare a reply (capitals and the marks dictation adds do
  not count). Labels that differ only in marks, such as "+1" and "-1", are told
  apart only as written: a message that could be either is read back, so that the
  note never names the other one. Nothing is restated, nothing waits, no tool is
  held, and the agent reads one short note that it picked the option, named as
  the agent wrote it: the agent acts on it, whether it is a yes, a choice or a
  no, and after an option that declines the offer says so in one short sentence.
  A label is matched before the lists, so a "No" button is the option it names.
- A question of another session that came since and still waits reads a plain
  yes or no back, which may be meant for it, and a click too. The review had let
  a click through there, as it is on this session's box; the owner chose to have
  it read back ("No, read it back", 2026-11-29), so `confirm.clicked` is gone.
- A `Stop` that comes again in the same turn, after another hook made the agent
  go on (`stop_hook_active`), and asks nothing itself leaves the question the
  turn's first `Stop` kept, buttons and all: that `Stop` took the box to read its
  question, and the box still shows. Before, the second `Stop` forgot it, and a
  click or a plain yes was read back. The box shown again in that turn with no
  question still forgets it.
- A message that only starts with a label, or adds words to it ("Yes, skip it and
  push"), is a new message, read back as before. Typing a label counts as
  clicking it: the hook cannot tell them apart. A plain yes or no that is no
  label, a reply to a read-back, the unlock flow, Confirm off, scripted runs and
  commands are as they were; a read-back's own box is refused like every tool
  while its request waits, and keeps nothing.
- Kept: the labels, which the agent wrote, never the user's words. The note names
  no word of the user's either: it quotes the label as the agent wrote it, with
  the label's own double quotes made typographic.
- `vc confirm` says so, as do the README's Confirm section and what it says is
  kept, docs/replies.md and docs/architecture.md.

### Confirm: a plain yes to the agent's own question is not read back

The owner's request of 2026-11-29. A plain "Yes." to a question the agent had just
asked of its own accord was restated and asked about again, though it answered
the agent's question. Now:

- With nothing waiting, when the main agent's last turn in the session ended on a
  question for the user, a message made only of the phrases of the confirm list
  ("Yes.", "Go ahead.") is that question's answer: nothing is restated, nothing
  waits, no tool is held, and the agent reads one short note, in place of a
  read-back note, that the user said a plain yes, which it takes as its answer and
  carries on, asking which one if its question offered a choice that a yes does
  not settle. A message made only of the phrases of the decline list ("No.") is a
  plain no, taken as the answer too: if the agent asked whether to do something,
  it does not do it, and says so in one short sentence. The lists match as they
  match a reply to a read-back, and a message of both lists is no plain answer.
- Anything else is a new message, read back as before: "Yes, but use baz", a new
  request, a long message. A plain yes counts however long after the turn it
  comes (see "Confirm: the agent's own question counts until the next turn").
- Which turn ended on a question is not guessed anew: the reply hook passes on,
  at `Stop`, what it already reads there for the session's record. That is the
  question of the desktop app's next-step box of that turn (the agent's
  `mcp__ccd_turn__wrap_up` call with an `ask`, which the hook sees at `PreToolUse`
  and keeps for the turn's end), else the question the reply ends on, and in a
  turn Brief went on with, the reply Brief held. In Brief mode the question the
  spoken version ends on counts too: the user heard it, and Brief's request asks
  for one when the user must decide something, so the reply on screen may not
  ask it. Brief keeps only that the spoken version ends on a question, as a flag
  at the speak call it allows, and it counts while the session still has the
  voice at the `Stop`. Left out: a question tool, whose answer comes in its own
  dialog and never as a message, and a reply whose question is not its last
  sentence ("Shall I add a test? Let me know.").
- The next-step box's question belongs to its turn: it is kept with the call's
  `prompt_id`, so a turn that never stops (Esc, an error) leaves it to no later
  turn, such as one a task notice starts, and the box shown again in its turn
  with no question drops it. The voice no longer reads such a stale question after
  a later turn's reply either.
- Only the last turn's question counts, in the session it was asked in: the
  user's next message, and any other prompt that starts a turn (a command, a task
  notice, a wake-up, `/vc setup`), forgets it, while any other typed `/vc` line,
  which starts no turn, leaves it. A helper agent's question never reaches it, and
  a turn that ends while a request waits is a read-back, whose question is
  answered as before. Confirm off keeps nothing, and turning it off forgets what
  was kept, so a question asked before Confirm was turned on is read back. Only
  the time a turn ended on a question is kept, never its words.
- When another session asked the user something after the question, its record
  says so: a question its turn ended on, or a permission or a form it waits for,
  written later. A plain yes may then be meant for that one, heard last as a ping
  through the voice, so it is a new message and read back. A question the user
  has answered in its own window waits no more there, and does not count.
- `vc confirm` says so, as do the descriptions of the two lists, the README's
  Confirm section and settings, docs/replies.md and docs/architecture.md. The
  one-line descriptions of Confirm (`/vc`, `vc help`, the `confirm` setting) say
  that the agent restates each new message.

### Confirm: the agent asks in its own words and judges the answer

The owner's request of 2026-11-29. Confirm judged replies by exact words, so "Yes,
go ahead." and "... all others I agree. go ahead." were both taken as corrections
and restated again. Now:

- The restatement ends with one short yes-or-no question in the agent's own
  words, such as "Shall I go ahead?", whose yes means go ahead, with no list of
  replies after it.
- A reply made only of the phrases of one list settles the request at once: the
  replies that confirm ("yes", "y", "go ahead", "do it", "go on", "correct",
  "right", "you're right", "you are right", "you're correct", "you are correct")
  or those that decline ("cancel", "no", "never mind"), in any order, repeated,
  with "and" or the marks of dictation between them. Capitals and those marks do
  not count, an apostrophe is a mark as before, and a phrase counts only as whole
  words: "yesterday", "go ahead and delete everything" and "yes but use baz"
  settle nothing. The lists are new settings, `confirm_words` and `decline_words`
  (`/vc config confirm-words yes, sure`, with or without quotes), whose defaults
  are lines of the engine's word list; an empty or broken list is the default
  again, and `/vc config confirm-words ""` brings it back.
- Any other reply goes to the agent, with a note that asks it to judge: a plain
  yes in any words is carried out; a change or an addition, even after a yes or a
  no, is restated as it now stands and asked again, unless the message ends by
  clearly saying to go ahead, and then it is carried out as changed; a request
  about something else drops the one that waited and is a new message, so an
  earlier request is never carried out without a yes to it; a no is dropped, in
  one short sentence. A reply comes within the hour: a message sent later than
  that after a restatement is a new message.
- A new message is restated unless it clearly says to act without a read-back
  (for example it ends with "go ahead", or says there is no need to confirm): the
  agent judges that too, and carries it out at once. The fixed phrase "go on
  without confirm" is gone.
- The agent passes on what it judged with the `unlock` tool of the plugin's own
  server, the pinned engine's `vc mcp`, with "go" or "drop". The hook releases the
  request when it sees that call at PreToolUse, and allows it, so that it never
  asks for permission; the tool itself only answers. Only a call in the turn of
  the user's message releases anything: the hook keeps that turn's `prompt_id`,
  and in a turn the user did not start, such as a task notice or a wake-up, it
  refuses the call. While a request waits, every other tool is still refused,
  except the tool search that loads `unlock`. The refusal follows what set the
  request waiting: a new message is read back first, and a yes to an earlier
  request does not count; after a reply, the user's latest message decides. One
  server, not a second one: it is declared already, starts once per session, and
  its tool says nothing of Claude Code or of Confirm's rules.
- Each note names Voice Companion, says that the tool search loads `unlock`, that
  the call needs no word (a word about it would be read aloud as an update), and
  what to do in a session that has no `unlock` tool, such as one open before this
  version: ask for a plain yes or no, which the lists settle.
- What stays: a command typed while a request waits drops it, and now `/vc setup`
  does too, since the agent runs it in a turn; scripted prompts are never
  restated; Brief asks for no spoken version of a restatement; Confirm works in
  every mode and with the voice off. `vc config confirm off` drops what waits, as
  `vc confirm off` does. A message that starts with a tag of the user's own, such
  as "<div> is misaligned", is restated: only a program's markup is passed over. A
  state that cannot be written holds nothing back. `/vc confirm`, the state `/vc`
  shows, the help, the skill, the README, docs/replies.md and
  docs/architecture.md say the new rules. The engine is pinned at the commit that
  adds the lists, the setting of phrases, the unlock tool, the commas of other
  languages, unquoted lists and `Profile.changed`.

### Steps and labels at the voice's own speed

The engine now says a step and a label such as "Code on screen." at the rate of
the reading, only a little quieter (the owner, 2026-11-29). The engine is pinned
with that change, and the docs say so.

### Playback fixes from the review of the night build

The engine is pinned with the playback fixes the review of the night build found:

- Next during an update, a step, a ping or a prompt line skips it and plays what
  waits. When a reply had been cut off before, as sending a message cuts it, Next
  went back into that reply at its next sentence and read on from there.
- Next past the newest reply during a replay lets what waited be said, such as
  another session's prompt line or a ping. It was dropped.
- A microphone hold ends after the Mac slept, once the microphone has been found
  free for two and a half seconds; a dictation that goes on is found again within
  that time and keeps the hold. It never ended, and every reading was refused.
- A final reply kept during a microphone hold is read from its start by Next too,
  pressed once or twice. Next began at its second sentence, or said where things
  stand, and a double press skipped the reply.
- `vc say`, the Quick Action and Brief's speak tool read in the session that has
  the voice even when its controller has left after an idle hour, and start it.
  They read in a controller of their own, and the next ping started the owner's
  controller beside it: two voices at once. That controller reads now only while
  nobody has the voice, or while a reading begun there then goes on, and the
  Quick Action, the reader bridge and the speak tool's stop_speaking stop what
  plays there as well.

### Prompt lines and Confirm, after the review of the night build

The fixes of the review's area "prompt line and Confirm", and those of the skeptic who checked them. The engine is pinned at
22065a0.

- In the terminal, a question and a plan were said twice: their own line, then
  "Approval needed: use a tool." about six seconds later, from a notification that
  names no tool. A notification is now no second line while the session's record
  says it waits on a line that was said, whatever its words; this replaces the
  count of told requests in `prompt-waits.json`, which is no longer written. A wait
  that no line announced and that names no tool is "Approval needed.", never "use
  a tool". The question a turn ended on is no such wait: the record marks it
  `ended`, and a dialog that opens while the session rests (a message of another
  session that needs approval, the browser) is said, in a session without the
  voice too, where it went unheard.
- The sandbox's ask for the network is recognised in the terminal's words ("A
  sandboxed command needs network access") and always said as "connect to the
  network", also right after a permission that was answered at once, which used
  to swallow it.
- At the rung of updates, the agent's words before a call that waits for
  permission (or a form) were read after the approval line, so the same thing was
  said twice and the wait was not the last thing heard. They are passed over, as
  before a question or a plan, and no step follows the line either.
- Your message stops what is being read, but keeps the prompt lines of other
  sessions while one of them still waits for you in its turn, since that agent is
  blocked: one that waited behind the reading is said at once, and one that is
  being said is said to its end. When the voice moves to the session you typed
  in, the controller of the session you left hands the lines over (the engine's
  `interrupt` with `keep` and `hand_over`), and the session you typed in says
  them: two voices never speak at once, and the media keys stay with you. A line
  whose wait you answered meanwhile in its own window goes with the reading, as
  every line did before; a double press still drops everything.
- More approval lines say what the call does: "read a file", "search the files",
  "search the web", "start planning", "use a skill", and a tool server's tool by
  the name Claude Code shows ("use create issue"). A notification for a wait no
  request announced says as much: the desktop app's "Create Issue" is "use create
  issue", the terminal's "Claude Code wants to enter plan mode" is "start
  planning", and its "Claude Code needs your approval for the plan" is known as
  the plan, whose line was said when it started.
- Confirm: "yes" confirms, as "go ahead" and "y" do, and the restatement ends by
  naming the replies. A command or a skill typed while a request waits drops the
  request, so that its tools run (they were all refused), and the agent is told
  so, since its last note said that every tool is refused. A call that Confirm
  refuses says no question line and no step, keeps no wrap-up question and marks
  nothing as waiting. Every tool is refused while a request waits, the speak tool
  and tool search too: Brief asks for no spoken version of a restatement, and the
  note no longer says the speak tool may run.
- Known limits. Claude Code's request names no call, so a session's record holds
  one wait: with two requests at once, or a helper that waits while the main
  agent works on, the answer to one or the agent's next call ends the record's
  wait, and the notification of the other adds a plain "Approval needed.". A call
  that was approved and still runs keeps its wait until it ends, so a dialog it
  opens that no hook announces is not said, as before. A line still queued when
  its wait is answered in its own window, with no message typed, is said later
  (the review's finding 10, left for after the merge).

### Pings and the session rule after review (review of the night build)

- Prompts that come back by themselves never move the voice: a `/loop`, a timer or a wake-up when it fires, a scheduled task of
  the desktop app, and the first message of a session the desktop app starts or
  hands a task to. Claude Code sends no `source` with them, so the hook keeps a
  digest of the prompt (never its words, in `scheduled.json`) when the tool that
  sets it is called (`CronCreate`, `ScheduleWakeup` and `start_session`), and from
  the list of what will wake the session that every `Stop` carries
  (`session_crons`). It knows the prompt where it fires, and nowhere else: a timer
  or a wake-up in the session that set it, a timer saved with the project
  (`durable`) in a later session of that folder, a new session's brief once,
  wherever it opens. The same words typed in another session are the user's, and
  never keep a digest alive. A timer counts until the end of a turn no longer
  lists it (the loop was stopped or ran out), its session ends, or 30 days pass,
  as Claude Code ends recurring jobs then; a wake-up only around the time it is
  due. The desktop's own openings ("Background (from the session that started
  this one):", "Task (...)", a hand-off's words, a scheduled run's tag and notice)
  and a timer Claude set, in any words ("[Hourly timer set by Claude ...]"), are
  known by their words.
- A message that starts with a tag of its own, such as `<div> is misaligned`, is
  the user's and moves the voice. A tag whose name has a "-" or a "_" is always a
  program's (`<task-notification>`, `<mcp-polling-update>`, `<slack-ping>`, and a
  tag Claude Code adds later), and so are the one-word tags Claude Code uses
  (`<tick>`, `<event>`, `<channel>`, `<wake>`, `<relay>`); pasted text and a shell
  command typed in the prompt hold the user's words. The cost: a message that
  starts with a component of the user's own named with a "-" moves nothing. What
  the desktop app puts before the user's words (a terminal's selection, the
  element picked in a preview, an attached issue or files) is passed over, as the
  editor's selection is. Messages that open with "A message arrived from ...:" (a
  channel or a plugin), "Another Claude session sent a message while you were
  working:", a peer's or the coordinator's message, activity in a bound
  conversation, or a voice call's record are known by their words too.
- Terminal and VS Code sessions are named by the title Claude Code made for them
  (its `ai-title` records), where they used to be named after their folder. The
  name somebody gave last, read from the transcript, comes first, since a rename
  shows there at once; then the title Claude Code hands the hooks, which can be
  the one from before a rename. The record Next reads and the ping now use the
  same name. A session in the home folder is "home folder", not the login name,
  which sounded like a person replying.
- The first sentence of a ping always ends with a stop, so an item of a list no
  longer runs into "Question:". The items of a list are said together, up to
  three ("Fixed the stream and added a test."), and a lead-in that ends with a
  colon takes what it leads to: the next sentence ("Here is what I found: the
  cache is stale."), or the items of its list ("Two options: ship now and wait.").
  A line in bold that stands as a heading ("**What changed:**") is passed over as
  a heading is. The question the reply ends on is never taken into a lead-in, and
  a question the first sentence says already is not said again after
  "Question:".
- A turn that ends on an error, such as a rate limit, fires `StopFailure` and no
  `Stop`. It now says "Voice companion engine stopped on an error.", as a ping from
  another session and at once in the session that has the voice, and the session's
  record says it is done; it used to say nothing and stay "working" for a day.
- A helper's permission request no longer keeps the session waiting until the
  helper finishes: that helper's call ending, its next call or its stop ends the
  wait. A question of the main agent stays while a helper works beside it. The
  permission notification that follows the request names nobody, so it leaves the
  wait to the helper that asked, with the voice off as well.
- A record that says a session works is written again when a call ends or a helper
  goes on, at most once a minute, so Next never says "No news" of a session at work.
- A pointer to the current session that cannot be written no longer keeps the
  session the user left from being stopped.
- The engine is pinned at b2276cb: Next leaves out records from before the Mac
  started, says "No news for ..." of a session that sent nothing for ten minutes
  (Esc fires no hook), says what one other waiting session waits for, and counts
  several of one name ("two web app sessions"); the pointer is written through a
  temporary file of each writer's own, and a controller whose pointer cannot be
  written still reads.

### Brief and the steps, after the review of the night build

From the review of the night build. The engine is
pinned at 014e206.

- The speak tool of an older setup, `mcp__voice-companion__speak`, which the
  Claude app's own server still gives Code-tab sessions with the order to speak
  after every reply, is refused in every mode, with a reason that says Voice
  Companion reads replies itself and asks the agent not to call it again or
  mention it and to go on as if it had run, which fits a call in the middle of
  the work too. Its older engine retired this plugin's controllers. When the
  agent writes only text after the refusal, such as a comment on it, the turn
  ends on the reply it wrote with the call: that is read, or asked of in Brief,
  or pinged, and the comment is not. Quitting the Claude app and opening it
  again removes the tool.
- One Brief turn without a speak call no longer sets Brief aside for the whole
  session: its reply is read as written, and only two such turns in a row say
  that Brief does not work there. `/vc brief` there counts from none again, also
  after a single miss.
- When the user sends a message in another session while Brief's request runs,
  the speak call is refused instead of being read in the other session, and the
  turn ends with a ping of its reply, not of what the agent wrote after the call.
  A speak call that came just before the move gets the ping too, since the
  user's message stopped that reading.
- A Brief turn whose request ends on an error (StopFailure) reads its reply as
  written instead of losing it.
- A Brief reply that ends on a question leaves the session waiting on it, for
  Next, instead of done.
- The speak tool answers "Done: Voice Companion has the text. Nothing more is
  needed for it." instead of how many characters were read with which voice,
  which drew a comment on screen after every Brief call in the trial runs.
- A turn stopped with Esc no longer hears "Still working." twenty seconds later:
  the hooks give the engine the transcript, where Claude Code writes the stop.
  The two lines of a stop are named whole, so the copy that Claude Code makes of
  them in the next turn's first request, with a newline, does not silence the
  next turn's heartbeat.
- The short sound when your message is received, at the rung of steps: macOS's
  Tink, quiet, for your own messages only. Tests stand in for the player.
- `/vc more` reaching the steps in the command line or VS Code says that the
  steps of a task list need `CLAUDE_CODE_ENABLE_TODO_TOOLS=1` when it is not set.

### Commands and docs after the review of the night build

- `/vc read`, `/vc ping` and `/vc brief` turn the voice on when it is off, and
  say so ("Voice Companion is on."): the first `/vc off` suggests Ping
  "instead", which left the voice off and Ping silent. `/vc more` and `/vc less`
  do not turn it on.
- In Ping mode, `/vc more` and `/vc less` say that Ping reads one line per turn
  and that the ladder is for Read and Brief, and move nothing. They used to move
  the ladder silently, so a later `/vc read` brought steps nobody chose.
- `/vc` names the other modes too ("Type /vc ping or /vc brief to listen another
  way, ..."), as the first-run line, which sends a new user there to change what
  is read, promises; in Ping mode it names Read and Brief instead of the ladder.
  At the bottom of the ladder, `/vc less` suggests Ping.
- A typed `/vc` line is matched without regard to capitals or a full stop at its
  end, so a dictated "/vc Ping." runs, and `vc` and one command without the slash,
  such as `vc help`, run too; Confirm leaves them alone as it does a `/vc` line,
  and the session rule reads them as the start hook does, so none moves the
  voice. A longer line without the slash stays a message for the agent. The text
  of `say` and `test` is kept as typed; a voice's name and a setting keep their
  capitals but lose the full stop, so a dictated "/vc voice Samantha." works. A
  line that still cannot be run gets one line that points to `/vc help` and names
  only the words the command does not take ("`confirm` does not take
  `please`."), never argparse's usage, also for a shortened `--he`; `/vc -h` is
  the help.
- Inside a session the help and every message name the commands as they are
  typed there, `/vc ...`; a terminal keeps `vc ...`. The engine is pinned where
  the key commands say that the voice is off instead of "disabled", where the
  help says what Next does with nothing newer, and where `vc-python` never runs
  the stub python3 of a Mac without the Command Line Tools.
- On a Mac without Python 3, every hook ran that stub, which asks to install the
  tools and fails. Now nothing runs, and the session shows once that Voice
  Companion needs Python 3 and how to get it (`xcode-select --install`): the
  engine's launcher runs `claude_code/no_python.sh` in the hook's place, which
  says it at a session's start or a prompt, never at a session's end, where
  nobody would see it. `bin/vc-hook` still hands its process on, so a hook that
  Claude Code ends on its timeout leaves nothing running.
- When a session ends, a reply that Brief held for a spoken version that never
  came (after an Esc) is forgotten, as the question kept for the end of its turn
  already was. The README's privacy section names both.
- `scripts/dev/install_local.sh` no longer says the snapshot is live when Claude
  Code reads the plugin from another marketplace of the same name, such as the
  GitHub one: it says so and stops, before it installs anything from there. When
  it cannot export HEAD, as outside a git checkout, it stops too, and leaves the
  snapshot as it was: the export used to go through a pipe that lost git's
  failure, and an empty export emptied the snapshot.
- The README and `claude_code/context.py` say what `VC_OFF=1` does: it keeps
  the hooks out of a run, while the `vc` command and the speak tool still speak.
  The Python requirement comes before the install lines.

### Replay is a plain playlist

The engine is pinned where replay is a plain playlist, at the owner's word.
Previous or Next moves to a reply in the list,
and the replies after it follow in order to the end of the list. Nothing
remembers what was playing when the key was pressed: it ends there, and a reply
is read from its start when the list comes to it. A replay used to set the
reading that played aside and hand back to it when the replay ended with nothing
new. Anything new still plays at once and ends the run. The README says so.

After review, the engine is pinned at 4f1fbfb: a prompt line, a ping or an update
that was already waiting no longer ends the run, and is said when the list has
played to its end; a reply in the list that nobody has heard yet is read live in
its turn instead of replayed; the reader's next batch no longer cuts the batch the
list reads again; and a replay of a Siri voice is spoken through one stream, so
its sentences no longer tick.

### The README, rewritten around the modes

The README now starts with what Voice Companion is good at (free, no time limit,
the agent's exact words, voices that stay on the Mac, any model inside Claude
Code, DeepSeek included), then installs, then goes by scene: Read for listening
along, Ping for being away, Brief for listening instead of reading, with the
ladder and its steps, what waits for you, the keys and the commands, several
sessions, Confirm, and the settings. It is a quarter shorter than before.

- It says what it costs: Read and Ping ask no model for anything, Brief costs one
  short extra exchange per turn, and the model has to call the speak tool when
  asked.
- The table of steps moved to `docs/replies.md`, where steps are described, and
  the README keeps a short account of them. A line there that still said `cues off`
  is gone: the labels have no switch.
- The Languages section says what is true now: the lines Voice Companion adds
  itself (prompt lines, pings, steps, the first-run line) are English until the
  other languages come back.
- The demo video and its scripts are not changed. It shows Read mode, and says so.

### Fewer commands, and fixed behavior instead of switches

`/vc` is simpler, at the owner's word, and so is the engine's `vc` that this
plugin pins. The commands are `read` (and the modes the plan adds), `more` and
`less`, `on`, `off`, `play`, `pause`, `stop`, `previous`, `next`,
`voice [name]`, `speed [number]`, `say`, `test`, `setup [kokoro | quick-action]`,
`doctor` and `help`. `/vc` alone shows the state and says nothing aloud;
`/vc help` lists the commands and the media keys, and the skill lists the same.

- Gone: `status` (it is `/vc` alone), `history`, `replay N`, `back`, `forward`
  (Previous and Next always work), `resume` (`play`), `interrupt` (`stop`,
  which is what a double press of play/pause does), `voices` (`voice`),
  `sessions` (`doctor` lists them), and `here` and `move` (the voice follows
  the user). A word that is no command says so, and points to `/vc help`.
- `config` stays out of the help, for the few switches that need an escape
  hatch, such as the media keys.
- `hush_on_prompt`, `instant_commands`, `unattended`, `cues` and `mic_pause`
  are not settings any more. A new message always stops what is read, a typed
  `/vc` command always runs at once, scripted runs such as `claude -p` are
  never read, the labels are always said, and a microphone in use always stops
  speech. A key of an earlier version in the settings file is not read.
- The first-run line comes from the engine's word list, as every fixed line
  does, and `/vc doctor` lists the sessions the plugin has seen, newest first,
  with the one that has the voice marked.
- The first `/vc off` ever suggests Ping, once: "If you only want to hear when a
  turn ends, or when something waits for you, type /vc ping instead." The
  mark is `~/.voice-companion/ping-suggested`. Nobody in Ping mode is told.

### One line for each thing that waits for you

A permission, a question, a plan and a form that a tool server asks for are one
spoken line each, said at once and in full, in every mode, as a prompt line.
Before, a permission gave two sentences with one meaning: an announcement ("A
permission prompt waits for your approval.") and then Claude Code's own message.
The words of every line are the engine's word list; the plugin only fills them.

- **A permission:** "Approval needed: stop the old controller." The action is
  what the call does, in plain words, never a path or a command: for a shell
  command the agent's own description of it, as written, with a small first
  letter; otherwise "run a command", "edit a file", "write a file", "open a web
  page", or "use a tool" for any other tool (more words after review, above). It
  comes from the new `PermissionRequest` hook, as Claude Code is about to ask.
- **A question:** "Question: Which name should the project use?", one line for
  each question of the dialog, in order; the options stay on the screen. **A
  plan:** "A plan waits for approval." The update that led up to the dialog is
  not read, since the line would cut it after one sentence, often only "Update."
- **A form** that a tool server asks for comes from the new `Elicitation` hook:
  "A tool asks you to fill in a form.", or "A tool asks you to open a web page."
  for an address.
- The `Notification` hook keeps only `permission_prompt`, for what no request
  covers: the sandbox asking to let a command reach an address ("Approval
  needed: connect to the network."). A permission that a request line said
  already is never said a second time. It is still the session hook that
  receives it, and it hands it to the prompt hook: a session that was open
  before the update keeps the registration it started with, and so still gets
  its permission, form and address notifications said, once, in place of the
  hooks it does not have.
- `vc_agents/prompts.py` has `prompt_line(tool_name, tool_input)`, the line for
  any tool call, for a front end that tells you what waits, such as a ping.
- The first word of a reply, and of a prompt line, comes within a second of the
  hook that starts it, and in about a tenth of a second when the controller is
  running already. The first reading of a controller takes close to a second,
  because the engine asks `say` for the list of voices then (`tests/test_first_word.py`).
- Gone: the announcements "A question waits for your answer." and "A permission
  prompt waits for your approval.", the plan sentence in each language, and
  `phrases.py`, which held them. Other languages return with the word list.

### Ping mode, the voice follows you, and Next says where things stand

Build item 4 of the plan of record (items 9, 10, 11, 13
and 15).

- The voice follows the session you last sent a message in. Your own message
  moves it there at once and silently: the session is marked current, so the
  media keys act on it, and what the voice was reading stops, in the session it
  left and in the one the keys were on. Its controller and its list stay, for
  when you come back. Task notices and other messages that start with the
  markup of Claude Code or another agent, scripted runs, prompts that Claude
  Code says it sent itself and a typed `/vc` line never move it; pasted text
  and what an editor puts before your words (the open file, a selection, a
  reminder) do not hide your message. With our media-key helper running, the
  new session's controller starts at once, so the keys reach it before its
  first reading. `/vc here` and `vc move` are gone, and so is the line that
  told a session it was silent.
- A session never takes the voice by speaking: the reply hook asks with
  `claim=False`, and so does a prompt nobody typed. While nobody has the voice,
  a session that starts takes it (as the window after `/clear` does), and so
  does your next message; meanwhile pings go through the voice the media keys
  follow, if it answers, else through the pinging session's own. A test that
  drives the reply hook for a session makes it the owner first
  (`tests/test_hook.py`, `own`).
- Every other session pings through your session's voice: "Voice companion
  engine replied: the stream bug is fixed. Question: push it now?", with the
  question kept for the end of the turn or the one the reply ends on. A
  question, a plan or a permission that waits there is said at once, after
  "Voice companion engine waits for you." Its updates are never read. The name
  is the session's last title in its transcript, else the title Claude Code
  gave the hooks, else its folder's name read as words, else "Another
  session".
- Ping mode (`/vc ping`): your own session's turn ends with a ping too, and no
  update is read. Play, with nothing playing, reads the whole reply the last
  ping announced: the reply goes with the ping (engine protocol 4).
- Next, with nothing playing, nothing waiting and nothing newer, says where
  things stand. Every hook event writes the session's record in
  `~/.voice-companion/status`: its name, working, waiting or done, since your
  last message, its last step and what waits. No reply is kept. The record goes
  at SessionEnd. `sessions.note_tool_done` turns a wait that was answered back
  into work, for a hook on PostToolUse; none is registered here yet.
- Pings past three merge into one line ("Two more sessions finished."), checked
  end to end through the hooks and the vendored controller.

### Steps: true verbose, the third rung of the ladder

At the rung of steps a turn is read in full: what the agent is doing is said
the moment it starts, as the engine's kind `step` (a little faster and quieter,
said at once or never, the newest wins, the same words twice in a row once).

- A command is said in the agent's own description, turned into the "-ing"
  form: "Run the tests" is said "Running the tests." A description that cannot
  be read as it stands, or none, is "Running a command."
- A step of a task list is said when it starts, in its present form, and
  "Finished." when it is done: Claude Code's task tools (TaskCreate gives the
  words, TaskUpdate starts the step, TaskCompleted ends it), the older
  TodoWrite, and the desktop app's own task list in its four shapes.
- A helper agent: "A helper starts:" and its description, then "The helper is
  done." when one that was seen to start stops; a page fetched by a helper is
  "Browsing.". A web search: "Searching the web for" and its query. Files:
  "Reading.", "Searching.", "Editing.", "Writing."; any other tool: "Using a
  tool.". A compaction: "Making room in the conversation."
- On trial: "Finished." after a step of more than ten seconds, "Failed." after
  one that failed (a step the user cancels fires none), and the heartbeat,
  "Still working." after twenty seconds with nothing said inside a turn, once,
  never while something waits for the user or a microphone is in use. The
  engine keeps its time; the start of a turn arms it, each tool renews it, and
  the end of the turn ends it.
- Only the main agent's steps are said; a helper only when it starts and when
  it is done. What the agent wrote before a tool call is read instead of the
  step of that call. The agent's bookkeeping (finding a tool, the task list
  itself, the wrap-up box) and the tools that ask the user something are no
  steps of their own.
- The new hook `step` runs in the background (`async`), so no tool waits for
  it, on PostToolUse, PostToolUseFailure, SubagentStart, SubagentStop,
  TaskCompleted, PreCompact and StopFailure. The step a tool call starts is
  said from the PreToolUse hook, after any update, and the heartbeat is armed
  by the start hook and ended by the reply hook at Stop, so that a session open
  before this update, which runs those hooks and not the new one, still ends
  it with its turn.
- The rung of steps no longer says that steps are not read yet.
- Not built: the short sound when the user's message is received, since the
  engine cannot play a sound yet.
- The README says that models other than Claude, such as DeepSeek in the command
  line and VS Code, need `CLAUDE_CODE_ENABLE_TODO_TOOLS=1` for the steps of a
  task list.
- The engine is pinned at its heartbeat and its new `step.` lines.

### Brief mode

`/vc brief` is for listening instead of reading: you hear the agent's own
spoken version of each final reply, and the reply on screen stays as it was
written. Updates and steps are read as in Read mode, by the ladder.

- At the final reply only, the Stop hook goes on with the turn once, with
  `hookSpecificOutput.additionalContext`: a request that asks the agent to call
  the speak tool once with a short, conversational spoken version of its reply
  (plain sentences, no code, paths or lists, ending on one clear question when
  the user must decide something) and to write nothing else. It is the plugin's
  own text (`brief.py`), not a line of the word list: it is not said, and no
  theme may change what the agent is asked.
- The reply is marked as read before the request, and the Stop that ends the
  turn reads nothing. Brief asks once per turn, keyed by `prompt_id`, and never
  at a Stop with `stop_hook_active`. While the request runs, nothing the agent
  does for it is read as an update.
- The plugin declares the speak tool's server, the pinned engine's `vc mcp`,
  under `mcpServers` in `.claude-plugin/plugin.json`. The agent sees the tool as
  `mcp__plugin_voice-companion_voice-companion__speak`, and the request says how
  to load it with the tool search where Claude Code holds it back. The engine's
  server gives no instructions, so a session in Read mode is told nothing.
- Permission: the PreToolUse hook allows the speak tool for Brief's own call
  only, the first call in the turn Brief asked in, and refuses a second one.
  Every other call is left to the user's permissions. No setting is written.
- The spoken version reads as a final reply in this session's controller, which
  the hook makes sure listens first, so Previous and Next reach it.
- A session that was open before the install has no speak tool: a session gets
  a plugin's tool servers when it starts. There the first reply in Brief mode
  says "Brief mode is not working in this session, so replies are read as
  written. Start a new session to use it.", is read as written, and so are the
  session's later replies, until it starts again or `/vc brief` is typed there;
  `/vc` says so. A session that starts or resumes tries Brief again.
- A reply of a few plain sentences with nothing for the eye, an empty reply, a
  reply in plan mode and a turn another hook went on with are read as written.
- The engine is pinned at the commit that has the line above, no instructions
  in the speak server, and a final reply kept in the list during a microphone
  hold counted as taken.

### The engine's priorities and word list are pinned

The pinned engine (f6b3faf) names the kinds final, update, prompt, step and
ping, and ranks them as the plan says: a final reply or an update cuts a
playing update gently, after the sentence being said; updates play live and
are not listed under Previous and Next; while a microphone is in use nothing
is read. Every fixed line comes from its word list. The plugin sends the new
kind names (kinds.py), and a line the engine does not take, as while a
microphone is in use, no longer counts as said, so the first-run line waits
for the next prompt.

### Read mode replaces the dial, the contract and the brief

Voice Companion asks the agent for nothing now: the conversation is what it
would be without the plugin, and the agent's own text is read as it was
written. The entries after this one describe the dial, the contract and the
brief as they were built before, and stay as history.

- `mode` and `ladder` replace `contract`, `final`, `middle`,
  `brief-min-chars`, `brief-words`, `questions` and `alerts`. Read is the mode,
  and the default. The ladder is `final` (the final reply), `updates` (and the
  updates between tool calls; the default) or `steps` (and the steps; they are
  not read yet, so it reads what `updates` reads). A key of an earlier version
  in the settings file is not read, and nothing maps it.
- `/vc read` chooses the mode, and `/vc more` and `/vc less` move along the
  ladder. `/vc` alone, or `/vc status`, shows the mode, the rung, what is read,
  and what to type to change it; it says nothing aloud, since `/vc` is for
  settings. `/vc level` and `/vc report` are gone.
- The final reply is read whole: no brief is looked for, and there is no length
  cap. It is labelled "Final reply." after updates of the same turn, and when it
  takes a minute or more to read, "Final reply, about two minutes.", with the
  hint "Press next twice to skip." The labels "Brief." and "Answer." are gone.
- Questions, plans and permission prompts are always announced; nothing turns
  them off.
- The first-run line replaces the welcome. It is said once, in the session that
  has the voice, and shown there: "Voice Companion reads replies aloud. Press
  play or pause twice quickly to stop a reading, and type /vc to change what is
  read." One press pauses; two quick presses stop. Without the media keys it
  names `/vc stop` instead. The voice says "/vc" as "slash V C", in the agent's
  text too.
- Gone: the format guide given to the agent (`contracts/`), its retraction and
  its switches (`VC_FORMAT`, `format-off`); the brief split, the brief trace and
  its report; and the reasons of verbose, a sentence taken from the agent's
  reasoning and the bare "Still working". The words of a step that the rung of
  steps will read (the description of a command, the started step of a task
  list, the kind of work) stay, in `steps.py`.
- The hook at the start of a session and of each turn is `start`; it was
  `format`. A session that still names a hook that is gone stays silent instead
  of failing. Such a session, open before the update, never runs the start hook,
  so its typed `/vc` commands and new prompts do not reach the plugin until it
  reloads: type `/reload-plugins` in it, or start a new session. `vc status`
  says so. The speech guide an earlier version gave the agent stays in that
  session's conversation until the session ends.
- The corpus holds replies as an agent writes them, read whole, and the dry run
  shows a turn at each rung.

### Confirm checks what you dictated

`/vc confirm` turns Confirm on and off (`/vc confirm on` and `/vc confirm off`
set it; the setting `confirm` is off by default). It is a switch, not a mode: it
works with any mode, and with the voice off, since it checks what was said to the
agent and not what the agent says. While it is on:

- Each message of the user is restated by the agent in its own words before the
  agent does anything. The hook adds a plain note to the message (`additionalContext`)
  and marks the session as waiting; the user's message is never blocked.
- While a request waits, `PreToolUse` refuses every tool call of the main agent
  (`permissionDecision` "deny", with a reason that says what to reply and how to
  turn Confirm off). After review, no tool is left out (above). A helper agent's
  calls are left alone.
- The next message answers it. `go ahead`, `yes` (after review), or the single
  letter `y`, confirms: the session is released and the agent is told to carry the
  request out now. `cancel`
  drops it. Anything else is a correction, and is restated again. The reply must be
  exactly those words, and capitals and the marks that dictation adds (a full stop,
  a comma, a question mark) do not count. An empty Enter cannot confirm, since an
  empty send does not reach the hook reliably, so the letter takes its place.
- A message that ends with `go on without confirm` skips the read-back for that
  message: the agent is told in one line that the phrase is a Voice Companion command
  to ignore, and nothing waits. It counts only at the very end of a message. Sent
  alone after a read-back, it is a `go ahead`.
- A message that is empty, automated (a task notice, "[SYSTEM NOTIFICATION",
  a scheduled wake-up), a `/vc` command, or starts with "/" is never restated. A
  `/vc` line leaves what waits as it was; any other command or skill drops it
  (after review, above).
- Turning Confirm off drops what waits in every session, and each session that was
  told about Confirm is told once, at its next message, that it is off. A cleared
  session is forgotten.
- Scripted runs (`claude -p`, the SDK, `VC_OFF`) are left alone, even with the
  `unattended` setting on: nobody could answer. It works in whichever session the user
  types in, not only the one that has the voice.

The hook is `claude_code/confirm_hook.py`, started as `vc-hook confirm` on
`UserPromptSubmit`, `PreToolUse` and `SessionStart` (when a session is cleared);
the rules and the state are `confirm.py`. The state is a flag, a time and whether the
session was told, for each session, in `confirm-state.json` under a lock, since hooks
run in parallel; what the user wrote is never kept. A state that cannot be read or
written means no refusal: a broken file never holds a session back. The words
are lines of the engine's word list (`confirm.go_ahead`, `confirm.yes_word`,
`confirm.yes`, `confirm.cancel`, `confirm.skip`), and the pinned engine is the one that adds the
last two.

### Earlier unreleased changes

How much is read aloud is one dial now, with five levels and a plain mode that
adds nothing to the prompt, and the spoken summary is called the brief. The
engine also moved to a repository of its own,
[voice-companion-engine](https://github.com/BeardBourne/voice-companion-engine), and this
plugin carries a pinned copy of it.

### Changed

- Code that the voice reads as words gets no pause before or after it; only
  what is left out ("this", "these") brings a pause (engine pin).
- The Chat tab's speak tool setup (`vc setup chat`) is gone, and so is the
  speak tool's standing order to be called after every reply, which made a
  reply heard twice where the hook reads it too. A chat is read like any other
  app, by selecting the text. The `/vc` skill no longer offers `setup chat`.
- A question, a permission prompt and a plan are announced before their own
  words are read: "A question waits for your answer." comes first, in the
  language of the question.
- The dial has four levels now: `plain`, `brief`, `full`, `verbose`. `brief` is
  what `quiet` was, the brief of the final reply and silent updates. The
  first-sentence updates are gone; `middle` is `off`, `full` or `verbose`.
- The second section of the reply is `## Original answer`, so the model writes
  its normal reply there, nothing expanded; `## Detail` is still found. A lead
  sentence before the first pair of `---` lines is read before the brief, and
  the guide says nothing may come before the first pair. The spoken labels of
  the parts (Brief, Answer, Update, Final reply) are now the plugin's own
  words, put together with the engine's duration and hints.
- The spoken summary is the brief, everywhere: the agent writes `## Brief`,
  `summary-min-chars` is `brief-min-chars`, the trace is `brief-trace.jsonl`, and
  `/vc report` says brief. A reply that says `## Summary` is found as before, and
  so is every translated heading. A trace written under the old names still
  counts in the report.
- Three settings replace `summary`, `detail`, `mid-turn` and `thinking-notes`.
  `contract` is on or off. `final` is `brief`, which reads only the brief, or
  `full`, which reads the brief and then the detail. `middle` is `off`, `brief`,
  `full` or `verbose`, and decides what is read of the updates the agent writes
  between tool calls, thinking notes included. A settings file of an earlier
  version is mapped once, and its old keys are taken out: `detail` off is `final
  brief`, `mid-turn` off is `middle off`, `summary` off is `contract off`.
- The contract is rewritten short and concrete, for a model that may not be a
  strong one: one example for each rule, a part for the updates between tool
  calls that depends on the level, and one sentence before any block that is for
  the eye (a table, code of any length, program output, a diagram, a formula),
  or nothing when a listener needs to know nothing, so the block is skipped in
  silence. It replaces the rule about fences longer than ten lines, and asks that
  strike-through carry no meaning.
- A contract that changed says that it replaces the one the agent already holds.
  `/vc level` and `/vc config` say when a change reaches the agent: with the next
  prompt.
- The settings are registered with the engine, which reads, checks and saves them,
  and `vc config` lists the plugin's settings among the engine's. The plugin keeps
  the dial, the mapping of an older file and the refusal of a brief in plain mode.
- The labels are this plugin's words, said as cues. They are said quieter and
  faster than the text and are not sentences of the reading, so a key never
  stops on one. The plugin hands the engine each label and the text as separate
  segments, and the
  engine says the hint, "Press next twice to skip.", when it is due and counts
  it.
- A note of `verbose` is offered to the engine to be added only when nothing is
  playing, paused, held or waiting, in one step. The plugin no longer asks the
  state of the voice first, and a note that is declined uses up nothing of the 25
  seconds.
- A brief is two to six sentences, where it was two to four, and at most
  `brief-words` words.
- The pinned engine reads a literal in code marks only when it is plain words or a
  number (`make test`, `2.1.330`); anything else, and any bare address or path, is
  "this". The contract says so and asks the writer to name a path in words with the
  literal in brackets right after, and a literal in brackets is not read.
- The pinned engine also reads a semicolon between clauses, a colon before more
  words and a dash between two words as a comma: "Cause: the session check ignored
  the expiry." is heard as "Cause, the session check ignored the expiry."

### Added

- `/vc level` shows the level and the three settings beneath it. `/vc level
  plain`, `quiet`, `brief`, `full` or `verbose` sets all three. A combination of
  your own shows as `custom`. The dial stores nothing of its own.
- Plain mode (`contract off`). The hook that gives the contract writes nothing at
  all, not even the first-run line. The final reply is read whole, never split,
  and `final brief` and `middle brief` are refused there, because nothing asked
  the agent to write a brief.
- `middle brief` reads the first sentence of each update, at most about forty
  words.
- `middle verbose` reads every update and, for a step where the agent wrote
  nothing, the reason behind it: a sentence of its long reasoning that states
  what it is about to do, the step of its task list that just started, or the
  description of a shell command. A bare "Still working: reading files." comes
  only after three minutes without any speech. At most one such note comes for a
  group of tool calls and one in 25 seconds, and none while something is being
  read.
- Labels before each part: "Brief.", "Answer." (with how long it takes when that
  is a minute or more, and, the first three times, "Press next twice to skip."),
  "Update." once at the start of a run of updates, and "Final reply." before a
  reply read whole in plain mode when updates came before it. After a sentence
  that introduced a table or a block of code, "Table on screen." or "Code on
  screen." is said, and the block is skipped. English, Japanese and Simplified
  Chinese only. `cues off` turns them all off.
- `brief-words`, the most words a brief may have: 100 by default, from 30 to 300.
  The agent is told the number, and what it comes to in Chinese and Japanese
  characters. The reading does not count words and never cuts a brief short.
- A reply opens with two lines of `---` above the brief, so that its start is easy
  to find in a dark theme. The reading drops them and never speaks them.
- Speech pauses while a program records from the microphone, the engine's
  `mic-pause`, and goes on about a second after it ends. It sees the default
  microphone and the macOS dictation, not another microphone, rests on two
  measured dictations, and holds for ten minutes at most.
- `vc doctor` says the level.
- `scripts/dev/dry_run.py` shows what the hooks read for one turn at each level,
  with a stand-in voice and no sound.
- `vendor/` holds the pinned copy of the engine, and `vendor/ENGINE.json` says
  which engine commit it is and holds a SHA-256 over its files.
  `scripts/release_engine.py` copies an engine checkout in and writes the
  record. `scripts/release_engine.py --check` fails when the copy was edited,
  and a test runs it.
- `docs/replies.md` describes the dial, the contract, the brief and the detail,
  the reasons of verbose, the labels, and what is read when.
- `vc bridge`, the engine's command for a Mac app that hands over sentences and is
  told which one is being spoken, runs through this plugin's `vc` as it is, and a
  test starts it as an app would.

### Fixed

- A reading said through one process is said once. The controller judged
  the process before it took its reports of what it had said, so a reading
  that had been said through looked cut short and its later sentences were
  said again, the last one most often. The engine's fix is pinned
  (`6542d6c`); its changelog has the details.
- In an English reply a run of text in a script the voice cannot read is said as
  "this", and a list of them as "these", and no script is named. This is the
  engine's rule; its changelog has the details.
- `scripts/dev/demo_video.swift` ended only when killed: after it wrote its file
  it waited on the main thread for an answer that can come on the main thread. It
  now ends in the answer, or fails with a message after a minute.

### Moved

- The rules, voices, languages, playback, `vc say`, the Quick Action, the chat
  tool, the media keys and Kokoro are the engine's now. Their code, tests,
  sample texts and documents (`docs/rulebook.md`, `docs/engines.md`) went with
  it.
- The plugin's own Python code is in `vc_agents/` instead of
  `voice_companion/claude_code/`, so nothing of the plugin is called
  `voice_companion` and shadows the engine's package. The brief split, the
  settings that only an agent's replies need, the sentence for a plan and the
  brief report were taken out of the engine's files into it.
- The plugin reaches the rules only through the engine's `prepare` function.

### Next to the standalone reader

- `~/.voice-companion/bin/vc` runs the reader when it is installed and this
  plugin otherwise. It carries a number, and no copy writes over a higher one.
  Inside Claude Code, `/vc` is always the plugin's own.
- A hook sends commands only to a playback controller that speaks its own
  protocol number. One of another number is asked to finish its reading and
  leave, and the hook starts its own controller. `/vc interrupt` always works.
- After an update, only the helpers of the old plugin folder are asked to leave.
- A setting this plugin does not know is kept when it saves another, so the
  reader and the plugin never reset each other's.
- `/vc doctor` says which copy of the engine answers `vc`.

## 0.1.0

The first release as a Claude Code plugin. Earlier, the project was a set of
install scripts called Agent Radio.

### Listening

- Reads the final reply, updates written during a turn, questions the agent
  asks in a dialog, plans waiting for approval and permission prompts.
- A short thinking note is read when the agent wrote nothing else before a
  tool, because some apps show it as a progress line.
- Summary mode: the agent leads with a short spoken summary; the detail can be
  switched off.
- One session is read aloud at a time. `/vc here`, `/vc sessions` and
  `/vc move` say which. A session that stays silent because another has the
  voice says so once. After `/clear` the voice follows the session that
  continues, and a restart of the Mac frees it.
- A new prompt stops what is still being read. A final reply replaces updates
  still waiting; an alert goes to the front of the line.

### Voices and languages

- Each reply is read by a voice of its own language, detected on the machine.
- Per language the best installed voice is chosen: Siri, then Premium,
  Enhanced and basic. `/vc voices` shows the result; `/vc config voice.ja NAME`
  overrides it.
- Phrase packs for Japanese, Chinese (Simplified and Traditional), Korean,
  Spanish, French, German, Portuguese and Italian.
- In those languages too, an aside in brackets is left out unless it warns.
  In Japanese and Chinese a sentence ends at `。` and never at `.`, and a
  space, which the voices run straight over, is spoken as a short break.
- Japanese has more rules of its own, each measured on the Siri voice and on
  Kyoko. A date and the weekday in brackets after it are said: 2026/11/19(木)
  is 2026年11月19日木曜日. A range says から. A minus sign, and the triangle
  that stands for it in accounts, say マイナス. Money and unit signs are said
  in words, a decimal keeps its point, and marks that only decorate are left
  out.
- An English voice cannot read other scripts: one engine said "Chinese
  letter" for every character, another skipped them. In an English reply
  full-width forms are read as their plain twins, and key signs such as ⌘ say
  their names.
- `/vc setup` adds Siri voices and the media keys in a private Python
  environment.
- `/vc setup kokoro` installs Kokoro, an open neural voice, as an optional
  engine with 41 voices in six languages. Engine voices are chosen like any
  other voice, for example `kokoro:bf_emma`. Every file it downloads is
  checked against a SHA-256 kept in this repository.
- A voice is used only for a language it can read; setting one for the wrong
  language is refused with the reason.

### Speech rules

- Paths, commands, flags, settings, versions, addresses, links, requests,
  comparisons, units and counts are spoken as words.
- Code blocks and tables are replaced by the sentence that introduces them.
- Expressions that cannot be read are called "this" instead of being
  mislabelled.
- Text is read, never obeyed: speech commands written in a reply are opened
  up, no pause is longer than two seconds, control characters are dropped.
- A dash between two parts of a sentence is a break for every voice.

### Control

- `/vc` commands run at once, without a model turn.
- Media keys: pause, resume and interrupt on play/pause. Previous and next
  move by a sentence when pressed once and by a reply when pressed twice
  quickly. `vc previous` and `vc next` do the same from a key of your own.
- `~/.voice-companion/bin/vc` works from any terminal and survives updates.
- `vc say` reads any text aloud, from its arguments, the clipboard or a pipe.
- `vc setup quick-action` adds "Read with Voice Companion" to the Services
  menu of every app, for selected text.
- `vc mcp` is a tool server with a `speak` tool for chat apps, which run no
  hooks; `vc setup chat` registers it with the Claude app.
- Readings form a list: after going back, the later ones follow by
  themselves, and the next key works after a reading has ended.
- `/vc doctor` checks the installation, including whether hooks are running
  in the current session.

### Care

- Scripted runs such as `claude -p` are neither spoken nor given the format
  guide, unless `unattended` is on.
- Text reaches the speech process on standard input, never on a command line.
- A failed voice is retried once with a plain voice of the same language, and
  the reason is shown by `/vc status`.
- A hook never fails the session: a broken setting or a state folder that
  cannot be written means silence, not an error.
- An update lets the current reading finish before the new code takes over.
