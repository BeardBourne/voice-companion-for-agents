# Inside WSL

Claude Code or Codex may run as a Linux program inside WSL while Voice Companion
is installed on Windows by `install.ps1`. The add-on then runs its front end,
its state, its locks, its controller and the voice on the Windows side, so a WSL
session shares the one voice with the Windows sessions.

This needs:

- the Windows install: `%VC_HOME%\python\python.exe` (the Python `install.ps1`
  brought) and the engine in the same home;
- WSL interop on, which is the default. If it is off, the Linux add-on is used.

## What happens

The add-on's launchers (`bin/vc-python`, reached by `bin/vc`, `bin/vc-hook` and
the launcher `vc codex install` writes) check for WSL and for the
`WSLInterop` binfmt entry. Each hook event or `vc` command then starts the
Windows `python.exe` directly with `-X utf8` and the Windows path of the
add-on's own script, converted with `wslpath -w`. No socket or port is opened,
and no `cmd.exe` or `.cmd` file is in the path of the command. `cmd.exe` is
asked once for the Windows home (`%VC_HOME%`, else
`%USERPROFILE%\.voice-companion`), and that answer is cached for a short while
in the WSL user's cache folder.

The Windows Python reads the hook JSON on standard input and the transcript
through the WSL share, at `\\wsl.localhost\<distro>\...`. A hook event is still
one Windows Python process (plus the one persistent controller the first
reading starts, as on Windows); `vc say` and the other commands are one each.
The WSL side reads or writes no state and takes no lock: there is one
front-end, one lock, one controller and one voice, all on Windows.

The WSL variables the add-on and engine read for a session (its id, entry
point, plugin root, config folder, the place, the harness) are passed to the
Windows child through `WSLENV`, with `/w` and `/p` as appropriate; they are
set by the launcher and need no setting from the user.

## Codex, DeepSeek Harness and Claude Code

- **Claude Code** inside WSL installs the plugin as usual. Its hooks run
  `bin/vc-hook` in WSL, which crosses to Windows as above.
- **Codex** inside WSL: run `vc codex` (`install`, `remove`, or no action for
  its status) in WSL. All `vc codex` commands stay on the Linux side, because
  Codex's `hooks.json` and the stable launcher live in the WSL home. The
  launcher they write runs the add-on's `bin/vc-hook`, which finds WSL and
  crosses at hook time. A Codex plugin of this add-on is run the same way.
- **DeepSeek Harness** inside WSL: `vc dsh install`, `remove` and its status
  also stay on the Linux side. They write the POSIX launcher and the plug-in's
  row into the WSL home's `.dsh` patch file (or `DSH_HOME`); the plug-in then
  runs that launcher on each event, and it crosses to Windows at hook time just
  as Codex's does.

## Fallback

If WSL interop is off, `wslpath` or `cmd.exe` cannot be reached, or the
Windows home has no Windows Python, nothing crosses: the command runs with the
Linux add-on and its engine inside WSL, exactly as on Linux. Setting
`VC_WSL_BRIDGE=off` in the WSL environment also chooses that path. There is
no half-bridged command.

## Not known yet

- Ears: no one has listened to a WSL session yet.
- The Brief speak tool (MCP): its manifest starts `sh` and the engine's own
  `vendor/bin/vc`; inside WSL that is the Linux engine, not the Windows
  controller. Brief inside WSL is not verified.
- The place in a session's name: the Windows process's parents are WSL's host
  programs, so the terminal or editor a WSL session runs in may be named
  wrongly or left out.
- Whether the controller survives WSL itself being shut down or the distro
  terminated, as opposed to the hook and the harness ending.
- A home with characters outside the console code page is handled with
  `cmd.exe /u` and `iconv`; paths through `\\wsl.localhost` to a large
  transcript have not been timed for a whole turn.
