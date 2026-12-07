#!/usr/bin/env python3
"""What waits for the user, and the one line that says so.

A listener is often not looking at the screen, so each thing that waits for the user is
said in one line, at once, on every rung:

  * a permission: "Approval needed: stop the old controller."
  * a question that the agent asks in a dialog: "Question: Which name?", one line for each
    of its questions, in order; its options are on the screen and are not read
  * a plan: "A plan waits for approval."
  * a form, or an address to open, that a tool server asks for

The words of every line are the engine's word list (its docs/words.md). This module fills
them from what a tool call says, and says nothing else: no announcement before a line, and
never a path or a command in it.

The action of a permission is what the call does, in plain words. For a shell command it is
the agent's own description of it, as the agent wrote it, with its first letter in lower
case ("run the unit tests"); the rulebook reads that text as it reads any other, so a path
inside it is "this". Where the agent gave no description, and for every other tool, it is the
kind of work: "run a command", "edit a file", "write a file", "read a file", "search the
files", "open a web page", "search the web", "connect to the network", "start planning", "use
a skill"; a tool of a tool server is named as Claude Code shows it ("use create issue"), and
any other tool is "use a tool". A notice that names no tool at all is "Approval needed."

`prompt_line(tool_name, tool_input)` is the function a front end needs when it wants to say
what waits, as a ping does: the line for a tool call that waits for the user.

The desktop app's wrap-up box can carry a question too, read after the reply that ends the
turn (`end_question`), with reply buttons under it whose labels Confirm takes as answers
(`end_replies`). After the question the voice says those labels, so that a listener hears
the choices without looking (`choices_line`): "Choices: yes read them, or not now."

This module knows Claude Code's tool names and nothing of its hooks. The hooks are
claude_code/prompt_hook.py (a permission, a form, a notification) and claude_code/reply_hook.py
(a question and a plan, which are known when their call starts, before their dialog opens).
"""
import re
import unicodedata

from voice_companion import words

ASK = "AskUserQuestion"
PLAN = "ExitPlanMode"
# Tools that are a dialog in themselves: their line comes from the call, when it starts, and not
# from a request for permission.
DIALOGS = (ASK, PLAN)
EDITS = ("Edit", "MultiEdit", "NotebookEdit")
WRITES = ("Write",)
WEB = ("WebFetch",)
READS = ("Read",)
SEARCHES = ("Grep", "Glob")
WEB_SEARCHES = ("WebSearch",)
PLANNING = ("EnterPlanMode",)
SKILLS = ("Skill",)
# The name Claude Code gives the sandbox when it asks to let a command reach an address. That
# ask never reaches a PermissionRequest hook; its notification is the only sign of it.
SANDBOX = "SandboxNetworkAccess"
# What a notification says about the tool: "Claude needs your permission to use Bash".
_USE = re.compile(r"permission to use\s+(.+?)\s*$", re.IGNORECASE)
# What the terminal's notifications say where they name no tool, and the tool each one is about
# (Claude Code 2.1.331): the sandbox asking for the network, plan mode, and the plan.
_TERMINAL = ((re.compile(r"\bneeds network access\b", re.IGNORECASE), SANDBOX),
             (re.compile(r"\bwants to enter plan mode\b", re.IGNORECASE), PLANNING[0]),
             (re.compile(r"\bneeds your approval for the plan\b", re.IGNORECASE), PLAN))
# The tools whose kind of work action_words names. Any other name a notification gives is a tool of
# a tool server, or one of Claude Code's own that is not named.
NAMED = ("Bash",) + EDITS + WRITES + WEB + (SANDBOX,) + READS + SEARCHES + WEB_SEARCHES + PLANNING + SKILLS
# A word of a tool's name as Claude Code shows a tool server's: a capital, then no other.
_SHOWN_WORD = re.compile(r"[^\W_][^\W_A-Z]*")
# The first word of a description is a pronoun that keeps its capital: "I", "I'll".
_PRONOUN = re.compile(r"I(?:['’]|$)")
# Inside a label, the marks that the rulebook says as a pause, as it says a comma: a comma, a semicolon or a colon
# before a space, a dash between spaces, an em dash, and the commas of Japanese, Chinese and Arabic. In a line of
# choices only the commas between them may pause, or "Yes, read them" would be heard as two choices. So do the marks
# that end a sentence inside it ("Yes! Do it", "Fix it. Then push"), which the rulebook says as a longer pause; a full
# stop only after a word of two letters or more, so that "e.g." stays. And brackets: the rulebook leaves out what they
# hold as an aside, which in a label is often what tells two choices apart ("Merge (squash)", "Merge (rebase)").
_LABEL_BREAKS = re.compile(r"[,;:](?=\s)|\s[-–]+(?=\s)|—|[、，､﹐،]|[!?…。！？](?=\s)|(?<=\w\w)\.(?=\s)"
                           r"|[()\[\]{}（）［］【】]")
# The marks that end a label: the line puts its own comma or full stop there.
_LABEL_ENDS = ".!?…。！？,;:、，､﹐،"
# Not a word: every mark, the apostrophe and the underscore too, as Confirm compares a reply with a label.
_NOT_WORDS = re.compile(r"[\W_]+")


def described(text):
    """The agent's description of a call, ready to follow "Approval needed:", or "" when it gave none.

    It is the agent's own words as it wrote them, on one line. Its first letter is in lower
    case, since the line goes on from "Approval needed:", unless the first word has a capital
    inside it or is a pronoun: "SSH into the server" and "GitHub login" keep their form.
    """
    if not isinstance(text, str):
        return ""
    said = " ".join(text.split())
    if not said:
        return ""
    first = said.split(" ", 1)[0]
    if any(letter.isupper() for letter in first[1:]) or _PRONOUN.match(first):
        return said
    return said[:1].lower() + said[1:]


def server_tool(tool_name):
    """The name of a tool server's tool as Claude Code shows it, in words, or "": mcp__github__create_issue is "create issue".

    Claude Code shows the last part of the name with spaces for its underscores. A name with no
    letter in it cannot be said.
    """
    parts = tool_name.split("__") if isinstance(tool_name, str) else []
    if len(parts) < 3 or parts[0] != "mcp":
        return ""
    said = " ".join(parts[-1].replace("_", " ").split())
    return said if re.search(r"[^\W\d_]", said) else ""


def action_words(tool_name, tool_input):
    """What a tool call does, in plain words: never a path and never code.

    A shell command is described by the agent's own description of it, and is "run a command"
    when there is none. A tool that edits, writes, reads or searches files, a tool that opens a
    web page or searches the web, the sandbox that asks for the network, plan mode and a skill
    are the kind of work they do. A tool of a tool server is named as Claude Code shows it,
    and any other tool is "use a tool".
    """
    name = tool_name or ""
    data = tool_input if isinstance(tool_input, dict) else {}
    if name == "Bash":
        return described(data.get("description")) or words.say("prompt.action_command")
    if name in EDITS:
        return words.say("prompt.action_edit")
    if name in WRITES:
        return words.say("prompt.action_write")
    if name in WEB:
        return words.say("prompt.action_web")
    if name == SANDBOX:
        return words.say("prompt.action_network")
    for names, key in ((READS, "prompt.action_read"), (SEARCHES, "prompt.action_search"),
                       (WEB_SEARCHES, "prompt.action_web_search"), (PLANNING, "prompt.action_plan"),
                       (SKILLS, "prompt.action_skill")):
        if name in names:
            return words.say(key)
    tool = server_tool(name)
    if tool:
        return words.say("prompt.action_server_tool", tool=tool)
    return words.say("prompt.action_tool")


def question_stems(tool_input):
    """The questions of an AskUserQuestion call, in order, as the agent wrote them."""
    data = tool_input if isinstance(tool_input, dict) else {}
    asked = data.get("questions")
    if not isinstance(asked, list):
        return []
    return [item["question"].strip() for item in asked
            if isinstance(item, dict) and isinstance(item.get("question"), str) and item["question"].strip()]


def question_line(question):
    """The line for one question: "Question: Which name should the project use?"."""
    return words.say("prompt.question", question=question)


def dialog_line(tool_name, tool_input):
    """The line for a tool that is a dialog in itself, a question or a plan, or None for any other tool.

    A question has one line for each of its questions, in order, one under the other. The
    options of a question and the text of a plan stay on the screen.
    """
    if tool_name == ASK:
        return "\n\n".join(question_line(stem) for stem in question_stems(tool_input)) or None
    if tool_name == PLAN:
        return words.say("prompt.plan")
    return None


def prompt_line(tool_name, tool_input):
    """The one line to say when a call of this tool waits for the user, or None when there is nothing to say.

    A question or a plan is its own line (see `dialog_line`); any other tool waits for
    permission: "Approval needed: stop the old controller." A front end that tells the user
    what waits, as a ping does, says this line as it stands.
    """
    if tool_name in DIALOGS:
        return dialog_line(tool_name, tool_input)
    return words.say("prompt.approval", action=action_words(tool_name, tool_input))


def form_line(mode=None):
    """The line for a tool server that asks the user for input: a form, or with mode "url" an address to open."""
    return words.say("prompt.page" if mode == "url" else "prompt.form")


def next_step_box(tool_name):
    """True for the tool that shows the desktop app's next-step box at the end of a turn, its wrap-up box."""
    return isinstance(tool_name, str) and tool_name.endswith("wrap_up")


def end_question(tool_name, tool_input):
    """The question that a tool puts at the end of a turn, or None.

    The wrap-up box of the desktop app can carry one. It blocks nothing, so it is no line of
    its own: it is read after the reply that ends the turn.
    """
    data = tool_input if isinstance(tool_input, dict) else {}
    ask = data.get("ask")
    if next_step_box(tool_name) and isinstance(ask, str) and ask.strip():
        return ask.strip()
    return None


def end_replies(tool_name, tool_input):
    """The labels of the reply buttons under the question that a tool puts at the end of a turn, in order.

    The wrap-up box shows its question with up to two buttons, its `actions`. A click on a
    reply button sends the button's label as the user's message, which Confirm takes as the
    question's answer. An entry that names an app action, such as commit, sends no label:
    it is no reply button. A box with no question has none.
    """
    data = tool_input if isinstance(tool_input, dict) else {}
    actions = data.get("actions")
    if end_question(tool_name, tool_input) is None or not isinstance(actions, list):
        return []
    labels = []
    for entry in actions:
        label = entry.get("label") if isinstance(entry, dict) and not entry.get("action") else None
        if isinstance(label, str) and label.strip() and label.strip() not in labels:
            labels.append(label.strip())
    return labels


def choice_words(label):
    """A reply button's label as a line of choices says it: "Yes, read them" is "yes read them".

    It is the agent's words, on one line, with a small first letter as in a description (see
    `described`), except a first word of one letter, which names an option more often than it
    is "a" ("A first", "B first"). The commas of the line tell the choices apart, so a mark
    inside the label that the voice would say as a pause goes, and so does the mark it ends
    with: the line puts its own comma or stop there. Brackets go and their words stay.
    """
    if not isinstance(label, str):
        return ""
    said = " ".join(_LABEL_BREAKS.sub(" ", label).split())
    if len(said.split(" ", 1)[0]) > 1:
        said = described(said)
    return said.rstrip(_LABEL_ENDS + " ")


def _words_of(text):
    """The words of a text in lower case, without marks: a label is named when its words come in a text in a row."""
    return _NOT_WORDS.sub(" ", unicodedata.normalize("NFKC", text or "").casefold()).split()


def _names(said, wanted):
    """True when the words `said` hold all the words `wanted`, in a row."""
    return bool(wanted) and any(said[start:start + len(wanted)] == wanted
                                for start in range(len(said) - len(wanted) + 1))


def choices_line(replies, said="", heard=None):
    """The line that says the reply buttons under the question that ends a turn, or "" when there is none to say.

    "Choices: yes read them, or not now.", the labels in their order, the last after "or"
    (`prompt.choices` in the word list). The labels are those of `end_replies`, so an app
    action is never said. A listener who does not look hears what a click would answer, so
    the line is said only for two buttons or more: one alone would sound like the only
    answer, while the user may answer anything, and the box may hold an app action beside
    it. A label with nothing a voice says, such as one of emoji only, is left out, and two
    that sound the same cannot be told apart by ear, so then no line is said at all. Nor
    when `said`, what the listener hears before the line (the reply with its question line,
    or the spoken version Brief asked for), names every label already, in its words and in
    a row, as "Shall I push it, or wait for CI?" names "Push it" and "Wait for CI".

    All of that is judged on what the voice says: `heard`, when given, makes speech of a text
    as the voice does (the rulebook), so that a label written only in a table, a code block or
    a path, which the voice leaves out or says as "this", is not named.
    """
    hear = heard or (lambda text: text)
    choices, sounds, named = [], [], []
    for label in replies if isinstance(replies, (list, tuple)) else ():
        choice = choice_words(label)
        spoken = hear(choice) if choice else ""
        if not _words_of(spoken):
            continue
        sound = " ".join(spoken.casefold().split())  # marks the voice reads count: "+1" is not "-1"
        if sound in sounds:
            return ""
        choices.append(choice)
        sounds.append(sound)
        named.append(_words_of(spoken))
    if len(choices) < 2:
        return ""
    before = _words_of(hear(said)) if said else []
    if all(_names(before, wanted) for wanted in named):
        return ""
    return words.say("prompt.choices", choices=", ".join(choices[:-1]), last=choices[-1])


def is_own_tool(tool_name):
    """True for a tool of Voice Companion's own tool server: nothing waits for the user when it is called."""
    parts = tool_name.split("__") if isinstance(tool_name, str) else []
    return len(parts) >= 3 and parts[0] == "mcp" and "voice-companion" in parts[1]


def notified_tool(message):
    """The tool that a permission notification names, or "": "Claude needs your permission to use Bash" is "Bash".

    Claude Code names a tool of a tool server by its last part, with spaces for underscores and
    a capital for each word ("Create Issue"). The terminal names no tool, but some of its words
    say which: "A sandboxed command needs network access" is the sandbox, "Claude Code wants to
    enter plan mode" is plan mode, and "Claude Code needs your approval for the plan" is the plan.
    """
    text = message if isinstance(message, str) else ""
    found = _USE.search(text)
    if found:
        return found.group(1).strip(" .,:;")
    return next((tool for words_of, tool in _TERMINAL if words_of.search(text)), "")


def shown_tool(tool):
    """A tool server's tool, in words, from the name a notification shows, or "": "Create Issue" is "create issue".

    Claude Code shows a tool server's tool as words with a capital each ("Create Issue",
    "Navigate"). A name with a capital inside a word ("TaskCreate") is one of Claude Code's own
    tools, which a line does not name.
    """
    said = " ".join(tool.split()) if isinstance(tool, str) else ""
    if not said or not all(_SHOWN_WORD.fullmatch(word) for word in said.split(" ")):
        return ""
    return said.lower() if re.search(r"[^\W\d_]", said) else ""


def names_a_dialog(tool):
    """True when a tool name, as a notification words it, is a question or a plan: they have their own line."""
    return re.sub(r"[\s_]", "", tool or "").lower() in (ASK.lower(), PLAN.lower())


def approval_for_notification(message):
    """The approval line for a permission notification: the sandbox asking for the network, for one.

    A notification names the tool and nothing else, so the action is the kind of work the tool
    does: "run a command" for a shell command. A tool of a tool server is named as the
    notification shows it ("use create issue"), as its request names it. One that names no tool,
    as most of the terminal's do ("Claude needs your permission"), is the plain line: "Approval
    needed."
    """
    tool = notified_tool(message)
    if not tool:
        return words.say("prompt.approval_plain")
    shown = "" if tool in NAMED else shown_tool(tool)
    if shown:
        return words.say("prompt.approval", action=words.say("prompt.action_server_tool", tool=shown))
    return words.say("prompt.approval", action=action_words(tool, {}))
