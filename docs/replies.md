# How a reply is read

Two things shape what you hear from a Claude Code session.

- **The ladder and the brief switch** in [`vc_agents/`](../vc_agents/) decide what is
  read: the plugin picks the text out of the session and hands it to the
  engine.
- **The rulebook** of the engine turns that text into speech. It is the
  engine's
  [rulebook](https://github.com/BeardBourne/voice-companion-engine/blob/main/docs/rulebook.md),
  and it treats a reply as any other text.

With Brief off the conversation is what it would be without the plugin: no hook
adds a word to it. A good reading of any reply belongs in the rulebook. Brief
asks the agent for one thing, once a turn, after its reply.

## The agent's own words

With Brief off, the agent's own text is read
as it wrote it: the final reply whole, with no length cap, and, by the ladder,
the updates it writes between tool calls. The keys skip and stop a reading, and
a new prompt stops what is still being read.

## Brief

Brief is for listening instead of reading: a switch, `/vc brief` (or `/vc brief
on|off`), the setting `brief`. It works at every rung above pings. Nothing is
asked of the agent during a turn, and the reply on screen stays as it was
written. At the final reply only, the Stop hook goes on with the turn once: it
answers Claude Code with `hookSpecificOutput.additionalContext`, a request that
asks the agent to call the speak tool once with a spoken version of its reply —
the reply's language, at most six short sentences, outcome first, one idea each,
things named by what they do rather than by path, code or link, ending on one
clear question when the user must decide something — and to write nothing else.
The request is the plugin's own text (`REQUEST` in
[`claude_code/brief.py`](../vc_agents/claude_code/brief.py)); it is not said, so
it is not in the engine's word list. `decision: block` would go on with the turn
too, but it shows as a hook error, with the request as a message of the user's.

- **The speak tool** is the pinned engine's `vc mcp`, declared under
  `mcpServers` in `.claude-plugin/plugin.json` (not in a `.mcp.json`, which
  Claude Code would also offer to anyone working on this repository as a server
  of the project). The agent sees it as
  `mcp__plugin_voice-companion_voice-companion__speak`, and the request names it
  so, with the tool search query that loads it where Claude Code holds tools
  back. It reads its text as a final reply, so Previous and Next reach it; the
  PreToolUse hook makes sure this session's controller listens first, so the
  spoken version goes into this session's list.
- **Permission.** The PreToolUse hook answers `permissionDecision: allow` for
  Brief's own call: the first call of the speak tool in the turn Brief asked in,
  matched by the session and the turn's `prompt_id`. A second call there gets
  `deny`, with a reason that tells the agent to write nothing more. Any other
  call of the tool gets no answer from the plugin, so Claude Code's permissions
  and the user's decide. An allow at PreToolUse means no permission prompt is
  shown, so no `PermissionRequest` or `Notification` comes for the call. Nothing
  is written to the user's settings. The tool answers a reading it took with
  "Done: Voice Companion has the text. Nothing more is needed for it.", which
  gives the agent nothing to comment on screen after the call. It is a
  statement, not an order, since the user may ask for a reading in the middle
  of other work.
- **An older speak tool.** A speak tool of any other server named after Voice
  Companion, such as `mcp__voice-companion__speak`, which the Claude app's own
  server gave Code-tab sessions with the order to speak after every reply, is
  refused at PreToolUse on every rung, whoever calls it, with a reason that says
  Voice Companion reads the replies itself, and asks the agent not to call it
  again or mention it and to go on as if it had run. The words fit a call at the
  end of a reply, as that server asks, and one in the middle of the work. Nothing
  is read for the call. When the agent writes only text after the refusal, such
  as a comment on it, the turn's reply is the text it wrote with the call: the
  Stop reads that, and Brief asks for its spoken version. A turn that goes on
  with other tools reads that text as an update, at the rung of updates, and
  ends on its own final reply. The hook state keeps only which turn had such a
  call; the text comes from the transcript. The Claude app keeps that server
  until it is quit and opened again.
- **The guard.** Brief asks once per turn, keyed by `prompt_id`, and never at a
  Stop with `stop_hook_active`: Claude Code does not stop a hook that always goes
  on, and a turn whose agent runs tools is not stopped by its count of
  continuations either. A Stop with no `prompt_id` is read as written. The Stop at
  which Brief asked, sent again (Claude Code may send a Stop twice), does nothing
  at all, also once the turn has ended: the request runs, the next-step box stays
  for the turn's end, and so does the turn's heartbeat.
- **What is read.** Before it asks, the hook marks the reply as read, so nothing
  reads it later. While the request runs, PreToolUse reads nothing of the turn:
  the tool search and the speak call are not updates. The Stop that ends the turn
  reads nothing either: its `last_assistant_message` is what the agent wrote
  after the speak call, not a reply. A question kept for the end of the turn is
  dropped then: the spoken version ends on the question itself. The record of
  where the session stands takes what waits from the held reply, so a reply that
  ends on a question leaves the session waiting on it.
- **The choices in it.** When the turn ends on the desktop app's next-step box
  with two reply buttons or more, the request asks the agent to end its spoken
  version on the box's question and then say the choices in the buttons' own
  words, the last after "or", with no comma inside a choice (`brief.CHOICES`, with
  the labels quoted). Said that way, they come in the agent's voice right after
  the question.
- **The choices after it.** When the spoken version does not name every label
  after all, the Stop that ends the turn says their line of choices
  ("Choices: push it, or wait for CI.") right after it. At the speak call it
  allows, the hook compares the call's text, as the voice says it, with the labels
  kept for the turn's end, and Brief keeps a flag that holds the time of the call;
  the Stop takes it once, so that Stop coming again says no second line. The line
  is a final reply that names the spoken version in `follows`: the first final
  reply the speak tool added to the session's list after that time. The engine
  says it right after the spoken version and lets no prompt line or ping in
  between, which would make the choices sound like the answers to another
  question; when something else was said after the spoken version, the line is
  not said at all. When the spoken version is not in the session's list, the line
  is not said either: it would follow nothing. It goes into the list after the
  spoken version, so a replay of that plays on into it. A turn that ends on an
  error after the speak call (`StopFailure`) says the line the same way, before
  the line that it stopped. The box is kept for its turn however long Brief's
  continuation takes, so a slow one still has its choices and its buttons.
- **No spoken version.** When that last Stop comes and the agent never called the
  speak tool, the reply the hook held is read as written. One such turn is no
  sign that Brief cannot work in the session: a model may answer in text once.
  After two in a row, most often because the session started before the plugin
  declared the server, the voice says `brief.unavailable` once, and the session
  reads its replies as Read does until it starts again or `/vc brief` is typed
  there. `/vc` says so. `/vc brief` counts the turns from none again, also after
  a single miss.
- **The user moves on.** When the user sends a message in another session while
  the request runs, the speak call is refused (the spoken version would be read
  in the middle of the other session), and the Stop that ends the turn pings the
  held reply, as any session without the voice pings its reply. It does so after
  a speak call that came before the move too: the user's message stopped that
  reading, which takes longer than the few seconds to the turn's end, and Play
  reads the reply after the ping. A turn whose request ends on an error
  (`StopFailure`, such as a usage limit) reads the held reply as written; neither
  counts against Brief.
- **Read as written.** A reply of a few plain sentences, with nothing for the eye
  (at most 40 words and 300 bytes), an empty reply, plan mode, the voice off, and
  a turn another hook went on with are read as Read reads them.
- **New sessions.** Claude Code connects a plugin's tool servers when a session
  starts. A session that was open before the install has the hooks (they run
  from the plugin's folder) but not the server.

## Ping

Ping, the bottom rung of the ladder, is for when you are away from the screen. A turn that ends says a short
ping: the session's name, the first paragraph of its reply, and what you need to
do, the line of what waits or the question the reply ended on: "Voice companion
engine replied: the stream bug is fixed. All tests pass. Question: push it now?"
The first sentence is always said, cut at 40 words; the whole sentences after it
in its paragraph follow while the whole stays within 50 words, and a lead-in at
the end of the paragraph, which says nothing alone, ends it. What is said always
ends with a stop, so an item of a list does not run into what follows. A line in bold that stands as a heading ("**What changed:**") is passed
over as a heading is. The items of a list are said together, up to three ("Fixed
the stream and added a test."), and a lead-in that ends with a colon takes what it
leads to: the next sentence ("Here is what I found: the cache is stale."), or the
items of its list ("Two options: ship now and wait."). The question the reply ends
on is never taken into the lead-in nor into the first paragraph: it is said once,
after "Question:". It comes with the sentences of its own paragraph that lead up
to it, from the paragraph's start and whole, within the same 50 words, so that
"Want it?" says what it offers: "I can also write a short guide. Question: Want
it?". A question that is a paragraph of its own is said alone, and so is one the
first paragraph already led up to. A question the first sentence says already is
not said again. A turn that ends on an error, such
as a rate limit, says so instead: "Voice companion engine stopped on an error." A
question, a plan or a permission that waits is said as its line, at once. No
update is read, whatever the ladder says. Play, with nothing playing, reads the
whole reply the last ping announced, prepared as Read reads it: with the question
the turn ended on in the next-step box, and the choices of its reply buttons. The
ping leaves those choices out and stays short: it tells a listener away
from the screen who is done and what they ask, between other readings, and past
three pings they merge; the choices matter once the user answers, and Play has
them. `/vc less` reaches it; `/vc more` goes back.
Moving along the ladder while the voice is off turns it on: the first `/vc off`
suggests `/vc hear pings` instead.

## The ladder

How much of a turn is read is a ladder of four rungs, the setting `ladder`.
`/vc more` and `/vc less` move one rung, and `/vc` shows where you are.

| Rung | What is read |
|---|---|
| `ping` | the first paragraph of the reply when a turn ends (see Ping) |
| `final` | the final reply |
| `updates` (the default) | the final reply, and the updates between tool calls |
| `steps` (experimental; `/vc hear everything`) | all that, and the steps the agent takes |

Questions, plans and permission prompts are read at every rung. How a reply is
read is a second setting, Brief: in full with it off, in brief with it on (see
Brief). The commands, and the reader app's menu, Agent Replies, name the two
apart: how much you hear, and how a reply is read.

## What the hooks pick up

| Claude Code event | What the plugin does |
|---|---|
| `SessionStart` | Notes the session. Writes the shared `vc` command and records where this plugin lives. Says the first-run line once, if this session has the voice. A session that starts or comes back tries Brief again. |
| `UserPromptSubmit` | Runs a typed `/vc` line at once, always: capitals and a full stop at its end do not count, and neither does the slash when the line is `vc` and one command. Your own message moves the voice to this session and always stops what is still being read, here and in the session it left. While another session still waits for you in its turn, the prompt lines of other sessions are kept: one that waits is said at once and one that is being said is said to its end; the session it left hands its lines to this session, which says them. A line whose wait you answered meanwhile goes with the reading. Starts loading an engine voice if one is chosen. At the rung of steps, arms the heartbeat of the turn. |
| `PreToolUse` | Reads what the agent wrote before the tool, at the rung of updates and above, unless the call waits for you: then only its prompt line is heard. Says a question or a plan that the tool is about to put to you, as a prompt line. At the rung of steps, says the step the tool starts when nothing was read for it. In another session, only the prompt line, after the session's name. In Brief mode, allows the speak tool for Brief's own call, and notes whether its text, as the voice says it, names the reply buttons of the turn's next-step box. In every mode, refuses the speak tool of an older setup. A call that Confirm refuses says nothing, and neither do the two it lets run, its `unlock` tool and the tool search. Keeps a digest of the prompt that a timer, a wake-up or a session started on the agent's brief will send, so that it moves nothing when it comes. |
| `PermissionRequest` | Says "Approval needed:" and what the call does, in plain words, as a prompt line, as Claude Code is about to ask. In another session, after the session's name. |
| `Elicitation` | Says that a tool server asks you to fill in a form or to open a web page, as a prompt line. In another session, after the session's name. |
| `PostToolUse`, `PostToolUseFailure` | At the rung of steps: "Finished." after a step of more than ten seconds, "Failed." after one that failed. Renews the heartbeat of the turn. In every session, a wait that was answered is over in the session's record; a helper's call ends only what that helper asked, and so does its next call. |
| `SubagentStart`, `SubagentStop` | At the rung of steps: "The helper is done." when a helper it saw start stops. In every session, a helper that stops ends what it asked. |
| `TaskCompleted`, `PreCompact` | At the rung of steps: "Finished." when a step of the task list is done, "Making room in the conversation." before a compaction. |
| `Stop` | Reads the final reply, from the text Claude Code hands over, then the question of the desktop app's next-step box and the choices of its reply buttons. In Brief mode, asks the agent for its spoken version instead, naming those buttons, and at the `Stop` that ends that turn says the choices right after it, unless the spoken version named them. In Ping mode, and in another session, says the ping. Ends the heartbeat of the turn. Keeps what the turn lists as waking the session later (`session_crons`), and forgets the session's timers it no longer lists. With Confirm on, tells it whether the turn ended on a question for you, with the labels of the reply buttons the desktop app showed under it, so that a plain yes or no after it, or one of those labels, is that question's answer; a `Stop` that comes again in the turn after another hook made the agent go on (`stop_hook_active`) and finds no question leaves what the first one told it. The same `Stop` sent twice reads nothing twice and tells Confirm the same. |
| `StopFailure` | A turn that ended on an error, such as a rate limit, sends no `Stop`: says once that it stopped ("Voice companion engine stopped on an error."), at once in the session that has the voice, as a ping from another; the session's record says it is done. Ends the heartbeat of the turn. In Brief mode, a reply held for a spoken version that will not come now is read as written instead of that line; after a spoken version that did not name the next-step box's choices, their line is said right after it, before that line. |
| `Notification` | For a permission prompt only: says what no other hook covered, such as the sandbox asking for the network. Never a second line while the session's record says that its turn waits on a line that was said, whatever the words of the notification: the terminal's name no tool. A question the turn ended on is no such wait, so a dialog that opens while the session rests is said. A wait that no line announced and that names no tool is "Approval needed." (The session hook receives it and hands it to the prompt hook.) |
| `SessionEnd` | Gives the voice up if this session had it, and stops its playback. The timers and wake-ups the session set end with it. Forgets a question kept for the end of its turn, and a reply Brief held for a spoken version that never came. Forgets Confirm's question of the last turn, with the labels of its reply buttons, and leaves a request that waits for your answer. |

Every event also writes a small record of where the session stands, in
`~/.voice-companion/status`: its name, whether it works, waits for you or is
done, since your last message, its last step, and the line of what waits,
marked `ended` when that is the question the turn ended on, which blocks
nothing. No reply is kept there. Next, pressed when nothing plays, nothing waits and
nothing is newer, says one line from these records: "Working for about three
minutes. Last step: running the tests. One other session is working. Voice
companion engine waits for you. Question: push it?" The record goes when the
session ends. No hook tells of a turn stopped with Esc, so a session that works
and has sent no news for ten minutes is said to have sent none ("No news for
about forty minutes."); a helper at work, or a call that ends, is news. A record
from before the Mac started is left out.

## Sessions: the voice follows you

The voice follows the session you last acted in: where you sent a message or
answered what waited for you (a permission, a question, a plan). `/vc stay` holds
it in its session, whatever you do elsewhere, until `/vc stay` in another session
or `/vc follow`. Your message moves it there at once and silently: the media keys act on that session from then on, and
what the session you left was reading stops. Messages that Claude Code or
another agent sends, such as the notice of a finished background task, the
hand-back of another session or a helper, or a timer Claude set, and scripted
runs such as `claude -p`, never move it, and neither does a typed `/vc` line.
Nor do prompts that come back by themselves: a `/loop` or a timer when it fires, a
wake-up, a scheduled task of the desktop app, and the first message of a session
the desktop app starts or hands a task to. Most come marked; a timer, a wake-up
and a session started on the agent's brief come as plain text. So the hook keeps
a digest of such a prompt (never its words, in `~/.voice-companion/scheduled.json`)
when the tool that sets it is called, and from the list of what will wake the
session that Claude Code hands over at the end of every turn, and knows it when
it comes where it fires: a timer or a wake-up in the session that set it, a timer
saved with the project in a later session of that folder, a new session's brief
once, wherever it opens. The same words typed in any other session are yours. In
the session that set it, a timer counts until it is gone from that list (you
stopped the loop, it ran out), the session ends, or 30 days pass, as Claude Code
ends recurring jobs then; a wake-up counts only around the time it is due.

Messages from programs come in tags of their own (`<task-notification>`, `<tick>`,
`<mcp-polling-update>` and the like), or open with words such as "A message
arrived from web-app:" or "Another Claude session sent a message while you were
working:". A tag whose name has a "-" or a "_" is always a program's, so a tag
Claude Code adds later moves nothing either; of the tags of one word, only those
Claude Code uses are. A message of yours that starts with a tag of its own, such
as `<div> is misaligned`, is yours, and so are pasted text and a shell command
you typed in the prompt. One that starts with a component of your own named with a
"-", such as `<my-button> does not render`, is taken for a program's: it moves
nothing. What an editor or the desktop app puts before your words (the open file,
a selection, a terminal's selection, the element you picked in a preview, an
attached issue or files) does not hide your message. A Stop hook that makes the
turn go on sends no message at all.

A session never takes the voice by speaking. While nobody has it, after its
session ended or after the Mac started again, a session that starts takes it,
as the window after `/clear` does, and so does your next message. Meanwhile the
pings of the others go through the voice the media keys follow, if it still
answers, or else through the pinging session's own.

Every other session pings through the voice of yours, so nothing talks over
anything: a ping when its turn ends, "Voice companion engine replied: ...",
and the line of anything that waits for you there, after its name ("Voice
companion engine waits for you. Approval needed: run the tests."). A session's name
is its title as Claude Code shows it: the name you gave the session last, read from
the end of its transcript, where a rename shows at once; else the title Claude Code
hands the hooks; else the title Claude Code made up for it; or else its folder's
name read as words, and
"home folder" for your home folder, whose name is your login. Pings that pile up
are said one after another at the next pause, after the replies of the session
that has the voice, and a reply of that session cuts a ping that is being said,
after its sentence. A session that finishes again before its ping is said is
announced once, with its newest reply. Past
three, the rest are one line ("Two more sessions finished."). Play, with
nothing playing, reads the reply the last ping announced, whichever session it
came from, and keeps it out of your list; the other keys stay with yours. A
reader app that takes the Play key through the engine's bridge is asked first,
and reads the selection when there is one. When the
voice comes to a session, its list becomes its last ten replies, read from its
transcript and not played, so the keys go through that session's own replies.

Subagents are never read, and scripted runs such as `claude -p` are never read.

Confirm, which is off until you turn it on with `/vc confirm`, has a hook of its
own on `UserPromptSubmit`, `PreToolUse` and `SessionStart` (when a session is
cleared). It reads nothing aloud. It adds a note to each message you send, and
refuses the agent's tools while a request waits for your answer, in every session
you type in, whether or not it has the voice. A reply made only of the words of one
list (`confirm-words`, `decline-words`) is settled by the hook; the agent judges any
other reply, as it judges a new message that says to act without a read-back, and
passes on what it judged with the `unlock` tool of the plugin's server,
`mcp__plugin_voice-companion_voice-companion__unlock`. Confirm's hook answers that
call with `permissionDecision: allow`, as the reply hook answers Brief's call of the
speak tool, so it asks for no permission, and releases the request before the tool
runs; the tool itself only answers. Only a call in the turn of your message releases
anything: the hook keeps that turn's `prompt_id`, and refuses the call in a turn you
did not start, such as a task notice or a wake-up. The tool search runs too, so that
the agent can load the tool.

A plain yes or no after a turn that ended on a question of the agent's own is that
question's answer, not a message to read back. The reply hook's `Stop` tells Confirm
whether the main agent's turn ended on a question for you, the same question the
session's record holds: the one in the desktop app's next-step box of that turn (the
agent's `mcp__ccd_turn__wrap_up` call with an `ask`, seen at `PreToolUse`), else the
one the reply ends on, and in a turn Brief went on with, the reply Brief held. Brief
adds one that the record does not hold: the question its spoken version ends on,
which you heard. Only that it ends on one is kept, at the speak call Brief allowed,
and it counts while the session still has the voice at its `Stop`. A turn that ends
while a request waits is a read-back, and keeps nothing. A message that one list
makes up is then the answer, unless the record of another session says that
something waits for you there that came since, a question its turn ended on or a
permission: you may have heard that one last, and be answering it. Once you answer
that one, its record no longer waits, and the plain answer counts again. Nothing is
restated and no tool is held, and the agent reads a short note, in place of a
read-back note, that you said a plain yes or a plain no, which it takes as its
answer. Your next message, and any other prompt that starts a turn, such as a
command, a task notice or `/vc setup`, forgets the question; any other typed `/vc`
line starts no turn and leaves it. The session hook's `SessionEnd` forgets it too,
and leaves a request that waits; turning Confirm off forgets both. The hour does
not: the question counts however long you take, since it stays on the screen and
holds nothing back, while a request that waits keeps its hour (`ANSWER_WITHIN`),
after which a message is a new one. Only Confirm's clean-up of old records goes by
the clock: a session's record two weeks old goes (`FORGET_AFTER`), and so do all but
the 50 latest (`MAX_SESSIONS`). A `Stop` that comes again in the same turn
(`stop_hook_active`), after another hook made the agent go on, leaves the question
of the turn's first `Stop` unless it finds one itself: the first `Stop` took the
next-step box to read its question, and the box still shows. The box shown again in
that turn with no question forgets it. The same `Stop` sent twice, the same turn
ending on the same words, finds the box the first one took, and tells Confirm the
same question and labels.

The next-step box's question may have reply buttons under it: the entries of the
call's `actions` that have a `label` and no app `action`. A click on one sends its
label as your message. The reply hook keeps the labels with the question at
`PreToolUse` and passes them on at `Stop`, and Confirm keeps them with the time
of the question and forgets them with it. A message that is one of them is the
question's answer under the same conditions as a plain yes or no, and is matched
before the lists: the label as written, spaces aside, or else the only label it
matches as the lists compare a reply, without capitals and marks. Labels that
differ in marks alone, such as `+1` and `-1`, are told apart only as written: a
message that could be either is read back. Nothing is restated and no tool is held,
and the agent reads a short note that it picked the option, named as the agent
wrote it: the agent acts on it, and after an option that declines the offer it
says so in one short sentence. A message that only starts with a label, or adds
words to it, is a new message. Typed, a label counts as clicked: the hook cannot
tell them apart. While a question another session asked since still waits, a
label is read back as a plain yes or no is, since it may be meant for that one
(the owner's choice, 2026-11-29). See the [README](../README.md#confirm).

## The final reply

The final reply is read whole, from the text Claude Code hands over at the end
of the turn. Nothing is split, cut short or left out for its length; the
rulebook leaves out what is for the eye, such as a table or a block of code, and
says a label after a sentence that introduced one. A final reply drops updates
that are still waiting to be read: the answer has arrived. A question kept for
the end of the turn is read after it, with the choices of its reply buttons (see
below).

## Updates between tool calls

The text the agent writes before a tool is an update. Each block of text is
remembered by its id and read once, at the rung of updates and above. Thinking is
not read: the ladder is about what the agent writes and the steps it takes.

## Labels

A listener cannot see where one reading ends and the next begins, so a short
label is said where it helps. The words are this plugin's, in English, Japanese,
Simplified Chinese and Spanish; a reply in another language gets none. They are
always said: no setting turns them off.

| Label | Said |
|---|---|
| "Update." | once at the start of a run of updates, never before each one. A new run starts with a new prompt, after a final reply, or after two minutes in which nothing was said |
| "Final reply." | before a final reply that comes after updates of the same turn |
| "Final reply, about two minutes." | before a final reply that takes a minute or more to read, whatever came before it |
| "Press next twice to skip." | after the label of a final reply that takes a minute or more, the first three times only |
| "Table on screen.", "Code on screen." | after a sentence that introduced a table or a block of code, which is skipped |

A label is quieter and faster than the text, and it is not a sentence of the
reading: a key never stops on it, and Previous and Next count the sentences
only. The plugin builds each label from its own words (`cues.label` in
`vc_agents/cues.py`) and hands the reading over as segments, a label marked as a
cue and the text between. No word of a label is in the reading's own text, so a
controller that does not know cues reads the text and no label.

The hint is offered with every label that says a length. The engine decides
when it is due, says it, and counts it in `hints.json` in the state folder; the
plugin keeps no count.

## Steps

The rung of steps, `/vc hear everything`, is experimental. At it a turn is read
in full: what the agent is doing is said
the moment it starts. What is said for each tool, and when:

| What the agent does | What you hear |
|---|---|
| runs a command | its own description of it: "Running the tests." |
| starts a step of its task list | the step: "Checking the queue rules." |
| starts a helper agent | "A helper starts: explore the auth module." |
| a helper finishes | "The helper is done." |
| searches the web | "Searching the web for" and the query |
| reads a web page | "Browsing." |
| reads or searches files | "Reading.", "Searching." |
| edits or writes a file | "Editing.", "Writing." |
| uses any other tool | "Using a tool." |
| finishes a step of its task list, or a step that took more than ten seconds | "Finished." |
| a step fails | "Failed." |
| compacts the conversation | "Making room in the conversation." |
| says nothing for twenty seconds | "Still working.", once, and never while something waits for you or a microphone is in use |
| you send a message | a short, quiet sound |

"Finished.", "Failed." and "Still working." are on trial and may go. The steps of
a task list come from Claude Code's task tools, which are on by default only for
some Claude models; other models need `CLAUDE_CODE_ENABLE_TODO_TOOLS=1` (see the
[README](../README.md#steps)). `/vc more` says so when it reaches the steps in a
session of the command line or VS Code that has not turned them on. How it works:

- **The words.** `vc_agents/steps.py` finds them. A command is said in the
  agent's own description of it, turned from an order into what is going on: it
  writes "Run the tests", and the voice says "Running the tests." A step of a
  task list is said in its present form, the `activeForm` that the task tools
  give, or its words turned the same way (the desktop app's list). A helper is
  said with its description. Words that cannot be read as they stand, such as a
  path, are not said: the line without them is ("Running a command.", "A helper
  starts."), or nothing for a step of a task list. Every line comes from the
  engine's word list, the `step.` keys.
- **When.** The step a tool call starts is said by the hook that runs before the
  tool, once it has read what the agent wrote before the call: the agent's own
  words come first, and the step is said only when there were none. The others
  come from hooks that run in the background, so no tool waits for them. The
  bookkeeping of the agent (finding a tool, its task list, the wrap-up box) and
  the tools that ask you something, which a prompt line announces, are no steps
  of their own.
- **How it sounds.** A step goes to the engine as the kind `step`: said at once
  or never, a little quieter than the text at the same speed, never queued behind
  anything, and the same words twice in a row are said once. A final reply, an
  update or a prompt line that comes cuts a step after its sentence.
- **Only the main agent.** An event that carries an `agent_id` is a helper's and
  is not said, except that a helper starts and is done. A helper is known to be
  done only when it was seen to start, so the agents Claude Code runs for itself,
  such as the one that writes the summary of a compaction, are never "the
  helper".
- **Still working.** No hook fires while the agent thinks or a command runs, so
  the engine keeps the time. The hook at the start of a turn arms the engine's
  heartbeat, the hooks after each tool renew it, and the end of the turn ends it.
  After twenty seconds with nothing said, the engine says "Still working." once,
  and never while something waits for you (a prompt line holds it until the next
  tool has run), while a microphone is in use, or in a session that does not
  have the voice. A turn stopped with Esc fires no hook, but Claude Code writes
  "[Request interrupted by user]" (or "... for tool use]") in the transcript: the
  hooks name the transcript and those lines when they arm the heartbeat, and the
  engine looks for them before it speaks, so a stopped turn ends its heartbeat
  unheard. The lines are named whole, up to the closing quote: Claude Code copies
  the line into the record of the next turn's first request, with a newline at
  its end, and that copy must not end the next turn's heartbeat. An arming that
  is not renewed still lapses after ten minutes.
- **Your message received.** The user's own message is greeted with a short,
  quiet sound (macOS's Tink) when its turn is armed; a prompt that Claude Code or
  another agent sends gets none. Not while a microphone is in use or the voice
  is off.

## Questions and plans

Each thing that waits for you is one line, said at once and in full, in every
mode, as a prompt line (the kind `prompt`: the engine cuts an update or a step
that plays for it, and lets a final reply that plays finish first). The words
of every line are the engine's word list ([docs/words.md][words]); the code
that fills them is `vc_agents/prompts.py`.

- **A permission.** "Approval needed: stop the old controller." The action is
  what the call does, in plain words, and never a path or a command. For a
  shell command it is the agent's own description of it, as the agent wrote it,
  with its first letter in lower case; where there is none, it is "run a
  command". A tool that edits a file is "edit a file", one that writes a file
  is "write a file", one that reads a file is "read a file", one that searches
  files is "search the files", one that opens a web page is "open a web page",
  a web search is "search the web", the sandbox asking for the network is
  "connect to the network", plan mode is "start planning" and a skill is "use
  a skill". A tool of a tool server is named as Claude Code shows it ("use
  create issue"), and any other tool is "use a tool". The line comes as Claude
  Code is about to ask, from the `PermissionRequest` hook. The notification
  that follows about six seconds later for the same wait says nothing, in the
  terminal too, where it names no tool. The update that led up to the request
  is not read after the line, as before a question. A notification says a wait
  that no request announced: the tool it names as the request would ("use
  create issue" for the desktop app's "Create Issue"), the terminal's plan mode
  as "start planning", its sandbox as "connect to the network", and anything
  else that names no tool as "Approval needed."
- **A question.** "Question: Which name should the project use?", one line for
  each question of the dialog, in order. The options are on the screen and are
  not read. The line is said when the question's call starts, before the dialog
  opens, from the `PreToolUse` hook. The update that led up to the dialog is
  not read: the line would cut it after one sentence, and that is often only
  the label "Update."
- **A plan.** "A plan waits for approval." The plan itself stays on the screen.
- **A form or an address.** A tool server that asks you to fill in a form, or
  to open a web page, is "A tool asks you to fill in a form." or "A tool asks
  you to open a web page.", from the `Elicitation` hook.
- **A question shown after the reply.** The wrap-up box of the desktop app can
  carry a question. It blocks nothing, so it is no line of its own: it is kept,
  read as "Question:" and its words after the reply that ends the turn, and
  dropped when the session ends. A reply that asks the same question in the same
  words is not followed by it. It is kept with its turn's `prompt_id`, for that
  turn's end however long the turn takes: a turn that never stops (Esc, an error)
  leaves it to no later turn, such as one a task notice starts, and the box
  shown again in its turn with no question drops it. A box whose turn is not
  known is dropped after ten minutes. The `Stop` that reads it keeps it for
  itself until the next message: the same `Stop` sent twice, the same turn ending
  on the same words, finds the same question, reads nothing twice and tells
  Confirm the same; any other `Stop` finds nothing. The labels of the reply
  buttons under it are kept with it, and with Confirm on, a click on one is the
  question's answer (see Confirm above).
- **The choices under that question.** The labels of the reply buttons follow
  the question as one line, `prompt.choices` in the word list: "Question: Should
  the voice read the button choices aloud? Choices: yes read them, or not now."
  They are the agent's words in their order, the last after "or", each with a
  small first letter as in a description (a first word of one letter, "A first",
  keeps its capital), without the mark it ends with, and without a comma of its
  own or any other mark the rulebook says as a pause (a semicolon or a colon
  before a space, a dash between spaces, a mark that ends a sentence inside it):
  the commas between them tell the choices apart, and "Yes, read them" said with
  its comma would sound like two. Brackets go and their words stay, since the
  rulebook leaves out what brackets hold, which in a label is often what tells two
  choices apart ("Merge (squash)", "Merge (rebase)"). An entry that names an app
  action, such as commit, sends no label and is not said. A label with nothing a
  voice says, such as an emoji, is left out. The line needs two labels or more:
  one alone would sound like the only answer, while the user may answer anything
  and an app action may stand beside it; and when two would sound the same, no
  line is said. It is left out when what comes before it, the reply with its
  question line, names every label already, its words in a row, as "Shall I push
  it, or wait for CI?" names "Push it" and "Wait for CI". That is judged on what
  the voice says (`reply_hook.hearing`): labels written only in a table, a code
  block or a path, which the voice leaves out or says as "this", are not named. In
  Brief the agent is asked to say them in its spoken version, and the line
  follows that version when it does not (see Brief above); a ping leaves it to the
  reply it carries (see Ping above).

A helper agent's request for permission waits for you as much as the main
agent's does, so it is said too. Voice Companion's own tool waits for nobody and
has no line. A scripted run, such as `claude -p`, has no line either.

Known limits. Claude Code's request names no call, so a session's record holds
one wait: with two requests at once, or a helper that waits while the main agent
works on, the answer to one, or the agent's next call, ends the record's wait,
and the notification of the other adds a plain "Approval needed." A call that
was approved and still runs keeps its wait in the record until it ends, so a
dialog it opens that no hook announces is not said. A line still queued when
its wait is answered in its own window, with no message typed, is said later.

Prompt lines are always said; no setting turns them off.

[words]: https://github.com/BeardBourne/voice-companion-engine/blob/main/docs/words.md

## The first run

The first time a session is read aloud, the voice says one line, and the
session shows it:

```text
Voice Companion reads replies aloud. Press play or pause twice quickly to stop a reading, and type /vc to change what is read.
```

One press of play or pause pauses a reading; two quick presses stop it. Without
the media keys the play key does nothing, so the line says "Type /vc
stop to stop a reading" instead, and the line that is shown adds how to set the
keys up. The voice says the command as "slash V C". It is said once on a Mac:
the file `first-run` in `~/.voice-companion` records that the controller took
it. If no controller was reached, the file is removed and the next prompt tries
again.

## While you speak

A microphone in use interrupts anything. When a program records from the
default microphone, as in a call or the macOS dictation, what plays ends at
once, a reading you paused too, what waits is dropped, and nothing new is read,
prompt lines too, until about a second after the microphone is free; nothing
plays after it. A final reply that arrives meanwhile goes into the list
unheard, so Previous or Next reads it from its start; Previous and Next speak
anyway. This is the
engine's, it needs no permission, and its limits are in the engine's
[architecture page](https://github.com/BeardBourne/voice-companion-engine/blob/main/docs/architecture.md#a-microphone-in-use).
There is no switch for it.

## Where things live

| What | Where |
|---|---|
| The ladder and the brief switch, and their words | `vc_agents/modes.py` |
| The settings of this plugin, which the engine reads and checks | `vc_agents/settings.py` |
| The labels, built from this plugin's words | `vc_agents/cues.py` |
| The kinds of reading handed to the engine | `vc_agents/kinds.py` |
| What waits for the user, the one line for it, and the choices under a question | `vc_agents/prompts.py` |
| The words of a step, for the rung of steps | `vc_agents/steps.py` |
| Saying the steps, and the heartbeat of a turn | `vc_agents/claude_code/step_hook.py` |
| Pick text out of a session, hand it over | `vc_agents/claude_code/` |
| Brief's request, its guard and the speak tool's permission | `vc_agents/claude_code/brief.py` |
| Turn text into speech | the engine's rulebook, through `prepare` |
| Say it | the engine's playback |

The plugin gives the text to `voice_companion.prepare`, which is the only way in
to the rulebook. `cues.py` knows no agent: it takes text and a table of
settings and returns text. `steps.py` knows Claude Code's tools by their names
and inputs, keeps nothing and speaks to nobody; an adapter for another agent
would give it a table of its own tools. The rulebook knows nothing of the words
Update and Final reply.
