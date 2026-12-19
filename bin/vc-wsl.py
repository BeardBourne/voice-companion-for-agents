#!/usr/bin/env python3
"""The last step of the WSL bridge: hand the translated command to Windows Python.

`bin/vc-wsl` has already found the Windows install and the Windows `python.exe`,
and converted the script and the path-valued arguments. This program runs on the
WSL side with a Python 3 of the distribution. Before Windows Python replaces it:

  * for a hook script, the hook JSON on standard input is read and every
    path-valued field (`cwd`, `transcript_path`, `agent_transcript_path`, and a
    file path in `tool_input`) is converted with `wslpath -w`; everything else,
    including text that merely looks like a path, is left as it was;
  * for `vc_agents/cli.py`, only the arguments that are paths are converted
    (`--codex-home`, `--dsh-home`, `--app-dir`, `--root`), because `vc say`
    and the other commands take text that may begin with a slash.

The translated hook JSON is put in an unlinked temporary file and made standard
input, then the process executes Windows Python directly with
`-X utf8 <Windows path of the script> ...`. The Windows Python is the same
process the WSL hook is waiting for, and its exit code is the command's.

Only the standard library is used; this file also runs under Ubuntu 22.04's
Python 3.8. `VC_WSL_WSLPATH` names another `wslpath` program for tests.
"""
import json
import os
import subprocess
import sys
import tempfile

# The arguments of the add-on and engine command lines that name a path. Text arguments are never converted.
PATH_OPTIONS = ("--codex-home", "--dsh-home", "--app-dir", "--root")
# Hook fields that are paths, at the top of the event and inside a tool's input.
TOP_LEVEL_PATHS = ("cwd", "transcript_path", "agent_transcript_path")
TOOL_PATH_KEYS = ("path", "cwd", "file_path", "notebook_path")


def convert_path(command, path):
    """`path` as Windows sees it, through `wslpath -w`; unchanged when it is not a WSL path or the call fails."""
    if not isinstance(path, str) or not path.startswith("/"):
        return path
    try:
        done = subprocess.run([command, "-w", path], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return path
    if done.returncode != 0:
        return path
    converted = done.stdout.rstrip(b"\r\n").decode("utf-8", "surrogateescape")
    return converted if converted.startswith(("\\\\", "//")) or (len(converted) > 1 and converted[1] == ":") \
        else path


def translate_hook(data, convert):
    """Convert the path-valued fields of one hook event, in place, and return it."""
    if not isinstance(data, dict):
        return data
    for name in TOP_LEVEL_PATHS:
        value = data.get(name)
        if isinstance(value, str):
            data[name] = convert(value)
    tool_input = data.get("tool_input")
    if isinstance(tool_input, dict):
        for name, value in list(tool_input.items()):
            if isinstance(value, str) and (name in TOOL_PATH_KEYS or name.endswith("_path")):
                tool_input[name] = convert(value)
    return data


def translate_hook_bytes(raw, convert):
    """The hook JSON as UTF-8 bytes with its path fields converted. Unreadable input is passed through."""
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return raw
    if not isinstance(data, dict):
        return raw
    translate_hook(data, convert)
    try:
        return json.dumps(data, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        return json.dumps(data, ensure_ascii=True).encode("ascii")


def translate_argv(args, convert):
    """The command-line arguments with the path values of the known path options converted."""
    out = []
    index = 0
    while index < len(args):
        argument = args[index]
        matched = False
        for option in PATH_OPTIONS:
            if argument == option and index + 1 < len(args):
                out.extend((argument, convert(args[index + 1])))
                index += 2
                matched = True
                break
            if argument.startswith(option + "="):
                out.append(option + "=" + convert(argument[len(option) + 1:]))
                index += 1
                matched = True
                break
        if not matched:
            out.append(argument)
            index += 1
    return out


def main(argv):
    executable = os.environ.get("VC_WSL_PY") or ""
    script = os.environ.get("VC_WSL_SCRIPT") or ""
    mode = os.environ.get("VC_WSL_MODE") or "argv"
    command = os.environ.get("VC_WSL_WSLPATH") or "wslpath"
    if not executable or not script:
        sys.stderr.write("voice-companion: the WSL bridge was started without its Windows Python or script.\n")
        return 127
    seen = {}

    def convert(path):
        if path not in seen:
            seen[path] = convert_path(command, path)
        return seen[path]

    args = list(argv)
    stdin_file = None
    if mode == "hook":
        stdin_file = tempfile.TemporaryFile()
        stdin_file.write(translate_hook_bytes(sys.stdin.buffer.read(), convert))
        stdin_file.flush()
        os.lseek(stdin_file.fileno(), 0, os.SEEK_SET)
        if stdin_file.fileno() != 0:
            os.dup2(stdin_file.fileno(), 0)
    else:
        args = translate_argv(args, convert)
    final = [executable, "-X", "utf8", script] + args
    try:
        os.execv(executable, final)
    except OSError as error:
        sys.stderr.write("voice-companion: could not start the Windows Python for WSL: %s\n" % error)
        return 127


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
