#!/usr/bin/env python3
"""Shapes that should never reach a listener, whatever the text said.

A check of what the rulebook made, used by the corpus tests and by
scripts/corpus_lint.py. Pure: it looks at text and nothing else.
"""
import re

CLASSES = ["seam", "duplicate", "leak", "any"]
_DOUBLE = re.compile(r"\b(the|a|an)\s+\1\b", re.I)
_DOUBLE_ACROSS_PAUSE = re.compile(r"\b([A-Za-z][\w'-]*)\b(?:\s*\[\[slnc \d+\]\]\s*)+\1\b", re.I)


def plain(text):
    """The words of spoken text, without pause markers."""
    return re.sub(r"\s+", " ", re.sub(r"\[\[slnc \d+\]\]", " ", text or "")).strip()


def _doubles(text):
    """How many words stand twice in a row, side by side or across a pause."""
    return len(_DOUBLE.findall(plain(text))) + len(_DOUBLE_ACROSS_PAUSE.findall(text or ""))


def find(spoken, source=None):
    """The defects of one spoken text, as {class: bool}; `source` is what it was made from.

    A doubled word counts only when the rulebook made it: a text that says "the the" says it.
    """
    raw = spoken or ""
    flat = plain(raw)
    result = {
        "seam": bool(re.search(r"\s+[.,;:!?]", flat)),
        "duplicate": _doubles(raw) > _doubles(source),
        "leak": bool(re.search(r"[`|]|\*\*", flat)),
    }
    result["any"] = any(result.values())
    return result
