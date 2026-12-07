---
name: vc
description: Control Voice Companion, the plugin that reads replies aloud. Use when the user wants to turn the voice on or off, play, pause or stop a reading, go to the previous or next sentence or reading, hear more or less of a turn (more or less: ping, the final reply, the updates between tool calls, the steps), turn Brief (the agent's spoken version of each final reply) on or off, turn Confirm (the dictation check) on or off, change the voice or the speed, read some text aloud, test the sound, check the installation, or see what Voice Companion is doing now.
argument-hint: more | less | brief [on|off] | confirm [on|off] | here | free | attended [on|off] | on | off | play | pause | stop | previous | next | voice [name] | speed [number] | say TEXT | test | setup [kokoro | piper | espeak | quick-action] | doctor | help
allowed-tools: Bash(vc *)
---

Arguments: $ARGUMENTS

Voice Companion is controlled with the `vc` command, which this plugin puts on the Bash tool's `PATH`. Run it exactly once with Bash:

- No arguments, or a request to see the state: run `vc --session ${CLAUDE_SESSION_ID}`. It shows the state and says nothing aloud.
- `help`: run `vc help`. It lists the commands and the media keys.
- `brief`, `brief on` or `brief off`, or a request to hear a short spoken version of each final reply, or the reply as written again: run `vc --session ${CLAUDE_SESSION_ID} brief` with the same words. With neither `on` nor `off` it turns Brief the other way. While Brief is on, the Stop hook asks you once at the end of each turn to call the speak tool; do only what it asks. A session that was open before Voice Companion was installed has no speak tool: tell the user to start a new session for Brief.
- `more` or `less`, or a request to hear more or less of a turn: run `vc more` or `vc less`. The ladder goes from Ping (the first paragraph of the reply when a turn ends, and one line when something waits), to the final reply alone, to the final reply and the updates between tool calls, to all that and the steps. Either one turns the voice on when it is off.
- `confirm`, `confirm on` or `confirm off`, or a request to have messages restated and confirmed before the agent acts (the dictation check): run `vc confirm` with the same words. With neither `on` nor `off` it turns Confirm the other way.
- `on` or `off`, or a request to turn the voice on or off: run `vc on` or `vc off`. The first `vc off` ever also suggests `vc less`, down to Ping; keep that line in the reply.
- `play`, `pause`, `stop`, `previous` or `next`: run `vc` with the same word. They are the media keys as commands. `stop` ends what plays and drops what waits, as a double press of play/pause does. `previous` and `next` move by a sentence, or by a reply when pressed twice quickly. `next`, when nothing plays and nothing newer waits, says where things stand.
- `voice` alone: run `vc voice` and reply with the voice each language gets. `voice NAME`: run `vc voice` with the name as one quoted argument. A name that is no voice lists the voices it matches, such as a language (`en`, `ja`) or a part of a name: reply with at most five matching names. `voice auto` gives the choice back to Voice Companion.
- `speed` alone says how fast the voice speaks. `speed NUMBER`: run `vc speed` with the same words; the number is words a minute, from 90 to 400.
- `attended` alone says whether background sessions are read. `attended on` or `attended off`: run `vc attended` with the same words. Claude Code marks background and child sessions unattended, and the plugin stays silent in them by default; `attended on` makes this machine's sessions read from their next hook.
- `say ...`: run `vc say` with the text as one quoted argument.
- `test` or `doctor`: run `vc` with the same word. `doctor` also lists the sessions Voice Companion has seen.
- `setup`, `setup kokoro`, `setup piper`, `setup espeak` or `setup quick-action`: run `vc setup` with the same words. `setup quick-action` adds a Services menu entry that reads selected text in any app. `setup kokoro` installs an optional neural voice and downloads about 500 MB; give it a timeout of ten minutes. `setup piper` installs another neural voice with two English voices, about 240 MB of downloads and 0.7 GB on disk; give it a timeout of ten minutes too. `setup espeak` uses the espeak-ng program on Linux; macOS is not offered it. Plain `setup` makes a private Python environment and downloads PyObjC, which can take a minute; give the command a timeout of five minutes. If the download is blocked, tell the user to run `~/.voice-companion/bin/vc setup` in a terminal.
- A rare switch, such as turning the media keys off (`media-keys off`), choosing a voice for one language (`voice.ja "NAME"`; language codes are `en`, `ja`, `zh`, `zh-Hant`, `ko`, `es`, `fr`, `de`, `pt`, `it`), or the replies that Confirm settles at once (`confirm-words "yes, go ahead"`, `decline-words "no, cancel"`; `""` brings the defaults back): run `vc config` with the same words. It is not in `vc help`. Quote a voice name that contains spaces, and a list of replies as one argument. A list replaces the whole setting: to add a reply, show the list with `vc config confirm-words` first and give it again with the new reply.

The voice follows the user from session to session: a message, or an answer to what waited, moves it. `here`, or a request to keep the voice in this session: run `vc --session ${CLAUDE_SESSION_ID} here`; the voice then stays there, whatever the user does elsewhere. `free`, or a request to let the voice follow again: run `vc free`.

Do not use shell metacharacters or extra commands. Reply with the command's output in one or two short sentences; for `help`, keep its lines as they are.
