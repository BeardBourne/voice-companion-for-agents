#!/usr/bin/env python3
"""The key helper: the program that catches the media keys and Control-Option-R. Is it running? Start it.

On a Mac it is the Now Playing app (media.py, run behind `vc media`), on Linux the MPRIS player
(media_linux.py), and on Windows the shortcut helper (media_windows.py: the media keys stay with
Windows's own media controls, and seven global shortcuts carry the same actions instead). One helper
serves the whole machine: it follows the session the keys act on (sounding.key_session) and sends the
controller of that session Play, Previous, Next and Stop. Where no controller runs for that session, it
hands Play to the reader front ends (readers.hand_over), so that the first press after a login is not
lost; the other keys have nothing to act on.

It is started from two places, and both go through `KeyHelper`, so that it is started in one way:

- A playback controller starts it when it starts to speak (Controller._spawn_media). That was the
  only place, so after a login or a restart the keys did nothing until something had been read once.
- The reader bridge starts it at the `hello` of a front end that answers Play (`"keys":["play"]`, see
  bridge.py and readers.py), before anything is read. That makes no sound and starts no controller.

Asking again is cheap and harmless. A helper that runs is left alone (its lock makes it one instance
anyway), a launch that came to nothing is not repeated for a minute, and a helper of a copy that no
longer answers `vc` is stopped, so that the copy that answers now starts it.
"""
import os
import plistlib
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from voice_companion import platforms  # noqa: E402
from voice_companion import state  # noqa: E402

MEDIA_HELPER = os.environ.get("VC_MEDIA_HELPER") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "media.py"
)
MEDIA_LINUX_HELPER = os.environ.get("VC_MEDIA_LINUX_HELPER") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "media_linux.py"
)
MEDIA_WINDOWS_HELPER = os.environ.get("VC_MEDIA_WINDOWS_HELPER") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "media_windows.py"
)
MEDIA_APP_NAME = "VoiceCompanionMedia.app"
MEDIA_APP = os.environ.get("VC_MEDIA_APP") or os.path.join(state.VC_HOME, MEDIA_APP_NAME)
MEDIA_APP_SOURCE = os.path.join(state.ENGINE_ROOT, "native", MEDIA_APP_NAME)
MEDIA_APP_PLIST = os.path.join("Contents", "Info.plist")
MEDIA_RETRY_SECONDS = 60.0
MEDIA_CHECK_SECONDS = 15.0  # how long an answer to "is the helper alive" is kept
LSREGISTER = (
    "/System/Library/Frameworks/CoreServices.framework/Frameworks/"
    "LaunchServices.framework/Support/lsregister"
)


class KeyHelper:
    """The key helper as one process sees it: whether it runs, and starting it when it does not.

    `session` is for a helper started bare on a Mac, which follows that one session and leaves when
    its controller is gone. With none, the shared helper is started, which follows the session the
    keys act on and stays. The app and the Linux player are the desktop's: `release` leaves them.
    """

    def __init__(self, session=None):
        self.session = session
        self.proc = None  # what this process started: `open` for the app, else the helper itself
        self.app = False  # `proc` is the `open` that launched the app
        self.tried = 0.0
        self.checked = 0.0
        self.alive = False

    def ready(self):
        """True when a helper of the copy that answers `vc` runs. Asked before every sentence: answered from memory."""
        now = time.time()
        if now - self.checked < MEDIA_CHECK_SECONDS:
            return self.alive
        self.checked = now
        self.alive = False
        pid = state.media_helper_pid()
        if pid is None:
            return False
        root = state.read_json(state.MEDIA_READY).get("root")
        if root and not state.same_folder(root, state.answering_root()):
            # The helper runs a copy that no longer answers: it was updated, or
            # the standalone reader came or went. Stop it so the next launch
            # starts the copy that answers now.
            state.terminate(pid)
            return False
        self.alive = True
        return True

    @staticmethod
    def bundle_version(app):
        """The CFBundleVersion of the Now Playing app at `app`, or 0 when it has none."""
        try:
            with open(os.path.join(app, MEDIA_APP_PLIST), "rb") as handle:
                return int(plistlib.load(handle).get("CFBundleVersion"))
        except Exception:
            return 0

    def install_app(self):
        """Keep a copy of the Now Playing app next to our state.

        LaunchServices needs a stable path, and a copy of the engine can move,
        so the bundle is copied out. The copy is shared by every copy of the
        engine and only ever replaced by a newer bundle (CFBundleVersion): an
        older copy must not undo what a newer one put there. Raise the number
        when the bundle changes.
        """
        if os.environ.get("VC_MEDIA_APP") or not os.path.isdir(MEDIA_APP_SOURCE):
            return
        parts = (MEDIA_APP_PLIST, os.path.join("Contents", "MacOS", "VoiceCompanionMedia"))
        whole = all(os.path.isfile(os.path.join(MEDIA_APP, part)) for part in parts)
        if whole and self.bundle_version(MEDIA_APP) >= self.bundle_version(MEDIA_APP_SOURCE):
            return
        try:
            shutil.rmtree(MEDIA_APP, ignore_errors=True)
            shutil.copytree(MEDIA_APP_SOURCE, MEDIA_APP)
            os.chmod(os.path.join(MEDIA_APP, parts[1]), 0o755)
            if os.access(LSREGISTER, os.X_OK):
                subprocess.run(
                    [LSREGISTER, "-f", MEDIA_APP],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                )
        except (OSError, subprocess.SubprocessError, shutil.Error):
            pass

    def start(self):
        """Start the helper unless one runs. True when something was launched; it makes no sound.

        Not at all with `VC_MEDIA=0` or with the setting `media_keys` off.
        """
        if os.environ.get("VC_MEDIA", "1") == "0":
            return False
        if self.ready():
            return False
        # The helper needs PyObjC (macOS) or dbus and GLib (Linux). Without
        # them the launch fails at once, so do not relaunch on every sentence.
        now = time.time()
        if now - self.tried < MEDIA_RETRY_SECONDS:
            return False
        self.tried = now
        if not state.load_config().get("media_keys", True):
            return False
        if sys.platform == "win32":
            # The Windows helper: seven global shortcuts, following the session the keys act on. It
            # stays (the shared helper), as the Mac's app and Linux's player do; `spawn_detached`
            # gives it no console window and lets it outlive the hook or app that asked for it.
            try:
                self.proc = platforms.spawn_detached([sys.executable, MEDIA_WINDOWS_HELPER])
            except OSError:
                self.proc = None
                return False
            return True
        if sys.platform != "darwin":
            # One MPRIS player follows the session with the voice; the media
            # keys and the desktop's Now Playing menu talk to it.
            try:
                self.proc = subprocess.Popen(
                    [sys.executable, MEDIA_LINUX_HELPER],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError:
                self.proc = None
                return False
            return True
        self.install_app()
        if os.path.isdir(MEDIA_APP):
            # One Now Playing owner follows the active session. A bare Python
            # process is not supported, but the app bundle is. The app starts
            # the helper through the shared `vc` command, so that is kept there.
            try:
                state.ensure_cli_shim()
            except OSError:
                pass
            try:
                self.proc = subprocess.Popen(
                    ["/usr/bin/open", "-g", "-a", MEDIA_APP],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                self.app = True
            except OSError:
                self.proc = None
                return False
            return True
        if self.proc or not os.path.exists(MEDIA_HELPER):
            return False
        try:
            self.proc = subprocess.Popen(
                [sys.executable, MEDIA_HELPER] + (["--session", self.session] if self.session else []),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            self.proc = None
            return False
        return True

    def collect(self):
        """Collect the `open` that launched the app: it exits at once, and would stay a zombie."""
        if self.proc is not None and self.app:
            self.proc.poll()

    def release(self):
        """Stop a helper this process started bare. The app and the Windows shortcut helper are the
        desktop's, and are left running: the helper stays for the keys and the next controller."""
        if self.proc and not self.app and sys.platform != "win32":
            try:
                self.proc.terminate()
            except OSError:
                pass
