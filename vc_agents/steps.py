#!/usr/bin/env python3
"""The steps an agent takes, in words: what the rung of steps reads (see modes.py).

A step is a tool call, said the moment it starts. Its words are the agent's own
where it gives a tool call some: the short description of a shell command ("Run
the tests", said "Running the tests."), or the step of its task list that has
just started, in the present form ("Checking the queue rules."). Where the agent
gives none, the kind of work the tool does is the line: "Reading.",
"Searching.", "Using a tool." Every line is a key of the engine's word list
(`step.` keys, see the engine's docs/words.md), returned with its fields.

Nothing here asks a model anything. Each rule is a plain test of the text, and
words that do not pass it are not said: the line without them is, or nothing. A
step is never made up. This module knows tool names and tool inputs and returns
keys with fields; it keeps nothing and speaks to nobody. The hook that says the
lines is claude_code/step_hook.py.

The "-ing" form is English. Other languages are not part of this round.
"""
import re

# A step that can be read as it stands has none of these, and nine in ten of its characters
# are letters, spaces and these marks.
FORBIDDEN = frozenset("_/=<>{}[]()#（）［］｛｝＜＞＿／＝＃")
PLAIN = frozenset(".,;:!?'’\"“”‘-–—…、。，！？：；「」『』・")
STEP_WORDS = 20  # the longest step of a task list that is read
COMMAND_WORDS = 12  # the longest description of a command, query or helper that is read
LONG_STEP_MS = 10000  # a step that ran longer than this says "Finished." (the plan's trial line)


def _cjk(text):
    """True when most of the letters of a text are Japanese, Chinese or Korean."""
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return False
    wide = sum(1 for ch in letters
               if u"぀" <= ch <= u"ヿ" or u"㐀" <= ch <= u"鿿" or u"가" <= ch <= u"힯")
    return wide / len(letters) >= 0.3


def size(text):
    """How long a text is for the ear: its words, or half its characters when it has no spaces to count."""
    if _cjk(text):
        return (len(re.sub(r"\s", "", text)) + 1) // 2
    return len(text.split())


def speakable(text, low, high):
    """True when a text can be read as it stands: from `low` to `high` words, plain, and no code."""
    if not low <= size(text) <= high:
        return False
    if text.count("`") > 2 or any(ch in FORBIDDEN for ch in text):
        return False
    plain = sum(1 for ch in text if ch.isalpha() or ch.isspace() or ch in PLAIN)
    return plain >= 0.9 * len(text)


def _clean(text):
    """The agent's words as a line takes them: one line, no marks of emphasis, no colon or comma at the end."""
    text = " ".join((text or "").split())
    return text.strip("*_ ").rstrip(",;:").strip()


# --- the "-ing" form ------------------------------------------------------------------
# The description of a command is an order ("Run the tests"); said as it is, it sounds like one to
# the listener. The present form says what is going on: "Running the tests."

# Verbs that a description of a command, a step or a helper starts with. A word that is not here
# still counts as a verb when a word follows it that begins what a verb acts on (WHAT_FOLLOWS).
VERBS = frozenset("""
access add adjust align allow analyse analyze annotate append apply approve archive ask assemble
assert attach audit back backfill benchmark bind bisect block boot bootstrap break bring browse
build bump bundle cache calculate call cancel capture catch change check choose clean clear clone
close collect combine comment commit compare compile complete compress compute concatenate configure
confirm connect consolidate convert copy correct count crawl create curl cut debug decode decompress
dedupe deduplicate define delete deploy describe destroy detach detect diagnose diff dig disable
discard dispatch display document double download draft drain drop dry dump echo edit embed emit
empty enable encode encrypt end enforce ensure enter erase estimate evaluate examine execute exercise
expand explain explore export expose extend extract fail fetch figure fill filter find finish fix
flag flatten flip flush fold follow force fork format freeze gather generate get give glance grab
graph grep group guard handle hash hide highlight hook identify ignore implement import improve
include index infer initialize inject insert inspect install instrument integrate invalidate invoke
isolate iterate join keep kill label launch leave lint link list load locate lock log look lower make
map mark match measure merge migrate minify mirror mock modify monitor mount move name navigate note
notify normalize observe obtain open optimize order organize outline overwrite pack package page
parse pass paste patch pause peek perform pick pin ping pipe place plan play plot poll populate post
prefetch prepare preview print probe process produce profile promote prompt protect provide prune
publish pull purge push put query queue quit raise rank re-run read rebase rebuild recheck record
recover recreate redact redirect redo reduce refactor refresh regenerate register reindex reinstall
reject release reload remember remove rename render reopen reorder repair repeat replace replay reply
report reproduce request require rerun reset reshape resize resolve restart restore restrict resume
retry return reuse reveal revert review revise rewrite roll rotate run sample sanitize save scaffold
scan schedule scrape scroll search seed select send separate serve set settle share shift ship show
shrink shut shutdown sign simplify simulate skim skip sleep slice snapshot sort source spawn split
squash stage start stash step stop store stream strip stub submit summarize swap switch symlink sync
tag tail take tally tar tear test time toggle touch trace track train transcribe transform translate
trigger trim truncate try tune turn type unblock uncomment undo unify uninstall unlink unlock unpack
unpin unset unstage unzip update upgrade upload use validate verify view visit vendor wait walk warm
watch weigh wipe wire wrap write zip
""".split())
# The words that begin what a verb acts on: after an unknown first word they make it a verb.
WHAT_FOLLOWS = frozenset("""
the a an all every each both any some this that these those it its them their my our your his her
everything anything nothing whatever what which whether how where who why if up out down off back
away again together
""".split())
# Verbs of more than one syllable that double their last letter, and the endings that spell the
# "-ing" form of a few verbs of their own way.
DOUBLED = frozenset("""
abet acquit admit allot begin commit compel confer control debug defer deter embed emit equip excel
expel forget format handicap incur infer input kidnap occur offset omit output patrol permit prefer
program propel rebut recur refer regret remit repel submit transfer transmit unzip upset
""".split())
OWN_WAY = {"be": "being", "see": "seeing", "flee": "fleeing", "free": "freeing", "agree": "agreeing",
           "dye": "dyeing", "eye": "eyeing", "singe": "singeing", "panic": "panicking", "mimic": "mimicking"}
# The beginnings of a verb whose rest doubles its last letter as a verb of one syllable does:
# rerun, unpin, preset, outrun, overlap, upset.
PREFIXES = ("re", "un", "pre", "out", "over", "up")
_TOKEN = re.compile(r"^([^A-Za-z]*)([A-Za-z](?:[A-Za-z'-]*[A-Za-z])?)(.*)$")


def _one_syllable_cvc(verb):
    """True for a verb of one syllable that ends in a consonant, a vowel, a consonant: run, stop, quit."""
    word = verb.replace("qu", "q")  # the u of "qu" is no vowel: quit, squat
    if len(word) < 3 or word[-1] in "aeiouwxy" or word[-2] not in "aeiou" or word[-3] in "aeiou":
        return False
    return len(re.findall(r"[aeiouy]+", word[1:] if word[0] == "y" else word)) == 1


def _doubles(verb):
    """True when the "-ing" form doubles the last letter: running, committing, rerunning."""
    if verb in DOUBLED or _one_syllable_cvc(verb):
        return True
    return any(verb.startswith(prefix) and len(verb) - len(prefix) >= 3 and _one_syllable_cvc(verb[len(prefix):])
               for prefix in PREFIXES)


def _ing(verb):
    """The "-ing" form of an English verb in small letters, by the rules of spelling."""
    if "-" in verb:
        head, last = verb.rsplit("-", 1)
        return head + "-" + _ing(last)
    if verb in OWN_WAY:
        return OWN_WAY[verb]
    if verb.endswith("ie"):
        return verb[:-2] + "ying"  # die, tie
    if verb.endswith(("ee", "oe", "ye")):
        return verb + "ing"  # see, toe
    if verb.endswith("e") and len(verb) > 2:
        return verb[:-1] + "ing"  # make, use, queue
    if _doubles(verb):
        return verb + verb[-1] + "ing"
    return verb + "ing"


def _split(token):
    """(what comes before the word, the word, what comes after it) of a token; None for a token with no word."""
    found = _TOKEN.match(token)
    return found.groups() if found else None


def _is_verb(word, following, known_only):
    """True when `word` is the verb of an order: one this module knows, or one a word in WHAT_FOLLOWS follows."""
    lower = word.lower()
    if not lower.isascii():
        return False
    following = (following or "").lower()
    if "-" in lower:
        head, last = lower.rsplit("-", 1)
        return last in VERBS and (following in WHAT_FOLLOWS or head in ("re", "double", "dry", "cross"))
    if lower in VERBS:
        return True
    # A word in "-ing" is said as it is, and one in "-ed", "-ly" or "-s" begins no order.
    if known_only or len(lower) < 3 or not lower.isalpha() or lower.endswith(("ing", "ed", "ly", "s")):
        return False
    return following in WHAT_FOLLOWS


def _turned(word):
    """A verb in its "-ing" form, with a capital where it had one."""
    done = _ing(word.lower())
    return done[:1].upper() + done[1:] if word[:1].isupper() else done


def doing(text):
    """An order in the "-ing" form, as a listener hears what is going on: "Run the tests" -> "Running the tests".

    The first word is turned when it is a verb this module knows, or a word it does not know that
    is followed by one that begins what a verb acts on ("the", "all", "it"). An adverb in "-ly"
    before it stays: "Quietly search the logs" -> "Quietly searching the logs". A verb this module
    knows after "and" or "then" is turned too: "Build the engine and run the tests" -> "Building the
    engine and running the tests". A text that does not begin with a verb is left as it is: "Git
    status of the repository". So is one already in the "-ing" form.
    """
    parts = re.split(r"(\s+)", (text or "").strip())
    words = parts[0::2]
    if not words or not words[0]:
        return (text or "").strip()

    def word_at(index):
        found = _split(words[index]) if 0 <= index < len(words) else None
        return found[1] if found else ""

    start = 0
    adverb = word_at(0).lower()
    if len(words) > 2 and adverb.endswith("ly") and adverb not in VERBS and word_at(0) == words[0]:
        start = 1  # an adverb first: "Quietly search ...", where "Apply ..." is a verb
    first = _split(words[start])
    if not first or first[0] or not _is_verb(first[1], word_at(start + 1), known_only=False):
        return " ".join(" ".join(words).split())
    turned = {start}
    for index in range(start + 2, len(words)):
        before = words[index - 1].lower()
        found = _split(words[index])
        if before in ("and", "then") and found and not found[0] and _is_verb(found[1], word_at(index + 1), True):
            turned.add(index)
    for index in turned:
        lead, word, tail = _split(words[index])
        words[index] = lead + _turned(word) + tail
    return " ".join(words)


# --- the line of a step ---------------------------------------------------------------

READING = ("Read", "NotebookRead", "LS")
SEARCHING = ("Grep", "Glob")
EDITING = ("Edit", "MultiEdit", "NotebookEdit")
WRITING = ("Write",)
HELPERS = ("Agent", "Task")  # the tool that starts a helper agent; Task is its older name
# Task lists: Claude Code's task tools (on with CLAUDE_CODE_ENABLE_TODO_TOOLS for some models), its
# older TodoWrite, and the desktop app's own. A step of one is said when it starts or finishes,
# never for the call itself (see step_hook.py).
TASK_TOOLS = ("TaskCreate", "TaskGet", "TaskList", "TaskUpdate", "TodoWrite")
PLAN_TOOL = "mcp__ccd_turn__update_plan"
# Tools that are the agent's own bookkeeping, or that put something to the user, which a prompt line
# says: no step of their own.
QUIET = TASK_TOOLS + (PLAN_TOOL, "ToolSearch", "AskUserQuestion", "ExitPlanMode", "EnterPlanMode",
                      "mcp__ccd_turn__wrap_up", "mcp__ccd_session__mark_chapter")


def quiet(tool_name):
    """True for a tool that is no step of its own: bookkeeping, a question to the user, or Voice Companion's own tools."""
    name = tool_name or ""
    return name in QUIET or (name.startswith("mcp__") and "voice-companion" in name.replace("_", "-"))


def _own_words(text, words=COMMAND_WORDS):
    """The agent's words as a line takes them, or "" when they cannot be read as they stand."""
    said = _clean(text) if isinstance(text, str) else ""
    return said if said and speakable(said, 1, words) else ""


def _lowered(text):
    """A text that goes after a colon: its first word in small letters, unless it is a name such as "API" or "iOS"."""
    first = text.split(" ", 1)[0]
    if len(first) > 1 and first[0].isupper() and first[1:].islower():
        return text[:1].lower() + text[1:]
    return text


def command(tool_input):
    """(key, fields) of a shell command: its description in the "-ing" form, or "Running a command."."""
    said = _own_words((tool_input or {}).get("description") if isinstance(tool_input, dict) else None)
    if said:
        return "step.command", {"action": doing(said)}
    return "step.command_plain", {}


def starts(tool_name, tool_input):
    """(key, fields) of the step a tool call starts, or None for a call that is no step of its own.

    A step of a task list needs what the list was before, so it is not found here (see task_step
    and plan_after).
    """
    name = tool_name or ""
    data = tool_input if isinstance(tool_input, dict) else {}
    if quiet(name):
        return None
    if name == "Bash":
        return command(data)
    if name in READING:
        return "step.reading", {}
    if name in SEARCHING:
        return "step.searching", {}
    if name in EDITING:
        return "step.editing", {}
    if name in WRITING:
        return "step.writing", {}
    if name == "WebSearch":
        query = _own_words(data.get("query"))
        return ("step.web_search", {"query": query}) if query else ("step.web_search_plain", {})
    if name == "WebFetch" or (name in HELPERS and data.get("subagent_type") == "web-fetch"):
        return "step.browsing", {}  # a page is fetched by a helper of its own, which is no helper to the listener
    if name in HELPERS:
        task = _own_words(data.get("description"))
        return ("step.helper_starts", {"task": _lowered(task)}) if task else ("step.helper_starts_plain", {})
    return "step.tool", {}


def long_step(tool_name, tool_input, duration_ms):
    """True when a finished call was a step long enough to say "Finished." of.

    A helper says its own end ("The helper is done."), except the one that fetches a page; a tool
    that waits for the user, or that is no step of its own, says nothing.
    """
    try:
        took = float(duration_ms)
    except (TypeError, ValueError):
        return False
    name = tool_name or ""
    if took <= LONG_STEP_MS or quiet(name):
        return False
    if name in HELPERS:
        return isinstance(tool_input, dict) and tool_input.get("subagent_type") == "web-fetch"
    return True


def failed_step(tool_name, is_interrupt=False):
    """True when a failed call says "Failed.": not one the user cut short, nor one that is no step of its own."""
    return not is_interrupt and not quiet(tool_name)


# --- task lists -------------------------------------------------------------------------

def task_words(text):
    """The words of a step of a task list as they are said: in the present form, or "" when they cannot be said."""
    said = _own_words(text, STEP_WORDS)
    return doing(said) if said else ""


def task_step(started, finished):
    """(key, fields) for a change of a task list: the step that started, else "Finished.", else None.

    A step that starts says that the one before it is done, so the start is the one line said.
    """
    words = task_words(started) if started else ""
    if words:
        return "step.task", {"task": words}
    if finished:
        return "step.finished", {}
    return None


def change(before, after):
    """What changed from one state of a task list to the next: (the words of a step that started, or None, whether one finished).

    Each state is a list of [key, status, words]; a step is known by its key. A step is started
    when it is in progress and was not, and finished when it is completed and was pending or in
    progress. A list seen for the first time finishes nothing.
    """
    known = {item[0]: item[1] for item in before}
    started = next((item[2] for item in after if item[1] == "in_progress" and known.get(item[0]) != "in_progress"),
                   None)
    finished = any(item[1] == "completed" and known.get(item[0]) in ("pending", "in_progress") for item in after)
    return started, finished


def todos(tool_input):
    """A TodoWrite list as [content, status, words]: the words are its present form, `activeForm`, or its content."""
    data = tool_input if isinstance(tool_input, dict) else {}
    found = []
    for item in data.get("todos") if isinstance(data.get("todos"), list) else []:
        if isinstance(item, dict) and isinstance(item.get("content"), str) and item["content"].strip():
            words = item.get("activeForm") if isinstance(item.get("activeForm"), str) else item["content"]
            found.append([item["content"].strip(), str(item.get("status") or "pending"), words])
    return found


def plan_after(items, tool_input):
    """The desktop app's task list after one call of its task tool, as [content, status, words].

    `items` is the list before. The tool takes the whole list (`items`, each a content and a
    status), or `advance` (the step in progress is done and the next pending one starts), or
    `done` (the numbers of steps that are done, from 1) with `start` (the number of the step that
    starts). Its steps are orders ("Read the code"), so their words are their content.
    """
    data = tool_input if isinstance(tool_input, dict) else {}
    found = [list(item) for item in items if isinstance(item, (list, tuple)) and len(item) == 3]
    if isinstance(data.get("items"), list):
        found = [[item["content"].strip(), str(item.get("status") or "pending"), item["content"].strip()]
                 for item in data["items"]
                 if isinstance(item, dict) and isinstance(item.get("content"), str) and item["content"].strip()]
    done = data.get("done")
    for number in (done if isinstance(done, list) else [done]):
        if isinstance(number, int) and not isinstance(number, bool) and 1 <= number <= len(found):
            found[number - 1][1] = "completed"
    start = data.get("start")
    if isinstance(start, int) and not isinstance(start, bool) and 1 <= start <= len(found):
        found[start - 1][1] = "in_progress"
    if data.get("advance") is True:
        going = next((index for index, item in enumerate(found) if item[1] == "in_progress"), None)
        if going is not None:
            found[going][1] = "completed"
        after = next((index for index, item in enumerate(found)
                      if item[1] == "pending" and (going is None or index > going)), None)
        if after is not None:
            found[after][1] = "in_progress"
    return found
