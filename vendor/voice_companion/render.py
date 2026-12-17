#!/usr/bin/env python3
"""Pure text-to-speech renderer for the voice companion.

Turns Markdown/technical assistant text into spoken text with conservative
`say` pause markers. No front-end logic, no state: a pure function that can be
unit-tested and ported. The few English words the renderer says itself ("this",
"Here's some code.") come from the word list (words.py), which is read once.

The rulebook below is English. A reply in another language takes a shorter
path (see `_render_other`): the structure is handled the same way, English
wording is left out, and the few phrases the renderer says itself come from
that language's pack in languages.py.

Verified on macOS `say` with Kate (Enhanced): only [[slnc]] is emitted. The
tested no-ops [[emph]] and unverified [[inpt PHON]] are deliberately absent;
[[volm]], [[pbas >= 50]] and [[rate]] remain available for later prosody work.
"""
import re
import unicodedata

from voice_companion import languages
from voice_companion import words as vc_words

# The pauses, in milliseconds, as a ladder: the bigger the break in the text, the longer the
# silence, so that the ear hears the structure. The voice adds its own at a comma (about 0.2 s)
# and at a full stop (about 0.8 s), measured with the British Siri voice.
PAUSE_INLINE = 300
PAUSE_BLOCK = 900  # where a block stood that no sentence introduced
PAUSE_PARAGRAPH = 700
PAUSE_ITEM = 450  # between list items, quoted lines, and before the first item of a list
PAUSE_NUMBER = 250
PAUSE_SLASH = 250
PAUSE_HEADING = 900  # before a heading
PAUSE_AFTER_HEADING = 450  # a heading belongs to what follows it
PAUSE_SENTENCE = 200
PAUSE_COLON = 250  # after the comma that a colon between words becomes
PAUSE_LABEL = 400  # after a label in bold that opens an item or a paragraph: "**Push:** it works"
PAUSE_DASH = 400  # a spaced dash between two parts of a sentence: a clear break, beyond the comma it also becomes
# No pause the renderer writes is longer than this. A longer one in what leaves
# here is a mistake or somebody's joke, and a listener would take it for a hang.
MAX_PAUSE_MS = 2000

# White space. A pattern that begins with a run of white space is tried at every place in the run, and
# at each it reads on to the end of the run before it fails: a hundred thousand spaces would take minutes.
# So such a pattern begins with `(?<![ \t])` (or `(?<!\s)`), and may start only where the run starts. The
# match is the same, because a match from a later place in a run is always also one from its first. Where
# a match also ends in white space, the next may begin right after it, and the guard is for the run alone:
# `(?:(?<!\s)\s+)?&&\s*`.

SHELL_LANGS = {"sh", "bash", "zsh", "shell", "console", "fish"}

COMMANDS = {
    "git", "gh", "npm", "npx", "yarn", "pnpm", "bun", "deno", "node", "python",
    "python3", "pip", "pip3", "uv", "uvx", "say", "ls", "cd", "cat", "grep",
    "rg", "sed", "awk", "curl", "wget", "brew", "docker", "kubectl", "make",
    "cargo", "go", "claude", "killall", "kill", "chmod", "chown", "mkdir", "rm",
    "cp", "mv", "echo", "export", "source", "sudo", "ssh", "scp", "tar",
    "find", "open", "pytest", "jest", "terraform", "aws", "tail",
    "head", "touch", "ln", "env", "which", "pkill", "ps", "jq", "swift",
    "afinfo", "afconvert", "say", "defaults", "launchctl", "mdfind", "sed",
    "eval", "exec", "printf", "read", "set", "unset", "alias", "mise",
}


# Pronunciation lexicon: what `say` should actually receive. Keys are matched
# case-insensitively unless they appear in _PRONOUNCE_CASE. Acronyms are
# rewritten with spaces so `say` speaks letter names, not invented words.
_PRONOUNCE = {
    "jsonl": "jason lines",
    "json": "jason",
    "yaml": "yam el",
    "yml": "yam el",
    "toml": "tom el",
    "sqlite": "sequel lite",
    "postgresql": "post gress Q L",
    "postgres": "post gress",
    "mysql": "my sequel",
    "mongodb": "mongo D B",
    "dynamodb": "dynamo D B",
    "kubectl": "kube control",
    "kubeconfig": "kube config",
    "kubelet": "kube let",
    "k8s": "kubernetes",
    "k3s": "k three s",
    "eksctl": "E K S control",
    "nginx": "engine x",
    "apache": "a patchy",
    "traefik": "traffic",
    "haproxy": "H A proxy",
    "envoy": "en voy",
    "containerd": "container d",
    "etcd": "E T C D",
    "systemd": "system d",
    "launchd": "launch d",
    "journalctl": "journal control",
    "systemctl": "system control",
    "chmod": "ch mod",
    "chown": "ch own",
    "chgrp": "ch group",
    "rsync": "R sync",
    "wget": "W get",
    "egrep": "E grep",
    "jq": "J Q",
    "yq": "Y Q",
    "gh": "G H",
    "npm": "N P M",
    "npx": "N P X",
    "pnpm": "P N P M",
    "deno": "dee no",
    "uvx": "U V X",
    "uv": "U V",
    "rustc": "rust C",
    "golang": "go lang",
    "cmake": "C make",
    "bazel": "bay zel",
    "gradle": "gray dle",
    "maven": "may ven",
    "terraform": "terra form",
    "ansible": "an si ble",
    "podman": "pod man",
    "sudo": "sue do",
    "stdout": "standard out",
    "stderr": "standard error",
    "stdin": "standard in",
    "eof": "end of file",
    "eol": "end of line",
    "pid": "P I D",
    "ppid": "P P I D",
    "tty": "T T Y",
    "utc": "U T C",
    "gmt": "G M T",
    "jst": "J S T",
    "iso": "I S O",
    "rfc": "R F C",
    "cdn": "C D N",
    "ttl": "T T L",
    "acl": "A C L",
    "rbac": "R B A C",
    "saml": "sam el",
    "oidc": "O I D C",
    "totp": "T O T P",
    "cname": "C name",
    "aes": "A E S",
    "rsa": "R S A",
    "dhcp": "D H C P",
    "imap": "I M A P",
    "smtp": "S M T P",
    "sftp": "S F T P",
    "ftp": "F T P",
    "smb": "S M B",
    "nfs": "N F S",
    "uri": "U R I",
    "urn": "U R N",
    "usb": "U S B",
    "ssd": "S S D",
    "hdd": "H D D",
    "cpu": "C P U",
    "gpu": "G P U",
    "vpn": "V P N",
    "vpc": "V P C",
    "dns": "D N S",
    "tls": "T L S",
    "ssl": "S S L",
    "tcp": "T C P",
    "udp": "U D P",
    "prs": "P R's",
    "pr": "P R",
    "ci/cd": "C I C D",
    "ci": "C I",
    "cd": "C D",
    "qa": "Q A",
    "wip": "W I P",
    "ips": "I P's",
    "ip": "I P",
    "ui": "U I",
    "ux": "U X",
    "tts": "T T S",
    "stt": "S T T",
    "pdf": "P D F",
    "csv": "C S V",
    "xml": "X M L",
    "apis": "A P I's",
    "api": "A P I",
    "aws": "A W S",
    "sdk": "S D K",
    "cli": "C L I",
    "urls": "U R L's",
    "url": "U R L",
    "https": "H T T P S",
    "http": "H T T P",
    "html": "H T M L",
    "css": "C S S",
    "uuid": "U U I D",
    "ssh": "S S H",
    "scp": "S C P",
    "mfa": "M F A",
    "sso": "S S O",
    "iam": "I A M",
    "arn": "A R N",
    "s3": "S 3",
    "ec2": "E C 2",
    "eks": "E K S",
    "ecs": "E C S",
    "rds": "R D S",
    "sqs": "S Q S",
    "sns": "S N S",
    "jwt": "J W T",
    "grpc": "G R P C",
    "oauth": "oh auth",
    "tcp/ip": "T C P I P",
    "i/o": "I O",
    "and/or": "and or",
    "n/a": "not applicable",
    "24/7": "twenty four seven",
    "sql": "sequel",
    "js": "JavaScript",
    "ts": "TypeScript",
    "vs code": "V S Code",
    "vscode": "V S Code",
    "jsx": "J S X",
    "tsx": "T S X",
    "mdx": "M D X",
    "ini": "I N I",
    "envs": "environments",
    "env": "environment",
    "args": "arguments",
    "arg": "argument",
    "cmds": "commands",
    "cmd": "command",
    "dirs": "directories",
    "dir": "directory",
    "pkgs": "packages",
    "pkg": "package",
    "deps": "dependencies",
    "dep": "dependency",
    "authn": "authentication",
    "authz": "authorization",
    "regexes": "rej exes",
    "regex": "rej ex",
    "kwargs": "keyword arguments",
    "tmp": "temp",
    "src": "source",
    "usr": "user",
    "node_modules": "node modules",
    "readme": "read me",
    "changelog": "change log",
    "makefile": "make file",
    "dockerfile": "docker file",
    "gitignore": "git ignore",
    "eslint": "es lint",
    "tsconfig": "T S config",
    "webhooks": "web hooks",
    "webhook": "web hook",
    "unix": "you nix",
    "gnu": "guh new",
    "zsh": "Z shell",
    "crontab": "cron tab",
    "macos": "mac O S",
    "ipados": "eye pad O S",
    "watchos": "watch O S",
    "tvos": "T V O S",
    "ios": "eye O S",
    "mise": "meez",
    "graphql": "graph Q L",
    "rpc": "R P C",
    "e2e": "end to end",
    "i18n": "internationalization",
    "l10n": "localization",
    "a11y": "accessibility",
    "scss": "S C S S",
    "png": "P N G",
    "jpeg": "J peg",
    "svg": "S V G",
    "xlsx": "X L S X",
    "docx": "doc x",
    "md": "Markdown",
    "sh": "shell",
}
# Uppercase-only tokens: lower-case "id", "os", "am" and "ram" are ordinary words.
_PRONOUNCE_CASE = {
    "IDs": "I D's",
    "ID": "I D",
    "OS": "O S",
    "PM": "P M",
    "AM": "A M",
    "NAT": "N A T",
    "RAM": "ram",
}


def _build_pronounce(mapping, ignore_case):
    keys = sorted(mapping, key=len, reverse=True)
    flags = re.IGNORECASE if ignore_case else 0
    pattern = re.compile(
        r"(?<![A-Za-z0-9_])(?:" + "|".join(re.escape(k) for k in keys) + r")(?![A-Za-z0-9_])",
        flags,
    )
    return pattern, mapping


_PRONOUNCE_CI = _build_pronounce(_PRONOUNCE, True)
_PRONOUNCE_CS = _build_pronounce(_PRONOUNCE_CASE, False)

# Units are case-sensitive: "ms" is milliseconds but "MS" is not, and a capital
# letter after a number ("3D", "5G", "100M") is not a unit at all. A lone "m",
# "g" or "l" is too ambiguous to expand: minutes or meters, grams or gigabytes.
_UNITS = {
    "ms": "milliseconds", "us": "microseconds", "µs": "microseconds",
    "μs": "microseconds", "ns": "nanoseconds", "s": "seconds",
    "sec": "seconds", "secs": "seconds", "min": "minutes",
    "mins": "minutes", "h": "hours", "hr": "hours", "hrs": "hours",
    "d": "days", "day": "days", "days": "days",
    "kb": "kilobytes", "KB": "kilobytes", "kB": "kilobytes",
    "mb": "megabytes", "MB": "megabytes", "gb": "gigabytes", "GB": "gigabytes",
    "tb": "terabytes", "TB": "terabytes",
    "kib": "kibibytes", "KiB": "kibibytes", "mib": "mebibytes",
    "MiB": "mebibytes", "gib": "gibibytes", "GiB": "gibibytes",
    "hz": "hertz", "Hz": "hertz", "khz": "kilohertz", "kHz": "kilohertz",
    "mhz": "megahertz", "MHz": "megahertz", "ghz": "gigahertz", "GHz": "gigahertz",
    "px": "pixels", "fps": "frames per second",
    "rpm": "revolutions per minute", "km": "kilometers",
    "cm": "centimeters", "mm": "millimeters", "kg": "kilograms",
    "mg": "milligrams", "ml": "milliliters", "mL": "milliliters",
    "°C": "degrees Celsius", "°F": "degrees Fahrenheit",
}
_UNIT_ALTERNATION = "|".join(
    re.escape(unit) for unit in sorted(_UNITS, key=len, reverse=True)
)
_UNITS_RE = re.compile(
    r"(?<![\w.])([+-]?\d+(?:\.\d+)?)\s*(" + _UNIT_ALTERNATION + r")(?![\w])"
)
# Unit words that stand alone, without a number: "latency in ms".
_UNIT_WORDS = {
    unit: words for unit, words in _UNITS.items()
    if len(unit) > 1 and unit not in {"us", "sec", "min", "hr", "day", "days", "°C", "°F"}
}
_UNIT_WORDS_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:"
    + "|".join(re.escape(unit) for unit in sorted(_UNIT_WORDS, key=len, reverse=True))
    + r")(?![A-Za-z0-9_])"
)
# "1h 5m", "2m 30s": next to another duration part, "m" can only be minutes.
_DURATION_RE = re.compile(
    r"(?<![\w.])(?:(\d+)\s?h\s?)?(\d+)\s?m\s?(\d+)\s?s(?![\w])"
    r"|(?<![\w.])(\d+)\s?h\s?(\d+)\s?m(?![\w])"
)
_PER_UNITS = {
    "s": "second", "sec": "second", "second": "second", "min": "minute",
    "minute": "minute", "h": "hour", "hr": "hour", "hour": "hour",
    "d": "day", "day": "day", "week": "week", "month": "month", "mo": "month",
    "year": "year", "yr": "year",
}
_RATE_RE = re.compile(
    r"(?<=[\w)])/(" + "|".join(sorted(_PER_UNITS, key=len, reverse=True)) + r")(?![\w/])"
)
_COUNT_RE = re.compile(r"(?<![\w/.:-])(\d{1,7})/(\d{1,7})(?![\w/-]|\.\d)")

_SYMBOLS = (
    ("-->", " to "), ("⟶", " to "), ("→", " to "), ("←", " from "),
    ("↔", " to and from "), ("⇒", " therefore "), ("⇔", " if and only if "),
    ("×", " times "), ("≤", " less than or equal to "),
    ("≥", " greater than or equal to "), ("≈", " approximately "),
    ("±", " plus or minus "),
)


def _expand_symbols(text):
    for symbol, phrase in _SYMBOLS:
        text = text.replace(symbol, phrase)
    return text


def _singular_unit(unit):
    special = {
        "hertz": "hertz", "kilohertz": "kilohertz", "megahertz": "megahertz",
        "gigahertz": "gigahertz", "frames per second": "frame per second",
        "revolutions per minute": "revolution per minute",
        "degrees Celsius": "degree Celsius",
        "degrees Fahrenheit": "degree Fahrenheit",
    }
    if unit in special:
        return special[unit]
    return unit[:-1] if unit.endswith("s") else unit


def _plural(number, word):
    return word if str(number) not in ("1", "1.0") else _singular_unit(word)


def _expand_durations(text):
    def repl(match):
        if match.group(4) is not None:
            hours, minutes, seconds = match.group(4), match.group(5), None
        else:
            hours, minutes, seconds = match.group(1), match.group(2), match.group(3)
        parts = []
        if hours is not None:
            parts.append(f"{hours} {_plural(hours, 'hours')}")
        parts.append(f"{minutes} {_plural(minutes, 'minutes')}")
        if seconds is not None:
            parts.append(f"{seconds} {_plural(seconds, 'seconds')}")
        return " ".join(parts)

    return _DURATION_RE.sub(repl, text)


def _expand_units(text):
    def repl(match):
        number, unit = match.group(1), match.group(2)
        if unit == "s" and match.string[match.end():match.end() + 4] == " of ":
            return match.group(0)  # "100s of files" is hundreds, not seconds
        return f"{number} {_plural(number, _UNITS[unit])}"

    return _UNITS_RE.sub(repl, _expand_durations(text))


def _expand_counts(text):
    """`9/10` is nine of ten; a larger first number is a ratio."""
    def repl(match):
        first, second = match.group(1), match.group(2)
        word = "of" if int(first) <= int(second) else "over"
        return f"{first} {word} {second}"

    return _COUNT_RE.sub(repl, text)


def _pronounce(text):
    # First, so that a unit or a word of the table after its last part is read: 10.15.7ms, ios17.1.2.
    text = _say_points(text)
    # A tilde right before a figure says "about" (the word list's, as with "this" below):
    # ~3s, ~50%. One between two figures is a range and stays.
    text = _about_other(text, _english_words())
    # A minus right before a figure is said: "-6.4%" is "minus 6.4 percent". A hyphen after a
    # letter or a figure (GPT-4, 10-12) is no sign, and a spaced dash is the pause rule's.
    text = _minus_other(text, {"minus": "minus", "comma": ", "})
    # A slash before a time unit is a rate: "5 MB/s", "requests/min".
    text = _RATE_RE.sub(lambda m: " per " + _PER_UNITS[m.group(1)], text)
    text = _expand_units(text)
    text = _UNIT_WORDS_RE.sub(lambda m: _UNIT_WORDS[m.group(0)], text)
    text = re.sub(r"(?<=\d)\s*%", " percent", text)
    text = text.replace("%", " percent ")
    text = text.replace("°C", " degrees Celsius ").replace("°F", " degrees Fahrenheit ")
    text = re.sub(r"(?<=\d)\s*°", " degrees", text)
    text = _expand_symbols(text)
    text = re.sub(r"\be\.g\.", "for example", text, flags=re.I)
    text = re.sub(r"\bi\.e\.", "that is", text, flags=re.I)
    text = re.sub(r"\betc\.", "et cetera", text, flags=re.I)
    text = re.sub(r"\bvs\.", "versus", text, flags=re.I)
    text = re.sub(r"\bw/", "with ", text)
    text = re.sub(r"\bb/c\b", "because", text, flags=re.I)
    text = re.sub(r"(?:(?<!\s)\s+)?&&\s*", " and ", text)
    text = re.sub(r"(?:(?<!\s)\s+)?\|\|\s*", " or ", text)
    text = re.sub(r"(?:(?<!\s)\s+)?&\s*", " and ", text)
    text = text.replace("->", " to ").replace("=>", " returns ")
    text = text.replace("!=", " not equal to ")
    text = text.replace(">=", " greater than or equal to ")
    text = text.replace("<=", " less than or equal to ")
    text = text.replace("==", " equals ")
    this = _english_words()["this"]  # the word list's, as everywhere the rulebook leaves something out
    text = re.sub(r"(?:(?<!\s)\s+)?(?:<<|>>)\s*", lambda _match: " %s " % this, text)
    # A lone sign and the white space before it are "this". The first space after a word stays: a match
    # may not begin right after a word, a sign or a slash. The two lookbehinds are that rule with the guard
    # above: a match may begin at the start of a run, or at the second place of one that follows a word.
    text = re.sub(r"(?:(?<![\w<>/\s])|(?<=[\w<>/]\s))\s*[<>](?=\s|[.,;:!?]|$)", lambda _match: " " + this, text)
    text = re.sub(r"(?<![ \t])[ \t]+([.,;:!?])", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = _PRONOUNCE_CS[0].sub(
        lambda m: _PRONOUNCE_CASE.get(m.group(0), m.group(0)), text
    )
    text = _PRONOUNCE_CI[0].sub(
        lambda m: _PRONOUNCE.get(m.group(0).lower(), m.group(0)), text
    )
    text = _expand_counts(text)
    # A prose slash is a list separator, not the word "slash": give it a
    # comma and a short pause. Compound terms were already rewritten above.
    text = re.sub(
        r"(?<=[\w)])\s*/\s*(?=[\w(])",
        f", [[slnc {PAUSE_SLASH}]] ",
        text,
    )
    return re.sub(r"[ \t]{2,}", " ", text)


def _mark(phrase):
    return f" [[slnc {PAUSE_INLINE}]] {phrase} [[slnc {PAUSE_INLINE}]] "


def _left_out(several=False, words=None):
    """What is said where something is left out: "this", or "these" for several, and a short pause after it.

    `words` holds the two words of a language (see _english_words and languages.py). A
    language that has none says only the pause.
    """
    words = words or _english_words()
    return words["these" if several else "this"] + f" [[slnc {PAUSE_INLINE}]] "


def _words(name):
    name = re.sub(r"\(\)$", "", str(name))
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)
    name = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", name)
    name = re.sub(r"[_\-./:+]+", " ", name)
    return re.sub(r"\s+", " ", name).strip()


# --- blocks: what is for the eye ------------------------------------------------
# A table, a block of code, a diagram and a formula are for the eye. What carries
# meaning is the sentence that introduces one, and that is read like any other
# sentence. The block itself is skipped, in silence, and never described: a
# listener who wants it can look at the screen. A block that no sentence
# introduced is skipped with nothing said at all, unless nothing else is left to
# say (see _settle). The one thing said of a block is the head of a command that
# fills a fence on one line.
#
# Inside the renderer a block is one private-use character, an anchor, which no
# pass touches. It says which kind of block it was and whether a sentence
# introduced it. Where one did, a front end may follow that sentence with a cue
# (see render_parts and cues.py).

KINDS = ("table", "code", "diagram", "formula")
DIAGRAM_LANGS = {"mermaid", "plantuml", "puml", "dot", "graphviz", "gv"}
FORMULA_LANGS = {"math", "latex", "tex", "katex"}
_FIRST_ANCHOR = 0xE001
_ANCHOR_RE = re.compile("[-]")


# Likewise one private-use character stands for a piece left out, until the passes that
# need to see the words around it have run (see _leave_out_runs). A piece is a run of text
# in a script the voice cannot read, a literal in code marks that is not plain, a web
# address or a path.
_OMIT = "\ue010"
# And one at the start of a line says what the line is, until add_pauses chooses the pause before
# it and after it: an item of a list or a quoted line, or a heading (see _strip_markdown).
_ITEM_MARK = "\ue011"
_HEADING_MARK = "\ue012"


def _anchor(kind, introduced):
    return chr(_FIRST_ANCHOR + KINDS.index(kind) * 2 + int(bool(introduced)))


def _decode(anchor):
    """(kind, whether a sentence introduced it) of an anchor."""
    number = ord(anchor) - _FIRST_ANCHOR
    return KINDS[number // 2], bool(number % 2)


def _fence_kind(lang):
    parts = (lang or "").strip().split()
    first = parts[0].lower().strip("{}.") if parts else ""
    if first in DIAGRAM_LANGS:
        return "diagram"
    if first in FORMULA_LANGS:
        return "formula"
    return "code"


# Programs whose first word after the program is a subcommand: the head of
# `npm install --save-dev vitest` is `npm install`. Any other program is its own head.
_SUBCOMMANDS = {
    "git", "gh", "npm", "yarn", "pnpm", "bun", "deno", "pip", "pip3", "uv", "brew",
    "docker", "kubectl", "cargo", "go", "claude", "terraform", "aws", "swift", "mise",
    "launchctl", "defaults", "make",
}
# A line that chains commands, pipes, redirects or substitutes is not one command.
_COMPOUND_RE = re.compile(r"&&|\|\||[;|<>`]|\$\(")
_PROGRAM_RE = re.compile(r"^[A-Za-z][\w+.-]*$")
_SUBCOMMAND_RE = re.compile(r"^[a-z][a-z-]*$")
_ENV_RE = re.compile(r"^[A-Za-z_]\w*=\S*$")
# Fences that may hold any program; in others the line has to be known as a command.
_PROGRAM_LANGS = SHELL_LANGS - {"console"}


def _command_head(lang, body):
    """(program, subcommand) of a fence that holds one simple command, else None.

    The head is all that is ever said of a command: never an option, never an
    argument. `git push --force-with-lease origin main` is `git push`. A program
    that takes an operand and has no subcommand, as `cd src` does, has no head
    worth saying: the bare verb tells a listener nothing, and a block that is
    skipped is followed by a cue. A fence in another language, or any line
    that chains commands, is not a command.
    """
    lines = [line for line in body.splitlines() if line.strip()]
    if len(lines) != 1:
        return None
    line = lines[0].strip()
    prompted = line.startswith("$ ")
    if prompted:
        line = line[2:].lstrip()
    if line.startswith("#") or line.endswith("\\") or _COMPOUND_RE.search(line):
        return None
    parts = (lang or "").strip().split()
    first = parts[0].lower() if parts else ""
    tokens = line.split()
    while tokens and (_ENV_RE.match(tokens[0]) or tokens[0] == "sudo"):
        tokens = tokens[1:]
    if not tokens or not _PROGRAM_RE.match(tokens[0]):
        return None
    program, rest = tokens[0], tokens[1:]
    if not (first in _PROGRAM_LANGS or prompted or (first in ("", "console") and program in COMMANDS)):
        return None
    if program in _SUBCOMMANDS and rest and _SUBCOMMAND_RE.match(rest[0]):
        return program, rest[0]
    if any(not token.startswith("-") for token in rest):
        return None
    return program, None


_FENCE_TOKEN = "\x00FENCE\x00"
_FENCE_OPEN_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})([^`\n]*)$")
# A formula that fills lines of its own, in the two forms a Markdown reader takes.
_DISPLAY_FORMULAS = (("$$", "$$"), ("\\[", "\\]"))
_MAX_FORMULA_LINES = 60


def _is_intro_line(line):
    """A sentence that can introduce a block: prose, ending like a sentence.

    A list item counts, since it is read as a sentence of its own. A heading, a
    row of a table, a quotation and a marker left by an earlier pass do not.
    """
    text = re.sub(r"^[ \t]*(?:[-*+]|\d+[.)])[ \t]+", "", line.strip())
    text = re.sub(r"[*_~]+$", "", text).strip()
    if not text or len(text) > 160:
        return False
    if text.startswith(("#", ">", "|", "```", "~~~", "[[slnc", _FENCE_TOKEN)) or _ANCHOR_RE.match(text):
        return False
    if "|" in text:
        return False
    return bool(re.search(r"[.!?:。！？：][\"')\]”’」』）]*$", text))


def _intro_before(out):
    """The sentence a block follows, or None: the last line before it, a blank line or two between at most."""
    for index in range(len(out) - 1, max(-1, len(out) - 4), -1):
        if out[index].strip():
            return out[index] if _is_intro_line(out[index]) else None
    return None


def _display_formula_end(lines, start):
    """The last line of the formula that starts at lines[start], or None when none starts there."""
    stripped = lines[start].strip()
    for opener, closer in _DISPLAY_FORMULAS:
        if not stripped.startswith(opener) or stripped.startswith(opener + "$"):
            continue
        if len(stripped) >= len(opener) + len(closer) and stripped.endswith(closer):
            return start
        for index in range(start + 1, min(len(lines), start + _MAX_FORMULA_LINES)):
            if lines[index].strip().endswith(closer):
                return index
    return None


def _consume_fence_anchors(text, stop="."):
    out = []
    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped.startswith(_FENCE_TOKEN):
            out.append(line)
            continue
        kind, _, head = stripped[len(_FENCE_TOKEN):].rstrip("\x00").partition("\x01")
        if head:
            out.append(head + stop)  # the head of a command is said, whether or not a sentence came before
        else:
            out.append(_anchor(kind, _intro_before(out) is not None))
    return "\n".join(out)


def _replace_fences(text, say_head=None, stop="."):
    """Swap each block of code, and each display formula, for an anchor.

    Line-based: a closing fence must use the same character and be at least as
    long as the opening one, so a four-backtick fence can hold a three-backtick
    one. A fence that never closes runs to the end, as it does on screen. A
    fence that holds one command is swapped for the words of its head instead,
    when `say_head(program, subcommand)` gives some.
    """
    def closed(kind, lang, body):
        head = _command_head(lang, body) if kind == "code" and say_head else None
        words = say_head(*head) if head else ""
        return _FENCE_TOKEN + kind + "\x01" + (words or "") + "\x00"

    lines = text.split("\n")
    out, body = [], []
    marker = lang = None
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if marker is None:
            opened = _FENCE_OPEN_RE.match(line)
            if opened:
                marker, lang, body = opened.group(1), opened.group(2), []
                continue
            last = _display_formula_end(lines, index - 1)
            if last is not None:
                out.append(_FENCE_TOKEN + "formula\x01\x00")
                index = last + 1
            else:
                out.append(line)
            continue
        stripped = line.strip()
        if (
            stripped
            and set(stripped) == {marker[0]}
            and len(stripped) >= len(marker)
        ):
            out.append(closed(_fence_kind(lang), lang, "\n".join(body)))
            marker = None
        else:
            body.append(line)
    if marker is not None:
        out.append(closed(_fence_kind(lang), lang, "\n".join(body)))
    return _consume_fence_anchors("\n".join(out), stop)


# The line under a table's head: dashes in cells, with or without bars, colons and spaces. Each run of
# white space has one way to be matched (`\s*(?:\|\s*)?`, not `\s*\|?\s*`), so a long one is read once.
_TABLE_RULE_RE = re.compile(r"^\s*(?:\|\s*)?:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*(?:\|\s*)?$")


def _replace_tables(text):
    out, block = [], []

    def flush():
        if not block:
            return
        has_sep = any(_TABLE_RULE_RE.match(line) for line in block)
        all_piped = len(block) >= 2 and all(line.lstrip().startswith("|") for line in block)
        if has_sep or all_piped:
            out.append(_anchor("table", _intro_before(out) is not None))
        else:
            out.extend(block)
        block.clear()

    for line in text.split("\n"):
        if line.strip() and "|" in line:
            block.append(line)
        else:
            flush()
            out.append(line)
    flush()
    return "\n".join(out)


# --- marks a voice would read as symbols, or as true --------------------------
# Footnote markers, struck-out text, formulas and the boxes of a checklist. Each
# is said as little as can be said without saying something wrong.

_CODE_SPAN_RE = re.compile(r"`[^`\n]*`")


def _outside_code(line, fix):
    """Apply `fix` to what stands between the code spans of one line, and to nothing inside them."""
    out, position = [], 0
    for match in _CODE_SPAN_RE.finditer(line):
        out.append(fix(line[position:match.start()]))
        out.append(match.group(0))
        position = match.end()
    out.append(fix(line[position:]))
    return "".join(out)


# A note is `[^1]: its text`. A marker in the text refers to a note that is written
# somewhere, or is a bare number: any other `[^abc]` is a pattern, and is left alone.
_FOOTNOTE_NOTE_RE = re.compile(r"(?m)^[ \t]{0,3}\[\^([^\]\s]+)\]:[ \t]*")
_FOOTNOTE_MARK_RE = re.compile(r"\[\^([^\]\s]+)\]")
_STRUCK_RE = re.compile(r"~~(?!~)[^\n]+?(?<!~)~~|<(del|strike)\b[^>\n]*>.*?</\1\s*>", re.I | re.S)
_FORMULA_RE = re.compile(
    r"\\\(.+?\\\)"
    r"|\$\$(?![\s$])[^$\n]+?(?<![\s$])\$\$"
    r"|(?<![\\$\w/=&?#])\$(?![\s$])(?:[^$\n\\]|\\.)+?(?<![\s\\])\$(?![\d$])"
)
# Between single dollar signs it is a formula only if it looks like one: money
# ("$5 and $6") and shell variables ("$HOME/$USER") are not.
_MATHY_RE = re.compile(r"[\\^_={}+<>*()|≤≥≈±×÷∑∫√∞]|^[^\W\d_]{1,3}$")


def _formula_speech(match, word):
    text = match.group(0)
    if text.startswith("$") and not text.startswith("$$") and not _MATHY_RE.search(text[1:-1]):
        return text
    return _mark(word) if word else f" [[slnc {PAUSE_INLINE}]] "


def _clean_marks(text, words):
    """Leave out footnote markers and struck-out text; say "a formula" for a formula.

    A footnote's own text is read without its marker, where the note stands.
    Struck-out text is no longer true, so it is not said at all. Code spans are
    left to the pass that reads them.
    """
    defined = {match.group(1) for match in _FOOTNOTE_NOTE_RE.finditer(text)}
    text = _FOOTNOTE_NOTE_RE.sub("", text)
    formula = words["formula"]

    def fix(piece):
        piece = _FOOTNOTE_MARK_RE.sub(
            lambda match: "" if match.group(1) in defined or match.group(1).isdigit() else match.group(0), piece)
        piece = _STRUCK_RE.sub(" ", piece)
        return _FORMULA_RE.sub(lambda match: _formula_speech(match, formula), piece)

    out = []
    for line in text.split("\n"):
        cleaned = _outside_code(line, fix)
        if cleaned != line and re.fullmatch(r"[ \t]*(?:[-*+]|\d+[.)])?[ \t]*", cleaned):
            cleaned = ""  # nothing was left of it but its list marker
        out.append(cleaned)
    return "\n".join(out)


_TASK_RE = re.compile(r"^[ \t]*(?:[-*+]|\d+[.)])[ \t]+\[([ xX])\][ \t]+(\S(?:.*[^ \t\n])?)[ \t]*$")


def _say_checklist(items, words):
    """`Done: write tests. To do: update docs, ship.`"""
    comma, stop = words["comma"], words["stop"]
    spaced = comma.endswith(" ")

    def group(head, texts):
        if not texts:
            return ""
        joined = comma.join(re.sub(r"(?<![ \t])[ \t]*[.!?;:,。！？、，；：]+$", "", text) for text in texts)
        return head + (" " if spaced else "") + joined + stop

    done = [text for finished, text in items if finished]
    todo = [text for finished, text in items if not finished]
    return (" " if spaced else "").join(part for part in (group(words["done"], done), group(words["todo"], todo)) if part)


def _checklists(text, words):
    """A run of checkboxes is said by state, grouped, and never as brackets.

    Without words for the two states (a language that has no pack) the boxes are
    only left out.
    """
    out, run, held = [], [], []

    def flush():
        if run:
            if words["done"] and words["todo"]:
                out.append(_say_checklist(run, words))
            else:
                out.extend("- " + item for _finished, item in run)
            del run[:]
        out.extend(held)
        del held[:]

    for line in text.split("\n"):
        task = _TASK_RE.match(line)
        if task:
            del held[:]  # a blank line between two items is layout
            run.append((task.group(1) != " ", task.group(2)))
        elif run and not line.strip():
            held.append(line)
        else:
            flush()
            out.append(line)
    flush()
    return "\n".join(out)


def _replace_links(text):
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    return text


def _replace_inline(text, speak):
    """Say each literal in code marks as `speak(literal)` says it.

    A literal said as words is read like the words around it, with no pause of its own (the
    owner's rule of 2026-11-28), so the spaces written around it are only layout (see _gap).
    One that is left out (_OMIT) is set off by pauses, which _leave_out_runs turns into "this"
    and the one short pause after it: only what is left out brings a pause.
    """
    # One pass over the text: a pattern that also took the spaces in front of a span would
    # try every space of a long run as a start, and a reply full of spaces would take minutes.
    out, position = [], 0
    for match in _INLINE_CODE_RE.finditer(text):
        piece, code = text[position:match.start()], match.group(1)
        position = match.end()
        if not code.strip():
            out.append(piece + " ")
            continue
        said = speak(code)
        if said == _OMIT:
            out.append(piece + _mark(said))
            continue
        kept = piece.rstrip(" \t")
        lead = piece[len(kept):]
        start = match.start() - len(lead)
        before = text[start - 1] if start > 0 else ""
        trail = _SPACES_RE.match(text, position).group(0)
        position += len(trail)
        after = text[position] if position < len(text) else ""
        out.append(kept + _gap(before, said[0], lead) + said + _gap(said[-1], after, trail))
    out.append(text[position:])
    return "".join(out)


_INLINE_CODE_RE = re.compile(r"`([^`\n]*)`")
_SPACES_RE = re.compile(r"[ \t]*")


# Marks that never take a space before them.
_NO_SPACE_BEFORE = ".,;:!?)]}。、，！？：；）」』”’"


def _gap(left, right, written):
    """The space between a literal read as words and its neighbour, `written` being the one in the text.

    A written space stays where it keeps two words apart, but not between two Japanese or
    Chinese letters, where it would be heard as a comma (see _separator_spaces), nor before a
    mark that closes. Where none was written, one goes only between two letters or figures,
    which would otherwise run into one word.
    """
    if not left or not right or left.isspace() or right.isspace():
        return written
    if _CJK_RE.match(left) and _CJK_RE.match(right):
        return ""
    if written:
        return "" if right in _NO_SPACE_BEFORE else " "
    return " " if left.isalnum() and right.isalnum() else ""


# A web address or a path in the prose is left out: it is what a voice would read as a long
# noise. An address has a scheme or starts with www. A path has slashes and starts with /, ~/,
# ./ or ../, or ends in a slash, or ends in a file name. Words with a slash stay as they are:
# and/or, TCP/IP, km/h, 24/7, input/output. Only ASCII belongs to either, so that Japanese
# or Chinese text right after it is not taken along.
#
# So is a hash or a long id: a token that stands alone (no letter, figure, "_", "-" or "/"
# touches it, and no point that joins it to a word) and has one of three shapes. Seven or more
# hex characters with both a letter and a figure: a1b289a, 820878f, a digest. There is no finer
# line to draw: a short hash and a word joined to a number (ed25519, abc1234) have the same
# shape, and a hash is what prose has far more of. Letters alone or figures alone are still a
# word or a number (deadbeef, 20261212). A UUID: hex groups of 8, 4, 4, 4 and 12 joined by
# hyphens. Twenty or more letters, figures, "_" and "-" that change between a letter and a
# figure at least four times: the id of a call or a key.
_BARE_RE = re.compile(
    r"(?P<address><?(?:(?<![\w+.-])[a-z][\w+.-]*://|(?<![\w.-])www\.)[^\s<>\u0080-\U0010ffff]+>?)"
    r"|(?P<slashed>(?<![\w/.~@<>$+-])[\w.@~+$-]*(?:/[\w.@~+$-]*)+)"
    r"|(?P<token>(?<![\w/-])(?<!\w\.)[\w-]{7,}(?![\w/-]|\.\w))",
    re.A | re.I,
)
_PATH_SHAPE = re.compile(r"^(?:~|\.{1,2})?/[\w.@~+$-]|/[^/]*\.[a-z]\w*$", re.A | re.I)
_HEX_RE = re.compile(r"[0-9a-f]+", re.A | re.I)
_UUID_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.A | re.I)
_LETTER_FIGURE_RE = re.compile(r"(?<=[a-z])(?=[0-9])|(?<=[0-9])(?=[a-z])", re.A | re.I)  # a change between them


def _is_id(token):
    """True for a hash or a long id (see above), which is left out like an address."""
    if _UUID_RE.fullmatch(token):
        return True
    changes = len(_LETTER_FIGURE_RE.findall(token))
    if _HEX_RE.fullmatch(token):
        return changes >= 1
    return len(token) >= 20 and changes >= 4


def _replace_bare(text):
    """Leave out each web address, each path, each hash and each long id in the prose; words with a slash stay."""
    def repl(match):
        if match.group("token") is not None:
            return _mark(_OMIT) if _is_id(match.group("token")) else match.group(0)
        body = match.group(0).strip("<>")
        said = body.rstrip(".,;:!?)]}'\"")  # what ends a sentence or an aside is not part of it
        if match.group("slashed") is not None:
            # A slash at the end counts only where the token ends: not in a/(b) or 1/#2.
            after = match.string[match.end():match.end() + 1]
            closed = not after or after.isspace() or not after.isascii() or after in ")]}>,.;:!?'\""
            if not (_PATH_SHAPE.search(said) or (said.endswith("/") and said.strip("/") and closed)):
                return match.group(0)
        return _mark(_OMIT) + body[len(said):]

    return _BARE_RE.sub(repl, text)


_HTML_TAGS = (
    "a|abbr|b|blockquote|br|code|dd|del|details|div|dl|dt|em|h[1-6]|hr|i|img|"
    "ins|kbd|li|mark|ol|p|pre|q|s|samp|small|span|strong|sub|summary|sup|"
    "table|tbody|td|tfoot|th|thead|tr|u|ul|var"
)
_TAG_RE = re.compile(r"</?(?:" + _HTML_TAGS + r")(?:\s[^<>]*)?/?>", re.I)


# A line in bold and nothing else, a colon at most after it, stands as a heading: "**What changed:**".
# One that ends like a sentence ("**Do not push.**") is a sentence.
_BOLD_LINE_RE = re.compile(r"(?m)^[ \t]{0,3}(\*\*|__)([^*_\n]+?)\1[ \t]*:?[ \t]*$")
# A label in bold that opens an item or a paragraph, its colon inside the bold or after it:
# "**Push:** it works", "1. **Push**: it works".
_BOLD_LABEL_RE = re.compile(r"(?m)^(%s?(?:\d+\. )?)(\*\*|__)([^*_\n]{1,60}?)(?::\2|\2:)[ \t]+(?=\S)" % _ITEM_MARK)


def _bold_line(match):
    words = match.group(2).strip().rstrip(":").strip()
    if not words or words[-1] in ".!?…。！？":
        return match.group(0)
    return "\n\n%s%s\n\n" % (_HEADING_MARK, words)


def _strip_markdown(text):
    # Only real HTML tags go. `<owner>` is a placeholder and `x<y and y>z` is a
    # comparison; deleting everything between angle brackets loses text.
    text = _TAG_RE.sub(" ", text)
    text = re.sub(r"<([A-Za-z][\w-]{0,30})>", r"\1", text)
    text = re.sub(r"\b([A-G])#(?![\w#])", r"\1 sharp", text)
    text = text.replace("&amp;", " and ").replace("&lt;", " less than ")
    text = text.replace("&gt;", " greater than ").replace("&nbsp;", " ")
    # Blockquote, heading and list lines each become their own paragraph so
    # consecutive lines get an audible pause instead of running together.
    # The mark at the start of each tells add_pauses which pause goes around it.
    text = re.sub(r"(?m)^\s{0,3}>\s?(.*)$", "\n\n%s\\1\n\n" % _ITEM_MARK, text)
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s+(.*)$", lambda m: "\n\n%s%s\n\n" % (_HEADING_MARK, m.group(1).strip()), text)
    text = _BOLD_LINE_RE.sub(_bold_line, text)
    # List markers go at any depth: a nested item is indented further. A number is said.
    # The glyphs chat apps draw a bullet with are list markers too: "•", "◦", "‣" and "·"
    # (Slack writes "• " and the voice would otherwise name the mark).
    text = re.sub(r"(?m)^[ \t]*(?:[-*+\u2022\u25e6\u2023\u00b7]\s+)+(.*)$", "\n\n%s\\1\n\n" % _ITEM_MARK, text)
    text = re.sub(r"(?m)^[ \t]*(\d+)[.)]\s+(.*)$", "\n\n%s\\1. \\2\n\n" % _ITEM_MARK, text)
    text = _BOLD_LABEL_RE.sub(r"\1\3, [[slnc %d]] " % PAUSE_LABEL, text)
    text = re.sub(r"(?m)^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$", " ", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"__(.+?)__", r"\1", text)
    # Struck-out text was left out by _clean_marks; only stray marks remain.
    text = text.replace("**", "").replace("~~", "")
    text = re.sub(r"(?<!\w)[*_]([^*_\n]+)[*_](?!\w)", r"\1", text)
    # A plain double pipe is the logical-or operator, not table syntax.
    text = re.sub(r"(?:(?<!\s)\s+)?\|\|\s*", " or ", text)
    text = re.sub(r"[`#|]+", " ", text)
    text = re.sub(r"(?<!\s)\s+([.,;:!?])", r"\1", text)
    return text


# --- signs of figures -----------------------------------------------------------
# A minus sign decides whether a figure is a gain or a loss. Dropping one, or
# turning it into a pause, says the opposite of what was written. So a minus is
# said, and a bracket that is only a figure with a sign or a unit is content,
# not an aside.

_MINUS_MARKS = "-－−"
_FIGURE_ASIDE_RE = re.compile(
    r"^(?P<sign>[+\-−－±])?[ \t]*(?:(?P<cur>[$€£¥￥])[ \t]*)?"
    r"(?P<num>[0-9０-９](?:[0-9０-９,，]*[0-9０-９])?(?:[.．][0-9０-９]+)?)"
    r"[ \t]*(?P<unit>%|％|‰|°[CF]?|℃|[^\W\d_]{1,4})?$"
)
# Units that make an unsigned figure in brackets worth saying: (12 MB), (350ms), (5%), (3件).
_FIGURE_UNITS = set(_UNITS) | {"%", "％", "‰", "°", "°C", "°F", "℃"}
_FIGURE_UNIT_CHARS = set("万億亿兆千百円元圆件人名点個个台回次本枚位分秒時时間间週周日年月倍度")
# An amount in accounting brackets is a negative one: $(120) million.
_ACCOUNTING_RE = re.compile(r"([$€£¥￥])\(\s*([0-9０-９][0-9０-９,，.．]*)\s*\)")
# A hyphen right before a figure, with no figure or letter before it, is a minus sign.
_MINUS_RE = re.compile(r"(?<![0-9０-９A-Za-zＡ-Ｚａ-ｚ])[-－](?=[0-9０-９])")


def _is_figure_unit(unit):
    return unit in _FIGURE_UNITS or all(char in _FIGURE_UNIT_CHARS for char in unit)


def _figure_aside(inner, minus, spaced):
    """What a bracket is said as when it holds only a figure with a sign or a unit, else None.

    "(-6.4%)" is content: the sign is said, and so is the unit. A bare figure,
    "(2)" or "(2026)", is a reference or a year, and stays an aside.
    """
    match = _FIGURE_ASIDE_RE.match(inner.strip())
    if not match:
        return None
    sign, currency, number, unit = (match.group(name) or "" for name in ("sign", "cur", "num", "unit"))
    if not (sign or currency or (unit and _is_figure_unit(unit))):
        return None
    if sign and sign in _MINUS_MARKS and minus:
        sign = minus + (" " if spaced else "")
    return sign + currency + number + unit


def _accounting(text, word, spaced):
    """`$(120)` is minus 120 dollars written the way accounts write it."""
    if not word:
        return text
    gap = " " if spaced else ""
    return _ACCOUNTING_RE.sub(lambda match: gap + word + gap + match.group(1) + match.group(2), text)


def _minus_other(text, pack):
    """Say the minus sign before a figure with the language's word; leave the rest to the voice."""
    word = pack["minus"]
    if not word:
        return text
    said = word + (" " if pack["comma"].endswith(" ") else "")
    text = _MINUS_RE.sub(said, text)
    return re.sub("−(?=[0-9０-９])", said, text)


_ES_COMMA_RE = re.compile(r"(?<![\d.,])(\d+(?:\.\d+)*),(\d{1,2})(?![\d,])")
_ES_PERCENT_RE = re.compile(r"(?<=\d)\s*[%％]")
# Units said in words after a figure, with the singular for 1. A unit alone, or
# one inside a word, is left to the voice; the figure must not follow a letter
# (x5s is no 5 s). km/h has no singular, and a degree is a degree Celsius.
_ES_UNITS = {
    "km/h": ("kilómetros por hora", "kilómetros por hora"),
    "°C": ("grado Celsius", "grados Celsius"),
    "ms": ("milisegundo", "milisegundos"),
    "min": ("minuto", "minutos"),
    "MB": ("megabyte", "megabytes"),
    "GB": ("gigabyte", "gigabytes"),
    "KB": ("kilobyte", "kilobytes"),
    "kg": ("kilogramo", "kilogramos"),
    "km": ("kilómetro", "kilómetros"),
    "hs": ("hora", "horas"),
    "s": ("segundo", "segundos"),
    "h": ("hora", "horas"),
    "m": ("metro", "metros"),
}
_ES_UNIT_RE = re.compile(
    r"(?<![\w.])(\d+)\s*("
    + "|".join(re.escape(unit) for unit in sorted(_ES_UNITS, key=len, reverse=True))
    + r")(?!\w)"
)


def _numbers_es(text):
    """Spanish figures: the decimal comma, the percent sign and units are said in words.

    3,5 is 3 coma 5, since Spanish writes the decimal with a comma. A comma with a
    space after it is a list separator and stays, and so does a figure grouped with
    exactly three digits after the comma (12,500); one written with points before
    the decimal comma (1.234,56) is left as it is, points and all. 12 % is 12 por
    ciento. After a figure, the units above are said in Spanish words, with the
    singular for 1: 1 segundo, 2 segundos, 90 kilómetros por hora. Unknown units
    stay, and so do versions and the points of thousands (1.234.567).
    """
    text = _ES_COMMA_RE.sub(
        lambda match: match.group(0) if "." in match.group(1)
        else "%s coma %s" % (match.group(1), match.group(2)),
        text)
    text = _ES_PERCENT_RE.sub(" por ciento", text)

    def unit(match):
        number, unit_word = match.group(1), match.group(2)
        one, many = _ES_UNITS[unit_word]
        return "%s %s" % (number, one if number == "1" else many)

    return _ES_UNIT_RE.sub(unit, text)


# --- Chinese figures ---------------------------------------------------------
# A hyphen after a Han character joins a name to its number and is no minus:
# 苏-27, 行为-3820. It is a minus only where a unit, a percent sign, 万 or 亿,
# or a decimal follows the figure: 净利润为-3820万美元. The unit letters are the
# ones Chinese says in words (see _numbers_zh); MB, GB and KB stay as letters.
_ZH_HAN = "㐀-䶿一-鿿豈-﫿々〆"
_ZH_MINUS_TAIL = (
    r"[0-9０-９](?:[0-9０-９,，]*[%％℃万萬亿億兆千百円元圆件名点個个台回次本枚位分秒時时間间週周日年月倍度]"
    r"|[0-9０-９,，]*[.．][0-9０-９]"
    r"|[0-9０-９]*(?:ms|kg|km|s|h|min)(?![\w]))"
)
# Units said in words after a figure, the ones a Chinese reply writes in Latin
# letters. No singular or plural: 350ms is 350毫秒. MB, GB and KB stay letters.
_ZH_UNITS = {"°C": "摄氏度", "ms": "毫秒", "kg": "千克", "km": "千米"}
_ZH_UNIT_RE = re.compile(
    r"(?<![0-9A-Za-z.０-９Ａ-Ｚａ-ｚ])([+-]?[0-9０-９]+(?:[.．][0-9０-９]+)?)\s*("
    + "|".join(re.escape(unit) for unit in sorted(_ZH_UNITS, key=len, reverse=True))
    + r")(?!\w)"
)
# A comma that groups three figures is never said, so the voice does not pause
# at it: 12,500 is 12500, 1,234,567 is 1234567. A comma with one or two figures
# after it (3,5) is another shape and stays.
_ZH_THOUSANDS_RE = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+)(?![\d,])")


def _minus_zh(text, word):
    """Say the minus sign before a figure in Chinese, where there is one.

    A hyphen after a Han character joins a name to its number and is no minus:
    苏-27, 行为-3820. There it is a minus only where a unit, a percent sign, 万
    or 亿, or a decimal follows the figure: 净利润为-3820万美元 is 净利润为负3820
    万美元. Anywhere else, a hyphen right before a figure with no figure, Latin
    letter or Han character before it is a minus, as in every language; a hyphen
    after a figure or a Latin letter is a join and stays (GPT-4).
    """
    text = re.sub(r"(?<=[%s])[-－−](?=%s)" % (_ZH_HAN, _ZH_MINUS_TAIL), word, text)
    return re.sub(r"(?<![0-9０-９A-Za-zＡ-Ｚａ-ｚ%s])[-－−](?=[0-9０-９])" % _ZH_HAN, word, text)


_ZH_RANGE_RE = re.compile(
    r"(?<!%s)(?<!%s%s)(%s{1,2})\s*([〜～~–－\-ー])\s*(%s{1,2})(?!%s|%s%s)"
    % ("[0-9０-９]", "[0-9０-９]", "[-－‐]", "[0-9０-９]", "[0-9０-９]", "[0-9０-９]", "[-－‐]", "[0-9０-９]")
)


def _ranges_zh(text, word):
    """Between two figures that rise, a range mark is said with 到: 3-5, 3~5, 3〜5.

    The same shapes as the Japanese range rule, so one shape serves both languages:
    the mark may have spaces around it, and a figure may be one or two digits. A
    hyphen is a range only where the figures rise: 96-91 is a score or a section
    and stays. A chain (1-2-3) and a hyphen between a Han character and a figure
    (苏-27) are no range.
    """
    def pair(match):
        first, mark, second = match.group(1), match.group(2), match.group(3)
        if re.fullmatch("[-－‐]", mark) and int(second) <= int(first):
            return match.group(0)  # 96-91 is a score or a section, never a range
        return first + word + second

    return _ZH_RANGE_RE.sub(pair, text)


def _numbers_zh(text, word):
    """Chinese figures: ranges say the pack's word, thousands join, units are said in words.

    A comma that joins a three-figure group is never said, so the voice does not
    pause at it: 12,500 is 12500. After a figure, ms, °C, kg and km are said in
    words, with no letter before the figure's start: 5ms works, x5ms does not.
    """
    if word:
        text = _ranges_zh(text, word)
    text = _ZH_THOUSANDS_RE.sub(lambda match: match.group(0).replace(",", ""), text)
    return _ZH_UNIT_RE.sub(lambda match: "%s%s" % (match.group(1), _ZH_UNITS[match.group(2)]), text)


def _about_other(text, pack):
    """A tilde right before a figure says the pack's word for "about": ~3s, ~5秒.

    One between two figures is a range, which the range rule has already said its own
    way, so a figure right before it is left alone, and so is a Latin letter (a~5 may
    be a range with a letter end). A Han character right before it stays a word next
    to the tilde: 需要~30分 is 需要约30分. Where the pack's own word stands right before
    the tilde it is not said twice. A lone tilde, or one with no figure right after it,
    stays too. A pack without the word leaves the mark to the voice.
    """
    word = pack["about"]
    if not word:
        return text
    said = word + (" " if pack["comma"].endswith(" ") else "")
    pattern = re.compile(r"(?<![0-9０-９A-Za-z_])[~～](?=[0-9０-９])")

    def repl(match):
        start = match.start()
        if match.string[max(0, start - len(word)):start] == word:
            return match.group(0)  # 約~5: the word is already written
        return said

    return pattern.sub(repl, text)


_CAVEAT_RE = re.compile(
    r"(?i)\b(?:not|never|no|except|unless|only|warning|caution|careful|must|cannot|without)\b|n't\b"
)


_ASIDE_RE = re.compile(r"[(（]([^()（）]*)[)）]")  # either width, also mixed
_AFTER_COMMA = ".,;:!?。、，！？：；"
_WHITE_RUN = re.compile(r"\s*")


def _drop_opening_mark(text, mark):
    r"""Take away each `mark` that opens a line, with the white space around it, which may be whole lines.

    It is `re.sub(r"(?m)^\s*MARK\s*", "", text)` without trying every line of a long run of blank lines:
    every line start in one run of white space sees the same end of it, so the run is looked at once.
    """
    pieces, last, position, size = [], 0, 0, len(text)
    while position <= size:  # `position` is a line start
        end = _WHITE_RUN.match(text, position).end()
        if text.startswith(mark, end):
            after = _WHITE_RUN.match(text, end + len(mark)).end()
            pieces.append(text[last:position])
            last = position = after
            if text[after - 1] == "\n":  # the match ended a line: the next one starts here
                continue
        newline = text.find("\n", max(end, position))
        if newline < 0:
            break
        position = newline + 1
    pieces.append(text[last:])
    return "".join(pieces)


def _drop_parentheticals(text, comma, minus, caveat=_CAVEAT_RE):
    """Omit parenthesised asides; they are rarely useful aloud.

    An aside that carries a caveat ("not on Windows", "only once") is content,
    not decoration, so it is spoken, set off by commas. So is a figure with a
    sign or a unit, "(-6.4%)", with its sign said. `caveat`, `comma` and
    `minus` are those of the language the text is written in. When the whole
    text is an aside, as a selection can be, it is what there is to say, so it
    stays.
    """
    spaced = comma.endswith(" ")  # a language that writes spaces between words
    mark = comma.strip()

    def repl(match):
        inner = match.group(1).strip()
        if inner and caveat.search(inner):
            return f"{mark} {inner}{mark}" if spaced else f"{mark}{inner}{mark}"
        figure = _figure_aside(inner, minus, spaced)
        if figure is not None:
            return f"{mark} {figure}{mark}" if spaced else f"{mark}{figure}{mark}"
        # The renderer's own pause markers carry digits ("slnc 300") and must not count, nor
        # does a left-out piece: the words of the aside itself decide ("48 of 50" has both).
        aside_text = re.sub(r"\[\[slnc \d+\]\]", " ", inner)
        if re.search(r"[0-9０-９]", aside_text) and re.search(r"[^\W\d_]", aside_text):
            # A figure and a word inside the brackets: "48 de 50", "2 tests, 1 doc" changes what
            # the sentence says, so it is content, set off by the commas. A bare figure (a
            # citation, a step number) and a word alone are still left out.
            return f"{mark} {inner}{mark}" if spaced else f"{mark}{inner}{mark}"
        return " " if spaced else ""

    reduced = text
    for _ in range(3):
        reduced = _ASIDE_RE.sub(repl, reduced)
    if not re.search(r"[\w" + _OMIT + "]", reduced) and re.search(r"[\w" + _OMIT + "]", text):
        return re.sub(r"[()（）]", " ", text)
    # A comma that now stands before another mark, or opens a line, says nothing.
    reduced = re.sub(r"%s\s*(?=[%s])" % (re.escape(mark), re.escape(_AFTER_COMMA)), "", reduced)
    reduced = _drop_opening_mark(reduced, mark)
    return re.sub(r"[ \t]{2,}", " ", reduced)


# Letters of Japanese and Chinese, the wide digits and letters among them.
_CJK = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff10-\uff19\uff21-\uff3a\uff41-\uff5a\uff66-\uff9f々〆"
_WIDE_SPACE_RE = re.compile("(?<![ \t])[ \t]*\u3000[ \t\u3000]*")
_CJK_RE = re.compile("[%s]" % _CJK)
_SPACE_BETWEEN_RE = re.compile("(?<=[%s])[ \t]+(?=[%s])" % (_CJK, _CJK))
_TAB_RE = re.compile("(?<![ \t])[ \t]*\t[ \t]*")
_SAID_ALREADY = ",;:!?。、，！？：；…"  # not ".": there it is a decimal point or a number's dot


def _separator_spaces(text, comma):
    """Speak the spaces and separators of Japanese and Chinese as breaks.

    These languages write no spaces between words, so a space is a separator
    somebody put there: between two figures, two names, a label and its value.
    The voices run straight over it (measured: no pause at all, against a
    fifth of a second for a comma), so it becomes the comma of the language.
    A space at the edge of a line, or next to a mark that already makes a
    pause, is only layout.

    The same goes for an ASCII colon or comma followed by a space when
    Japanese is beside it: "最大震度: 震度5弱" is heard with a pause, as the
    full-width colon is. A time (02:22), a ratio (16:9) and Latin text (key:
    value) have no space there, or no Japanese beside them, and keep their marks.
    """
    def wide(match):
        line = match.string
        before = line[match.start() - 1] if match.start() else "\n"
        after = line[match.end()] if match.end() < len(line) else "\n"
        if before == "\n" or after == "\n":
            return ""
        if before in _SAID_ALREADY or after in _SAID_ALREADY or after in ")）」』】":
            return ""
        return comma

    text = _WIDE_SPACE_RE.sub(wide, text)
    text = _SPACE_BETWEEN_RE.sub(comma, text)
    text = re.sub("(?<=[%s]):[ \t]+|:[ \t]+(?=[%s])" % (_CJK, _CJK), "：", text)
    text = re.sub("(?<=[%s])[,;][ \t]+|[,;][ \t]+(?=[%s])" % (_CJK, _CJK), comma, text)
    # A tab is a column that was copied with the text: a break wherever it stands.
    text = _TAB_RE.sub(wide, text)
    # The full-width semicolon is run over by the voice (measured 0.08 s): a break.
    return text.replace("；", comma)


def _merge_pauses(match):
    longest = max(int(n) for n in re.findall(r"\d+", match.group(0)))
    return f"[[slnc {longest}]]"


def _repair_seams(text):
    # A pause before punctuation would split the phrase from its comma. Before
    # a comma, semicolon or colon (of either width) the pause moves after it, so
    # the break between list items is not weaker than the break inside one. A
    # sentence end already brings its own pause.
    text = re.sub(r"(?<![ \t])[ \t]*(\[\[slnc \d+\]\])\s*([,;:，、；：])", r"\2 \1", text)
    text = re.sub(r"(?<![ \t])[ \t]*(\[\[slnc \d+\]\])\s*([.!?。！？])", r"\2", text)
    text = re.sub(r"(?<![ \t])[ \t]+([.,;:!?])", r"\1", text)
    text = re.sub(
        r"\[\[slnc \d+\]\](?:[\s.]*\[\[slnc \d+\]\])+",
        _merge_pauses,
        text,
    )
    text = re.sub(r"^\s*\[\[slnc \d+\]\]\s*", "", text)
    text = re.sub(r"(?<!\s)\s*\[\[slnc \d+\]\]\s*$", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text


def _break_before(kind, before):
    """The pause between two paragraphs, by what they are: None for prose, "item" or "heading"."""
    if kind == "heading":
        return PAUSE_HEADING
    if before == "heading":
        return PAUSE_AFTER_HEADING
    return PAUSE_ITEM if kind == "item" else PAUSE_PARAGRAPH


def add_pauses(text, stop=".", ends=".!?"):
    paragraphs, current, kind = [], [], None
    for line in text.split("\n"):
        line = re.sub(r"\s+", " ", line).strip()
        if not line:
            if current:
                paragraphs.append((kind, " ".join(current)))
                current = []
            continue
        if not current:
            kind = "item" if line.startswith(_ITEM_MARK) else "heading" if line.startswith(_HEADING_MARK) else None
        line = line.replace(_ITEM_MARK, "").replace(_HEADING_MARK, "").strip()
        if not line:
            continue
        line = re.sub(r"^(\d+)[.)]\s+", rf"\1. [[slnc {PAUSE_NUMBER}]] ", line)
        # A heading is said without a stop: the pauses around it set it apart.
        if kind != "heading" and not re.search(r"([.!?:;,…。！？：；、，][\"')\]”’」』）]*|\[\[slnc \d+\]\]|[-])$", line):
            line += stop
        current.append(line)
    if current:
        paragraphs.append((kind, " ".join(current)))
    out = ""
    for number, (kind, paragraph) in enumerate(paragraphs):
        if number:
            out += " [[slnc %d]] " % _break_before(kind, paragraphs[number - 1][0])
        out += paragraph
    out = out.strip()
    # A sentence boundary inside a paragraph gets a short extra beat. The
    # period alone is not always enough for the ear.
    if ends:
        out = re.sub(
            r"([%s])\s+(?=[A-Z0-9])" % re.escape(ends),
            rf"\1 [[slnc {PAUSE_SENTENCE}]] ",
            out,
        )
    # Chinese and Japanese sentences end without a following space.
    out = re.sub(
        r"([。！？])(?![\s。！？」』）\"')\]]|$)",
        rf"\1 [[slnc {PAUSE_SENTENCE}]] ",
        out,
    )
    return out


# A mark that separates two clauses reaches the voice as a comma. A voice may say the name of
# a mark where the text means a pause: the British Siri voice (en-GB-C) says "semicolon" in
# "It only asks; it never moves it." and "colon" in "He asks: why?", and each costs a second
# more than a comma does. It takes next to no pause at a hyphen with spaces around it. So no
# voice is handed a semicolon, a colon or a dash with spaces around it between two parts of a
# sentence. A mark with no space after it (a;b, 12:30, 16:9), the full-width ones and the
# semicolon that ends a character reference (&copy;) are left alone. A colon with nothing but a
# pause or the end after it is a comma too: the voice says "colon" there as well. A semicolon
# that ends the text is its stop.
#
# A dash (-, --, an en dash, an em dash) stays where a figure follows it and either a figure
# stands before it (3 - 5, $20 - $5: a range or a subtraction) or it is a single hyphen (n - 1
# may be a minus, and a sign is never changed). The figure may be anywhere in the word next to
# the dash. After "this" and its pause the comma comes before the pause, as it does where the
# comma is written. A dash that opens a line or follows a stop parts nothing and is left alone,
# also where a closing quote or bracket stands after the stop: a quote and its source,
# "Great value." \u2014 Dana. A comma there would follow the stop.
_ENDS_OR_PAUSES = re.escape(_AFTER_COMMA) + "\u2026"  # marks after which, or before which, a dash parts nothing
_STOP_CLOSED_RE = re.compile("[.!?\u2026\u3002\uff01\uff1f][\"'\u201d\u2019\u00bb)\u300d\u300f\uff09]+$")
_CLAUSE_RE = re.compile(
    r"(?P<reference>&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]+);)"
    r"|(?<![ \t])[ \t]*(?P<semicolon>;)(?=\s|$)"
    r"|(?<![ \t])[ \t]*(?P<colon>:)(?=\s*(?:$|\[\[slnc |" + _ANCHOR_RE.pattern + r")|\s+(?!\[\[slnc |" + _ANCHOR_RE.pattern + r")\S)"
    r"|(?<=[^\s\]" + _ENDS_OR_PAUSES + r"])(?P<pause>[ \t]+\[\[slnc \d+\]\])?"
    r"[ \t]+(?P<dash>-{1,2}|[\u2013\u2014])[ \t]+(?=[^\s\[" + _ENDS_OR_PAUSES + r"])"
)
_FIGURE_RE = re.compile(r"\d")
_WORD_AFTER_RE = re.compile(r"[^\s\[\]]*")


def _word_before(text, end):
    """The word that ends at `end`, back to the white space or the pause before it."""
    start = end
    while start > 0 and not text[start - 1].isspace() and text[start - 1] != "]":
        start -= 1
    return text[start:end]


def _dash_stays(match):
    """True for a dash that parts nothing, or is a range, a subtraction or a minus: see above."""
    text = match.string
    if _STOP_CLOSED_RE.search(text[max(0, match.start() - 8):match.start()]):
        return True
    if not _FIGURE_RE.search(_WORD_AFTER_RE.match(text, match.end()).group(0)):
        return False
    return match.group("dash") == "-" or bool(_FIGURE_RE.search(_word_before(text, match.start())))


# What may follow a colon. Only pauses before a block: the colon ends the sentence that introduced
# it, said as a stop, so that the voice does not hang on a comma before the label of the block.
# A pause or the end: the comma is enough. Words: the comma, and a pause of our own after it.
_BLOCK_AHEAD_RE = re.compile(r"\s*(?:\[\[slnc \d+\]\]\s*)*" + _ANCHOR_RE.pattern)
_PAUSE_AHEAD_RE = re.compile(r"\s*(?:$|\[\[slnc )")


def _clause_marks(text, stop="."):
    """Say each such mark as a comma, and a semicolon that ends the text as `stop`.

    A colon between words is a comma and PAUSE_COLON; one before a block is `stop`.
    """
    end = len(text.rstrip())

    def repl(match):
        if match.group("reference"):
            return match.group("reference")
        if match.group("dash"):
            if _dash_stays(match):
                return match.group(0)
            # a parting dash is a comma and a clear pause of its own, unless "this" already put a pause before it
            return "," + (match.group("pause") or " [[slnc %d]]" % PAUSE_DASH) + " "
        if match.group("colon"):
            ahead = text[match.end():]
            if _BLOCK_AHEAD_RE.match(ahead):
                return stop
            return "," if _PAUSE_AHEAD_RE.match(ahead) else ", [[slnc %d]]" % PAUSE_COLON
        return stop if match.group("semicolon") and match.end() >= end else ","

    return _CLAUSE_RE.sub(repl, text)


# --- replies in other languages: marks, brackets and figures ------------------

_JOIN_CHAR = re.compile(r"[0-9A-Za-z０-９Ａ-Ｚａ-ｚ]")  # either width
# Marks that only decorate, point or join: bullets, boxes, arrows, rules,
# slashes and hyphens. At the start or end of a line they are dropped; between
# words they are a break, which is all the ear gets from them.
_DECOR = "■□▪▫▮▯●○◎◉◆◇◈◊◦•‣⁃▲△▼▽▶▷◀◁※・･◾◽◼◻→←↑↓↔⇒⇔―—─━═/／-－‐"
_DECOR_CHAR = "[%s]" % re.escape(_DECOR)
_DECOR_RUN = _DECOR_CHAR + "+"
_WORD_HYPHENS = ("-", "－", "‐")
_WORD_SLASHES = ("/", "／")
_LATIN_LETTER = re.compile("[A-Za-zＡ-Ｚａ-ｚ]")
# Pictographs and dingbats: emoji, check marks, stars. They are never read by name.
_PICTOGRAPH_RE = re.compile(
    "(?:[\U0001F000-\U0001FAFF⌚⌛⏩-⏳◽◾"
    "☀-➓➕-➠➢-➿⬀-⯿][︎️⃣]*"
    "|[︎️‍⃣])+"
)
_WARNING_SIGN = "⚠"  # the warning sign, with or without its selector


def _joins(before, after):
    """True where two neighbours would run together into one figure or word."""
    return bool(_JOIN_CHAR.match(before or "")) and bool(_JOIN_CHAR.match(after or ""))


def _pause_if_joined(match, comma):
    """The comma that stands where a removed mark sat between two figures or letters."""
    text = match.string
    before = text[match.start() - 1:match.start()]
    after = text[match.end():match.end() + 1]
    return comma if _joins(before, after) else ""


def _speak_emoji(text, warning, comma):
    """Pictographs are never read by name, in any language.

    A warning sign says the language's word for a warning. Any other
    pictograph is left out; where it stood between two figures or Latin
    letters a comma stands in, so that the two are not run together.
    """
    def repl(match):
        if _WARNING_SIGN in match.group(0):
            return (warning + comma) if warning else comma
        return _pause_if_joined(match, comma)

    return _PICTOGRAPH_RE.sub(repl, text)


def _decorations(text, comma):
    """Marks that only decorate are not named.

    At the start or the end of a line they are dropped. Between words they are
    a break: a box or an arrow makes one for the ear, and the voices name it
    otherwise. A hyphen between two figures or Latin letters is no decoration,
    and neither is a slash between two Latin letters.
    """
    def between(match):
        text = match.string
        before = text[match.start() - 1:match.start()]
        after = text[match.end():match.end() + 1]
        if match.group(0) in _WORD_HYPHENS and _joins(before, after):
            # Inside a word or a number the voices read a hyphen well: Wi-Fi is
            # one word, 03-1234-5678 is said figure by figure, 1-2-3 with の.
            return "-"
        run = match.group(0).lstrip(" \t")
        if run in _WORD_HYPHENS and after[:1].isdigit() and not _JOIN_CHAR.match(before):
            # The minus of a figure, in a language that has no word for it: a
            # pause would turn a loss into a gain, so the sign is left to the voice.
            return match.group(0)[:len(match.group(0)) - len(run)] + "-"
        if match.group(0) in _WORD_SLASHES and _LATIN_LETTER.match(before) and _LATIN_LETTER.match(after):
            return "/"  # km/h, TCP/IP and I/O are read as the terms they are
        return comma

    text = re.sub(r"(?m)^[ \t]*%s[ \t]*" % _DECOR_RUN, "", text)
    # At the end of a line, and not from the middle of a run: a long run of marks is tried once.
    text = re.sub(r"(?m)(?:(?<![ \t])[ \t]+)?(?<!%s)%s[ \t]*$" % (_DECOR_CHAR, _DECOR_RUN), "", text)
    return re.sub(r"(?:(?<![ \t])[ \t]+)?%s[ \t]*" % _DECOR_RUN, between, text)


def _numbered_items_other(text):
    """A numbered item is said as its number and a pause: "2. 保存" is "2、保存"."""
    text = re.sub(r"(?m)^([ \t]*)[(（]?([0-9０-９]{1,2})[.．)）][ \t]*(?![0-9０-９])", r"\1\2、", text)
    return re.sub(r"[①-⑳⑴-⒇]", lambda match: "%d、" % unicodedata.numeric(match.group(0)), text)


def _ends_a_date(before_text):
    last = before_text.rstrip(" \t")[-1:]
    return last == "日" or bool(re.match(r"[0-9０-９]", last))


def _short_form_words(inner, before_text, pack):
    """What a short form in brackets is said as, or None when it is only an aside.

    Short forms are content, not decoration: a weekday or 祝 right after a date,
    a status such as 税込 or 予定, a company's 株 or 有, a count such as 123件.
    """
    mark = pack["comma"].strip()
    if not inner:
        return None
    if pack["counter"] and re.fullmatch(pack["counter"], inner):
        return mark + inner  # 成功（48秒）: the count is set off, as a clause of its own
    said = []
    for part in (piece.strip() for piece in re.split(r"[・･/／]", inner)):
        if part in pack["forms"]:
            said.append(pack["forms"][part])
        elif part in pack["dated"] and _ends_a_date(before_text):
            said.append(pack["dated"][part])
        else:
            return None
    return mark.join(said)


def _asides_other(text, pack):
    """Brackets in a reply that is not English: what is said and what is left out.

    A warning in brackets is said, set off by the commas of the language, as it
    always was. A short form is said as its words (see _short_form_words). Any
    other aside is left out, as in English. Where it stood between two figures
    or Latin letters a comma stands in, so "19(木)02" is never heard as 1902.
    """
    mark = pack["comma"].strip()
    spaced = pack["comma"].endswith(" ")
    caveat = re.compile(pack["caveat"], re.I)

    def repl(match):
        inner = match.group(1).strip()
        before_text = match.string[:match.start()]
        if inner and caveat.search(inner):
            return f"{mark} {inner}{mark}" if spaced else f"{mark}{inner}{mark}"
        said = _short_form_words(inner, before_text, pack)
        if said is not None:
            # A figure that follows starts something new: 19(木)02:22 is a day, then a time.
            rest = match.string[match.end():match.end() + 8]
            return said + mark if re.match(r"[ \t]*[0-9０-９]", rest) else said
        figure = _figure_aside(inner, pack["minus"], spaced)
        if figure is not None:
            return f"{mark} {figure}{mark}" if spaced else f"{mark}{figure}{mark}"
        # The renderer's own pause markers carry digits ("slnc 300") and must not count, nor
        # does a left-out piece: the words of the aside itself decide ("48 of 50" has both).
        aside_text = re.sub(r"\[\[slnc \d+\]\]", " ", inner)
        if re.search(r"[0-9０-９]", aside_text) and re.search(r"[^\W\d_]", aside_text):
            # A figure and a word inside the brackets: "48 de 50", "2 tests, 1 doc" changes what
            # the sentence says, so it is content, set off by the commas. A bare figure (a
            # citation, a step number) and a word alone are still left out.
            return f"{mark} {inner}{mark}" if spaced else f"{mark}{inner}{mark}"
        if spaced:
            return " "
        after = match.string[match.end():match.end() + 1]
        return mark if _joins(before_text[-1:], after) else ""

    reduced = text
    for _ in range(3):
        reduced = _ASIDE_RE.sub(repl, reduced)
    if not re.search(r"[\w" + _OMIT + "]", reduced) and re.search(r"[\w" + _OMIT + "]", text):
        return re.sub(r"[()（）]", " ", text)
    # A comma that now stands before another mark, or opens a line, says nothing.
    reduced = re.sub(r"%s\s*(?=[%s])" % (re.escape(mark), re.escape(_AFTER_COMMA)), "", reduced)
    reduced = _drop_opening_mark(reduced, mark)
    return re.sub(r"[ \t]{2,}", " ", reduced)


def _dates_other(text):
    """Dates written with slashes, hyphens or points are said as dates.

    2026/11/19 is 2026年11月19日 (the voices read the slashes differently, one
    as digits and one as a date). A month and day followed by a weekday in
    brackets is a date too: 11/25(火) is 11月25日. Any other slash between
    figures is a break, since 9/10 may be a fraction, a score or a date.
    """
    def full(match):
        year, month, day = match.group(1), match.group(2), match.group(3)
        if 1 <= int(month) <= 12 and 1 <= int(day) <= 31:
            return "%s年%s月%s日" % (year, month, day)
        return match.group(0)

    def short(match):
        month, day = match.group(1), match.group(2)
        if 1 <= int(month) <= 12 and 1 <= int(day) <= 31:
            return "%s月%s日" % (month, day)
        return match.group(0)

    def dotted(match):
        # Only a year of our time: 1234.5.6 is more likely a version.
        return full(match) if 1900 <= int(match.group(1)) <= 2099 else match.group(0)

    # The space after a date is layout ("2026/11/22 の"), so it is taken with the date.
    text = re.sub(r"(?<![0-9０-９])([0-9０-９]{4})[/／-]([0-9０-９]{1,2})[/／-]([0-9０-９]{1,2})(?![0-9０-９])[ \t]*",
                  full, text)
    # 2026.11.22: one voice reads it as a date, the other as figures and points.
    text = re.sub(r"(?<![0-9０-９A-Za-z.．])([0-9０-９]{4})[.．]([0-9０-９]{1,2})[.．]([0-9０-９]{1,2})"
                  r"(?![0-9０-９]|[.．][0-9０-９])[ \t]*", dotted, text)
    text = re.sub(r"(?<![0-9０-９/／])([0-9０-９]{1,2})[/／]([0-9０-９]{1,2})(?=\s*[(（][月火水木金土日祝][)）])",
                  short, text)
    return text


_FIGURE_CHAIN_RE = re.compile(r"(?<![0-9０-９])[0-9０-９]+(?:[-－‐–ー][0-9０-９]+)+(?![0-9０-９])")


def _ranges_other(text, word, width="1,2"):
    """A wave dash, a dash or a hyphen between two figures or two words is a range.

    "3〜5人" and "東京〜大阪" are said with the word for a range, which both
    voices read: one of them runs over the mark itself, the other skips it.
    A figure may be one or two digits, so a phone number keeps its hyphens;
    `width` widens both figures of a pair where a language writes years the
    same way (Spanish 2020-2024, "2020 a 2024").
    A hyphen is a range only where the figures rise: 10-12時, but not 3-2.
    Any other hyphen between figures stays, as a plain hyphen.
    """
    digit = "0-9０-９"
    figure = "[%s]" % digit
    hyphen = "[-－‐]"

    def pair(match):
        first, mark, second = match.group(1), match.group(2), match.group(3)
        if re.fullmatch(hyphen, mark) and int(second) <= int(first):
            return match.group(0)  # 3-2 is a score or a section, never a range
        return first + word + second

    # Between two times a hyphen is always a range, whichever is the later.
    clock = "%s{1,2}[:：]%s{2}" % (figure, figure)
    text = re.sub(r"(%s)\s*[〜～~–－\-]\s*(%s)" % (clock, clock),
                  lambda match: match.group(1) + word + match.group(2), text)
    # A hyphen between three or more figures makes a chain: an address (1-2-3)
    # or a number in parts. It is left as it is, for the voice.
    text = re.sub(r"(?<!%s)(?<!%s%s)(%s{%s})\s*([〜～~–－\-ー])\s*(%s{%s})(?!%s|%s%s)"
                  % (figure, figure, hyphen, figure, width, figure, width, figure, hyphen, figure), pair, text)
    # Between a word and a figure, or two words. A hyphen between words is left
    # to the decorations: "ブラウザ-拡張" is a break, not a range.
    kana = "぀-ヿ㐀-䶿一-鿿豈-﫿ｦ-ﾟ々〆"
    text = re.sub(r"(?<=[%s])\s*[〜～~–]\s*(?=[%s%s])" % (kana, kana, digit), word, text)
    text = re.sub(r"(?<=[%s])\s*[〜～~–]\s*(?=[%s])" % (digit, kana), word, text)
    # Figures joined by hyphens: a phone number, an address, a score. Both voices
    # read the plain form well (measured: 03-1234-5678 figure by figure, 1-2-3
    # with の), and read thousands when the hyphens are made commas. A wide
    # hyphen, or the long-vowel mark typed for one, is read as a sound by Siri.
    return _FIGURE_CHAIN_RE.sub(
        lambda match: re.sub("[‐–ー]", "-", unicodedata.normalize("NFKC", match.group(0))), text)


_POINTED_RE = re.compile(r"(?<![0-9０-９.．])[0-9０-９]+(?:[.．][0-9０-９]+)+(?![0-9０-９]|[.．][0-9０-９])")


def _decimals_other(text, word, narrow):
    """Points between figures: one is a decimal, more make a version or an address.

    Both Japanese voices read a decimal well when its point is the narrow one:
    3.14 is さんてんいちよん. So where `narrow` is True the wide point of
    ３２．３度 is made narrow, and nothing else is touched. Written as 点, the
    figures after it are read as a whole number (さんてんじゅうよん). A version
    or an address has no decimal: v2.4.1 is v2点4点1, each part a number of its
    own. `word` is the pack's word for a point: 点 in Japanese and Chinese, 點 in
    Traditional Chinese.
    """
    def repl(match):
        number = match.group(0)
        if len(re.findall("[.．]", number)) == 1:
            return number.replace("．", ".") if narrow else number
        return re.sub("[.．]", word, number)

    return _POINTED_RE.sub(repl, text)


def _drop_symbol_lines(text):
    """A line with no letter or figure in it has nothing to say; a voice would name its marks."""
    return "\n".join(line if re.search(r"[^\W_]|[-\ue010]", line) else "" for line in text.split("\n"))


def _tidy_marks(text, comma):
    """Commas that stand in a row, before a full stop or at a line's edge say nothing."""
    mark = re.escape(comma.strip())
    if not comma.endswith(" "):  # a language that writes no spaces: a space after a comma is layout
        text = re.sub(r"(%s)[ \t]+" % mark, r"\1", text)
    text = re.sub(r"%s\s*(?=[。！？.!?%s])" % (mark, mark), "", text)
    text = re.sub(r"(?<=[。！？])\s*%s" % mark, "", text)
    text = re.sub(r"(?m)^[ \t]*%s[ \t]*" % mark, "", text)
    return re.sub(r"(?m)(?<![ \t])[ \t]*%s[ \t]*$" % mark, "", text)


def _render_other(text, language):
    pack = languages.pack(language)
    base = languages.base(language)

    def head(program, subcommand):
        return _pack_words(_words(" ".join(part for part in (program, subcommand) if part)), pack)

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _replace_fences(text, say_head=head, stop=pack["stop"])
    text = _clean_marks(text, pack)
    text = _replace_links(text)
    text = _replace_tables(text)
    text = _replace_inline(text, lambda code: _say_code(code, False, pack))
    text = _replace_bare(text)
    # After the tables and code spans, which may name a sign or count a check mark.
    text = _speak_emoji(text, pack["warning"], pack["comma"])
    if pack["numbered"]:
        text = _numbered_items_other(text)
    text = _checklists(text, pack)
    text = _strip_markdown(text)
    if pack["range"] and base == "ja":
        # Japanese only: before the brackets are read, a weekday in brackets
        # follows the date. Chinese says its range between two figures in
        # _numbers_zh, where a word next to a wave dash is "about", not a range.
        text = _dates_other(text)
    text = _accounting(text, pack["minus"], pack["comma"].endswith(" "))
    if pack["caveat"]:
        # Only where the words of a warning are known: without them an aside
        # that warns could be dropped, so every aside is read.
        text = _asides_other(text, pack)
    # Before the decorations, which would make a pause of a hyphen.
    if base == "zh":
        text = _minus_zh(text, pack["minus"])
    else:
        text = _minus_other(text, pack)
    for pattern, words in pack["signs"]:
        # The space after a sign is layout: "5㎏ で" is "5キログラムで".
        text = re.sub("(?:%s)\\s*" % pattern, words, text)
    if pack["range"] and base == "ja":
        text = _ranges_other(text, pack["range"])
    if base == "es":
        # Spanish has no word of its own in the pack for it: "3 a 5", with the
        # figures of a pair up to four digits, since 2020-2024 is a year range.
        # After "entre" the word is "y": entre 2020 y 2024.
        text = _ranges_other(text, " a ", width="1,4")
        text = re.sub(r"(\b[Ee]ntre\s+[0-9][0-9:.,]*)\s+a\s+(?=[0-9])", r"\1 y ", text)
    if pack["point"]:
        # The wide point of a decimal was measured on the Japanese voices only.
        text = _decimals_other(text, pack["point"], narrow=base == "ja")
    # After the ranges, so a tilde with a figure on each side, or one between a
    # word and a figure (令和～5年), is already said as a range; a tilde right
    # before a figure is "about".
    text = _about_other(text, pack)
    if base == "es":
        text = _numbers_es(text)
    if base == "zh":
        text = _numbers_zh(text, pack["range"])
    text = re.sub("・{2,}", "…", text)  # Siri says the dots of "・・・", Kyoko skips them
    text = _decorations(text, pack["comma"])
    if base in ("ja", "zh"):
        text = _separator_spaces(text, pack["comma"])
    text = _drop_symbol_lines(text)
    text = _tidy_marks(text, pack["comma"])
    text = _leave_out_runs(text, pack)
    if base == "zh":
        # A placeholder that a "这" phrase follows gives way: "这些，这两个地方" is "这两个地方",
        # as English's "the" gives way before "this" (the phrase already points).
        text = re.sub(r"[ \t]*(?:这个|这些|這個|這些|这里|這裡)(?:[ \t]*(?:\[\[slnc \d+\]\]))*[ \t]*(?=[这這])", "", text)
        # A place after a placeholder is "here": 这个里 / 这个里面 / 这些中 are 这里 / 这里面 / 这里.
        text = re.sub(r"(?:这个|这些)(?:[ \t]*(?:\[\[slnc \d+\]\])*)[ \t]*"
                      r"(?=里面|里边|裡邊|裡面)", "这", text)
        text = re.sub(r"(?:这个|这些)(?:[ \t]*(?:\[\[slnc \d+\]\])*)[ \t]*(?:里|中|内)", "这里", text)
        text = re.sub(r"(?:這個|這些)(?:[ \t]*(?:\[\[slnc \d+\]\])*)[ \t]*(?:裡|裏|中|內)", "這裡", text)
        # A number of them: 这些两个目录 is 这两个目录 (said of the two).
        text = re.sub(r"(?:这个|这些|這個|這些)(?:[ \t]*(?:\[\[slnc \d+\]\])*)[ \t]*"
                      r"(?=(?:[两兩二三四五六七八九十几\d]+[ \t]*"
                      r"(?:个|個|条|條|项|項|处|處|种|種|份|台|本|件|名|位)))", "这", text)
        # The rules of the placeholders leave a space where a Latin literal stood; Chinese
        # writes none between its characters.
        text = re.sub(r"(?<=[%s])[ \t]+(?=[%s])" % (_CJK, _CJK), "", text)
    if base == "ja":
        # A place after the placeholder is "here": こちら内の / こちらの中の are ここの / この中の.
        # (これ and これら were the placeholder before; a theme may still say them.)
        text = re.sub(r"(?:こちら|これら|これ)(?:[ \t]*(?:\[\[slnc \d+\]\]))*[ \t]*(?:内|中)(?=[のにでがは])",
                      "ここ", text)
        text = re.sub(r"(?:こちら|これら|これ)(?:[ \t]*(?:\[\[slnc \d+\]\]))*[ \t]*の"
                      r"(?:[ \t]*(?:\[\[slnc \d+\]\]))*[ \t]*(?=中)", "この", text)
    text = _repair_seams(text)
    text = add_pauses(text, stop=pack["stop"], ends=languages.narrow_ends(language))
    text = _repair_seams(text)
    return text.strip()


# Control characters, and halves of a character that lost their other half.
_UNSPEAKABLE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]")
# Private-use characters: an app draws an icon with one (Slack's bullet is U+E506), and no voice has a word for it.
# The renderer keeps its own anchors in the same range (see _ANCHOR_RE, _OMIT and the line marks), so they are
# dropped from the source before it puts any in. The object placeholder and the no-break spaces, the ordinary one
# and the narrow one (U+202F, which French typesetting puts before a mark such as "!"), are plain spaces.
_PICTURE_OR_SPACE = re.compile("[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd\ufffc\u00a0\u202f]")
# Marks that are never seen or said: the byte order mark, the zero-width space and non-joiner, the word joiner and
# the soft hyphen. They join the two sides of a word. The zero-width joiner (U+200D) is not among them: an emoji
# sequence is made with it.
_INVISIBLE = re.compile("[\ufeff\u200b\u200c\u2060\u00ad]")
_OWN_PAUSE = re.compile(r"\[\[slnc (\d+)\]\]")
_OPEN_PAIR = re.compile(r"\[(?=\[)")


def _guard_source(text):
    """Make sure what was written is read as text, never obeyed.

    A system voice takes `[[...]]` as a command: silence, volume, speed. So a
    pair written in the source is opened up before the renderer adds its own
    pause markers. Characters no voice can say are dropped: they would also
    end up in the Now Playing title and in the list of readings. That is done
    first, for every language, and before the renderer puts in its own
    anchors, which are private-use characters too.
    """
    text = _PICTURE_OR_SPACE.sub(" ", _UNSPEAKABLE.sub(" ", _INVISIBLE.sub("", text)))
    return _OPEN_PAIR.sub("[ ", text)


def _guard_spoken(text):
    """Only the renderer's own pauses leave, and none of them is long.

    Taking the markup out of a reply can push two brackets together again, so
    the spoken text is checked once more on the way out.
    """
    parts = []
    position = 0
    for match in _OWN_PAUSE.finditer(text):
        parts.append(_OPEN_PAIR.sub("[ ", text[position:match.start()]))
        parts.append("[[slnc %d]]" % min(MAX_PAUSE_MS, int(match.group(1))))
        position = match.end()
    parts.append(_OPEN_PAIR.sub("[ ", text[position:]))
    return "".join(parts).replace(_OMIT, " ")


# --- scripts an English voice cannot read -------------------------------------
# Kokoro says "Chinese letter" for each kanji and kana, "Chinese symbol" for the
# CJK compatibility units, and spells Cyrillic out one letter at a time. The
# Mac's English voice skips the same text. A run of such text is said as "this"
# (see _left_out). A mark that is talked about is named; a mark between English
# words does the job of its ASCII twin.

_KANA = (
    "\u3031-\u3035\u3041-\u3096\u3099-\u309f\u30a1-\u30fa\u30fc-\u30ff\u31f0-\u31ff"
    "\uff66-\uff9f\U0001b000-\U0001b16f"
)
_HAN = (
    "\u2e80-\u2fff\u3005-\u3007\u3021-\u3029\u3038-\u303b\u3100-\u312f"
    "\u3190-\u31ef\u3400-\u4dbf\u4dc0-\u4dff\u4e00-\u9fff\uf900-\ufaff"
    "\U00020000-\U0003ffff"
)
_HANGUL = (
    "\u1100-\u11ff\u3131-\u318e\ua960-\ua97f\uac00-\ud7a3\ud7b0-\ud7ff\uffa0-\uffdc"
)
_CYRILLIC = "\u0400-\u052f\u1c80-\u1c8f\u2de0-\u2dff\ua640-\ua69f"
_ARABIC = "\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufefc"
_HEBREW = "\u0591-\u05f4\ufb1d-\ufb4f"
_THAI = "\u0e01-\u0e5b"
_DEVANAGARI = "\u0900-\u097f\ua8e0-\ua8ff"
_FOREIGN = _KANA + _HAN + _HANGUL + _CYRILLIC + _ARABIC + _HEBREW + _THAI + _DEVANAGARI
# Allowed inside a run, between two of its letters: digits, spaces (but no line
# break, so list items stay apart) and punctuation. Brackets are left out, so an
# aside keeps its pair of brackets.
_GLUE = (
    "\\d\t \x0b\x0c\r\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000"
    r"!-#$%-&'*-/:-@\\^_`|~"
    r"\u00a1\u00a7\u00ab\u00b6\u00b7\u00bb\u00bf\u2010-\u2027\u2030-\u205e"
    r"\u3000-\u3004\u300c-\u300f\u301c\u301d-\u301f\u3030\u303d-\u303f\u30a0\u30fb"
    r"\uff01-\uff07\uff0a-\uff0f\uff1a-\uff20\uff3c\uff3e-\uff40\uff5c\uff5e\uff64\uff65"
)
# A run may take the quotation marks around it along with it.
_RUN = (
    "[「『“\"]?[" + _FOREIGN + "]+(?:[" + _GLUE + "]*[" + _FOREIGN + "]+)*"
    "(?:[" + _GLUE + "]*[」』”\"])?"
)
_MARK_CHARS = "、。，．：；！？・〜～\u3000"
_MARK_NAMES = {
    "、": "the Japanese comma", "。": "the Japanese full stop",
    "，": "the wide comma", "．": "the wide full stop", "：": "the wide colon",
    "；": "the wide semicolon", "！": "the wide exclamation mark",
    "？": "the wide question mark", "・": "the middle dot",
    "〜": "the wave dash", "～": "the wave dash", "\u3000": "the wide space",
}
# Used between words: the ASCII twin, with a space where the next word starts.
_USED_MARKS = {
    "、": ", ", "。": ". ", "，": ", ", "．": ". ", "：": ": ", "；": "; ",
    "！": "! ", "？": "? ", "・": ", ",
}
_QUOTE_NAME = "the Japanese quote mark"
_KEY_NAMES = {
    "⌘": "command", "⌥": "option", "⌃": "control", "⇧": "shift",
    "⏎": "return", "↩": "return", "⌫": "delete", "⌦": "forward delete",
    "⎋": "escape", "⇥": "tab", "⇪": "caps lock",
}
# Full-width ASCII, halfwidth kana and Hangul, and the CJK compatibility forms:
# each becomes its plain twin (NFKC). The marks above are left to _SCRIPT_RE.
_FOLD_RE = re.compile(r"[\uff00-\uffef\u3200-\u33ff\ufe10-\ufe19\ufe30-\ufe6f]")
_SCRIPT_RE = re.compile(
    r"(?P<run>" + _RUN + r")"
    r"|(?P<mention>[「『](?P<inner>[" + _MARK_CHARS + r"])[」』])"
    r"|(?P<mark>[" + _MARK_CHARS + r"])"
    r"|(?P<quote>[「」『』])"
    r"|(?P<key>[" + "".join(_KEY_NAMES) + r"])"
    r"|(?P<symbol>[\u3000-\u303f\u30a0\u3200-\u33ff\ufe10-\ufe6f\uff00-\uffef])"
)
_AFTER_DETERMINER_RE = re.compile(
    r"(?i)\b(?:a|an|the|this|that|these|those|some|any|each|every|no|my|your|"
    r"his|her|its|our|their|another)\s+$"
)
# An article before the name of a key must agree with it: "an option key".
_NAMED_RE = re.compile(
    r"\b([Aa]n?)(\s+(?:\[\[slnc \d+\]\]\s*)?)"
    r"(command|control|option|shift|return|delete|forward delete|escape|tab|caps lock)\b"
)
# A comma, or a Japanese one, between two pieces of such text makes a list of them.
_LIST_COMMA = re.compile(
    "(?<=[" + _FOREIGN + "」』”\"])[ \t]*[,、，][ \t]*(?=[「『“\"" + _FOREIGN + "])"
)
# A word that gives way to "this" when it stands right before something left out, because
# "this" already does its work: an article, a demonstrative or a possessive. Not "no", "each",
# "every", "any", "some", "both" or "all", which say something that "this" does not, and not
# "his" or "her", which can be other parts of speech.
_DETERMINERS = ("the", "a", "an", "this", "that", "these", "those", "my", "your", "our", "its", "their")
# Pieces with nothing between them but spaces, commas and the pauses of a code span are one
# thing, said once; in English "and" and "or" join them too.
_OMITTED = (
    r"(?:\[\[slnc \d+\]\][ \t]*)?" + _OMIT
    + r"(?:(?:[ \t,、，]|\[\[slnc \d+\]\]%s)*" + _OMIT + r")*"
    r"(?:[ \t]*\[\[slnc \d+\]\])?"
)
_NOUN = r"[^\W\d_]+"
# A word here is no noun to keep: a copula or a preposition makes "the file is `x`" a
# sentence, not a noun phrase, and it keeps its words ("the file is this").
_NOT_A_NOUN = (
    "is|are|was|were|be|been|am|and|or|of|in|on|at|to|for|with|by|from|as|that|which|who|"
    "it|we|you|they|i|the|a|an|this|these"
)
_OMITTED_RE = re.compile(
    r"(?i)(?:\b(?P<determiner>" + "|".join(_DETERMINERS) + r")(?:[ \t]|\[\[slnc \d+\]\])+"
    r"(?:(?P<noun>(?!(?i:" + _NOT_A_NOUN + r")\b)" + _NOUN + r")(?:[ \t]|\[\[slnc \d+\]\])+)?)?"
    + _OMITTED % r"|\b(?:and|or)\b"
)
_OMITTED_OTHER_RE = re.compile(_OMITTED % "")
_OMITTED_JOINED = {}  # a pack's joining and article words -> the pattern of _OMITTED that takes them


def _omitted_other(joins, articles=None, before_noun=None):
    """The pattern of _OMITTED for another language, whose words join the pieces as "and" does.

    Spanish "y", "o"; Japanese と, か; and so on, from the pack's `joins`. A word of Latin
    letters is matched as a whole word (so the y of "playa" joins nothing); a kana or han word
    as it stands. A pack with `articles` (Spanish) also takes an article and the noun right
    before the pieces: "el archivo `x`" is "este archivo" (see _leave_out_runs).
    """
    key = (tuple(joins or ()), tuple(sorted((articles or {}).items())), before_noun or "")
    if key not in _OMITTED_JOINED:
        if key[0]:
            branch = "|".join(re.escape(word) for word in key[0])
            latin = all(re.fullmatch(r"[A-Za-z]+", word) for word in key[0])
            snippet = r"|\b(?:" + branch + r")\b" if latin else r"|(?:" + branch + r")"
        else:
            snippet = ""
        prefix = ""
        if key[1]:
            words = "|".join(re.escape(word) for word in sorted((articles or {}), key=len, reverse=True))
            # The noun phrase takes up to three words, but never a joining word or an article:
            # "la playa y `x/`" keeps its y, and "el archivo de la carpeta `x/`" is not cut
            # short at "este archivo de la".
            skip = sorted(set(key[0]) | set(articles or {}), key=len, reverse=True)
            word = r"[^\W\d_]+"
            if skip:
                word = r"(?!(?i:" + "|".join(re.escape(piece) for piece in skip) + r")\b)" + word
            prefix = (r"(?:(?P<article>(?i:" + words + r"))\b[ \t]+"
                      r"(?:(?P<noun>" + word + r"(?:[ \t]+" + word + r"){0,2})[ \t]+)?)?")
        if before_noun:
            # 「ファイル `x`」 is 「このファイル」: the word right before the pieces, when it
            # ends in a kanji or a katakana (not a hiragana particle or an inflection), is
            # the noun the pieces describe.
            prefix += r"(?:(?P<before_noun>[\u4e00-\u9fff\u30a0-\u30ff][\u4e00-\u9fff\u30a0-\u30ff0-9]{0,3})[ \t]*)?"
        _OMITTED_JOINED[key] = re.compile(prefix + (_OMITTED % snippet))
    return _OMITTED_JOINED[key]
_WIDE_SPACE_CODE_RE = re.compile(r"`[ \t\u3000]*\u3000[ \t\u3000]*`")
_LINE_END_RE = re.compile(r"[ \t]*(?:\n|\Z)")
# Square and cubic metric units, read in words with agreement ("1 square meter",
# "2 cubic meters"). The compatibility symbols are ones Kokoro says as "Chinese
# symbol", and NFKC would turn them into "m2". Keys are written as escapes.
_UNIT_SYMBOLS = {
    "㍸": "square decimeters", "㎟": "square millimeters",
    "㎠": "square centimeters", "㎡": "square meters",
    "㎢": "square kilometers", "㎣": "cubic millimeters",
    "㎤": "cubic centimeters", "㎥": "cubic meters",
    "㎦": "cubic kilometers", "㍹": "cubic decimeters",
    "dm²": "square decimeters", "mm²": "square millimeters",
    "cm²": "square centimeters", "m²": "square meters",
    "km²": "square kilometers", "dm³": "cubic decimeters",
    "mm³": "cubic millimeters", "cm³": "cubic centimeters",
    "m³": "cubic meters", "km³": "cubic kilometers",
}
_UNIT_RE = re.compile(
    r"(?<![\w.,])(?:(\d+(?:\.\d+)?)\s*)?("
    + "|".join(re.escape(unit) for unit in sorted(_UNIT_SYMBOLS, key=len, reverse=True))
    + r")(?!\w)"
)


def _fold_one(match):
    char = match.group(0)
    if char in _MARK_CHARS or char in _UNIT_SYMBOLS:
        return char  # _script_repl and _unit_speech name these, with their neighbours in view
    if char == "\uff40":
        return "'"  # a full-width grave accent must not open a code span
    return unicodedata.normalize("NFKC", char)


def _unit_speech(match):
    number, unit = match.group(1), match.group(2)
    word = _UNIT_SYMBOLS[unit]
    return word if number is None else "%s %s" % (number, _plural(number, word))


def _isolated(text, start, end):
    """True when nothing but spaces, or the edge of the text, touches the span."""
    before = text[start - 1] if start > 0 else " "
    after = text[end] if end < len(text) else " "
    return before.isspace() and after.isspace()


def _used_mark(mark, text, start, end):
    """A mark between words: its ASCII twin, with a space where a word follows."""
    before = text[start - 1] if start > 0 else ""
    after = text[end] if end < len(text) else ""
    between_digits = before.isdigit() and after.isdigit()
    if mark in "〜～":
        return " to " if between_digits else " "
    if mark == "\u3000":
        return " "
    twin = _USED_MARKS[mark]
    if between_digits or not after or after.isspace():
        return twin.rstrip()
    return twin


def _script_speech(name, text, start, end, code):
    """A name, set off by pauses, with no pause straight after an article."""
    if code:
        return name
    if _AFTER_DETERMINER_RE.search(text[max(0, start - 40):start]):
        lead = ""
    else:
        lead = " [[slnc %d]] " % PAUSE_INLINE
    if _LINE_END_RE.match(text, end):
        # The name ends the line. No trailing pause, so add_pauses gives it a full stop.
        return lead + name
    return lead + name + " [[slnc %d]] " % PAUSE_INLINE


def _script_repl(match, code):
    text, (start, end) = match.string, match.span()
    if match.group("run") is not None:
        return ", ".join(_OMIT for _ in _LIST_COMMA.split(match.group("run")))
    if match.group("mention") is not None:
        return _script_speech(_MARK_NAMES[match.group("inner")], text, start, end, code)
    if match.group("mark") is not None:
        mark = match.group("mark")
        if _isolated(text, start, end):
            return _script_speech(_MARK_NAMES[mark], text, start, end, code)
        return _used_mark(mark, text, start, end)
    if match.group("quote") is not None:
        if _isolated(text, start, end):
            return _script_speech(_QUOTE_NAME, text, start, end, code)
        return '"'
    if match.group("key") is not None:
        return " %s " % _KEY_NAMES[match.group("key")]
    # Any other CJK symbol: named when it stands alone, dropped inside a word.
    if _isolated(text, start, end):
        return _script_speech("the symbol", text, start, end, code)
    return " "


def _name_scripts(text, code=False):
    """Mark the text in scripts the voice cannot read, and name the marks and keys. `code` is True inside inline code."""
    text = _FOLD_RE.sub(_fold_one, text)
    text = _UNIT_RE.sub(_unit_speech, text)
    return _SCRIPT_RE.sub(lambda match: _script_repl(match, code), text)


def _leave_out_runs(text, words=None):
    """Say "this" for each piece marked as left out, and "these" for several in a row.

    In English the determiner right before it gives way (see _DETERMINERS), with its capital
    if it had one. `words` is the pack of another language, which has no such list but has the
    words that join the pieces there ("y", と; see _omitted_other), and may have articles: in
    Spanish "el archivo `x`" is "este archivo", the article's form giving the demonstrative,
    and the pieces after a noun are left out of the words entirely; an article with no noun
    before the pieces gives way to "esto" as English's "the" does.
    """
    if _OMIT not in text:
        return text

    def repl(match):
        several = match.group(0).count(_OMIT) > 1
        said = _left_out(several, words)
        given = match.groupdict().get("determiner")
        article = match.groupdict().get("article")
        noun = match.groupdict().get("noun")
        before = match.groupdict().get("before_noun")
        if before and words is not None and words.get("before_noun"):
            code = ord(before[-1])
            if 0x30A1 <= code <= 0x30FF or 0x4E00 <= code <= 0x9FFF:
                return " " + words["before_noun"] + before
            return " " + before + " " + said
        if given and noun and words is None:
            # English: a determiner and the noun before the pieces give way to the
            # demonstrative and the noun — "the file `x`" is "this file".
            shown = "these" if several else "this"
            if given[0].isupper():
                shown = shown[0].upper() + shown[1:]
            return " " + shown + " " + noun
        if article and words is not None:
            shown = words.get("articles", {}).get(article.lower())
            if shown and noun:
                if article[0].isupper():
                    shown = shown[0].upper() + shown[1:]
                return " " + shown + " " + noun
            if not noun:
                # The article stands right before the pieces: it gives way, as English's "the"
                # does, but a contraction keeps its preposition ("del" is "de esto", "al" "a esto").
                kept = article.lower()
                kept = "de" if kept == "del" else "a" if kept == "al" else ""
                first = said[0].upper() + said[1:] if article[0].isupper() else said
                return " " + (kept + " " if kept else "") + first
        return " " + (said[0].upper() + said[1:] if given and given[0].isupper() else said)

    pattern = (_omitted_other(words.get("joins"), words.get("articles"), words.get("before_noun"))
               if words else _OMITTED_RE)
    return pattern.sub(repl, text)


def _name_articles(text):
    def repl(match):
        article, gap, word = match.groups()
        fixed = "an" if word[0] in "aeiou" else "a"
        return (fixed.capitalize() if article[0].isupper() else fixed) + gap + word

    return _NAMED_RE.sub(repl, text)


def _name_wide_space_code(text):
    """A code span of ideographic spaces only: _replace_inline would drop it as blank."""
    return _WIDE_SPACE_CODE_RE.sub(lambda match: _mark(_MARK_NAMES["\u3000"]), text)


# --- literals in code marks ------------------------------------------------------
# A literal is plain when every token of it is a word (letters only), a number (digits with
# "." or "," inside, a sign or a currency sign before, a "%" after), a word with a number
# right after it (python3, v0.1.0) or a number with a word right after it (48s, 12MB), and
# the tokens are separated by spaces, "_" or "-". A plain literal is read as words, as if it
# stood in the sentence. Any other literal is left out, whatever it is: it is said as "this".
_WORD = r"[^\W\d_]+"
_NUMBER = r"\d+(?:[.,]\d+)*"
# The signs before a number, in escapes: dollar, euro, pound, yen and the wide yen.
_TOKEN = r"(?:%s(?:%s)?|[+-]?[$\u20ac\u00a3\u00a5\uffe5]?%s(?:%%|%s)?)" % (_WORD, _NUMBER, _NUMBER, _WORD)
_PLAIN_RE = re.compile(_TOKEN + r"(?:(?: +|[_-])" + _TOKEN + r")*")
_CAPITAL_JOIN = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
# A number with two or more points is no decimal: a version, an address, a section. It says
# "point" between its parts, in code marks and in the prose, and a letter right before it is
# set apart: v2.4.1 is "v 2 point 4 point 1". A stop after it stays a stop, and a decimal
# (3.14) is left to the voice.
_DOTTED = re.compile(r"([^\W\d_]?)(?<!\d)(\d+(?:\.\d+){2,})")  # from where a run of figures starts, so a long one is read once


def _say_points(text):
    """Say "point" between the parts of each number with two or more points: 2 point 1 point 330."""
    return _DOTTED.sub(
        lambda match: (match.group(1) + " " if match.group(1) else "") + match.group(2).replace(".", " point "), text)


def _pack_words(text, pack):
    """The IT words of a language pack, said in its own script, for the words of text."""
    return " ".join(pack["words"].get(word, word) for word in text.split())


def _say_code(code, named=True, pack=None):
    """What a literal in code marks is said as: its words if it is plain, else _OMIT.

    `named` is True for an English voice, which cannot read some scripts (see _name_scripts).
    `pack` is the language pack of a text that is not English.
    """
    value = _name_scripts(code, code=True) if named else code
    value = re.sub(r"^([\"'])(.*)\1$", r"\2", " ".join(value.split()))
    if not _PLAIN_RE.fullmatch(value):
        return _OMIT
    value = _CAPITAL_JOIN.sub(" ", value.replace("_", " "))
    if pack is not None:
        return _pack_words(value, pack)
    return _say_points(value)


# What the renderer says itself in English: the `rulebook.` lines of the word list
# (words.py, docs/words.md), with the marks English writes. Another language has the
# same words in its pack (languages.py); one that has no pack says nothing of its own.
_RULEBOOK_WORDS = ("code", "table", "diagram", "formula_block", "formula", "minus", "negative", "about", "warning",
                   "done", "todo", "this", "these")
_LONE_BLOCK = {"table": "table", "code": "code", "diagram": "diagram", "formula": "formula_block"}


_ENGLISH = []  # [the lines of the word list it was made from, the words], made once for those lines


def _english_words():
    lines = vc_words.lines()
    if not _ENGLISH or _ENGLISH[0] is not lines:
        words = {name: vc_words.say("rulebook." + name) for name in _RULEBOOK_WORDS}
        words.update(comma=", ", stop=".")
        _ENGLISH[:] = [lines, words]
    return _ENGLISH[1]


def _words_for(language):
    return _english_words() if languages.is_english(language) else languages.pack(language)


def _anchored(text, language, voice_language):
    """The spoken text, with an anchor (see above) wherever a block stood."""
    if not text:
        return ""
    text = _guard_source(str(text))  # first: nothing that follows may meet a character no voice should be given
    if not languages.is_english(language):
        return _guard_spoken(_clause_marks(_render_other(text, language), languages.pack(language)["stop"]))
    named = languages.is_english((voice_language or language).replace("_", "-"))
    english = _english_words()
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _replace_fences(text, say_head=lambda program, subcommand: " ".join(
        part for part in (program, subcommand) if part))
    text = _clean_marks(text, english)
    text = _replace_links(text)
    text = _replace_tables(text)
    if named:
        text = _name_wide_space_code(text)
    text = _replace_inline(text, lambda code: _say_code(code, named))
    text = _replace_bare(text)
    # After the tables and code spans, which may name a sign or count a check mark.
    text = _speak_emoji(text, english["warning"], english["comma"])
    if named:
        text = _name_scripts(text)
        text = _name_articles(text)
    text = _checklists(text, english)
    text = _strip_markdown(text)
    text = _accounting(text, english["negative"], True)
    text = _drop_parentheticals(text, comma=english["comma"], minus=english["minus"])
    text = _leave_out_runs(text)
    text = _repair_seams(text)
    text = add_pauses(text)
    text = _repair_seams(text)
    text = _clause_marks(text)
    text = _pronounce(text)
    return _guard_spoken(text.strip())


def _settle(anchored, language):
    """Decide what the anchors of a finished text come to.

    A block that no sentence introduced is skipped in silence, as a pause. One
    that did stays an anchor, for render and render_parts to deal with. When
    blocks are all there is, one short line says what the text is, so that the
    voice is never simply dead; a language that has no words for it says nothing.
    """
    found = _ANCHOR_RE.findall(anchored)
    if not found:
        return anchored
    rest = _OWN_PAUSE.sub(" ", _ANCHOR_RE.sub(" ", anchored))
    if not re.search(r"\w", rest):
        return _words_for(language)[_LONE_BLOCK[_decode(found[0])[0]]]
    text = _ANCHOR_RE.sub(
        lambda match: match.group(0) if _decode(match.group(0))[1] else " [[slnc %d]] " % PAUSE_BLOCK, anchored)
    return _repair_seams(text)


def render(text, language="en", voice_language=None):
    """Return spoken text with conservative pause markers.

    `language` is the language the text is written in; see languages.detect.
    `voice_language` is the language of the voice that reads it, when that is not
    the text's own: with detection off the configured voice reads every reply.
    Text in a script the voice cannot read is left out ("this") only for an English
    voice; any other voice reads it. A literal in code marks, an address and a path
    are left out for every voice, unless the literal is plain words.

    A block is skipped; where a sentence introduced it, it is a pause.
    """
    settled = _settle(_anchored(text, language, voice_language), language)
    plain = _ANCHOR_RE.sub(" [[slnc %d]] " % PAUSE_BLOCK, settled)
    if plain == settled:
        return settled
    return _guard_spoken(_repair_seams(plain).strip())


_LEADING_PAUSES = re.compile(r"^(?:\s*\[\[slnc \d+\]\])+\s*")
_TRAILING_PAUSES = re.compile(r"(?<!\s)\s*(?:\[\[slnc \d+\]\]\s*)+$")


def render_parts(text, language="en", voice_language=None):
    """The spoken text in order, as ("say", words) and ("block", kind) pieces.

    A ("block", kind) piece stands where a table, code, a diagram or a formula
    was and a sentence introduced it. The words around it have no pause
    marker at that edge: what follows a block, and how long, is for the front
    end to say (see prepare.segments). Joined with a pause, the words are what
    render gives.
    """
    settled = _settle(_anchored(text, language, voice_language), language)
    anchors = _ANCHOR_RE.findall(settled)
    parts = []
    for index, piece in enumerate(_ANCHOR_RE.split(settled)):
        if index > 0:
            piece = _LEADING_PAUSES.sub("", piece)
        if index < len(anchors):
            piece = _TRAILING_PAUSES.sub("", piece.rstrip())
        piece = piece.strip()
        if piece:
            parts.append(("say", piece))
        if index < len(anchors):
            parts.append(("block", _decode(anchors[index])[0]))
    return parts
