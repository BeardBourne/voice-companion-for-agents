#!/bin/sh
# Try the current commit as an installed plugin on this Mac.
#
# It exports HEAD, not the working tree, into a folder that Claude Code loads
# in place. Unfinished edits never reach your live sessions, and running this
# again after a commit is the whole update. Sessions that already have the
# plugin pick the new reply hook up on their next Stop or tool call. The start
# hook was renamed (`format` is now `start`), so a session that was open before
# that rename never runs it: its typed /vc commands and new prompts do not reach
# the plugin until it reloads. A session open before the first install has no
# hooks at all. In either case type /reload-plugins there, or start a new session;
# `/vc` inside a session says when that is the case. The speech guide that
# an earlier version put in a session's conversation stays there until the
# session ends, and no reload removes it.
#
#   scripts/dev/install_local.sh            install or update
#   scripts/dev/install_local.sh --remove   uninstall and delete the snapshot
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
VC_DIR=${VC_HOME:-"$HOME/.voice-companion"}
LIVE=${VC_LIVE_DIR:-"$VC_DIR/live-plugin"}
NAME=voice-companion

if ! command -v claude >/dev/null 2>&1; then
    echo "The claude command is not on PATH." >&2
    exit 1
fi

stop_helpers() {
    # Long-lived helpers keep the code they started with. Controllers finish
    # what they are reading and then exit ($1 = retire), or stop at once
    # ($1 = stop); the next reading starts fresh ones from the new snapshot.
    # Only the helpers of the engine copies of this plugin: a standalone reader
    # that is installed beside it keeps its own. The plugin runs from the
    # snapshot, or from the folder Claude Code copied it to, which a hook
    # records in plugin-root; both are asked.
    [ -f "$LIVE/vendor/voice_companion/client.py" ] || return 0
    recorded=$(cat "$VC_DIR/plugin-root" 2>/dev/null || true)
    for folder in "$LIVE" "$recorded"; do
        [ -n "$folder" ] && [ -d "$folder/vendor" ] || continue
        # Controllers record the engine copy they run, which is the vendor folder. The key helper
        # records the plugin's own folder, where the shared `vc` command started it. Both are asked:
        # with the vendor folder alone the key helper was never restarted and kept its old code.
        for root in "$folder/vendor" "$folder"; do
            sh "$LIVE/vendor/bin/vc" helpers "${1:-retire}" --root "$root" >/dev/null 2>&1 || true
        done
    done
}

if [ "${1:-}" = "--remove" ]; then
    stop_helpers stop
    claude plugin uninstall "$NAME@$NAME" >/dev/null 2>&1 || true
    claude plugin marketplace remove "$NAME" >/dev/null 2>&1 || true
    rm -rf "$LIVE"
    echo "Removed the local install. Settings in $VC_DIR are kept."
    exit 0
fi

STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
# Into a file first: in a pipe, a failed export would leave an empty folder, and the rsync below would empty the
# snapshot that sessions read from. Here a failure stops the script, as does an export without the manifest.
mkdir "$STAGE/plugin"
if ! git -C "$ROOT" archive -o "$STAGE/head.tar" HEAD; then
    echo "Could not export HEAD of $ROOT: it must be a git checkout with a commit. The snapshot is left as it was." >&2
    exit 1
fi
tar -x -f "$STAGE/head.tar" -C "$STAGE/plugin"
if [ ! -f "$STAGE/plugin/.claude-plugin/plugin.json" ]; then
    echo "HEAD of $ROOT has no .claude-plugin/plugin.json. The snapshot is left as it was." >&2
    exit 1
fi
mkdir -p "$LIVE"
chmod 700 "$VC_DIR" 2>/dev/null || true
rsync -a --delete "$STAGE/plugin"/ "$LIVE"/

# A marketplace of the same name that reads from elsewhere, such as the GitHub one the README installs, keeps
# Claude Code on that copy, and the snapshot is never read. Claude Code's own record says where it reads from,
# and the script stops before it installs anything from there; nothing is said when the record cannot be read.
READS_FROM='
import json, os, sys
record, name, live = sys.argv[1:4]
try:
    with open(record, encoding="utf-8") as handle:
        source = json.load(handle)[name]["source"]
    kind = source["source"]
except (OSError, ValueError, KeyError, TypeError):
    sys.exit(0)
if kind != "directory":
    print("%s %s" % (kind, source.get("repo") or source.get("url") or ""))
elif os.path.realpath(source.get("path") or "") != os.path.realpath(live):
    print(source.get("path"))
'
ELSEWHERE=$(python3 -c "$READS_FROM" "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/known_marketplaces.json" \
    "$NAME" "$LIVE" 2>/dev/null || true)
if [ -n "$ELSEWHERE" ]; then
    echo "Claude Code reads $NAME from $ELSEWHERE, not from $LIVE." >&2
    echo "Run scripts/dev/install_local.sh --remove, then run it again." >&2
    exit 1
fi
if ! claude plugin marketplace list 2>/dev/null | grep -q "$NAME"; then
    claude plugin marketplace add "$LIVE"
fi
if ! claude plugin list 2>/dev/null | grep -q "$NAME"; then
    claude plugin install "$NAME@$NAME"
fi

stop_helpers retire

echo "Voice Companion $(git -C "$ROOT" rev-parse --short HEAD) is live from $LIVE"
echo "Each session that was open before this install: type /reload-plugins in it, or start a new session."
