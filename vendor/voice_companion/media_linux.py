#!/usr/bin/env python3
"""MPRIS media helper for the voice companion on Linux.

One helper owns the media keys and follows the session the keys act on, by the one rule
for it (sounding.key_session): the session whose reading sounds; with nothing sounding, a session
whose reading is paused; else the session the keys are pinned to with `vc keys --session`; else the
session that read last. When that changes, later commands go to the new session and the Now Playing
title is republished. A lock makes this a single instance even though several controllers may ask for it.

The shared helper (started without `--session`) stays, as the macOS one does: the keys must be
caught before anything has been read, and a reader front end starts the helper at its hello
(keyhelper.py), when no controller runs. It follows the session the keys act on whenever one answers.
When no controller runs for that session, Play is handed to the reader front ends (readers.hand_over):
the first press after a login reads the user's selection. The other keys have nothing to act on.
A pin whose session has had no controller for about ten seconds is dropped, as on the Mac, and the
keys follow the last reading again.

The helper claims `org.mpris.MediaPlayer2.voicecompanion`, which is what the
desktop's media keys and its Now Playing menu talk to. The commands map to the
same ones the macOS helper sends, so playback behaves the same: play, pause,
Play/Pause (a quick double press interrupts), Next and Previous (with the
moment they were pressed, so the controller can tell one press from two), and
Stop.

Run it with the system Python: it needs `dbus` and PyGObject's GLib, which a
desktop Ubuntu has.
"""
import argparse
try:
    import fcntl
except ImportError:  # Windows: these modules are never used there
    fcntl = None
import os
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from voice_companion import client  # noqa: E402
from voice_companion import readers  # noqa: E402
from voice_companion import sounding  # noqa: E402
from voice_companion import state as vc_state  # noqa: E402

try:
    import dbus
    import dbus.service
    from dbus.mainloop.glib import DBusGMainLoop
    from gi.repository import GLib
except Exception as error:  # pragma: no cover - platform guard
    # Imported cleanly where dbus is not there (Windows never uses it): main() says what is missing.
    _MISSING = error

    class _StubService:
        class Object:
            pass

        @staticmethod
        def method(*_args, **_kwargs):
            return lambda function: function

        @staticmethod
        def signal(*_args, **_kwargs):
            return lambda function: function

    class _StubDbus:
        service = _StubService

    dbus = _StubDbus()
    DBusGMainLoop = GLib = None
else:
    _MISSING = None

BUS_NAME = "org.mpris.MediaPlayer2.voicecompanion"
OBJECT = "/org/mpris/MediaPlayer2"
IFACE_ROOT = "org.mpris.MediaPlayer2"
IFACE_PLAYER = "org.mpris.MediaPlayer2.Player"
IFACE_PROPS = "org.freedesktop.DBus.Properties"
TRACK = "/io/github/beardbourne/voicecompanion/track/1"
GESTURE_WINDOW = 0.45
POLL_MS = 200
ALIVE_SECONDS = 2.0
DEAD_CHECKS = 5
LOG_PATH = os.environ.get("VC_MEDIA_LOG") or os.path.join(vc_state.VC_HOME, "media.log")


def _log(message):
    try:
        os.makedirs(os.path.dirname(LOG_PATH), mode=0o700, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write("%d %s\n" % (int(time.time()), message))
        os.chmod(LOG_PATH, 0o600)
    except OSError:
        pass


def _acquire_lock():
    for _attempt in range(10):
        handle = None
        try:
            os.makedirs(vc_state.VC_HOME, mode=0o700, exist_ok=True)
            handle = open(vc_state.MEDIA_LOCK, "a+", encoding="utf-8")
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.chmod(vc_state.MEDIA_LOCK, 0o600)
            return handle
        except (OSError, BlockingIOError):
            if handle is not None:
                handle.close()
            time.sleep(0.1)
    return None


def _write_ready(helper):
    vc_state.write_json(vc_state.MEDIA_READY, {
        "pid": os.getpid(),
        "session": helper.session or "",
        "root": os.environ.get("VC_LAUNCH_ROOT") or None,
        "at": time.time(),
    })


def _clear_ready():
    data = vc_state.read_json(vc_state.MEDIA_READY)
    try:
        if int(data.get("pid") or 0) == os.getpid():
            os.unlink(vc_state.MEDIA_READY)
    except (OSError, TypeError, ValueError):
        pass


class Helper:
    def __init__(self, session=None):
        self.follow_current = session is None
        self.session = session
        self.state_path = vc_state.media_path(session) if session else None
        self.status = "Stopped"
        self.title = "Voice Companion"
        self.last_toggle = 0.0
        self.last_signature = None
        self.last_alive_check = 0.0
        self.dead_checks = 0
        self.player = None
        self.loop = None

    def refresh_session(self):
        if not self.follow_current:
            return bool(self.session)
        # The same rule as the Mac helper, the `vc` command and the reader bridge: sounding.key_session.
        current = sounding.key_session()
        if current != self.session:
            self.session = current
            self.state_path = vc_state.media_path(current) if current else None
            self.last_signature = None
            self.dead_checks = 0
            _log("SESSION " + (current or "none"))
            _write_ready(self)
        return bool(self.session)

    def send(self, command, **extra):
        self.refresh_session()
        _log("COMMAND " + command + " session=" + (self.session or "none"))
        if not self.session:
            self.unheard(command)
            return
        try:
            answer = client.command(self.session, command, **extra)
            if isinstance(answer, dict) and answer.get("error") == "version":
                _log("REFUSED " + command + ": that controller is another version")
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

    def toggle(self):
        now = time.time()
        if now - self.last_toggle <= GESTURE_WINDOW:
            self.last_toggle = 0.0
            self.send("interrupt")
        else:
            self.last_toggle = now
            self.send("toggle")

    def metadata(self):
        return dbus.Dictionary({
            "mpris:trackid": dbus.ObjectPath(TRACK),
            "xesam:title": dbus.String(self.title),
            "xesam:artist": dbus.Array([dbus.String("Voice Companion")], signature="s"),
        }, signature="sv")

    def properties(self, interface):
        if interface == IFACE_ROOT:
            return {
                "Identity": dbus.String("Voice Companion"),
                "DesktopEntry": dbus.String("voice-companion"),
                "CanQuit": dbus.Boolean(False),
                "CanRaise": dbus.Boolean(False),
                "HasTrackList": dbus.Boolean(False),
                "SupportedUriSchemes": dbus.Array([], signature="s"),
                "SupportedMimeTypes": dbus.Array([], signature="s"),
            }
        if interface == IFACE_PLAYER:
            return {
                "PlaybackStatus": dbus.String(self.status),
                "Metadata": self.metadata(),
                "Position": dbus.Int64(0),
                "Rate": dbus.Double(1.0),
                "MinimumRate": dbus.Double(1.0),
                "MaximumRate": dbus.Double(1.0),
                "Volume": dbus.Double(1.0),
                "LoopStatus": dbus.String("None"),
                "Shuffle": dbus.Boolean(False),
                "CanControl": dbus.Boolean(True),
                "CanPlay": dbus.Boolean(True),
                "CanPause": dbus.Boolean(True),
                "CanSeek": dbus.Boolean(False),
                "CanGoNext": dbus.Boolean(True),
                "CanGoPrevious": dbus.Boolean(True),
            }
        return {}

    def publish(self):
        if not self.refresh_session():
            status, title = "Stopped", "Voice Companion"
        else:
            data = vc_state.read_json(self.state_path)
            state_word = data.get("state") or "stopped"
            status = {"playing": "Playing", "paused": "Paused"}.get(state_word, "Stopped")
            title = data.get("title") or "Voice Companion"
        signature = (self.session, status, title)
        if signature == self.last_signature:
            return
        self.last_signature = signature
        self.status, self.title = status, title
        if self.player is not None:
            self.player.PropertiesChanged(
                IFACE_PLAYER,
                {
                    "PlaybackStatus": dbus.String(status),
                    "Metadata": self.metadata(),
                },
                [],
            )

    def poll(self):
        try:
            self.publish()
            now = time.time()
            if now - self.last_alive_check >= ALIVE_SECONDS:
                self.last_alive_check = now
                alive = bool(self.session and client.is_available(self.session))
                self.dead_checks = 0 if alive else self.dead_checks + 1
                pinned = vc_state.keys_pin() if self.follow_current and self.dead_checks >= DEAD_CHECKS else None
                if pinned and pinned == self.session:
                    # The session the keys are pinned to has no controller (one ends after an hour with nothing
                    # to read): let them follow the last reading, as the Mac helper does.
                    vc_state.set_keys_pin(None)
                    _log("PIN cleared: its session is gone")
                    self.last_signature = None
                    self.dead_checks = 0
                # Only a helper bound to one session leaves with its controller; the shared one stays.
                if self.dead_checks >= DEAD_CHECKS and not self.follow_current:
                    _log("EXIT controller gone")
                    _clear_ready()
                    if self.loop is not None:
                        self.loop.quit()
                    return False
        except Exception:
            pass
        return True


class Player(dbus.service.Object):
    def __init__(self, bus, helper):
        super().__init__(bus, OBJECT)
        self.helper = helper

    # --- org.mpris.MediaPlayer2 ---
    @dbus.service.method(IFACE_ROOT)
    def Raise(self):
        pass

    @dbus.service.method(IFACE_ROOT)
    def Quit(self):
        self.helper.send("interrupt")

    # --- org.mpris.MediaPlayer2.Player ---
    @dbus.service.method(IFACE_PLAYER)
    def Play(self):
        self.helper.send("resume")

    @dbus.service.method(IFACE_PLAYER)
    def Pause(self):
        self.helper.send("pause")

    @dbus.service.method(IFACE_PLAYER)
    def PlayPause(self):
        self.helper.toggle()

    @dbus.service.method(IFACE_PLAYER)
    def Stop(self):
        self.helper.send("interrupt")

    @dbus.service.method(IFACE_PLAYER)
    def Next(self):
        self.helper.send("next", at=time.time())

    @dbus.service.method(IFACE_PLAYER)
    def Previous(self):
        self.helper.send("previous", at=time.time())

    @dbus.service.method(IFACE_PLAYER, in_signature="x")
    def Seek(self, offset):
        pass

    @dbus.service.method(IFACE_PLAYER, in_signature="ox")
    def SetPosition(self, track, position):
        pass

    @dbus.service.method(IFACE_PLAYER, in_signature="s")
    def OpenUri(self, uri):
        pass

    # --- org.freedesktop.DBus.Properties ---
    @dbus.service.method(IFACE_PROPS, in_signature="ss", out_signature="v")
    def Get(self, interface, prop):
        return self.helper.properties(interface).get(prop, dbus.String(""))

    @dbus.service.method(IFACE_PROPS, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        return self.helper.properties(interface)

    @dbus.service.signal(IFACE_PROPS, signature="sa{sv}as")
    def PropertiesChanged(self, interface, changed, invalidated):
        pass


def main(argv=None):
    if _MISSING is not None:
        print("media helper unavailable: %s" % _MISSING, file=sys.stderr)
        return 1
    parser = argparse.ArgumentParser(prog="vc media-linux", description=__doc__)
    parser.add_argument("--session", default=None)
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args(argv)
    if args.probe:
        print("bus name:", BUS_NAME)
        print("interfaces:", IFACE_ROOT, IFACE_PLAYER)
        return 0
    lock = _acquire_lock()
    if lock is None:
        _log("EXIT another helper holds the lock")
        return 0
    try:
        DBusGMainLoop(set_as_default=True)
        bus = dbus.SessionBus()
        helper = Helper(args.session)
        player = Player(bus, helper)
        helper.player = player
        try:
            # Keep the reference: a BusName that is collected releases the name.
            bus_name = dbus.service.BusName(BUS_NAME, bus, do_not_queue=True)
        except dbus.exceptions.NameExistsException:
            _log("EXIT the bus name is already taken")
            return 0
        _write_ready(helper)
        loop = GLib.MainLoop()
        helper.loop = loop
        GLib.timeout_add(POLL_MS, helper.poll)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, loop.quit)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, loop.quit)
        loop.run()
        _clear_ready()
        return 0
    finally:
        try:
            fcntl.flock(lock, fcntl.LOCK_UN)
            lock.close()
        except OSError:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
