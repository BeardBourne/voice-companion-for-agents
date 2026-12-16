#!/usr/bin/env python3
"""`vc codex`: Voice Companion's hooks in Codex's own hooks file, where they outlive the add-on's updates.

  vc codex install   writes the hooks into Codex's hooks file, $CODEX_HOME/hooks.json (~/.codex/hooks.json)
  vc codex remove    takes them out again, and nothing else
  vc codex           says what is installed, and whether Codex trusts it (and so does `vc doctor`)

Codex runs a hook only once the user trusts it, and keeps that trust as a hash of the hook: of its command, for a
hook in the hooks file; of the whole plugin, for a plugin's hooks, so that every update of a plugin asks for trust
again. So each hook written here names one launcher that stays where it is, LAUNCHER in the voice's folder, and
the launcher finds the add-on (the folder `vc codex install` ran from, else the plugin folder Claude Code's hooks
record) and hands the event to its hook entry, `bin/vc-hook`. An update of the add-on changes no command, and asks
for no new trust. The hooks file of the user's own hooks is merged with, never replaced: an entry of ours is found
by the launcher in its command, and is put back where it was, since Codex's trust is also kept by its place in the
file. While the hooks file has ours, the hooks of the plugin, if Codex has it installed too, stand down
(hooks.stands_down), so that nothing is said twice.

Codex keeps trust in the settings file it ran with: a session started with `--profile NAME` keeps it in that
profile's file, which the desktop app and VS Code do not read. The words the user is shown say so.
"""
import json
import os
import re
import shlex
import time

from voice_companion import state as vc_state

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FOLDER = os.path.join(vc_state.VC_HOME, "codex")
LAUNCHER = os.path.join(FOLDER, "vc-hook")
ADDON = os.path.join(FOLDER, "add-on")
RECORD = os.path.join(FOLDER, "installed.json")
LAUNCHER_VERSION = 1
# The events and the hook script each one runs (codex/hooks.py). Codex keeps the trust of each by its event and its
# place in the file: change this list and every user is asked to trust the hooks again.
EVENTS = (("SessionStart", "start"), ("UserPromptSubmit", "start"), ("PreToolUse", "reply"),
          ("PermissionRequest", "prompt"), ("PostToolUse", "step"), ("Stop", "reply"), ("Interrupt", "session"),
          ("SessionEnd", "session"))
TIMEOUT = 10

_LAUNCHER = """#!/bin/sh
# vc-codex-hook %(version)d
# Voice Companion's hook for Codex: Codex runs it for the events `vc codex install` put in its hooks file. Codex
# trusts a hook by its command, which names this file, so this file stays here while the add-on moves on with its
# updates: it finds the add-on and hands the event to the add-on's own hook entry. No add-on, no sound.
VC_HOME=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
VC_AGENT=codex
export VC_HOME VC_AGENT
for record in "$VC_HOME/codex/add-on" "$VC_HOME/plugin-root"; do
    root=$(cat "$record" 2>/dev/null)
    if [ -n "$root" ] && [ -f "$root/bin/vc-hook" ]; then
        exec sh "$root/bin/vc-hook" "$@"
    fi
done
cat >/dev/null
exit 0
"""

TRUST_HOW = ("Codex runs them only once you trust them: start codex in a terminal, with no --profile, and choose "
             "Trust all when it says the hooks need review. A session started with --profile keeps its own trust, "
             "which the desktop app and VS Code do not read.")


def codex_home(given=None):
    """Codex's folder: `given`, else CODEX_HOME, else ~/.codex."""
    return os.path.abspath(os.path.expanduser(given or os.environ.get("CODEX_HOME") or "~/.codex"))


def command(name):
    """The command of one hook: the launcher, and the script it hands the event to."""
    return "sh %s %s" % (shlex.quote(LAUNCHER), name)


# A command of ours, wherever the voice's folder was when it was written: the launcher, then a script's name.
_OURS = re.compile(r"(?:^|/)codex/vc-hook'?\s+(?:start|reply|prompt|step|session)\s*$")


def _ours(group):
    """True for an entry of a hooks file that runs Voice Companion's launcher."""
    handlers = group.get("hooks") if isinstance(group, dict) else None
    return isinstance(handlers, list) and any(
        isinstance(handler, dict) and _OURS.search(str(handler.get("command") or "")) for handler in handlers)


def _entry(name):
    return {"hooks": [{"type": "command", "command": command(name), "timeout": TIMEOUT}]}


def _read_hooks(path):
    """The hooks file as data: {} when there is none; None when it cannot be read as JSON (it is left alone)."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except FileNotFoundError:
        return {}
    except OSError:
        return None
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _write_json(path, data):
    tmp = path + ".vc-tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    os.replace(tmp, path)


def merged(data):
    """The hooks file with Voice Companion's hooks in it: each in the place one of ours had, else after the others."""
    data = dict(data)
    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
    hooks = dict(hooks)
    for event, name in EVENTS:
        groups = [group for group in hooks.get(event, []) if group] if isinstance(hooks.get(event), list) else []
        places = [index for index, group in enumerate(groups) if _ours(group)]
        if places:
            groups[places[0]] = _entry(name)
            groups = [group for index, group in enumerate(groups) if index not in places[1:]]
        else:
            groups.append(_entry(name))
        hooks[event] = groups
    data["hooks"] = hooks
    return data


def without(data):
    """The hooks file with every entry of Voice Companion's taken out, and nothing else changed."""
    data = dict(data)
    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else None
    if hooks is None:
        return data
    kept = {}
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            kept[event] = groups
            continue
        left = [group for group in groups if not _ours(group)]
        if left:
            kept[event] = left
    data["hooks"] = kept
    return data


def write_launcher():
    """Write the launcher, and the record of the add-on it runs: this one. Return True when the launcher changed."""
    os.makedirs(FOLDER, mode=0o700, exist_ok=True)
    content = _LAUNCHER % {"version": LAUNCHER_VERSION}
    try:
        with open(LAUNCHER, "r", encoding="utf-8") as handle:
            current = handle.read()
    except OSError:
        current = None
    changed = current != content
    if changed:
        tmp = LAUNCHER + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(tmp, 0o755)
        os.replace(tmp, LAUNCHER)
    with open(ADDON + ".tmp", "w", encoding="utf-8") as handle:
        handle.write(ROOT)
    os.replace(ADDON + ".tmp", ADDON)
    return changed


def install(given_home=None):
    """Write the hooks into Codex's hooks file. Return (exit code, what to tell the user)."""
    home = codex_home(given_home)
    if not os.path.isdir(home):
        return 1, ("Codex's folder %s was not found. Install Codex and start it once, or name its folder with "
                   "--codex-home." % home)
    path = os.path.join(home, "hooks.json")
    data = _read_hooks(path)
    if data is None:
        return 1, "%s is not a JSON object, so it was left as it is. Mend it, then type this again." % path
    write_launcher()
    after = merged(data)
    changed = after != data
    if changed:
        _write_json(path, after)
    vc_state.write_json(RECORD, {"hooks_file": path, "codex_home": home, "at": time.time()})
    head = ("Voice Companion's hooks are in %s, for %d events." % (path, len(EVENTS)) if changed else
            "Voice Companion's hooks were in %s already." % path)
    lines = [head, TRUST_HOW,
             "They name a launcher that stays where it is, %s, so an update of the add-on asks for no new trust." %
             LAUNCHER,
             "Take them out with: vc codex remove"]
    trust = trusted(path, home)
    if trust and trust[0] == trust[1]:
        lines[1] = "Codex trusts them already."
    return 0, "\n".join(lines)


def remove(given_home=None):
    """Take Voice Companion's hooks out of Codex's hooks file, and the launcher with them."""
    record = vc_state.read_json(RECORD)
    home = codex_home(given_home or record.get("codex_home"))
    path = os.path.join(home, "hooks.json")
    data = _read_hooks(path)
    said = []
    if data is None:
        return 1, "%s is not a JSON object, so it was left as it is." % path
    after = without(data)
    if after != data:
        if after.get("hooks") or set(after) - {"hooks"}:
            _write_json(path, after)
        else:
            os.unlink(path)
        said.append("Voice Companion's hooks are out of %s." % path)
    else:
        said.append("%s has no hooks of Voice Companion's." % path)
    for leftover in (RECORD, ADDON, LAUNCHER):
        try:
            os.unlink(leftover)
        except OSError:
            pass
    said.append("Codex keeps its note that you trusted them, which does nothing without the hooks.")
    return 0, "\n".join(said)


def installed_hooks_file():
    """The hooks file that has Voice Companion's hooks, as `vc codex install` recorded it; None when none has."""
    path = vc_state.read_json(RECORD).get("hooks_file")
    if not isinstance(path, str) or not os.path.isfile(LAUNCHER):
        return None
    data = _read_hooks(path)
    hooks = data.get("hooks") if isinstance(data, dict) and isinstance(data.get("hooks"), dict) else {}
    found = any(_ours(group) for groups in hooks.values() if isinstance(groups, list) for group in groups)
    return path if found else None


# --- trust ---------------------------------------------------------------------------------------------------------

def _snake(event):
    return re.sub(r"(?<!^)(?=[A-Z])", "_", event).lower()


def trust_entries(config_text):
    """The hooks Codex's settings say are trusted: {key: True} for each `[hooks.state."KEY"]` with a trusted hash that
    is not turned off. Read line by line: only the tables Codex writes there are looked at."""
    found, current, fields = {}, None, {}

    def close():
        if current is not None:
            found[current] = bool(fields.get("trusted_hash")) and fields.get("enabled") != "false"

    for line in (config_text or "").splitlines():
        header = re.match(r'^\s*\[\s*hooks\.state\.\"((?:[^"\\]|\\.)*)\"\s*\]\s*$', line)
        if header or re.match(r"^\s*\[", line):
            close()
            current, fields = (header.group(1).replace('\\"', '"').replace("\\\\", "\\"), {}) if header else (None, {})
            continue
        pair = re.match(r'^\s*([A-Za-z_]+)\s*=\s*"?([^"#]*)"?', line)
        if current is not None and pair:
            fields[pair.group(1)] = pair.group(2).strip()
    close()
    return found


def _config(home):
    try:
        with open(os.path.join(home, "config.toml"), "r", encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return ""


def ours_in_file(path):
    """The trust keys of Voice Companion's hooks in a hooks file: "<file>:<event>:<entry>:<handler>"."""
    data = _read_hooks(path) or {}
    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
    keys = []
    for event, groups in hooks.items():
        for index, group in enumerate(groups if isinstance(groups, list) else ()):
            if _ours(group):
                keys.append("%s:%s:%d:0" % (path, _snake(event), index))
    return keys


def trusted(path, home):
    """(how many of Voice Companion's hooks in the file Codex's main settings trust, how many there are)."""
    keys = ours_in_file(path)
    entries = trust_entries(_config(home))
    return sum(1 for key in keys if entries.get(key)), len(keys)


def plugin_ids(home):
    """The Codex plugins of this add-on that Codex's settings turn on: ["voice-companion@<marketplace>"]."""
    return re.findall(r'^\s*\[\s*plugins\.\"(voice-companion@[^"]+)\"\s*\]\s*\n\s*enabled\s*=\s*true', _config(home),
                      re.M)


def doctor_lines():
    """What `vc doctor` says of Codex: (passed, line, what to do), with passed None for a plain fact. [] without Codex."""
    record = vc_state.read_json(RECORD)
    home = codex_home(record.get("codex_home"))
    found = []
    path = installed_hooks_file()
    plugins = plugin_ids(home) if os.path.isdir(home) else []
    if path:
        count, total = trusted(path, home)
        found.append((None, "Codex: hooks in %s, through %s" % (path, LAUNCHER), None))
        found.append((count == total, "Codex trusts them (%d of %d)" % (count, total),
                      "Start codex in a terminal, with no --profile, and choose Trust all when it says the hooks "
                      "need review."))
        root = (open(ADDON, encoding="utf-8").read().strip() if os.path.isfile(ADDON) else "")
        found.append((os.path.isfile(os.path.join(root, "bin", "vc-hook")), "the launcher finds the add-on in %s" %
                      (root or "no folder"), "Type vc codex install again from the add-on's folder."))
        if plugins:
            found.append((None, "Codex plugin %s: its hooks stand down while the hooks file has these" %
                          ", ".join(plugins), None))
    elif plugins:
        entries = trust_entries(_config(home))
        for plugin in plugins:
            trusted_count = sum(1 for key, ok in entries.items() if key.startswith(plugin + ":") and ok)
            found.append((trusted_count > 0, "Codex plugin %s: %d of its hooks trusted" % (plugin, trusted_count),
                          "Start codex in a terminal, with no --profile, and choose Trust all. A plugin's hooks need "
                          "trusting again after every update; vc codex install avoids that."))
    elif os.path.isdir(home):
        found.append((None, "Codex: Voice Companion is not set up there; type vc codex install", None))
    return found


def command_line(args):
    """`vc codex [install | remove]`: do it, or say what is installed."""
    action = getattr(args, "action", None)
    given = getattr(args, "codex_home", None)
    if action == "install":
        code, said = install(given)
    elif action == "remove":
        code, said = remove(given)
    else:
        lines = doctor_lines() or [(None, "Codex was not found here.", None)]
        said = "\n".join(line + ("" if ok in (None, True) or not fix else "\n  " + fix) for ok, line, fix in lines)
        code = 0
    print(said)
    return code
