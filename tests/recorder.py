#!/usr/bin/env python3
"""A stand-in for a playback controller that writes down what a hook hands it.

The real controller is tested in the engine. Here the question is what this plugin sends
it: which command, which text, which segments. The stand-in answers the way a controller of
this engine's protocol does and plays nothing, so no test of it makes a sound either. It
keeps the final replies it took as its list, which `history` answers with, as a controller
does: a hook looks up there the spoken version the speak tool added. A controller also
flips the master switch itself when it is told `off` or `on` (the command line only does
it when no controller answers), so the stand-in does the same to the `disabled` file.

It leaves when the process that started it is gone, as a real controller leaves when it is
idle: a test run that is killed, or a test that forgets to stop it, leaves nothing behind.
"""
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: nothing but the code it
# hands to a new Python, whose imports count.
REACHES = []
ENGINE = os.path.join(ROOT, "vendor")

# argv: the session, and the file the commands are written to
SCRIPT = r'''
import json, os, select, socket, sys, time
sys.path.insert(0, %(engine)r)
from voice_companion import platforms, protocol, state
session, log = sys.argv[1:3]
state.ensure_dirs()
path = state.socket_path(session)
os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
if sys.platform == "win32":
    # Windows has no Unix sockets: the engine's Windows front ends use a loopback port and a token.
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    platforms.bind_endpoint(server, path)
else:
    try:
        os.unlink(path)
    except OSError:
        pass
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
server.listen(8)
with open(state.pid_path(session), "w") as handle:
    handle.write(str(os.getpid()))
open(log + ".ready", "w").close()
listed = []
parent = os.getppid()
while True:
    ready, _, _ = select.select([server], [], [], 0.05)
    if not ready:
        if os.getppid() != parent:
            break  # the test process that started this stand-in is gone
        continue
    conn, _ = server.accept()
    data = b""
    while not data.endswith(b"\n"):
        chunk = conn.recv(65536)
        if not chunk:
            break
        data += chunk
    if not data.strip():
        conn.close()
        continue
    payload = json.loads(data.decode("utf-8"))
    payload.pop("token", None)  # the private endpoint's credential is not part of the commands under test
    command = payload.get("cmd")
    with open(log, "a") as handle:
        handle.write(json.dumps(payload) + "\n")
    if command == "ping":
        answer = {"ok": True, "session": session, "protocol": protocol.CONTROL, "version": "stand-in", "root": %(engine)r}
    elif command == "shutdown":
        answer = {"ok": True}
        conn.sendall((json.dumps(answer) + "\n").encode("utf-8"))
        conn.close()
        break
    elif command == "enqueue":
        answer = {"ok": True, "added": True}  # the engine's controller says whether it took the reading
        if (payload.get("kind") or "final") == "final":
            listed.append({"index": len(listed), "id": payload.get("reading_id"), "kind": "final",
                           "title": payload.get("text", "")[:40], "status": "queued", "created": time.time()})
    elif command == "history":
        answer = {"ok": True, "history": listed, "cursor": len(listed) - 1}
    elif command == "heartbeat":
        answer = {"ok": True, "armed": bool(payload.get("on"))}
    elif command in ("off", "on"):
        state.set_disabled(command == "off")  # the controller's own switch, without the line it says
        answer = {"ok": True}
    else:
        answer = {"ok": True}
    conn.sendall((json.dumps(answer) + "\n").encode("utf-8"))
    conn.close()
'''


class Recorder:
    """Start with `Recorder(folder, session)`, where `folder` holds the home that the hooks use.

    A second session's stand-in in the same folder writes to a `log` of its own.
    """

    def __init__(self, folder, session, log="commands.log"):
        self.log = os.path.join(folder, log)
        self.script = os.path.join(folder, "recorder.py")
        with open(self.script, "w", encoding="utf-8") as handle:
            handle.write(SCRIPT % {"engine": ENGINE})
        env = dict(os.environ, VC_HOME=os.path.join(folder, "home"), VC_MEDIA="0")
        os.makedirs(env["VC_HOME"], mode=0o700, exist_ok=True)
        self.env, self.session = env, session
        self.proc = subprocess.Popen([sys.executable, self.script, session, self.log],
                                     env=env, stdin=subprocess.DEVNULL)
        deadline = time.time() + 8
        while time.time() < deadline and not os.path.exists(self.log + ".ready"):
            time.sleep(0.02)
        if not os.path.exists(self.log + ".ready"):
            self.stop()  # one that did not come up must not be left running either
            raise AssertionError("the stand-in controller did not start")

    def send(self, payload):
        """Send the stand-in one command as another front end would, such as the speak tool's reading. Its answer."""
        code = ("import json, sys; sys.path.insert(0, %r); from voice_companion import client; "
                "print(json.dumps(client.request(sys.argv[1], json.loads(sys.argv[2]))))" % ENGINE)
        done = subprocess.run([sys.executable, "-c", code, self.session, json.dumps(payload)], env=self.env,
                              capture_output=True, text=True, timeout=15)
        if done.returncode:
            raise AssertionError("the stand-in controller was not reached: %s" % done.stderr)
        return json.loads(done.stdout)

    def every(self):
        """Every command written down so far, those that only ask who it is and how it stands included."""
        try:
            with open(self.log, encoding="utf-8") as handle:
                return [json.loads(line) for line in handle if line.strip()]
        except OSError:
            return []

    def readings(self, count=1, timeout=8.0):
        """The readings handed over so far, once there are `count` of them."""
        deadline = time.time() + timeout
        found = []
        while time.time() < deadline:
            found = [payload for payload in self.every() if payload.get("cmd") == "enqueue"]
            if len(found) >= count:
                return found
            time.sleep(0.05)
        raise AssertionError("fewer than %d readings arrived: %r" % (count, found))

    def no_more_readings(self, count, wait=1.0):
        """True when no reading beyond `count` arrives in `wait` seconds."""
        time.sleep(wait)
        return len([p for p in self.every() if p.get("cmd") == "enqueue"]) == count

    def commands(self, name, count=1, timeout=8.0):
        """The commands of one name sent so far, such as "heartbeat", once there are `count` of them."""
        deadline = time.time() + timeout
        found = []
        while time.time() < deadline:
            found = [payload for payload in self.every() if payload.get("cmd") == name]
            if len(found) >= count:
                return found
            time.sleep(0.05)
        raise AssertionError("fewer than %d %s commands arrived: %r" % (count, name, found))

    def stop(self):
        self.proc.kill()
        self.proc.wait(timeout=5)
