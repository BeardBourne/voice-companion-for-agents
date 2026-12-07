#!/usr/bin/env python3
"""What a ping says: the name of a session, the first paragraph of its reply, and what waits for the user.

A ping is a few sentences, in the words of the word list ():

    Voice companion engine replied: the stream bug is fixed. The tests pass. Question: push it now?

The name is the session's title, or the name of its folder read as words. The first paragraph
is the first paragraph of prose in the reply: headings, a line in bold that stands as one, code,
tables and rules are passed over. Its first sentence is always said, and the whole sentences
after it while the ping stays short (PARAGRAPH_WORDS). A lead-in ("Two options:") is said with
what it leads to, and the items of a list are said together. What the user needs to do follows:
the line of what waits, or the question the reply ends on, with the sentences of its paragraph
that lead up to it ("I can also write a guide. Question: Want it?").

Nothing here asks a model anything, and this module knows no agent: it takes text and returns
text. The line it gives goes through the rulebook (`prepare`) as any text does before a voice
says it, so code and paths in it are said the way the rulebook says them.
"""
import os
import re

from voice_companion import words
from vc_agents import prompts

# The longest name said, in characters: a title can be a whole sentence.
NAME_CHARS = 60
# The longest first sentence said, in words. A ping is short; Play reads the whole reply.
SENTENCE_WORDS = 40
# The most words said of one paragraph: the first paragraph, or the paragraph of the question the reply ends on.
# Only whole sentences are added to the first one within it.
PARAGRAPH_WORDS = 50
# The most items of a list a ping says, joined: "Ship now and Wait".
LIST_ITEMS = 3

_CODE = re.compile(r"`[^`\n]*`")
_FENCE = re.compile(r"^\s*(```|~~~)")
_RULE = re.compile(r"^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s")
# A line in bold and nothing else, a colon at most after it: "**Summary**", "**What changed:**".
_BOLD_LINE = re.compile(r"^\s*(\*\*|__)((?:(?!\1).)+)\1\s*:?\s*$")
_ITEM = re.compile(r"^\s*(?:[-*+•]\s+|\d+[.)]\s+)")
_QUOTE = re.compile(r"^\s*>\s?")
_ENDS = re.compile(r"[。！？]+|([.!?]+)([\"')\]*_]*)(?=\s|$)")
_TRIM = "\"')]*_ "
_STOPS = tuple(".!?…。！？")


def folder_words(path):
    """The name of a folder read as words: "voice-companion-engine" is "voice companion engine"."""
    base = os.path.basename((path or "").rstrip("/"))
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", base)  # "myApp" -> "my App"
    return " ".join(re.sub(r"[-_.]+", " ", spaced).split())


def short_name(title):
    """A title as a name to say: one line, and at most NAME_CHARS, cut between words."""
    title = " ".join(str(title or "").split())
    if len(title) <= NAME_CHARS:
        return title
    cut = title[:NAME_CHARS + 1]
    cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:-–—") if " " in cut else ""
    return cut or title[:NAME_CHARS]


def _heading_like(line):
    """True for a line in bold and nothing else that ends with no stop: a heading written as bold text."""
    found = _BOLD_LINE.match(line)
    return bool(found) and found.group(2).rstrip(_TRIM + ":")[-1:] not in _STOPS


def paragraphs(text):
    """The paragraphs of prose in a text, as (words, True for an item of a list), in order.

    Code, tables, rules and headings are not prose, nor is a line in bold that stands as a
    heading ("**What changed:**"). The lines of a paragraph are joined, so a sentence wrapped
    over two lines is one sentence; an item of a list is a paragraph of its own.
    """
    found, lines, item, fence = [], [], False, False

    def close():
        if lines:
            found.append((" ".join(lines), item))
        del lines[:]

    for line in (text or "").splitlines():
        if _FENCE.match(line):
            fence = not fence
            close()
            continue
        if (fence or not line.strip() or _RULE.match(line) or _HEADING.match(line) or line.lstrip().startswith("|")
                or _heading_like(_QUOTE.sub("", line))):
            close()
            continue
        line = _QUOTE.sub("", line)
        if _ITEM.match(line):
            close()
            item = True
            line = _ITEM.sub("", line)
        elif not lines:
            item = False
        if line.strip():
            lines.append(line.strip())
    close()
    return found


def sentences(paragraph):
    """The sentences of a paragraph. A stop inside code, in a number or before a small letter ("e.g. this") ends none."""
    masked = _CODE.sub(lambda found: "x" * len(found.group()), paragraph)
    found, start = [], 0
    for match in _ENDS.finditer(masked):
        end = match.end()
        if match.group(1):
            following = masked[end:].lstrip()[:1]
            if match.group(1)[0] == "." and following.islower():
                continue
        found.append(paragraph[start:end].strip())
        start = end
    if paragraph[start:].strip():
        found.append(paragraph[start:].strip())
    return [piece for piece in found if piece]


def _capped(sentence):
    """A sentence of at most SENTENCE_WORDS words."""
    said = sentence.split()
    return sentence if len(said) <= SENTENCE_WORDS else " ".join(said[:SENTENCE_WORDS])


def _closed(sentence):
    """A sentence that ends with a mark that ends one: a full stop in place of a colon or of nothing.

    An item of a list, or a paragraph with no stop, would otherwise run into what a ping says after it.
    A colon inside closing bold goes too: "**Fixed:**" is "**Fixed**.".
    """
    core = sentence.rstrip(_TRIM)
    if not sentence or core[-1:] in _STOPS:
        return sentence
    if core[-1:] and core[-1] in ":;,":
        sentence = core.rstrip(":;,") + sentence[len(core):]
    return sentence.rstrip().rstrip(":;,") + "."


def _lead_in(sentence):
    """True for a sentence that leads to what follows: it ends with a colon, bold or not ("Two options:")."""
    return sentence.rstrip(_TRIM).endswith(":")


def _unstopped(piece):
    """A sentence without the mark that ends it, when it is a stop, a colon or a comma: "**Fixed.**" is "**Fixed**"."""
    piece = piece.rstrip()
    core = piece.rstrip(_TRIM)
    if core.endswith((".", ";", ":", ",")) and not core.endswith(".."):
        return core[:-1] + piece[len(core):]
    return piece


def _items(found, start, used=0):
    """The items of the list at `found[start]`, said as one: "Ship now and Wait".

    Each item gives its first sentence, without its stop: at most LIST_ITEMS of them, and the first
    always. One more is taken only when the whole sentence, with the `used` words before it, stays
    within SENTENCE_WORDS: a ping never stops in the middle of a second item.
    """
    said, count = [], used
    for pieces, item in found[start:start + LIST_ITEMS]:
        if not item:
            break
        piece = _unstopped(pieces[0])
        if said and count + len(piece.split()) > SENTENCE_WORDS:
            break
        said.append(piece)
        count += len(piece.split())
    if len(said) < 2:
        return said[0] if said else ""
    joined = words.say("status.and", names=", ".join(said[:-1]), last=said[-1])
    first = said[0]
    if joined[:1] == first[:1].upper() and joined[1:len(first)] == first[1:]:
        joined = first[:1] + joined[1:]  # the agent's words as written: "npm test and make"
    return joined


def _prose(text):
    """The paragraphs of prose in a text, as (their sentences, True for an item of a list)."""
    return [(pieces, item) for pieces, item in ((sentences(paragraph), item) for paragraph, item in paragraphs(text))
            if pieces]


def _asking(found):
    """Where in `found` (see _prose) the paragraph is that the text ends on a question in, or None.

    It is the last paragraph that is not an item of a list, when its last sentence asks something:
    only lists, code and tables follow it.
    """
    index = len(found) - 1
    while index >= 0 and found[index][1]:
        index -= 1
    if index >= 0 and found[index][0][-1].rstrip(_TRIM).endswith(("?", "？")):
        return index
    return None


def _first(found, asking):
    """first_paragraph of the paragraphs `found`, and where the last paragraph it said words of is."""
    if not found:
        return "", -1
    pieces, item = found[0]
    if item:
        return _closed(_capped(_items(found, 0))), 0
    sentence = pieces[0]
    if _lead_in(sentence) and len(pieces) == 1 and len(found) > 1:
        following, listed = found[1]
        if listed:
            return _closed(_capped(sentence + " " + _items(found, 1, len(sentence.split())))), 1
        if asking != 1 or len(following) > 1:
            return _closed(_capped(sentence + " " + following[0])), 1
        return _closed(_capped(sentence)), 0
    said = _capped(sentence)
    count = len(sentence.split())  # a first sentence that was cut has nothing after it
    for piece in pieces[1:-1] if asking == 0 else pieces[1:]:
        count += len(piece.split())
        if count > PARAGRAPH_WORDS or _lead_in(piece):
            break
        said += " " + piece
    return _closed(said), 0


def first_paragraph(text):
    """The first paragraph of prose in a text, as a ping says it, or "" when it has none.

    The first sentence is always said, cut at SENTENCE_WORDS; the whole sentences after it in its
    paragraph follow while the whole stays within PARAGRAPH_WORDS. The question the reply ends on
    is left for the ping to say after "Question:", and a lead-in at the end says nothing alone:
    either one ends it. A lead-in that ends with a colon as the first sentence says nothing of the
    result alone, so what it leads to follows it: the next sentence ("Here is what I found: The
    cache is stale."), or the items of the list it opens ("Two options: Ship now and Wait."). A
    reply that opens with a list says its items the same way. The question the reply ends on is
    never joined to a lead-in. What is said always ends with a stop.
    """
    found = _prose(text)
    return _first(found, _asking(found))[0]


def ending_question(text):
    """The question a text ends on, or "".

    It is the last sentence of the last paragraph that is not an item of a list, when it asks
    something and only lists, code and tables follow it: "Which one? 1. This 2. That" ends on
    "Which one?".
    """
    found = _prose(text)
    asking = _asking(found)
    return "" if asking is None else _capped(found[asking][0][-1])


def _leading(pieces, count):
    """The sentences that lead up to a question in its paragraph, from the paragraph's start and whole,
    while they and the question's `count` words stay within PARAGRAPH_WORDS."""
    said = []
    for piece in pieces:
        count += len(piece.split())
        if count > PARAGRAPH_WORDS:
            break
        said.append(piece)
    return " ".join(said)


def _plain(text):
    return re.sub(r"[\W_]+", " ", (text or "").lower()).strip()


def _says(sentence, asked):
    """True when a ping's sentence says the question already: it is the question, or ends with it."""
    plain, question = _plain(sentence), _plain(asked)
    if plain == question:
        return True
    return bool(question) and sentence.rstrip(_TRIM).endswith(("?", "？")) and (" " + plain).endswith(" " + question)


def ping_line(name, reply, question=None):
    """The line of a ping: who replied and its first paragraph, then a question for the user, if any.

    `question` is what waits for the user when the turn ended (a question the agent put to the
    user apart from its text); without one, the question the reply ends on is said, unless the
    first paragraph says it already. When that question ends a paragraph of its own words, not the
    first, the sentences that lead up to it come before it, so that "Want it?" says what it offers.
    A reply that has no sentence to say is "finished".
    """
    found = _prose(reply)
    asking = _asking(found)
    sentence, used = _first(found, asking)
    if sentence:
        said = words.say("ping.replied", session=name, sentence=sentence)
    else:
        said = words.say("ping.finished", session=name)
    asked, leading = (question or "").strip(), ""
    if not asked and asking is not None:
        asked = _capped(found[asking][0][-1])
        if asking > used:
            leading = _leading(found[asking][0][:-1], len(asked.split()))
    if asked and not _says(sentence, asked):
        if leading:
            said += " " + leading
        said += " " + prompts.question_line(" ".join(asked.split()))
    return said


# --- what waits for the user ----------------------------------------------------------------
# The line itself is the prompt line's (prompts.py); a ping only puts the session's name first.


def elsewhere(name, line):
    """A line that waits in another session, after its name: "Voice companion engine waits for you. ..."."""
    return words.say("ping.waits", session=name) + " " + line
