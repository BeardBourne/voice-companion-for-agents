#!/usr/bin/env python3
"""macOS Now Playing helper for the voice companion.

One helper owns the media keys and follows the active session. The
playback controller sets `~/.voice-companion/current` when a reading starts; when
that changes, the helper sends later commands to the new session and republishes
its Now Playing title. A lock makes this a single instance even though multiple
session controllers may ask for it.

The app in native/ starts it with `vc media`, through the shared `vc` command,
so the copy of the engine that answers `vc` is the one that runs it.

Note: MPRemoteCommandCenter delivers discrete commands, not key down/up events.
A true long press is therefore not available here. Interrupt is a quick double
Play/Pause; a single Play/Pause pauses or resumes. The previous and next keys
are passed on with the moment they were pressed: the playback controller makes
a sentence step of one press and a paragraph step of two quick ones.

A key goes to the controller of the session the keys act on. When none runs (after a login, a
restart, or a controller's idle exit), Play is handed to the reader front ends instead
(readers.hand_over): the first press then reads the user's selection, and the controller that
reading starts hears the keys after it. The other keys have nothing to act on and do nothing.

The helper also registers the keyboard shortcuts that do not depend on the Now Playing
arbitration (hotkeys.py): ⌃⌥R does exactly what Play does, and ⌃⌥V turns the whole engine
on or off. After music or a video played, macOS gives it the media key; these still come here.
"""
import argparse
try:
    import fcntl
except ImportError:  # Windows: these modules are never used there
    fcntl = None
import os
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from voice_companion import client  # noqa: E402
from voice_companion import hotkeys  # noqa: E402
from voice_companion import readers  # noqa: E402
from voice_companion import sounding  # noqa: E402
from voice_companion import state as vc_state  # noqa: E402

try:
    import AppKit
    import MediaPlayer
except Exception as error:  # pragma: no cover - platform guard
    # Imported cleanly off the Mac too (the module is never used there): main() says what is missing.
    AppKit = MediaPlayer = None
    _MISSING = error
else:
    _MISSING = None

GESTURE_WINDOW = 0.45
POLL_INTERVAL = 0.2
LOG_PATH = os.environ.get("VC_MEDIA_LOG") or os.path.join(
    vc_state.VC_HOME, "media.log"
)
LOCK_PATH = vc_state.MEDIA_LOCK


def _log(message):
    try:
        os.makedirs(os.path.dirname(LOG_PATH), mode=0o700, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write("%d %s\n" % (int(time.time()), message))
        os.chmod(LOG_PATH, 0o600)
    except OSError:
        pass


def _acquire_lock():
    # Whoever checks that a helper is alive holds the lock for an instant.
    # That is not another helper, so try for a moment before giving way.
    for _attempt in range(10):
        handle = None
        try:
            os.makedirs(vc_state.VC_HOME, mode=0o700, exist_ok=True)
            handle = open(LOCK_PATH, "a+", encoding="utf-8")
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.chmod(LOCK_PATH, 0o600)
            return handle
        except (OSError, BlockingIOError):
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
            # The copy that answers `vc`, when the shared command started this
            # helper. The controller stops a helper whose copy no longer answers.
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


class MediaHelper:
    def __init__(self, session=None):
        self.follow_current = session is None
        self.session = session
        self.state_path = vc_state.media_path(session) if session else None
        self.info_center = MediaPlayer.MPNowPlayingInfoCenter.defaultCenter()
        self.command_center = MediaPlayer.MPRemoteCommandCenter.sharedCommandCenter()
        self.last_toggle = 0.0
        self.hotkeys = None
        self.last_signature = None
        self.last_alive_check = 0.0
        self.dead_checks = 0
        self._register()
        self._register_hotkeys()
        self._refresh_session()

    def _refresh_session(self):
        if not self.follow_current:
            return bool(self.session)
        # "vc keys NAME" is the default focus ("the pin is only a default"): whatever sounds in
        # another session is steered while it sounds — a ping, a reply, or the app reading a
        # selection — and the keys fall back to the pin once that reading is over. The rule is
        # written once, for the keys, the `vc` command and the reader bridge: sounding.key_session.
        current = sounding.key_session()
        if current != self.session:
            self.session = current
            self.state_path = vc_state.media_path(current) if current else None
            self.last_signature = None
            self.dead_checks = 0
            _log("SESSION " + (current or "none"))
            _write_ready(self)
        return bool(self.session)

    def _send(self, command, **extra):
        self._refresh_session()
        _log("COMMAND " + command + " session=" + (self.session or "none"))
        if not self.session:
            self._unheard(command)
            return MediaPlayer.MPRemoteCommandHandlerStatusSuccess
        try:
            answer = client.command(self.session, command, **extra)
            if isinstance(answer, dict) and answer.get("error") == "version":
                _log("REFUSED " + command + ": that controller is another version of Voice Companion")
        except (FileNotFoundError, ConnectionRefusedError):
            self._unheard(command)  # no controller runs for the session
        except Exception:
            pass
        return MediaPlayer.MPRemoteCommandHandlerStatusSuccess

    def _unheard(self, command):
        """A key that no controller was there to hear: Play goes to a reader front end, the rest does nothing."""
        try:
            if readers.hand_over(command, self.session):
                _log("HANDED " + command + " to a reader front end")
        except Exception:
            pass

    def _play(self, _event):
        return self._send("resume")

    def _pause(self, _event):
        return self._send("pause")

    def _toggle(self, _event):
        now = time.time()
        if now - self.last_toggle <= GESTURE_WINDOW:
            self.last_toggle = 0.0
            return self._send("interrupt")
        self.last_toggle = now
        return self._send("toggle")

    def _register_hotkeys(self):
        """⌃⌥R and ⌃⌥V on the application's event target, whatever owns the media key."""
        try:
            self.hotkeys = hotkeys.HotKeys(self._hot_pressed)
            taken = self.hotkeys.register()
        except Exception as error:  # a missing framework must not stop the media keys
            _log("HOTKEYS failed: %s" % type(error).__name__)
            return
        for name in taken:
            _log("HOTKEY %s registered" % hotkeys.SHORTCUTS[name])
        for name, status in getattr(self.hotkeys, "errors", {}).items():
            _log("HOTKEY %s refused (%d)" % (hotkeys.SHORTCUTS[name], status))

    def _hot_pressed(self, name):
        """A shortcut pressed: Play's own logic, or the engine's switch."""
        _log("HOTKEY " + name)
        if name == hotkeys.SWITCH:
            return self._switch()
        return self._toggle(None)

    def _switch(self):
        """⌃⌥V: the whole engine off, and on again.

        The session's controller says "Voice off." or "Voice on." (its own on() and off()), so the
        switch is heard; with no controller to say it, the switch is written here, silently."""
        self._refresh_session()
        word = "on" if vc_state.is_disabled() else "off"
        # Through the `vc` command: it starts a controller if none is running, and the controller
        # says "Voice on." or "Voice off." (the switch must be heard).
        shim = vc_state.CLI_SHIM
        try:
            if os.path.isfile(shim):
                subprocess.Popen([shim, word], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
                _log("SWITCH %s through vc" % word)
            else:
                vc_state.set_disabled(word == "off")
                _log("SWITCH %s silently" % word)
        except Exception:
            pass
        return MediaPlayer.MPRemoteCommandHandlerStatusSuccess

    def _next(self, _event):
        return self._send("next", at=time.time())

    def _previous(self, _event):
        return self._send("previous", at=time.time())

    def _register(self):
        center = self.command_center
        for name, handler in (
            ("playCommand", self._play),
            ("pauseCommand", self._pause),
            ("togglePlayPauseCommand", self._toggle),
            ("nextTrackCommand", self._next),
            ("previousTrackCommand", self._previous),
        ):
            command = getattr(center, name)()
            command.setEnabled_(True)
            command.addTargetWithHandler_(handler)
            _log(
                "%s enabled=%s supported=%s"
                % (name, bool(command.isEnabled()), bool(command.isSupportedAndEnabled()))
            )

    def _publish(self):
        if not self._refresh_session():
            if self.last_signature != ("none",):
                self.last_signature = ("none",)
                self.info_center.setNowPlayingInfo_(None)
                self.info_center.setPlaybackState_(
                    MediaPlayer.MPNowPlayingPlaybackStateStopped
                )
            return
        data = vc_state.read_json(self.state_path)
        status = data.get("state") or "stopped"
        title = data.get("title") or "Voice Companion"
        signature = (self.session, status, title)
        if signature == self.last_signature:
            return
        self.last_signature = signature
        if status == "stopped":
            self.info_center.setNowPlayingInfo_(None)
            self.info_center.setPlaybackState_(MediaPlayer.MPNowPlayingPlaybackStateStopped)
            return
        rate = 1.0 if status == "playing" else 0.0
        info = {
            MediaPlayer.MPMediaItemPropertyTitle: title,
            MediaPlayer.MPMediaItemPropertyArtist: "Voice Companion",
            MediaPlayer.MPNowPlayingInfoPropertyPlaybackRate: rate,
        }
        self.info_center.setNowPlayingInfo_(info)
        playback = (
            MediaPlayer.MPNowPlayingPlaybackStatePlaying
            if status == "playing"
            else MediaPlayer.MPNowPlayingPlaybackStatePaused
        )
        self.info_center.setPlaybackState_(playback)

    def _poll(self):
        while True:
            try:
                self._refresh_session()
                self._publish()
                now = time.time()
                if now - self.last_alive_check >= 2.0:
                    self.last_alive_check = now
                    alive = bool(
                        self.session and client.is_available(self.session)
                    )
                    if alive:
                        self.dead_checks = 0
                    else:
                        self.dead_checks += 1
                    if self.dead_checks >= 5 and self.follow_current and vc_state.keys_pin():
                        # The session the user pinned the keys to is gone: let them follow the last reading.
                        vc_state.set_keys_pin(None)
                        _log("PIN cleared: its session is gone")
                        self.last_signature = None
                        self.dead_checks = 0
                    if self.dead_checks >= 5 and not self.follow_current:
                        _log("EXIT controller gone")
                        _clear_ready()
                        os._exit(0)
                    # The shared helper (no --session) stays: ⌃⌥R and ⌃⌥V must reach Voice
                    # Companion even before any reading has started a controller. It follows
                    # the current session whenever one answers.
            except Exception:
                pass
            time.sleep(POLL_INTERVAL)

    def run(self):
        thread = threading.Thread(target=self._poll, daemon=True)
        thread.start()
        app = AppKit.NSApplication.sharedApplication()
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
        app.run()


def probe():
    center = MediaPlayer.MPRemoteCommandCenter.sharedCommandCenter()
    for name in (
        "playCommand",
        "pauseCommand",
        "togglePlayPauseCommand",
        "nextTrackCommand",
        "previousTrackCommand",
    ):
        command = getattr(center, name)()
        command.setEnabled_(True)
        print(f"{name}: enabled={bool(command.isEnabled())} supported={bool(command.isSupportedAndEnabled())}")
    print("title key:", MediaPlayer.MPMediaItemPropertyTitle)
    print("playback states:", MediaPlayer.MPNowPlayingPlaybackStatePlaying,
          MediaPlayer.MPNowPlayingPlaybackStatePaused,
          MediaPlayer.MPNowPlayingPlaybackStateStopped)
    return 0


def main(argv=None):
    if _MISSING is not None:
        print(f"media helper unavailable: {_MISSING}", file=sys.stderr)
        return 1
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
    helper = MediaHelper(args.session)
    _write_ready(helper)
    helper.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
