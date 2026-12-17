#!/usr/bin/env python3
"""Which version of its conversation a program speaks.

Playback controllers and engine servers live for hours and keep the code they
started with. Several copies of Voice Companion can share one home folder: the
standalone reader, and any program that carries a copy of its own. So a
program never takes for granted that what answers on a socket speaks its own
version. It asks first. What answers with another number, or with none, is not
sent anything it might misread: it is asked to retire, and the program starts
a controller of its own once that one has left.

Raise CONTROL when a command of the controller, an argument or an answer
changes meaning. A new command that an old controller refuses harmlessly needs
no new number. Raise ENGINE_SERVER in the same way for the servers of the
speech engines.

A new field is not harmless when an old controller drops it without a word and
the feature goes with it. That is why CONTROL went to 2. Number 1, the number of
every engine before cues, takes the `segments` field of `enqueue`, reads `text` and
says no cue, and nothing replaced it while the number was the same. With number 2
it is asked to retire at the next reading, and a controller of ours reads that
reading with its cues.

CONTROL is 3 since the kinds of the plan of record: `final`,
`update`, `prompt`, `step` and `ping`, with their priorities and gentle cuts. The
kinds `mid` and `alert` are gone, and so is `enqueue_if_idle`: a `step` is said at
once or not at all, and the answer of every `enqueue` says `added`. A controller of
number 2 would read an `update`, a `step` or a `ping` as a final reply, so it is asked
to retire; and one of number 3 refuses a kind it does not know.

Number 3 was not released or installed when the review of its rules changed them,
so they changed within it: updates are kept out of the history, a reading that comes
while a microphone is in use is answered `added` false with `why` "held" (a final
reply with `listed`), a replay gives way to anything new, and a stream reports
`began` to its own controller, which is always of the same copy.

CONTROL is 4 since a ping carries the reply it announces. The `enqueue` of a ping may
hold `reply`, and Play with nothing playing reads it, whichever session it came from.
A controller of number 3 takes the field without a word and Play then finds nothing,
which is the case that raised the number to 2. With number 4 it is asked to retire at
the next reading. Number 4 also says where things stand when Next finds nothing newer
(see standing.py), and its answer then holds the line as `standing`; a copy that does
not know the field ignores it.

CONTROL is 5 since the lines of other sessions may have a voice of their own. `sender`
in an `enqueue` was a ping's alone; now any line may name the session it speaks for,
and a controller of another session reads it in the voice of the setting
`others_voices`, as it reads the reply its ping announces. A controller of number 4
takes the field without a word and reads every line in the one voice, the case that
raised the number to 2; with number 5 it is asked to retire at the next reading. The
`handed` lines of an `interrupt` keep their `sender` too, so that the controller the
voice moved to tells them apart in the same way.

CONTROL is 6 since a front end may keep the keys within readings of its own. `within`
in `sentence_back` and `sentence_forward` lists the readings a step may go to: the back of
the reader app at its first sentence says that sentence again rather than going into the
reply before it, and its forward at the last sentence it handed over goes nowhere. A
controller of number 5 takes the field without a word and steps out of those readings, the
case that raised the number to 2; with number 6 it is asked to retire at the next reading.
`rate`, which gives the readings it lists a new speed at once, is a new command: a
controller that does not know it refuses it, and nothing is misread.

CONTROL is 7 since one voice at a time (sounding.py). A controller takes the one voice of
the machine before it starts a speech process, and what it has to say while the controller
of another session has the voice waits for it. A controller of number 6 knows nothing of
that: it speaks the moment a reading comes, over the controller that has the voice, and a
rule between controllers holds only when every controller keeps it. With number 7 it is
asked to retire at the next reading, and until then it speaks as it always did. The fields
that came with the rule would have needed no number: `take` in an `enqueue` (the listener
asked for this reading now, so it takes the voice from another controller) and `reads_on`
(more of this text may follow, so the voice is kept for a moment after its last sentence),
`voice` in the answer of an `enqueue` and in `status` ("here", or "elsewhere" while a
reading waits for the controller that has it), and one more reason why a step is not said,
"elsewhere". A controller asks the one that has the voice to give way with `interrupt`,
which a controller of any number obeys. `cue` is a new command, which plays one of the
three short sounds (arrived, end, nothing); a controller that does not know it refuses it.
`unless_waiting` in an `interrupt` leaves a controller alone in which nothing plays or is
paused and whose readings only wait for the controller that has the voice: whoever stops
what is being read to read something else (say.stop) sends it.

CONTROL is 8 since the sound of the end is asked for. The reader bridge played it by itself when it wrote
`finished` for a reading that was spoken, and it cannot know that the text of its front end has ended: an
app sends a new `read` right after `finished` whenever its text goes on, and the sound chimed in the
middle of it. Now the front end asks for it with `cue` and the name `end`, and the hello of the bridge, which
gives this number as its `protocol`, lists the names it takes (`cues`). So a front end tells a bridge that
plays the end by itself from one that waits to be asked. No command, argument or answer of a controller
changed: `cue` took `end` before, and a controller of number 7 would misread nothing. It is asked to retire at
the next reading all the same, which is what one number for both conversations costs. No copy with number
7 was released.

CONTROL is 9 since a cue may carry a source. A front end that reads a document hands over the label of a
block in place of a sentence (the reader bridge's `label`: "Table on screen." where a table stands), and it
shows which block is meant while the label is said. The cue carries the id of that sentence as its `source`,
and the controller hands it back in `where` and in the `trail`, as it does for a text segment. A controller of
number 8 takes the field without a word and says the label with no source: the front end is never told that
the voice came to it, the case that raised the number to 2. With number 9 it is asked to retire at the next
reading. The hello of the bridge lists the labels it takes (`labels`), so a front end hands one over only to a
bridge that knows them, and one that meets an older bridge reads the block or leaves it out by its own rule.

CONTROL is 10 since a Play may say that no reader front end is to be asked, and a text segment may begin a
paragraph. A reader front end decides what its own Play does from what it knows: while a reading sounds or is
paused, a press is the voice's whatever is selected, and the bridge sends it as `toggle` (its `key` play, and its
own `toggle` and `resume`). The controller asked the reader front ends first all the same, and the one that had
just pressed the key was asked back and read its selection in place of what sounded. `ask` false in a `toggle`
or a `resume` says that a reader front end pressed it: no front end is asked, and Play does at once what it does
without a reader's answer. The media key, Control-Option-R and `vc play` send no `ask`, and ask first as before.
A text segment may say `paragraph` true (the bridge's mark on a sentence): it begins a paragraph, the pause
between two paragraphs of a reply stands before it, and the two quick presses of Previous and Next find it. A
controller of number 9 takes both fields without a word: it asks the front end back, and it finds no paragraph
in a front end's text, the case that raised the number to 2. With number 10 it is asked to retire at the next
reading. The hello of the bridge says `paragraphs` true, so a front end tells a voice that knows the mark from
one that ignores it. While a text a reader front end hands over is being read (a reading that `reads_on`, with
the batches that go on with it through `continues`), no press of Previous or Next leaves it: Previous at its
first sentence says that sentence again, Next at the last sentence handed over does nothing, and two quick
presses move by its paragraphs, from the first one to the start of the text. That is a rule of the controller,
with no field of its own; so is the bridge's `finished` for a text whose last batch was read to its end, whatever
a key skipped inside it.

CONTROL is 11 since the list of voices a front end's menu reads changed. `vc voice --json` lists only the voices
the user has: the system's, and of an engine the voices added to it one at a time (`vc voice add`), where it
listed every voice the engine offered. Each language gives the voice of the other sessions for it, its `others`
(the setting `others_voices`), where one `others` at the top stood for every language. Each engine gives the page
where its voices can be heard first (`samples`). No command, argument or answer of a controller changed, and a
controller of number 10 would misread nothing; it is asked to retire at the next reading all the same, which is
what one number for both conversations costs. The number is the one the hello of the bridge gives, and the apps
and their installers refuse an engine with a lower one and advise updating it: a menu that read the list of an
older engine would find no voice of the other sessions in any language.

CONTROL is 12 since a reading that a reader front end starts leaves the list when it ends. The answer of `history`
no longer lists such a reading once it has finished, was stopped or was replaced: its fate is in the new field
`ended` ({id, status}), and `end` takes the readings it names out of the list as well as ending them. A bridge of
number 11 that follows its reading through `history` would take one that was stopped for one long since read, and
tell its front end `finished` where `stopped` is true. `ended` is a field an older copy drops without a word,
which is the case this number is for. A controller of number 11 is asked to retire at the next reading, and the
apps and their installers refuse an engine with a lower number and advise updating it.

The hold of speech while a microphone is in use needed no number of its own. The
`held` and `held_by` fields of `status` are answers that a copy which does not know
them ignores.

The heartbeat needed none either. `heartbeat` is a new command, which a controller
that does not know it refuses as it refuses any command it does not know: the front
end then goes without "Still working.", and nothing is misread. The `heartbeat` field
of `status` is an answer that a copy which does not know it ignores.

The reader bridge (bridge.py) added three things to number 2 and did not raise it. No copy with
number 2 had been released or installed yet, so there was no controller of number 2 that lacked them
to be misread. A text segment may carry a `source`, which the controller keeps for every chunk of the
segment and hands back. `status` says where the voice is: `where`, the reading in play with the chunk
being said and its source, and `moves` with, for an asker that passes `since`, the `trail` of the
chunk starts after that number. And `end` ends the readings that are named and no others. A
controller that does not know `end` refuses it, as any command it does not know; a front end that
meets one reports that, and `interrupt` is not a fallback, because it would end the readings of
other front ends too.

Three changes of rules inside the controller needed no number either: `vc say`, the
Quick Action and the reader bridge send a `final` where they sent a `prompt`; a `prompt`
is kept out of the list, as an `update` is; and a microphone that comes into use ends a
reading that the listener paused, which it left paused. No command, field or answer
changed, so nothing is misread across copies. A `final` from a copy that has them goes
into the list of an older controller, as any final reply does; a `prompt` from an older
copy is said by a newer controller and not listed.

The replay as a plain playlist needed no number either: a replay ends the reading that
plays or is paused, where it set that reading aside and handed back to it when the
replay ended with nothing new. No command, field or answer changed; the reading that a
replay ends says `interrupted` at once.

`watch`, `ends_on` and `chime` in a `heartbeat` needed none, nor `chimed` in its answer. A
controller that does not know them arms the heartbeat as before: it may say "Still
working." after a turn that the user stopped, and it plays no sound for a message.

`continues` in an `enqueue` needed none. A final reply may name in it the reading whose
text it goes on with (the reader bridge's next batch), and a replay of that reading does
not give way to it. A controller that does not know the field is older than the plain
playlist: it handed the reading that played back after a replay, and a batch added then
waited behind it, as a final reply waits behind a live one.

`follows` in an `enqueue` needed none. A final reply may name in it the reading it is
said right after, such as a line of the answers a question offers after the reply that
asks it, and nothing that comes later goes between them; when something else was said
after that reading, the reply is not said, and the answer says `why` "late". A
controller that does not know the field puts the reply in line as any final reply: a
prompt line or a ping that comes meanwhile is said between the two, as before.

`keep` in an `interrupt` needed none. It names kinds of reading that are kept: the hush of a
new message passes ["prompt"], so that another session's prompt line that waits behind a
reply is still said, and one that is being said is said to its end. With `hand_over` as
well, the kept readings leave the controller instead, and its answer lists them in `handed`
({reading_id, text, kind, language, voice, rate}, a line's `sender` and a ping's `reply`), so that the front
end gives them to the controller the voice moved to. A controller that does not know the
fields ends everything, as every `interrupt` did before, and its answer has no `handed`: the
line is dropped as it always was, and nothing is misread.

ENGINE_SERVER stays 1. `volume` in a request to an engine server is a new field,
and a server that does not know it plays the sound at its full level: every word
is said, at the speed that was asked, and a cue is only not quieter. All the
copies of the engine on a Mac share one server for an engine, and a copy that
finds a server of another number retires it and loads the model again. A new
number would make two copies that differ by it do that to each other whenever
they take turns. A server that nobody uses leaves after fifteen minutes anyway.
"""

CONTROL = 12
ENGINE_SERVER = 1

# The kinds of reading `enqueue` takes (see controller.py, where the rules of each are).
# The client refuses any other before it sends anything, and so does the controller.
KINDS = ("final", "update", "prompt", "step", "ping")

# Understood by every version, for good: "are you there, and which version",
# "finish what you are reading, then leave" and "leave now". Nothing else is
# sent to a controller whose number is not ours.
ALWAYS = ("ping", "retire", "shutdown")
