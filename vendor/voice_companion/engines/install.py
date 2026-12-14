#!/usr/bin/env python3
"""Install and remove speech engines.

An engine is a few hundred megabytes of other people's software and a model,
so installing one is always the user's explicit choice (`vc setup kokoro`).
Everything goes into VC_HOME/engines/<name>; nothing else on the machine
changes, and removing the folder removes the engine.

What is downloaded is pinned by SHA-256: the Python runtime, the model files
and every package (prebuilt only; pip refuses a file whose hash is not in the
list). The engine counts as installed only after its self-test made sound and
opened the sound output, when installed.json is written.
"""
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request

from voice_companion import engines
from voice_companion import state
from voice_companion.engines import sound

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
USER_AGENT = "voice-companion-setup"
CHUNK = 1 << 20

# A self-contained CPython from the python-build-standalone project. The
# engine's packages need Python 3.10 or newer; macOS ships 3.9.
RUNTIME = {
    "version": "3.12.16",
    "release": "20261110",
    "base": "https://github.com/astral-sh/python-build-standalone/releases/download/20261110/",
    "arm64": {
        "file": "cpython-3.12.16+20261110-aarch64-apple-darwin-install_only_stripped.tar.gz",
        "sha256": "2f11b8aa3726bdbd87dd9eb76568412faddf4f47e26913fa45d6a2e424972acd",
        "size": 25200000,
    },
    "x86_64": {
        "file": "cpython-3.12.16+20261110-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz",
        "sha256": "6a9e62dad033790aef722dbd370e0ce76ce17b73627ba3ae679f537049350b39",
        "size": 34709145,
    },
    "aarch64": {
        "file": "cpython-3.12.16+20261110-aarch64-unknown-linux-gnu-install_only_stripped.tar.gz",
        "sha256": "b6a41defec4975d94b4ff1950236e7383e5c02ba40ea48c9ec33c66087a35aab",
        "size": 29440910,
    },
}
KOKORO_FILES = os.path.join(PACKAGE_DIR, "kokoro-files.json")
KOKORO_REQUIREMENTS = os.path.join(PACKAGE_DIR, "kokoro-requirements.txt")
KOKORO_REQUIREMENTS_LINUX = os.path.join(PACKAGE_DIR, "kokoro-requirements-linux.txt")
KOKORO_MIN_GLIBC = (2, 28)  # the oldest glibc the prebuilt Linux wheels support
PIPER_FILES = os.path.join(PACKAGE_DIR, "piper-files.json")
PIPER_REQUIREMENTS = os.path.join(PACKAGE_DIR, "piper-requirements.txt")
PIPER_REQUIREMENTS_LINUX = os.path.join(PACKAGE_DIR, "piper-requirements-linux.txt")
PIPER_DISK_BYTES = 700 * 1000 * 1000
PIPER_PACKAGES_BYTES = 90 * 1000 * 1000
KOKORO_MIN_MACOS = 14  # the oldest macOS the prebuilt onnxruntime supports
KOKORO_DISK_BYTES = 1500 * 1000 * 1000
KOKORO_PACKAGES_BYTES = 125 * 1000 * 1000


class SetupError(Exception):
    """Setup cannot go on; the message says why and what to do."""


def megabytes(count):
    return "%d MB" % round(count / 1e6)


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch(url, target, sha256, size=None, say=None, name=None):
    """Download a file and keep it only if its SHA-256 is the expected one. `name` heads each progress line."""
    if os.path.exists(target) and sha256_of(target) == sha256:
        return target
    os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
    partial = target + ".part"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=60) as response, open(partial, "wb") as out:
            total = int(response.headers.get("Content-Length") or size or 0)
            done, shown = 0, 0
            while True:
                block = response.read(CHUNK)
                if not block:
                    break
                out.write(block)
                done += len(block)
                if say and total > 50 * CHUNK and done * 4 // total > shown:
                    shown = done * 4 // total
                    say("      %s%d%% of %s" % (name + ": " if name else "", min(100, shown * 25), megabytes(total)))
    except (OSError, urllib.error.URLError, ValueError) as error:
        _unlink(partial)
        raise SetupError("Could not download %s: %s" % (url, error))
    actual = sha256_of(partial)
    if actual != sha256:
        _unlink(partial)
        raise SetupError(
            "The download of %s is not the expected file (SHA-256 %s...). Nothing was installed." % (url, actual[:16])
        )
    os.replace(partial, target)
    return target


def _unlink(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def _place(source, target):
    """Put a downloaded file where the engine keeps it, and keep the download as well until setup is done.

    The second name is a hard link, so no disk is spent twice. When setup fails, the engine's folder goes and the
    downloads stay, so that the next try does not fetch them again; when it works, the downloads go.
    """
    _unlink(target)
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)


def _kept(error, name, downloads, had):
    """The message of a failed setup: what went wrong, and where the downloads wait for the next try."""
    text = str(error)
    if had:
        text += "\nThe engine you had is back in place."
    if os.path.isdir(downloads) and os.listdir(downloads):
        text += ("\nWhat was downloaded stays in %s, so that the next try does not fetch it again. "
                 "It is deleted when setup works, or by `vc setup %s --remove`." % (downloads, name))
    return text


def _sound_ready(portaudio=True):
    """Refuse, before anything is downloaded, when this machine cannot play sound."""
    ok, what, fix = sound.check(portaudio)
    if not ok:
        raise SetupError("%s %s Nothing was downloaded." % (what, fix))


def _clean_environment():
    """The environment for the tools setup runs: without the user's pip settings.

    An index or an option set for other work (PIP_INDEX_URL, PIP_NO_BINARY, a
    pip.conf) must not change what is installed here.
    """
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PIP_")}
    env["PIP_CONFIG_FILE"] = os.devnull
    return env


def _run(argv, timeout, what):
    try:
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
                              env=_clean_environment())
    except (OSError, subprocess.SubprocessError) as error:
        raise SetupError("%s failed: %s" % (what, error))
    if done.returncode != 0:
        tail = "\n".join(("  " + row) for row in (done.stderr or done.stdout or "").strip().splitlines()[-6:])
        raise SetupError("%s failed:\n%s" % (what, tail))
    return done.stdout


def _inside(path):
    """A path from an archive, tidied; None when it would leave the folder."""
    if not path or os.path.isabs(path):
        return None
    tidy = os.path.normpath(path)
    if tidy == os.pardir or tidy.startswith(os.pardir + os.sep):
        return None
    return tidy


def _checked(members):
    """The members of an archive, or SetupError when one could write outside.

    The archive is trusted only as far as its checksum; this is the second
    lock. Paths are judged as written, before anything is on disk: no member
    may leave the folder, no link may point out of it, and nothing may be
    written through a link the archive itself has made. The system Python is
    too old to do this check for us.
    """
    links = set()
    for member in members:
        name = _inside(member.name)
        if name is None:
            raise SetupError("The Python runtime archive has an unexpected path: %s" % member.name)
        parts = name.split(os.sep)
        if any(os.sep.join(parts[:depth]) in links for depth in range(1, len(parts))):
            raise SetupError("The Python runtime archive writes through a link: %s" % member.name)
        if member.issym():
            # A symbolic link is read from the folder it lies in.
            target = None if os.path.isabs(member.linkname) else _inside(
                os.path.join(os.path.dirname(name), member.linkname))
            if target is None:
                raise SetupError("The Python runtime archive has an unexpected link: %s" % member.name)
            links.add(name)
        elif member.islnk():
            # A hard link names another member, from the top of the archive.
            if _inside(member.linkname) is None:
                raise SetupError("The Python runtime archive has an unexpected link: %s" % member.name)
        elif not (member.isfile() or member.isdir()):
            raise SetupError("The Python runtime archive has an unexpected entry: %s" % member.name)
    return members


def _extract(archive, folder):
    """Unpack the runtime, refusing any member that would land outside `folder`."""
    root = os.path.realpath(folder)
    with tarfile.open(archive, "r:gz") as tar:
        members = _checked(tar.getmembers())
        if hasattr(tarfile, "data_filter"):
            tar.extractall(root, members=members, filter="data")
        else:
            tar.extractall(root, members=members)


# --- Kokoro --------------------------------------------------------------------

def kokoro_files():
    with open(KOKORO_FILES, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _runtime():
    """The self-contained Python this machine can run the engine with."""
    machine = platform.machine().lower()
    if sys.platform == "darwin":
        key = "arm64"
    elif machine in ("x86_64", "amd64"):
        key = "x86_64"
    elif machine in ("aarch64", "arm64"):
        key = "aarch64"
    else:
        raise SetupError("The Kokoro engine has no Python runtime for %s so far." % platform.machine())
    return RUNTIME[key]


def _requirements():
    """The package list with the hashes of this platform's wheels."""
    if sys.platform == "darwin":
        return KOKORO_REQUIREMENTS
    if not os.path.exists(KOKORO_REQUIREMENTS_LINUX):
        raise SetupError("The Linux package list is missing from this copy of Voice Companion.")
    return KOKORO_REQUIREMENTS_LINUX


def kokoro_plan():
    """What installing Kokoro downloads: [(what, source, bytes), ...]."""
    files = kokoro_files()
    model = sum(entry["size"] for entry in files["files"].values())
    return [
        ("Python %s runtime" % RUNTIME["version"], "github.com", _runtime()["size"]),
        ("speech packages", "pypi.org and github.com", KOKORO_PACKAGES_BYTES),
        ("Kokoro model and %d voices" % sum(1 for path in files["files"] if path.startswith("voices/")),
         "huggingface.co", model),
    ]


def _glibc_version():
    try:
        text = os.confstr("CS_GNU_LIBC_VERSION") or ""  # "glibc 2.39"
        return tuple(int(part) for part in text.split()[-1].split(".")[:2])
    except (AttributeError, ValueError, OSError, IndexError):
        return None


def kokoro_supported():
    """Raise SetupError when this machine cannot run the engine."""
    if sys.platform == "linux":
        if platform.machine().lower() not in ("x86_64", "amd64", "aarch64", "arm64"):
            raise SetupError("The Kokoro engine is packaged for x86_64 and arm64 Linux so far.")
        glibc = _glibc_version()
        if glibc is not None and glibc < KOKORO_MIN_GLIBC:
            raise SetupError("The Kokoro engine needs glibc %d.%d or newer; this machine has %s." % (
                KOKORO_MIN_GLIBC + (("%d.%d" % glibc),)))
        return
    if sys.platform != "darwin":
        raise SetupError("The Kokoro engine is packaged for macOS and Linux so far.")
    if not _apple_silicon():
        raise SetupError("The Kokoro engine needs a Mac with Apple silicon; its speech runtime has no build for Intel Macs.")
    try:
        major = int(platform.mac_ver()[0].split(".")[0])
    except ValueError:
        major = 0
    if major and major < KOKORO_MIN_MACOS:
        raise SetupError("The Kokoro engine needs macOS %d or newer." % KOKORO_MIN_MACOS)


def _apple_silicon():
    """True on Apple silicon, also when this very program runs translated."""
    if platform.machine() == "arm64":
        return True
    try:  # a terminal opened "using Rosetta" reports an Intel machine
        done = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=5)
        return done.stdout.strip() == "1"
    except (OSError, subprocess.SubprocessError):
        return False


def _free_bytes(path):
    probe = path
    while not os.path.exists(probe):
        probe = os.path.dirname(probe)
    return shutil.disk_usage(probe).free


def install_kokoro(say=print, dry_run=False):
    """Install the Kokoro engine. Raises SetupError with a message for the user."""
    name = "kokoro"
    home = engines.home(name)
    downloads = os.path.join(engines.ENGINES_DIR, "downloads")
    plan = kokoro_plan()
    if not dry_run:
        kokoro_supported()
        _sound_ready()  # before anything is downloaded
    total = sum(size for _what, _source, size in plan)
    say("Kokoro is an open neural voice that runs on this machine. Setting it up downloads about %s:" % megabytes(total))
    for what, source, size in plan:
        say("  %-32s %7s  from %s" % (what, megabytes(size), source))
    say("It goes into %s and takes about 1 GB of disk." % home)
    say("Nothing outside %s changes." % state.VC_HOME)
    if dry_run:
        return 0
    if _free_bytes(engines.ENGINES_DIR) < KOKORO_DISK_BYTES:
        raise SetupError("There is not enough free disk space; about 1.5 GB is needed during setup.")
    engines.stop_all("shutdown")
    began = time.time()
    # An engine that works is set aside, not thrown away: if the new one cannot
    # be made (no network, say), the old one comes back. An unfinished install
    # has no claim on the folder.
    kept = home + ".before"
    _remove_tree(kept)
    had = engines.installed(name)
    if had:
        os.rename(home, kept)
    else:
        _remove_tree(home)
    os.makedirs(home, mode=0o700)

    def undo():
        _remove_tree(home)
        if had:
            os.rename(kept, home)

    try:
        say("1/5  Python runtime")
        runtime = _runtime()
        archive = fetch(RUNTIME["base"] + runtime["file"].replace("+", "%2B"),
                        os.path.join(downloads, runtime["file"]), runtime["sha256"], runtime["size"], say,
                        "Python runtime")
        _extract(archive, home)
        python = os.path.join(home, "python", "bin", "python3")
        if not os.access(python, os.X_OK):
            raise SetupError("The Python runtime did not unpack as expected.")

        say("2/5  Speech packages")
        _run([python, "-m", "venv", os.path.join(home, "venv")], 300, "Making the environment")
        _run([engines.python(name), "-m", "pip", "install", "--isolated", "--quiet", "--disable-pip-version-check",
              "--cache-dir", os.path.join(downloads, "pip"),
              "--require-hashes", "--no-deps", "--only-binary", ":all:", "-r", _requirements()],
             1800, "Installing the speech packages")

        say("3/5  Model and voices")
        files = kokoro_files()
        base = "https://huggingface.co/%s/resolve/%s/" % (files["repository"], files["revision"])
        for path, entry in sorted(files["files"].items(), key=lambda item: -item[1]["size"]):
            # The model has `onnx/model.onnx` upstream; here it is just the model.
            local = "model.onnx" if path == "onnx/model.onnx" else path
            cached = os.path.join(downloads, entry["sha256"][:16] + "-" + os.path.basename(path))
            fetch(base + path, cached, entry["sha256"], entry["size"], say, "model" if local == "model.onnx" else local)
            target = os.path.join(home, "model", local)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            _place(cached, target)

        say("4/5  Pronunciation data")
        found = _run([engines.python(name), "-c",
                      "import espeakng_loader; print(espeakng_loader.get_data_path())"], 120,
                     "Finding the pronunciation data").strip()
        if not os.path.isdir(found):
            raise SetupError("The pronunciation data was not found where the package said it is.")
        # A copy at a short path: see MAX_DATA_PATH in kokoro.py.
        shutil.copytree(found, os.path.join(home, "espeak-ng-data"))

        say("5/5  Trying it out")
        result = _run([engines.python(name), engines.SERVER, "--engine", name, "--selftest"], 600,
                      "The engine's first test").strip()
        if not result.startswith("ok"):
            raise SetupError("The engine's first test did not make sound: %s" % result[:200])
    except SetupError as error:
        undo()
        raise SetupError(_kept(error, name, downloads, had))
    except (OSError, tarfile.TarError, ValueError) as error:
        undo()
        raise SetupError(_kept("Setup stopped: %s" % error, name, downloads, had))
    state.write_json(engines.manifest_path(name), {
        "engine": name,
        "model": files["repository"],
        "revision": files["revision"],
        "python": RUNTIME["version"],
        "installed": int(time.time()),
    })
    _remove_tree(kept)  # only now: the new engine is complete
    shutil.rmtree(downloads, ignore_errors=True)
    say("Kokoro is installed (%s, %d seconds)." % (result, time.time() - began))
    return 0


# --- Piper --------------------------------------------------------------------

def piper_files():
    with open(PIPER_FILES, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _piper_requirements():
    """The package list with the hashes of this platform's wheels."""
    if sys.platform == "darwin":
        return PIPER_REQUIREMENTS
    if not os.path.exists(PIPER_REQUIREMENTS_LINUX):
        raise SetupError("The Linux package list is missing from this copy of Voice Companion.")
    return PIPER_REQUIREMENTS_LINUX


def piper_plan():
    """What installing Piper downloads: [(what, source, bytes), ...]."""
    files = piper_files()
    voices = sum(entry["size"] for entry in files["files"].values())
    return [
        ("Python %s runtime" % RUNTIME["version"], "github.com", _runtime()["size"]),
        ("speech packages", "pypi.org", PIPER_PACKAGES_BYTES),
        ("%d voices" % (len(files["files"]) // 2), "huggingface.co", voices),
    ]


def piper_supported():
    """Raise SetupError when this machine cannot run the engine."""
    if sys.platform == "linux":
        if platform.machine().lower() not in ("x86_64", "amd64", "aarch64", "arm64"):
            raise SetupError("The Piper engine is packaged for x86_64 and arm64 Linux so far.")
        glibc = _glibc_version()
        if glibc is not None and glibc < KOKORO_MIN_GLIBC:
            raise SetupError("The Piper engine needs glibc %d.%d or newer; this machine has %s." % (
                KOKORO_MIN_GLIBC + (("%d.%d" % glibc),)))
        return
    if sys.platform == "darwin":
        if not _apple_silicon():
            raise SetupError("The Piper engine is packaged for Apple silicon Macs so far.")
        try:
            major = int(platform.mac_ver()[0].split(".")[0])
        except ValueError:
            major = 0
        if major and major < 11:
            raise SetupError("The Piper engine needs macOS 11 or newer.")
        return
    raise SetupError("The Piper engine is packaged for macOS and Linux so far.")


def piper_missing():
    """The pinned files of Piper's voices that the installed engine lacks: [(path, entry), ...].

    A voice that joined the table after the engine was installed is not on the machine yet. A file
    whose size is not the pinned one counts as missing too: it is a download that broke off.
    """
    files = piper_files()
    voices = os.path.join(engines.home("piper"), "voices")
    missing = []
    for path, entry in sorted(files["files"].items()):
        target = os.path.join(voices, os.path.basename(path))
        try:
            whole = os.path.getsize(target) == entry["size"]
        except OSError:
            whole = False
        if not whole:
            missing.append((path, entry))
    return missing


def add_piper_voices(say=print, dry_run=False):
    """Add the voices this copy offers that the installed Piper lacks, and nothing else.

    Only their files are downloaded, each checked by its size and SHA-256 before it is used, and
    they go into place once every one of them is here, so that no model is there without its
    settings. The engine itself stays as it is, and so does every voice it had; a server that
    runs reads a new voice the first time it is asked for it. Raises SetupError.
    """
    missing = piper_missing()
    if not missing:
        return 0
    names = sorted({engines.PIPER_NAMES.get(os.path.basename(path).split(".")[0], os.path.basename(path))
                    for path, _entry in missing})
    total = sum(entry["size"] for _path, entry in missing)
    say("Piper is installed. Adding the voices it lacks: %s, about %s from huggingface.co." % (
        ", ".join(names), megabytes(total)))
    if dry_run:
        return 0
    files = piper_files()
    base = "https://huggingface.co/%s/resolve/%s/" % (files["repository"], files["revision"])
    downloads = os.path.join(engines.ENGINES_DIR, "downloads")
    voices = os.path.join(engines.home("piper"), "voices")
    try:
        fetched = [(fetch(base + path, os.path.join(downloads, entry["sha256"][:16] + "-" + os.path.basename(path)),
                          entry["sha256"], entry["size"], say), os.path.basename(path))
                   for path, entry in missing]
        os.makedirs(voices, mode=0o700, exist_ok=True)
        for cached, name in fetched:
            os.replace(cached, os.path.join(voices, name))
    except OSError as error:
        raise SetupError("Adding the voices stopped: %s. The voices Piper had are unchanged." % error)
    finally:
        shutil.rmtree(downloads, ignore_errors=True)
    say("Added %s." % ", ".join(names))
    return 0


def install_piper(say=print, dry_run=False):
    """Install the Piper engine. Raises SetupError with a message for the user."""
    name = "piper"
    home = engines.home(name)
    downloads = os.path.join(engines.ENGINES_DIR, "downloads")
    plan = piper_plan()
    if not dry_run:
        piper_supported()
        _sound_ready()  # before anything is downloaded
    total = sum(size for _what, _source, size in plan)
    say("Piper is an open neural voice that runs on this machine. Setting it up downloads about %s:" % megabytes(total))
    for what, source, size in plan:
        say("  %-32s %7s  from %s" % (what, megabytes(size), source))
    say("It goes into %s and takes about 0.7 GB of disk." % home)
    say("Nothing outside %s changes." % state.VC_HOME)
    if dry_run:
        return 0
    if _free_bytes(engines.ENGINES_DIR) < PIPER_DISK_BYTES:
        raise SetupError("There is not enough free disk space; about 0.7 GB is needed during setup.")
    engines.stop_all("shutdown")
    began = time.time()
    kept = home + ".before"
    _remove_tree(kept)
    had = engines.installed(name)
    if had:
        os.rename(home, kept)
    else:
        _remove_tree(home)
    os.makedirs(home, mode=0o700)

    def undo():
        _remove_tree(home)
        if had:
            os.rename(kept, home)

    try:
        say("1/4  Python runtime")
        runtime = _runtime()
        archive = fetch(RUNTIME["base"] + runtime["file"].replace("+", "%2B"),
                        os.path.join(downloads, runtime["file"]), runtime["sha256"], runtime["size"], say,
                        "Python runtime")
        _extract(archive, home)
        python = os.path.join(home, "python", "bin", "python3")
        if not os.access(python, os.X_OK):
            raise SetupError("The Python runtime did not unpack as expected.")

        say("2/4  Speech packages")
        _run([python, "-m", "venv", os.path.join(home, "venv")], 300, "Making the environment")
        _run([engines.python(name), "-m", "pip", "install", "--isolated", "--quiet", "--disable-pip-version-check",
              "--cache-dir", os.path.join(downloads, "pip"),
              "--require-hashes", "--no-deps", "--only-binary", ":all:", "-r", _piper_requirements()],
             1800, "Installing the speech packages")

        say("3/4  Voices")
        files = piper_files()
        base = "https://huggingface.co/%s/resolve/%s/" % (files["repository"], files["revision"])
        voices = os.path.join(home, "voices")
        os.makedirs(voices, mode=0o700, exist_ok=True)
        for path, entry in sorted(files["files"].items()):
            cached = os.path.join(downloads, entry["sha256"][:16] + "-" + os.path.basename(path))
            voice = os.path.basename(path).split(".")[0]
            fetch(base + path, cached, entry["sha256"], entry["size"], say, engines.PIPER_NAMES.get(voice, voice))
            _place(cached, os.path.join(voices, os.path.basename(path)))

        say("4/4  Trying it out")
        result = _run([engines.python(name), engines.SERVER, "--engine", name, "--selftest"], 900,
                      "The engine's first test").strip()
        if not result.startswith("ok"):
            raise SetupError("The engine's first test did not make sound: %s" % result[:200])
    except SetupError as error:
        undo()
        raise SetupError(_kept(error, name, downloads, had))
    except (OSError, tarfile.TarError, ValueError) as error:
        undo()
        raise SetupError(_kept("Setup stopped: %s" % error, name, downloads, had))
    state.write_json(engines.manifest_path(name), {
        "engine": name,
        "model": files["repository"],
        "revision": files["revision"],
        "python": RUNTIME["version"],
        "installed": int(time.time()),
    })
    _remove_tree(kept)
    shutil.rmtree(downloads, ignore_errors=True)
    say("Piper is installed (%s, %d seconds)." % (result, time.time() - began))
    return 0


# --- eSpeak NG ----------------------------------------------------------------

def espeak_plan():
    """What installing eSpeak NG downloads: nothing; the program is a package."""
    return [("eSpeak NG, from your package manager", "this machine", 0)]


def espeak_supported():
    """Raise SetupError when this machine cannot use the engine."""
    if sys.platform != "linux":
        # The server needs a sound output the engine's own Python can reach.
        # Kokoro and Piper bring sounddevice; this engine stays on the system
        # Python, and macOS has its own voices rather than this one.
        raise SetupError("The eSpeak NG engine is offered on Linux so far; macOS has its own voices.")
    if not engines.espeak_binary():
        raise SetupError(
            "The eSpeak NG engine needs the espeak-ng program. Install it with your package manager, "
            "for example: sudo apt install espeak-ng (Debian or Ubuntu), sudo dnf install espeak-ng "
            "(Fedora), or brew install espeak-ng (macOS). Then run this again.")


def install_espeak(say=print, dry_run=False):
    """Use the eSpeak NG program already on this machine as an engine."""
    name = "espeak"
    home = engines.home(name)
    say("eSpeak NG is a small robotic voice. It uses the espeak-ng program, which your package "
        "manager installs; nothing else is downloaded.")
    binary = engines.espeak_binary()
    if binary:
        say("Found %s." % binary)
    else:
        say("It was not found. Install it first, for example: sudo apt install espeak-ng")
    if dry_run:
        if not binary:
            say("Install the program, then run this again.")
        return 0
    espeak_supported()
    _sound_ready(portaudio=False)  # this engine runs on the system Python, which has no PortAudio of its own
    engines.stop_all("shutdown")
    _remove_tree(home)
    os.makedirs(home, mode=0o700)
    try:
        result = _run([sys.executable, engines.SERVER, "--engine", name, "--selftest"], 120,
                      "The engine's first test").strip()
        if not result.startswith("ok"):
            raise SetupError("The engine's first test did not make sound: %s" % result[:200])
    except SetupError:
        _remove_tree(home)
        raise
    state.write_json(engines.manifest_path(name), {
        "engine": name,
        "binary": binary,
        "installed": int(time.time()),
    })
    say("eSpeak NG is installed (%s)." % result)
    return 0


def _remove_tree(path):
    """Delete a folder, also when it is a link to a folder on another disk."""
    if os.path.islink(path):
        target = os.path.realpath(path)
        shutil.rmtree(target, ignore_errors=True)
        _unlink(path)
    else:
        shutil.rmtree(path, ignore_errors=True)
    return not os.path.lexists(path)


def remove(name, say=print):
    """Remove an engine and stop using its voices."""
    home = engines.home(name)
    if not os.path.isdir(home):
        say("The %s engine is not installed." % engines.ENGINES[name]["title"])
        return 0
    engines.stop_all("shutdown")
    _remove_tree(home + ".before")
    if not _remove_tree(home):
        say("Could not remove %s. Delete that folder by hand, then run this again." % home)
        return 1
    shutil.rmtree(os.path.join(engines.ENGINES_DIR, "downloads"), ignore_errors=True)
    config = state.load_config()
    changes = {}
    if engines.split(config.get("voice"))[0] == name:
        changes["voice"] = "auto"
    chosen = dict(config.get("voices") or {})
    kept = {language: voice for language, voice in chosen.items() if engines.split(voice)[0] != name}
    if kept != chosen:
        changes["voices"] = kept
    if changes:
        state.save_config(changes)
    say("Removed %s. %s" % (home, "The voices you had before are used again." if changes else ""))
    return 0
