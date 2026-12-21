#!/usr/bin/env python3
"""Pin a copy of the engine inside this plugin, or check that the pinned copy is untouched.

The plugin carries its own copy of the Voice Companion engine in vendor/. A
plugin manager installs exactly one repository, so the engine cannot be a
dependency: it is copied in, at a commit, by this script. Nobody edits the
copy. It has two parts:

  vendor/voice_companion/  the engine package
  vendor/bin/, native/     the launchers and the media-key app it needs
  vendor/LICENSE           its license
  vendor/ENGINE.json       the record: which engine commit, and a SHA-256 over
                           every copied file

  scripts/release_engine.py ../voice-companion-engine
      Copy the engine at the commit its checkout has, replace vendor/, and
      write the record. Only what is committed is copied.

  scripts/release_engine.py --check
      Check that vendor/ is exactly what the record says. Nothing is written.
      A test runs this.

  scripts/release_engine.py --check ../voice-companion-engine
      The same, and also check that the record's commit is in that checkout and
      holds exactly these files. Says how far the engine has moved on since.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR = os.path.join(ROOT, "vendor")
RECORD = "ENGINE.json"
# What is taken from the engine's repository, and nothing else.
PARTS = ("voice_companion", "bin", "native", "LICENSE")
IGNORED_DIRS = ("__pycache__",)
IGNORED_FILES = (".DS_Store", RECORD)


class Problem(Exception):
    """Something to tell the person who ran the script, and stop."""


def files_of(folder):
    """Relative paths of the files that count, in a fixed order."""
    found = []
    for base, dirs, names in os.walk(folder):
        dirs[:] = sorted(name for name in dirs if name not in IGNORED_DIRS)
        for name in names:
            if name in IGNORED_FILES or name.endswith((".pyc", ".pyo")):
                continue
            found.append(os.path.relpath(os.path.join(base, name), folder).replace(os.sep, "/"))
    return sorted(found)


def digest(folder, executables=None):
    """(SHA-256 over the files and whether each can be run, number of files).

    Each file contributes its path, one letter for the executable bit and the
    SHA-256 of its bytes, so a renamed, added, removed, changed or newly
    executable file all change the result.

    On Windows there is no executable bit in the file system, and os.access says every file can run. There
    the names in `executables` are the ones git records as executable; elsewhere the file system says.
    """
    total = hashlib.sha256()
    names = files_of(folder)
    for name in names:
        path = os.path.join(folder, *name.split("/"))
        with open(path, "rb") as handle:
            content = hashlib.sha256(handle.read()).hexdigest()
        if executables is not None:
            runnable = name in executables
        else:
            runnable = os.access(path, os.X_OK)
        mode = "x" if runnable else "-"
        total.update(("%s\0%s\0%s\n" % (name, mode, content)).encode("utf-8"))
    return total.hexdigest(), len(names)


def executable_files(checkout, commit):
    """The files at the top of the engine's parts that git records as executable."""
    raw = git(checkout, "ls-tree", "-r", "-z", commit, *PARTS, binary=True)
    found = set()
    for entry in raw.split(b"\0"):
        if not entry or b"\t" not in entry:
            continue
        meta, name = entry.split(b"\t", 1)
        if meta.split(b" ")[0] == b"100755":
            found.add(name.decode("utf-8", "replace"))
    return found


def checked_in_executables():
    """The files of vendor/ that this checkout's git records as executable, as paths inside vendor/.

    A record pinned on a Mac or Linux has no list of executables, since the file system says there; on Windows,
    where it cannot, the index of this checkout does.
    """
    try:
        raw = git(ROOT, "ls-files", "-s", "-z", "--", "vendor", binary=True)
    except Problem:
        return set()
    found = set()
    for entry in raw.split(b"\0"):
        if not entry or b"\t" not in entry:
            continue
        meta, name = entry.split(b"\t", 1)
        name = name.decode("utf-8", "replace")
        if meta.split(b" ")[0] == b"100755" and name.startswith("vendor/"):
            found.add(name[len("vendor/"):])
    return found


def git(checkout, *args, binary=False):
    try:
        done = subprocess.run(["git", "-C", checkout] + list(args), capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as error:
        raise Problem("git failed: %s" % error)
    if done.returncode != 0:
        raise Problem("git %s failed in %s: %s" % (args[0], checkout, done.stderr.decode("utf-8", "replace").strip()))
    return done.stdout if binary else done.stdout.decode("utf-8", "replace").strip()


def export(checkout, commit, into):
    """Put the parts of the engine at `commit` into the folder `into`."""
    # The archive is the engine's bytes as the engine keeps them (the .cmd files CRLF by its own attributes,
    # everything else LF), whatever this machine's core.autocrlf says: ENGINE.json's SHA-256 is over these bytes.
    archive = git(checkout, "-c", "core.autocrlf=false", "archive", "--format=tar", commit, *PARTS, binary=True)
    done = subprocess.run(["tar", "-x", "-C", into], input=archive, capture_output=True, timeout=120)
    if done.returncode != 0:
        raise Problem("could not unpack the engine: %s" % done.stderr.decode("utf-8", "replace").strip())


def read_fact(folder, relative, pattern, what):
    """A value from a file of the engine, found without importing it."""
    try:
        with open(os.path.join(folder, *relative.split("/")), encoding="utf-8") as handle:
            found = re.search(pattern, handle.read(), re.M)
    except OSError as error:
        raise Problem("%s: %s" % (relative, error))
    if not found:
        raise Problem("%s has no %s" % (relative, what))
    return found.group(1)


def facts(folder):
    return {
        "version": read_fact(folder, "voice_companion/__init__.py", r'^__version__ = "([^"]+)"', "__version__"),
        "protocol": int(read_fact(folder, "voice_companion/protocol.py", r"^CONTROL = (\d+)", "CONTROL")),
    }


def load_record():
    try:
        with open(os.path.join(VENDOR, RECORD), encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError) as error:
        raise Problem("vendor/%s cannot be read: %s" % (RECORD, error))
    if not isinstance(record, dict):
        raise Problem("vendor/%s is not a record" % RECORD)
    return record


def release(checkout):
    commit = git(checkout, "rev-parse", "HEAD")
    if git(checkout, "status", "--porcelain"):
        print("Note: %s has uncommitted changes. They are not copied; the commit is." % checkout)
    with tempfile.TemporaryDirectory() as staging:
        export(checkout, commit, staging)
        for part in PARTS:
            if not os.path.exists(os.path.join(staging, part)):
                raise Problem("%s has no %s at %s" % (checkout, part, commit[:12]))
        found = facts(staging)
        executables = executable_files(checkout, commit) if os.name == "nt" else None
        sha, count = digest(staging, executables)
        record = {"engine": "voice-companion-engine", "commit": commit, "version": found["version"],
                  "protocol": found["protocol"], "files": count, "sha256": sha}
        if executables is not None:
            record["executables"] = sorted(executables)
        shutil.rmtree(VENDOR, ignore_errors=True)
        os.makedirs(VENDOR)
        for part in PARTS:
            source = os.path.join(staging, part)
            target = os.path.join(VENDOR, part)
            if os.path.isdir(source):
                shutil.copytree(source, target, symlinks=True)
            else:
                shutil.copy2(source, target)
    with open(os.path.join(VENDOR, RECORD), "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\n")
    print("Pinned the engine %s at %s: protocol %d, %d files." % (record["version"], commit[:12], record["protocol"], count))
    return 0


def check(checkout=None):
    record = load_record()
    for key in ("engine", "commit", "version", "protocol", "files", "sha256"):
        if key not in record:
            raise Problem("vendor/%s has no %s" % (RECORD, key))
    if not re.fullmatch(r"[0-9a-f]{40}", str(record["commit"])):
        raise Problem("the commit in vendor/%s is not a full commit id" % RECORD)
    executables = None
    if os.name == "nt":
        listed = record.get("executables")
        executables = {str(name) for name in listed} if isinstance(listed, list) else checked_in_executables()
    sha, count = digest(VENDOR, executables)
    if sha != record["sha256"] or count != record["files"]:
        raise Problem(
            "vendor/ is not what vendor/%s says: it holds %d files with SHA-256 %s..., the record names %d with %s... "
            "Do not edit the copy; change the engine and run scripts/release_engine.py again."
            % (RECORD, count, sha[:12], record["files"], str(record["sha256"])[:12]))
    found = facts(VENDOR)
    if found["version"] != record["version"] or found["protocol"] != record["protocol"]:
        raise Problem("the record names version %s and protocol %s, the copy is %s and %s"
                      % (record["version"], record["protocol"], found["version"], found["protocol"]))
    print("vendor/ matches its record: engine %s at %s, protocol %d, %d files."
          % (record["version"], record["commit"][:12], record["protocol"], count))
    if checkout:
        git(checkout, "cat-file", "-e", record["commit"] + "^{commit}")
        with tempfile.TemporaryDirectory() as staging:
            export(checkout, record["commit"], staging)
            again, _ = digest(staging, executables)
        if again != record["sha256"]:
            raise Problem("the engine at %s does not hold these files" % record["commit"][:12])
        ahead = git(checkout, "rev-list", "--count", record["commit"] + "..HEAD")
        print("That commit is in %s and holds exactly these files. The engine is %s commits further on."
              % (checkout, ahead))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("engine", nargs="?", help="a checkout of the engine, voice-companion-engine")
    parser.add_argument("--check", action="store_true", help="check vendor/ against its record; write nothing")
    args = parser.parse_args()
    try:
        if args.check:
            return check(args.engine)
        if not args.engine:
            parser.error("name the engine checkout to copy, or use --check")
        return release(args.engine)
    except Problem as problem:
        print("release_engine: %s" % problem, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
