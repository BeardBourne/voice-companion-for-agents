#!/usr/bin/env python3
"""The Windows key helper: the voice's global shortcuts, following the session the keys act on.

The hardware media keys on Windows are Windows's own media controls: the shell gives them to the
player that is playing, so they go to whichever media app the user started (Spotify, a browser
tab, ...). Picking them up here would mean registering the media keys for ourselves, which takes
them from every other player, a player the user started after our reading included. That is not
done. (A Windows app can be a player to the system's media controls, SMTC, and let Windows route
the keys to it; the engine does not publish one. See README: "The keys on Windows".)

What the helper does instead is register seven global shortcuts with RegisterHotKey
(hotkeys_windows.py), which reach the voice whatever is in front and whatever is playing:

    Ctrl+Alt+Shift+R        play/pause; twice quickly: stop
    Ctrl+Alt+Shift+Period   stop
    Ctrl+Alt+Shift+Left     previous sentence; twice quickly: the paragraph before
    Ctrl+Alt+Shift+Right    next sentence; twice quickly: the paragraph after
    Ctrl+Alt+Shift+Up       faster
    Ctrl+Alt+Shift+Down     slower
    Ctrl+Alt+Shift+V        the voice off, and on again

It is the same helper as on the Mac (media.py) and on Linux (media_linux.py), with the same rule
for which session the keys act on (sounding.key_session): the session whose reading sounds; with
nothing sounding, a session whose reading is paused; else the session pinned with
`vc keys --session`; else the session that read last. When that changes, later commands go to
the new session. A lock makes this a single instance even though several controllers may ask
for it. The shared helper (started without `--session`) stays, as the Mac and Linux ones do: the
keys are caught before anything has been read, and a reader front end starts the helper at its
hello, when no controller runs. When no controller answers for the keys' session, Play is handed
to the reader front ends (readers.hand_over): the first press after a login reads the user's
selection, and the controller that reading starts hears the keys after it. The other keys have
nothing to act on and do nothing. A pin whose session has had no controller for about ten
seconds is dropped, and the keys follow the last reading again. A helper bound to one session
(`--session NAME`) leaves when that controller is gone.

Each press is sent with the words the Mac and Linux helpers send, through the controller's
existing protocol: Play is `toggle` (the controller asks the reader front ends about a selection,
as the Play key does) and a quick second press `interrupt`; Stop is `interrupt`; Previous and
Next are `previous` and `next` with the moment they were pressed, so the controller makes one
press a sentence and two quick ones (within 0.25 s) a paragraph; Faster and Slower step the
speed as `vc faster` and `vc slower` do, and tell a reading that is sounding to take it at once
(the controller's `rate`); the switch runs `vc off` or `vc on`, so the controller says it.

Started by keyhelper.KeyHelper when a reading starts or a reader front end that answers Play
says hello; never with `VC_MEDIA=0` or the setting `media_keys` off. `vc media` runs it, and
`vc media --probe` registers the shortcuts, says which took and lets them go.

Standard library and ctypes only.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from voice_companion import hotkeys_windows  # noqa: E402
from voice_companion import client  # noqa: E402
from voice_companion import platforms  # noqa: E402
from voice_companion import readers  # noqa: E402
from voice_companion import sounding  # noqa: E402
from voice_companion import state as vc_state  # noqa: E402

GESTURE_WINDOW = 0.45  # a second Play/pause press within this long is a double press: Stop
POLL_SECONDS = 0.05  # how long one wait of the loop may be: how soon a press is acted on
ALIVE_SECONDS = 2.0
DEAD_CHECKS = 5
RETRY_SECONDS = 2.0  # how often a shortcut another program holds is asked for again
NOT_TAKEN = object()  # a shortcut refused: left with errors[name]


def _log_path():
    return os.environ.get("VC_MEDIA_LOG") or os.path.join(vc_state.VC_HOME, "media.log")


def _log(message):
    try:
        path = _log_path()
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("%d %s\n" % (int(time.time()), message))
        os.chmod(path, 0o600)
    except OSError:
        pass


def _acquire_lock():
    """The one helper of this home folder: its lock is held while it lives."""
    for _attempt in range(10):
        handle = None
        try:
            os.makedirs(vc_state.VC_HOME, mode=0o700, exist_ok=True)
            handle = open(vc_state.MEDIA_LOCK, "a+", encoding="utf-8")
            if platforms.try_lock(handle):
                try:
                    os.chmod(vc_state.MEDIA_LOCK, 0o600)
                except OSError:
                    pass
                return handle
            handle.close()
        except OSError:
            if handle is not None:
                handle.close()
        time.sleep(0.1)
    return None


def _write_ready(helper):
    vc_state.write_json(
        vc_state.MEDIA_READY,
        {
            "pid": os.getpid(),
            "session": helper.session or "",
            # The copy that answers `vc`, when the shared command started this helper. The controller
            # stops a helper whose copy no longer answers.
            "root": os.environ.get("VC_LAUNCH_ROOT") or None,
            "at": time.time(),
        },
    )


def _clear_ready():
    data = vc_state.read_json(vc_state.MEDIA_READY)
    try:
        if int(data.get("pid") or 0) == os.getpid():
            os.unlink(vc_state.MEDIA_READY)
    except (OSError, TypeError, ValueError):
        pass


class Helper:
    """The key helper's work, without the Windows calls: a test presses it, and its loop drives it."""

    def __init__(self, session=None):
        self.follow_current = session is None
        self.session = session
        self.state_path = vc_state.media_path(session) if session else None
        self.last_toggle = 0.0
        self.last_alive_check = 0.0
        self.dead_checks = 0
        self.last_retry = 0.0
        self.hotkeys = None
        self.running = True

    # --- the session the keys act on -------------------------------------
    def refresh_session(self):
        if not self.follow_current:
            return bool(self.session)
        # "vc keys NAME" is the default focus ("the pin is only a default"): whatever sounds in
        # another session is steered while it sounds — a ping, a reply, or a reading — and the keys
        # fall back to the pin once that reading is over. The rule is written once, for the keys,
        # the `vc` command and the reader bridge: sounding.key_session.
        current = sounding.key_session()
        if current != self.session:
            self.session = current
            self.state_path = vc_state.media_path(current) if current else None
            self.dead_checks = 0
            _log("SESSION " + (current or "none"))
            _write_ready(self)
        return bool(self.session)

    # --- sends to the controller -----------------------------------------
    def send(self, command, **extra):
        self.refresh_session()
        _log("COMMAND " + command + " session=" + (self.session or "none"))
        if not self.session:
            self.unheard(command)
            return
        try:
            answer = client.command(self.session, command, **extra)
            if isinstance(answer, dict) and answer.get("error") == "version":
                _log("REFUSED " + command + ": that controller is another version of Voice Companion")
        except (FileNotFoundError, ConnectionRefusedError):
            self.unheard(command)  # no controller runs for the session
        except Exception:
            pass

    def unheard(self, command):
        """A key that no controller was there to hear: Play goes to a reader front end, the rest does nothing."""
        try:
            if readers.hand_over(command, self.session):
                _log("HANDED " + command + " to a reader front end")
        except Exception:
            pass

    # --- what each press does ---------------------------------------------
    def on_press(self, name):
        """A shortcut pressed, by name. The message loop calls this; tests call it too."""
        _log("HOTKEY " + name)
        if name == hotkeys_windows.SWITCH:
            return self.switch()
        if name == hotkeys_windows.STOP:
            return self.send("interrupt")
        if name == hotkeys_windows.PLAY:
            return self.toggle()
        if name in (hotkeys_windows.PREVIOUS, hotkeys_windows.NEXT):
            # The controller counts the two quick presses itself, from the moment each was pressed.
            return self.send(name, at=time.time())
        if name in (hotkeys_windows.FASTER, hotkeys_windows.SLOWER):
            return self.step_speed(1 if name == hotkeys_windows.FASTER else -1)

    def toggle(self):
        """Play/pause, with the double press: a second press within GESTURE_WINDOW stops, as on the Mac."""
        now = time.time()
        if now - self.last_toggle <= GESTURE_WINDOW:
            self.last_toggle = 0.0
            return self.send("interrupt")
        self.last_toggle = now
        return self.send("toggle")

    def switch(self):
        """Ctrl+Alt+Shift+V: the whole engine off, and on again.

        Through the `vc` command, as on the Mac: it starts a controller if none is running, and the
        controller says "Voice on." or "Voice off." (the switch must be heard). With no shared
        command to run, the switch is written here, silently.
        """
        self.refresh_session()
        word = "on" if vc_state.is_disabled() else "off"
        shim = vc_state.CLI_SHIM
        if os.path.isfile(shim):
            try:
                platforms.spawn_detached([shim, word])
                _log("SWITCH %s through vc" % word)
                return
            except OSError:
                pass
        vc_state.set_disabled(word == "off")
        _log("SWITCH %s silently" % word)

    def step_speed(self, by):
        """Ctrl+Alt+Shift+Up (1) and Down (-1): the next step of the speed, as `vc faster` and `vc slower` do.

        The step is kept in the setting (`speed`), so the next reading speaks at it, and a reading
        that is sounding now is told to take it at once through the controller's `rate` command (the
        sentence being said starts again at the new speed, as a speed chosen in the Ubuntu app).
        At either end nothing changes.
        """
        config = vc_state.load_config()
        current = config.get("speed", 1)
        try:
            current = float(current)
        except (TypeError, ValueError):
            current = 1.0
        step = vc_state.next_speed(current, by)
        if step is None:
            _log("SPEED already the %s: %g" % ("fastest" if by > 0 else "slowest", current))
            return
        config = vc_state.save_config({"speed": step})
        _log("SPEED %g" % step)
        self.steer_speed(config)

    def steer_speed(self, config):
        """Tell the reading that is sounding now to take the setting's speed at once, if one is."""
        self.refresh_session()
        if not self.session:
            return
        try:
            status = client.command(self.session, "status", timeout=0.5)
        except (OSError, ValueError):
            return
        current = status.get("current") if isinstance(status, dict) else None
        if not isinstance(current, dict) or not current.get("id"):
            return
        try:
            rate = int(vc_state.speech_rate(config))
            client.command(self.session, "rate", readings=[current["id"]], rate=rate)
            _log("RATE %d for %s" % (rate, current["id"]))
        except (OSError, ValueError):
            pass

    # --- the shortcuts -----------------------------------------------------
    def register(self):
        """Register the seven shortcuts; a refused one is logged and asked for again by the loop."""
        self.hotkeys = hotkeys_windows.HotKeys(self.on_press)
        taken = self.hotkeys.register()
        for name in taken:
            _log("HOTKEY %s registered" % hotkeys_windows.SHORTCUTS[name])
        for name, status in self.hotkeys.errors.items():
            _log("HOTKEY %s refused (%s)" % (hotkeys_windows.SHORTCUTS[name], hotkeys_windows.refusal(status)))
        self.last_retry = time.time()
        return taken

    def retry_hotkeys(self, now=None):
        """Ask again for the shortcuts another program held. True when one was taken over."""
        if self.hotkeys is None or not self.hotkeys.errors:
            return False
        now = time.time() if now is None else now
        if now - self.last_retry < RETRY_SECONDS:
            return False
        self.last_retry = now
        returned = self.hotkeys.retry()
        for name in returned:
            _log("HOTKEY %s registered" % hotkeys_windows.SHORTCUTS[name])
        return bool(returned)

    # --- the loop ----------------------------------------------------------
    def poll(self):
        """Follow the keys' session, and say False when a helper bound to one session should leave."""
        try:
            self.refresh_session()
            self.retry_hotkeys()
            now = time.time()
            if now - self.last_alive_check >= ALIVE_SECONDS:
                self.last_alive_check = now
                alive = bool(self.session and client.is_available(self.session))
                self.dead_checks = 0 if alive else self.dead_checks + 1
                if self.follow_current and self.dead_checks >= DEAD_CHECKS:
                    pinned = vc_state.keys_pin()
                    if pinned and pinned == self.session:
                        # The session the user pinned the keys to has no controller (one ends after an
                        # hour with nothing to read): let them follow the last reading, as the Mac does.
                        vc_state.set_keys_pin(None)
                        _log("PIN cleared: its session is gone")
                        self.dead_checks = 0
                # Only a helper bound to one session leaves with its controller; the shared one stays.
                if self.dead_checks >= DEAD_CHECKS and not self.follow_current:
                    _log("EXIT controller gone")
                    return False
        except Exception:
            pass
        return True

    def serve(self, limit=None):
        """Register the shortcuts and run the loop until stopped (or `limit` seconds have passed)."""
        self.register()
        _write_ready(self)
        started = time.time()
        try:
            while self.running and (limit is None or time.time() - started < limit):
                for name in hotkeys_windows.drain(self.hotkeys):
                    self.on_press(name)
                if not self.poll():
                    break
                time.sleep(POLL_SECONDS)
        finally:
            if self.hotkeys is not None:
                self.hotkeys.unregister()
            _clear_ready()
        return 0


def probe():
    """`vc media --probe`: register the shortcuts, say what took, let them go; say what is not taken."""
    keys = hotkeys_windows.HotKeys(lambda name: None)
    taken = keys.register()
    for name in hotkeys_windows.ACTIONS:
        if name in taken:
            print("%s: registered" % hotkeys_windows.SHORTCUTS[name])
        else:
            print("%s: refused (%s)" % (hotkeys_windows.SHORTCUTS[name],
                                         hotkeys_windows.refusal(keys.errors.get(name, 0))))
    keys.unregister()
    print("media keys: left to Windows's own media controls")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="vc media", description=__doc__)
    parser.add_argument("--session", default=None)
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args(argv)
    if args.probe:
        return probe()
    lock = _acquire_lock()
    if lock is None:
        _log("EXIT duplicate")
        return 0
    helper = Helper(args.session)
    return helper.serve()


if __name__ == "__main__":
    raise SystemExit(main())
