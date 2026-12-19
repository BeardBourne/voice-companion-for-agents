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
from voice_companion import platforms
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
    "windows": {
        "file": "cpython-3.12.16+20261110-x86_64-pc-windows-msvc-install_only_stripped.tar.gz",
        "sha256": "355ee61b8207b91574491b1c6dc9b0ebb4408fc56bfafe498f3ef439314b52dc",
        "size": 22365213,
    },
}
KOKORO_FILES = os.path.join(PACKAGE_DIR, "kokoro-files.json")
KOKORO_REQUIREMENTS = os.path.join(PACKAGE_DIR, "kokoro-requirements.txt")
KOKORO_REQUIREMENTS_LINUX = os.path.join(PACKAGE_DIR, "kokoro-requirements-linux.txt")
KOKORO_REQUIREMENTS_WINDOWS = os.path.join(PACKAGE_DIR, "kokoro-requirements-windows.txt")
KOKORO_MIN_GLIBC = (2, 28)  # the oldest glibc the prebuilt Linux wheels support
PIPER_FILES = os.path.join(PACKAGE_DIR, "piper-files.json")
PIPER_REQUIREMENTS = os.path.join(PACKAGE_DIR, "piper-requirements.txt")
PIPER_REQUIREMENTS_LINUX = os.path.join(PACKAGE_DIR, "piper-requirements-linux.txt")
PIPER_REQUIREMENTS_WINDOWS = os.path.join(PACKAGE_DIR, "piper-requirements-windows.txt")
PIPER_DISK_BYTES = 580 * 1000 * 1000
PIPER_PACKAGES_BYTES = 90 * 1000 * 1000
KOKORO_MIN_MACOS = 14  # the oldest macOS the prebuilt onnxruntime supports
KOKORO_DISK_BYTES = 1500 * 1000 * 1000
KOKORO_PACKAGES_BYTES = 125 * 1000 * 1000
# The win_amd64 wheels locked in kokoro-requirements-windows.txt come to 88.5 MB on PyPI.
KOKORO_PACKAGES_BYTES_WINDOWS = 88_500_000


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


def md5_of(path):
    digest = hashlib.md5(usedforsecurity=False) if sys.version_info >= (3, 9) else hashlib.md5()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch(url, target, sha256, size=None, say=None, name=None, md5=None, steps=4, least=50 * CHUNK):
    """Download a file and keep it only if it is the expected one: by its SHA-256, or, where none is known (a Piper
    voice of the catalogue that this copy does not pin), by its size and MD5 as the catalogue gives them. `name`
    heads each progress line, "      NAME: 25% of 63 MB", said `steps` times for a file larger than `least` bytes."""
    if os.path.exists(target) and (sha256_of(target) == sha256 if sha256 else
                                   md5 and os.path.getsize(target) == size and md5_of(target) == md5):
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
                if say and total > least and done * steps // total > shown:
                    shown = done * steps // total
                    say("      %s%d%% of %s" % (name + ": " if name else "", min(100, shown * 100 // steps),
                                                megabytes(total)))
    except (OSError, urllib.error.URLError, ValueError) as error:
        _unlink(partial)
        raise SetupError("Could not download %s: %s" % (url, error))
    except BaseException:
        _unlink(partial)  # cancelled: nothing half-written stays
        raise
    if sha256:
        actual = sha256_of(partial)
        if actual != sha256:
            _unlink(partial)
            raise SetupError(
                "The download of %s is not the expected file (SHA-256 %s...). Nothing was installed." % (url, actual[:16])
            )
    else:
        got = os.path.getsize(partial)
        actual = md5_of(partial) if md5 else None
        if not md5 or (size is not None and got != size) or actual != md5:
            _unlink(partial)
            raise SetupError("The download of %s is not the expected file (%d bytes, MD5 %s...). Nothing was "
                             "installed." % (url, got, (actual or "not checked")[:16]))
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


def _say_terms(name, say, voice=None):
    """Say, before anything is downloaded, that the engine is not part of Voice Companion, and what its setup with
    this voice downloads, from where and under which licence (engines.terms), with the address of the full list."""
    say("%s is not part of Voice Companion: you download it and use it under its own licences."
        % engines.ENGINES[name]["title"])
    for part in engines.terms(name, voice):
        say("  " + part["line"])
    say("All the licences: %s" % engines.LICENSES_URL)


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
    # Windows: a name with a drive or a root ("C:name", "\\name", "/name") leaves the folder, and
    # os.path.isabs does not say so for "/name" on every Python there. Found by the Windows suite.
    drive, rest = os.path.splitdrive(path)
    if drive or rest[:1] in ("/", "\\"):
        return None
    tidy = os.path.normpath(path)
    if tidy == os.pardir or tidy.startswith(os.pardir + os.sep) or os.path.isabs(tidy):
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


def _make_link(target, link, symbolic):
    """Write a link `_checked` has found inside the folder: a symbolic link or a hard link; where Windows
    will not make one (no privilege, say), a copy of what it names."""
    try:
        if symbolic:
            os.symlink(target, link)
        else:
            os.link(target, link)
        return
    except (OSError, NotImplementedError):
        pass
    if os.path.isdir(target):
        shutil.copytree(target, link)
    else:
        shutil.copy2(target, link)


def _extract(archive, folder):
    """Unpack the runtime, refusing any member that would land outside `folder`."""
    root = os.path.realpath(folder)
    with tarfile.open(archive, "r:gz") as tar:
        members = _checked(tar.getmembers())
        if platforms.IS_WINDOWS:
            # tarfile on Windows, with data_filter (3.12+) or without it (3.8), tries to make
            # symbolic links itself and fails with an invalid argument where the account cannot
            # create them. Extract only plain files and directories through tarfile; make the
            # links with _make_link, which writes a copy where Windows refuses a link.
            tar.extractall(root, members=[m for m in members if not (m.issym() or m.islnk())],
                           **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
            for member in members:
                if not (member.issym() or member.islnk()):
                    continue
                name = _inside(member.name)
                link = os.path.join(root, name)
                os.makedirs(os.path.dirname(link), exist_ok=True)
                if member.issym():
                    # A symbolic link's target is read from the folder the link lies in.
                    target = os.path.join(root, _inside(os.path.join(os.path.dirname(name), member.linkname)))
                else:
                    target = os.path.join(root, _inside(member.linkname))
                _make_link(target, link, member.issym())
        elif hasattr(tarfile, "data_filter"):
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
    elif sys.platform == "win32":
        if machine not in ("amd64", "x86_64"):
            raise SetupError("The engines have no Python runtime for %s on Windows so far." % platform.machine())
        key = "windows"
    elif machine in ("x86_64", "amd64"):
        key = "x86_64"
    elif machine in ("aarch64", "arm64"):
        key = "aarch64"
    else:
        raise SetupError("The Kokoro engine has no Python runtime for %s so far." % platform.machine())
    return RUNTIME[key]


def _runtime_python(home):
    """The interpreter of the unpacked runtime: python/bin/python3 on macOS and Linux, python/python.exe on Windows."""
    if sys.platform == "win32":
        return os.path.join(home, "python", "python.exe")
    return os.path.join(home, "python", "bin", "python3")


def _requirements():
    """The package list with the hashes of this platform's wheels."""
    if sys.platform == "darwin":
        return KOKORO_REQUIREMENTS
    if sys.platform == "win32":
        if not os.path.exists(KOKORO_REQUIREMENTS_WINDOWS):
            raise SetupError("The Windows package list is missing from this copy of Voice Companion.")
        return KOKORO_REQUIREMENTS_WINDOWS
    if not os.path.exists(KOKORO_REQUIREMENTS_LINUX):
        raise SetupError("The Linux package list is missing from this copy of Voice Companion.")
    return KOKORO_REQUIREMENTS_LINUX


def _kokoro_parts(voice=None):
    """The files a setup of Kokoro downloads: the model, its tokenizer and one voice (`voice`, an id with or without
    the engine's name; None: engines.first_voice), as [(path in the repository, entry)]. Raises SetupError for a
    voice that is not Kokoro's."""
    voice_id = (voice or engines.first_voice("kokoro")).split(":")[-1]
    files = kokoro_files()["files"]
    if "voices/%s.bin" % voice_id not in files:
        raise SetupError("Kokoro has no voice named %s. `vc voice catalogue kokoro` lists them." % voice_id)
    return [(path, entry) for path, entry in files.items()
            if not path.startswith("voices/") or path == "voices/%s.bin" % voice_id]


def kokoro_plan(voice=None):
    """What installing Kokoro with one voice (see _kokoro_parts) downloads: [(what, source, bytes), ...]."""
    parts = _kokoro_parts(voice)
    voice_id = (voice or engines.first_voice("kokoro")).split(":")[-1]
    return [
        ("Python %s runtime" % RUNTIME["version"], "github.com", _runtime()["size"]),
        ("speech packages", "pypi.org and github.com",
         KOKORO_PACKAGES_BYTES_WINDOWS if sys.platform == "win32" else KOKORO_PACKAGES_BYTES),
        ("Kokoro model and the voice %s" % engines.display_name(engines.find("kokoro:" + voice_id)),
         "huggingface.co", sum(entry["size"] for _path, entry in parts)),
    ]


def _glibc_version():
    try:
        text = os.confstr("CS_GNU_LIBC_VERSION") or ""  # "glibc 2.39"
        return tuple(int(part) for part in text.split()[-1].split(".")[:2])
    except (AttributeError, ValueError, OSError, IndexError):
        return None


def kokoro_supported():
    """Raise SetupError when this machine cannot run the engine."""
    if sys.platform == "win32":
        if platform.machine().lower() not in ("amd64", "x86_64"):
            raise SetupError("The Kokoro engine is packaged for 64-bit x86 Windows so far.")
        return
    if sys.platform == "linux":
        if platform.machine().lower() not in ("x86_64", "amd64", "aarch64", "arm64"):
            raise SetupError("The Kokoro engine is packaged for x86_64 and arm64 Linux so far.")
        glibc = _glibc_version()
        if glibc is not None and glibc < KOKORO_MIN_GLIBC:
            raise SetupError("The Kokoro engine needs glibc %d.%d or newer; this machine has %s." % (
                KOKORO_MIN_GLIBC + (("%d.%d" % glibc),)))
        return
    if sys.platform != "darwin":
        raise SetupError("The Kokoro engine is packaged for macOS, Linux and Windows so far.")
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


def install_kokoro(say=print, dry_run=False, voice=None):
    """Install the Kokoro engine with one voice: `voice`, or else its default for English (engines.first_voice).
    A reinstall keeps the voices the user had (engines.own). Raises SetupError with a message for the user."""
    name = "kokoro"
    home = engines.home(name)
    downloads = os.path.join(engines.ENGINES_DIR, "downloads")
    voice = "kokoro:" + (voice or engines.first_voice(name)).split(":")[-1]
    plan = kokoro_plan(voice)
    if not dry_run:
        kokoro_supported()
        _sound_ready()  # before anything is downloaded
    total = sum(size for _what, _source, size in plan)
    say("Kokoro is an open neural voice that runs on this machine. Setting it up downloads about %s:" % megabytes(total))
    for what, source, size in plan:
        say("  %-32s %7s  from %s" % (what, megabytes(size), source))
    say("It goes into %s and takes about 1 GB of disk." % home)
    say("Nothing outside %s changes." % state.VC_HOME)
    _say_terms(name, say, voice)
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
    keep = [row["id"].split(":", 1)[1] for row in engines.own(name)] if had else []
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
        python = _runtime_python(home)
        if not os.access(python, os.X_OK):
            raise SetupError("The Python runtime did not unpack as expected.")

        say("2/5  Speech packages")
        _run([python, "-m", "venv", os.path.join(home, "venv")], 300, "Making the environment")
        _run([engines.python(name), "-m", "pip", "install", "--isolated", "--quiet", "--disable-pip-version-check",
              "--cache-dir", os.path.join(downloads, "pip"),
              "--require-hashes", "--no-deps", "--only-binary", ":all:", "-r", _requirements()],
             1800, "Installing the speech packages")

        say("3/5  Model and voice")
        files = kokoro_files()
        base = "https://huggingface.co/%s/resolve/%s/" % (files["repository"], files["revision"])
        for path, entry in sorted(_kokoro_parts(voice), key=lambda item: -item[1]["size"]):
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
        result = _run([engines.python(name), engines.SERVER, "--engine", name, "--selftest",
                       "--voice", voice.split(":", 1)[1]], 600, "The engine's first test").strip()
        if not result.startswith("ok"):
            raise SetupError("The engine's first test did not make sound: %s" % result[:200])
    except SetupError as error:
        undo()
        raise SetupError(_kept(error, name, downloads, had))
    except (OSError, tarfile.TarError, ValueError) as error:
        undo()
        raise SetupError(_kept("Setup stopped: %s" % error, name, downloads, had))
    _keep_voices(kept, home, os.path.join("model", "voices"), [voice_id + ".bin" for voice_id in keep])
    state.write_json(engines.manifest_path(name), {
        "engine": name,
        "model": files["repository"],
        "revision": files["revision"],
        "python": RUNTIME["version"],
        "installed": int(time.time()),
        # the voices the user has (engines.own): the one this setup brought, and those a reinstall kept
        "voices": [voice.split(":", 1)[1]] + [voice_id for voice_id in keep if voice_id != voice.split(":", 1)[1]
                                              and os.path.exists(os.path.join(home, "model", "voices", voice_id + ".bin"))],
    })
    _remove_tree(kept)  # only now: the new engine is complete
    shutil.rmtree(downloads, ignore_errors=True)
    say("Kokoro is installed with the voice %s (%s, %d seconds)." % (
        engines.display_name(engines.find(voice)), result, time.time() - began))
    return 0


# --- Piper --------------------------------------------------------------------

def piper_files():
    with open(PIPER_FILES, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _piper_requirements():
    """The package list with the hashes of this platform's wheels."""
    if sys.platform == "darwin":
        return PIPER_REQUIREMENTS
    if sys.platform == "win32":
        if not os.path.exists(PIPER_REQUIREMENTS_WINDOWS):
            raise SetupError("The Windows package list is missing from this copy of Voice Companion.")
        return PIPER_REQUIREMENTS_WINDOWS
    if not os.path.exists(PIPER_REQUIREMENTS_LINUX):
        raise SetupError("The Linux package list is missing from this copy of Voice Companion.")
    return PIPER_REQUIREMENTS_LINUX


def piper_plan(voice=None, files=None):
    """What installing Piper with one voice downloads: [(what, source, bytes), ...]. `voice` is an id with or without
    the engine's name (None: engines.first_voice, Alba); `files` its files as catalogue.piper_files gives them, which
    a voice that is not pinned needs (the catalogue knows its size)."""
    from voice_companion.engines import catalogue
    voice = "piper:" + (voice or engines.first_voice("piper")).split(":")[-1]
    files = files if files is not None else catalogue.piper_files(voice.split(":", 1)[1])
    return [
        ("Python %s runtime" % RUNTIME["version"], "github.com", _runtime()["size"]),
        ("speech packages", "pypi.org", PIPER_PACKAGES_BYTES),
        ("the voice %s" % engines.display_name(engines.described(voice)), "huggingface.co",
         sum(size for _url, _file, size, _sha, _md5 in files)),
    ]


def piper_supported():
    """Raise SetupError when this machine cannot run the engine."""
    if sys.platform == "win32":
        if platform.machine().lower() not in ("amd64", "x86_64"):
            raise SetupError("The Piper engine is packaged for 64-bit x86 Windows so far.")
        return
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
    raise SetupError("The Piper engine is packaged for macOS, Linux and Windows so far.")


def _keep_voices(kept, home, folder="voices", names=None):
    """Move the voice files the engine had and the new one lacks into the new engine: setting an engine up again takes
    no voice of the user's away. `folder` is where the engine keeps them (Piper: voices, Kokoro: model/voices);
    `names`, the files to keep (None: every one)."""
    old = os.path.join(kept, folder)
    try:
        found = os.listdir(old)
    except OSError:
        return
    os.makedirs(os.path.join(home, folder), mode=0o700, exist_ok=True)
    for name in found:
        target = os.path.join(home, folder, name)
        if (names is None or name in names) and not os.path.exists(target):
            try:
                os.replace(os.path.join(old, name), target)
            except OSError:
                pass


def install_piper(say=print, dry_run=False, voice=None):
    """Install the Piper engine with one voice: `voice`, or else Alba (engines.first_voice). A reinstall keeps the
    voices the user had. Raises SetupError with a message for the user."""
    from voice_companion.engines import catalogue
    name = "piper"
    home = engines.home(name)
    downloads = os.path.join(engines.ENGINES_DIR, "downloads")
    voice = "piper:" + (voice or engines.first_voice(name)).split(":")[-1]
    try:
        files = catalogue.piper_files(voice.split(":", 1)[1])
    except catalogue.CatalogueError as error:
        raise SetupError(str(error))
    plan = piper_plan(voice, files)
    if not dry_run:
        piper_supported()
        _sound_ready()  # before anything is downloaded
    total = sum(size for _what, _source, size in plan)
    say("Piper is an open neural voice that runs on this machine. Setting it up downloads about %s:" % megabytes(total))
    for what, source, size in plan:
        say("  %-32s %7s  from %s" % (what, megabytes(size), source))
    say("It goes into %s and takes about 0.5 GB of disk." % home)
    say("Nothing outside %s changes." % state.VC_HOME)
    _say_terms(name, say, voice)
    if dry_run:
        return 0
    if _free_bytes(engines.ENGINES_DIR) < PIPER_DISK_BYTES:
        raise SetupError("There is not enough free disk space; about 0.6 GB is needed during setup.")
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
        python = _runtime_python(home)
        if not os.access(python, os.X_OK):
            raise SetupError("The Python runtime did not unpack as expected.")

        say("2/4  Speech packages")
        _run([python, "-m", "venv", os.path.join(home, "venv")], 300, "Making the environment")
        _run([engines.python(name), "-m", "pip", "install", "--isolated", "--quiet", "--disable-pip-version-check",
              "--cache-dir", os.path.join(downloads, "pip"),
              "--require-hashes", "--no-deps", "--only-binary", ":all:", "-r", _piper_requirements()],
             1800, "Installing the speech packages")

        say("3/4  Voice")
        voices = os.path.join(home, "voices")
        os.makedirs(voices, mode=0o700, exist_ok=True)
        title = engines.display_name(engines.described(voice))
        for url, file_name, size, sha256, md5 in files:
            cached = os.path.join(downloads, (sha256 or md5)[:16] + "-" + file_name)
            fetch(url, cached, sha256, size, say, title, md5=md5)
            _place(cached, os.path.join(voices, file_name))

        say("4/4  Trying it out")
        result = _run([engines.python(name), engines.SERVER, "--engine", name, "--selftest",
                       "--voice", voice.split(":", 1)[1]], 900, "The engine's first test").strip()
        if not result.startswith("ok"):
            raise SetupError("The engine's first test did not make sound: %s" % result[:200])
    except SetupError as error:
        undo()
        raise SetupError(_kept(error, name, downloads, had))
    except (OSError, tarfile.TarError, ValueError) as error:
        undo()
        raise SetupError(_kept("Setup stopped: %s" % error, name, downloads, had))
    pinned = piper_files()
    state.write_json(engines.manifest_path(name), {
        "engine": name,
        "model": pinned["repository"],
        "revision": pinned["revision"],
        "python": RUNTIME["version"],
        "installed": int(time.time()),
    })
    _keep_voices(kept, home)
    _remove_tree(kept)
    shutil.rmtree(downloads, ignore_errors=True)
    say("Piper is installed with the voice %s (%s, %d seconds)." % (title, result, time.time() - began))
    return 0


# --- eSpeak NG ----------------------------------------------------------------

def espeak_plan():
    """What installing eSpeak NG downloads: nothing; the program is a package."""
    return [("eSpeak NG, from your package manager", "this machine", 0)]


def espeak_supported():
    """Raise SetupError when this machine cannot use the engine."""
    if sys.platform == "win32":
        if not engines.espeak_binary():
            raise SetupError(
                "The eSpeak NG engine needs the espeak-ng program. Install it (for example with "
                "`winget install espeak-ng` or from the eSpeak NG releases), put it on PATH, then run this again.")
        return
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


def _engine_folder(folder, name=None):
    """True when `folder` is recognisably an engine's own: it holds the record that an engine (`name`, when given) is
    installed there, or the Python runtime the installer unpacks into it. Only such a folder is deleted through a link."""
    if not os.path.isdir(folder):
        return False
    engine = state.read_json(os.path.join(folder, "installed.json")).get("engine")
    if engine and (name is None or engine == name):
        return True
    return os.path.lexists(os.path.join(folder, "python", "bin", "python3")) or os.path.lexists(
        os.path.join(folder, "python", "python.exe"))


def _remove_tree(path, follow=None):
    """Delete a folder, or a file. A link is taken away itself; the folder it leads to goes too only when it is an
    engine's own, as an engine moved to another disk is: with `follow` None as _engine_folder judges it now, else as
    `follow` says, judged before the record that is the sign was deleted. Whatever else a link leads to stays. True
    when the path is gone; a link to a folder that was to go and could not stays, so that what is left can be found."""
    if os.path.islink(path):
        target = os.path.realpath(path)
        if _engine_folder(target) if follow is None else follow:
            shutil.rmtree(target, ignore_errors=True)
            if os.path.lexists(target):
                return False
        _unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    else:
        _unlink(path)
    return not os.path.lexists(path)


def disk_bytes(path, follow=False):
    """The disk space the files under `path` take, 0 when it is not there; a file with two names (a hard link) counts
    once. A link counts as the folder it leads to only with `follow`; else as nothing, since the link alone would go."""
    if os.path.islink(path) and not follow:
        return 0
    target = os.path.realpath(path)
    if not os.path.isdir(target):
        try:
            return _taken(os.lstat(target)) if os.path.lexists(path) else 0
        except OSError:
            return 0
    total, seen = 0, set()
    for folder, _folders, files in os.walk(target):
        for name in files:
            try:
                info = os.lstat(os.path.join(folder, name))
            except OSError:
                continue
            if info.st_nlink > 1:
                if (info.st_dev, info.st_ino) in seen:
                    continue
                seen.add((info.st_dev, info.st_ino))
            total += _taken(info)
    return total


def _taken(info):
    blocks = getattr(info, "st_blocks", None)
    return blocks * 512 if blocks is not None else info.st_size


def space(count):
    """An amount of disk as a person says it: "1.1 GB", "431 MB", "less than 1 MB"."""
    if count >= 1e9:
        return "%.1f GB" % (count / 1e9)
    if count >= 1e6:
        return megabytes(count)
    return "less than 1 MB"


def _what_goes(name):
    """What removing an engine deletes, judged before anything goes: [(path, follow, bytes)] for each path that is there.

    The paths are its folder (its Python runtime, its packages, its model and voices, the record that it is installed)
    and, where a setup left them, the engine a reinstall had set aside (NAME.before), what a failed setup downloaded
    (the shared `downloads`) and its log. `follow` is true only for the engine's folder when it is a link to a folder
    that is recognisably this engine's own (_engine_folder), as when the engine was moved to another disk: that folder
    goes too. Any other link is taken away alone and what it leads to stays, counted as no disk freed. Nothing here
    knows whether a setup of another engine is using `downloads` right now: no setup leaves a record that it runs.
    """
    home = engines.home(name)
    found = []
    for path in (home, home + ".before", os.path.join(engines.ENGINES_DIR, "downloads"), engines.log_path(name)):
        if os.path.lexists(path):
            follow = path == home and os.path.islink(path) and _engine_folder(os.path.realpath(path), name)
            found.append((path, follow, disk_bytes(path, follow)))
    return found


def removal_bytes(name):
    """The disk that removing an engine frees (see _what_goes): what a menu's question says."""
    return sum(size for _path, _follow, size in _what_goes(name))


def _end_its_reading(name):
    """End the reading that sounds in a voice of this engine now, as a front end ends a reading of its own.

    The engine's server says whether it is speaking. Only one controller has the voice at a time, so the one
    that plays is the one it speaks for; that reading is sent `end` (controller.end), which stops its sound at once
    and leaves it as a skip does, and what waits there goes on. Nothing is read in a stand-in voice, and nothing is
    noted as a failure, as it would be if the server went first. Return how many readings were ended.
    """
    try:
        speaking = engines.request(name, {"cmd": "status"}, timeout=1.0).get("speaking")
    except (OSError, ValueError):
        return 0
    if not speaking:
        return 0
    from voice_companion import client
    ended = 0
    for key in client.live_sessions():
        try:
            answer = client.command(key, "status")
            current = answer.get("current") or {}
            if answer.get("playing") and current.get("id"):
                ended += bool(client.command(key, "end", readings=[current["id"]]).get("ok"))
        except (OSError, ValueError, AttributeError):
            continue
    return ended


def _forget_voices(name, only=None):
    """Set back to auto the settings that name a voice of this engine (with `only`, that one voice): `voice`,
    `voices.LANG` and `others_voices.LANG`. Return their names, as `vc config` shows them (`voice.es`,
    `others_voice.en`)."""
    config = state.load_config()
    changes, named = {}, []

    def names(voice):
        return engines.split(voice)[0] == name and (only is None or (voice or "").strip() == only)

    if names(config.get("voice")):
        changes["voice"] = "auto"
        named.append("voice")
    for key, word in (("voices", "voice."), ("others_voices", "others_voice.")):
        chosen = dict(config.get(key) or {})
        kept = {language: voice for language, voice in chosen.items() if not names(voice)}
        if kept != chosen:
            changes[key] = kept
            named += [word + language for language in sorted(set(chosen) - set(kept))]
    if changes:
        state.save_config(changes)
    return named


def remove(name, say=print, dry_run=False):
    """Remove an engine: what it is made of, its server, and the settings that name its voices (`vc setup NAME --remove`).

    What goes is judged first (_what_goes): a link is followed only to the engine's own folder. Then, in this order,
    so that nothing starts it again while it goes and no reading fails on the way:
    1. the record that it is installed goes, so a sentence read from now on gets the voice that `auto` gives;
    2. the reading that sounds in one of its voices ends, as a reading of a front end ends (_end_its_reading);
    3. its server is stopped, that one only (engines.stop);
    4. its folders go, and with them the disk they took; a link that is not followed is taken away alone, and the
       path of what it leads to is said, for the user to delete if they wish;
    5. `voice`, `voices.LANG` and `others_voices.LANG` that name one of its voices are set back to auto.
    It says what it did and how much disk it freed. 0 when it is gone, or was never there; 1, with a sentence that
    says what to do, when something of it could not be deleted.
    """
    title = engines.ENGINES[name]["title"]
    home = engines.home(name)
    found = _what_goes(name)
    freed = sum(size for _path, _follow, size in found)
    links = [(path, os.path.realpath(path)) for path, follow, _size in found if os.path.islink(path) and not follow]
    deleted = ["%s and the folder it led to, %s" % (path, os.path.realpath(path)) if follow else path
               for path, follow, _size in found if follow or not os.path.islink(path)]
    if dry_run:
        if found:
            say("Would stop the %s server, delete %s (%s) and set back to auto the settings that name its voices."
                % (title, _listed(deleted), space(freed)) if deleted else
                "Would stop the %s server and set back to auto the settings that name its voices." % title)
            for link, target in links:
                say("Would take away the link %s, and keep what it leads to, %s." % (link, target))
        else:
            say("%s is not installed." % title)
        return 0
    installed = os.path.lexists(home)
    if installed:
        if not os.path.islink(home) or any(follow for path, follow, _size in found if path == home):
            _unlink(engines.manifest_path(name))  # never in a folder that is not the engine's own
        if _end_its_reading(name):
            say("The reading in a %s voice ended." % title)
        stopped = engines.stop(name)
        if stopped:
            say("Stopped the %s server." % title)
        elif stopped is False:
            say("The %s server did not stop; the disk it takes is freed when it ends." % title)
    left = []
    for path, follow, _size in found:
        if not _remove_tree(path, follow=follow):
            left.append(os.path.realpath(path) if follow and os.path.islink(path) else path)
    named = _forget_voices(name)
    if left:
        say("%s could not be removed completely: %s is still there. Delete it by hand, then run `vc setup %s "
            "--remove` again." % (title, left[0], name))
        return 1
    if installed:
        say("Removed %s and freed %s: deleted %s." % (title, space(freed), _listed(deleted)) if deleted else
            "Removed %s." % title)
    else:
        say("%s is not installed." % title)
        if deleted:
            say("Deleted what a setup of it had left, %s: %s." % (space(freed), _listed(deleted)))
    for link, target in links:
        if link == home:
            say("Took away the link %s. The folder it led to, %s, is not recognisably %s's own, so it stays: delete "
                "it yourself if you no longer need it." % (link, target, title))
        else:
            say("Took away the link %s; what it led to, %s, stays." % (link, target))
    if named:
        say("These settings named its voices and are auto again: %s." % ", ".join(named))
    return 0


# --- one voice at a time ------------------------------------------------------------

class Cancelled(SetupError):
    """The user stopped a download (`vc voice add` was asked to end): what was half-downloaded is deleted."""


def _voice_downloads(voice):
    """What adding one voice to its installed engine downloads, and where each file goes:
    [(url, file name, size, sha256 or None, md5 or None)], the folder. Piper: the model and its settings (see
    catalogue.piper_files); Kokoro: the voice's file, pinned in kokoro-files.json. Raises SetupError."""
    from voice_companion.engines import catalogue
    name, voice_id = engines.split(voice)
    if name == "piper":
        try:
            files = catalogue.piper_files(voice_id)
        except catalogue.CatalogueError as error:
            raise SetupError(str(error))
        return sorted(files, key=lambda part: not part[1].endswith(".json")), os.path.join(engines.home(name), "voices")
    if name == "kokoro":
        pinned = kokoro_files()
        entry = pinned["files"].get("voices/%s.bin" % voice_id)
        if entry is None:
            raise SetupError("Kokoro has no voice named %s. `vc voice catalogue kokoro` lists them." % voice_id)
        base = "https://huggingface.co/%s/resolve/%s/" % (pinned["repository"], pinned["revision"])
        return ([(base + "voices/%s.bin" % voice_id, voice_id + ".bin", entry["size"], entry["sha256"], None)],
                os.path.join(engines.home(name), "model", "voices"))
    raise SetupError("%s is not a voice of Kokoro or Piper." % voice)


def voice_bytes(voice):
    """What downloading one voice takes, in bytes (its files only). Raises SetupError."""
    files, _folder = _voice_downloads(voice)
    return sum(size for _url, _file, size, _sha, _md5 in files)


def _keep_record(add=(), drop=()):
    """Write Kokoro's record of the voices the user has (engines.own): what it lists now, with `add` and without
    `drop`. An engine installed before the record was kept gets one, from the voices it keeps listing."""
    record = engines.kokoro_record()
    if record is None:
        record = [row["id"].split(":", 1)[1] for row in engines.own("kokoro")]
    record = [voice_id for voice_id in record if voice_id not in drop] + [voice_id for voice_id in add
                                                                          if voice_id not in record]
    state.write_json(engines.manifest_path("kokoro"), dict(engines.manifest("kokoro"), voices=record))


def add_voice(voice, say=print, dry_run=False):
    """`vc voice add ID` for an installed engine: download that one voice, its files only, each checked by its size and
    digest before it is used, and put them in place once all of them are here (Piper's settings before its model, so
    that no model is there without them). The engine stays as it is, and so does every voice it had; a server that
    runs reads the new voice the first time it is asked for it. Kokoro's record of the user's voices gets it.

    The progress lines are setup's: "      NAME: 45% of 114 MB" for each twentieth of a file of a megabyte or more.
    Cancelled (from a signal the caller turns into it) deletes what was half-downloaded. Raises SetupError."""
    name, voice_id = engines.split(voice)
    title = engines.display_name(engines.described(voice))
    shown = engines.label(voice)
    files, folder = _voice_downloads(voice)
    if engines.downloaded(voice):
        if name == "kokoro" and not engines.has(voice):
            if not dry_run:
                _keep_record(add=[voice_id])
            say("%s was already on this machine: it is now one of your voices." % shown)
        else:
            say("%s is already one of your voices." % shown)
        return 0
    total = sum(size for _url, _file, size, _sha, _md5 in files)
    say("Adding %s: about %s from huggingface.co." % (shown, megabytes(total) if total >= 1e6 else "1 MB"))
    say("  " + engines.voice_part(voice)["line"])
    if dry_run:
        return 0
    downloads = os.path.join(engines.ENGINES_DIR, "downloads", "voice")
    try:
        fetched = [(fetch(url, os.path.join(downloads, (sha256 or md5)[:16] + "-" + file_name), sha256, size, say,
                          title, md5=md5, steps=20, least=CHUNK), file_name)
                   for url, file_name, size, sha256, md5 in files]
        os.makedirs(folder, mode=0o700, exist_ok=True)
        for cached, file_name in fetched:
            os.replace(cached, os.path.join(folder, file_name))
        if name == "kokoro":
            _keep_record(add=[voice_id])
    except OSError as error:
        raise SetupError("Adding %s stopped: %s. The voices you had are unchanged." % (shown, error))
    finally:
        shutil.rmtree(downloads, ignore_errors=True)
    say("Added %s." % shown)
    return 0


def remove_voice(voice, say=print, dry_run=False):
    """`vc voice remove ID`: delete one voice's files, take it from Kokoro's record, and set back to auto every setting
    that names it (`voice`, `voices.LANG`, `others_voices.LANG`). The engine stays, also when this was its last voice:
    `vc setup NAME --remove` removes the engine. 0 when the voice is gone or was not here; 1 when a file of it could
    not be deleted."""
    name, voice_id = engines.split(voice)
    shown = engines.label(voice)
    path = engines.voice_file(voice)
    present = [found for found in (path, path + ".json" if name == "piper" else None) if found and os.path.lexists(found)]
    recorded = name == "kokoro" and engines.has(voice)
    if not present and not recorded:
        say("%s is not one of your voices." % shown)
        return 0
    freed = sum(disk_bytes(found) for found in present)
    if dry_run:
        say("Would delete %s (%s) and set back to auto the settings that name it." % (shown, space(freed)))
        return 0
    if name == "kokoro":
        _keep_record(drop=[voice_id])
    for found in present:
        _unlink(found)
    named = _forget_voices(name, voice)
    left = [found for found in present if os.path.lexists(found)]
    if left:
        say("%s could not be removed completely: %s is still there. Delete it by hand." % (shown, left[0]))
        return 1
    say("Removed %s and freed %s." % (shown, space(freed)))
    if named:
        say("These settings named it and are auto again: %s." % ", ".join(named))
    if engines.installed(name) and not engines.own(name):
        say("%s has no voice now, and stays installed: `vc voice add` adds one, `vc setup %s --remove` removes it."
            % (engines.ENGINES[name]["title"], name))
    return 0


def _listed(words):
    """The words as "A", "A and B" or "A, B and C"."""
    return " and ".join(filter(None, [", ".join(words[:-1]), words[-1]])) if words else ""
