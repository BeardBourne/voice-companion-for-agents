#!/usr/bin/env python3
"""Whether anybody is listening to this Claude Code session.

Scripted runs (`claude -p`, the Agent SDK, scheduled tasks) have no listener.
Reading them aloud is noise, and a line added to their output would change what
other programs parse. Voice Companion stays out of them by default.
`VC_OFF=1` in the environment Claude Code starts in keeps the plugin's hooks out
of that run as well, as if it were scripted; the `vc` command and the speak tool
do not read it, and still speak.

Claude Code also marks a background or child session unattended, even when a
person is reading it: this conversation runs in `claude bg-spare`, not in the
terminal it was started from. Such a session can opt in, explicitly and only
for the machine's whole state folder: `vc attended on` (or `VC_ATTENDED=1`)
makes the hooks read. The marker is a file, `~/.voice-companion/attended`, so a
running session picks it up on its next hook; `vc attended off` removes it.
"""
import os

_OFF = {"0", "false", "no", "off", ""}
_ON = {"1", "true", "yes", "on"}
ATTENDED_FILE = "attended"


def _home():
    return os.environ.get("VC_HOME") or os.path.expanduser("~/.voice-companion")


def attended():
    """True for a session a person is using, False for a scripted run."""
    if os.environ.get("VC_OFF", "").strip().lower() in _ON:
        return False
    forced = os.environ.get("VC_ATTENDED")
    if forced is not None:  # an explicit answer, whatever Claude Code said
        return forced.strip().lower() not in _OFF
    if os.path.exists(os.path.join(_home(), ATTENDED_FILE)):
        return True  # a background session opted in (see the module docstring)
    flag = os.environ.get("CLAUDE_CODE_SESSION_ATTENDED")
    if flag is not None:
        return flag.strip().lower() not in _OFF
    # Older versions do not say; the entry point still tells the SDK apart.
    return not os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk")
