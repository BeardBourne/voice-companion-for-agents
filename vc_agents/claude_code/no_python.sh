#!/bin/sh
# Run by the engine's launcher in a hook's place when this Mac has no Python 3, as before the Command Line Tools
# are installed (bin/vc-hook names it in VC_NO_PYTHON). Its first word is the hook that could not run.
#
# Where the launcher would say so, a hook's output is never seen, so the session shows one line instead, once on
# this Mac, and every later event is silent. Only the hooks of a session's start and of a prompt say it, whose
# lines the session is known to show: at a session's end, for one, nobody would see it, and the next session that
# starts says it.
cat >/dev/null
case "$1" in
    */start_hook.py | */confirm_hook.py | start | confirm) ;;
    *) exit 0 ;;
esac
VC_DIR="${VC_HOME:-$HOME/.voice-companion}"
if mkdir -p -m 700 "$VC_DIR" 2>/dev/null && (set -C; : > "$VC_DIR/no-python-said") 2>/dev/null; then
    # The words are for the machine: the Command Line Tools are a Mac's, install.ps1 is Windows's, and the
    # package manager is Linux's.
    case "$(uname -s)" in
        Darwin) line="Voice Companion needs Python 3, which comes with the Command Line Tools. Run xcode-select --install in a terminal." ;;
        MINGW*|MSYS*) line="Voice Companion needs its own Python. Run install.ps1 once in the Voice Companion engine's folder, then start a new session." ;;
        *) line="Voice Companion needs Python 3. Install it with your package manager, for example: sudo apt install python3" ;;
    esac
    printf '{"systemMessage": "%s"}\n' "$line"
fi
exit 0
