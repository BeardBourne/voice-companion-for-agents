#!/usr/bin/env python3
"""A macOS Quick Action that reads the selected text in any app.

A Quick Action is a small Automator workflow in ~/Library/Services. macOS then
lists it in every app's Services menu and under Keyboard Shortcuts, where the
user can give it a key. Ours passes the selection to `vc say --now`.

It reaches anywhere text can be selected: a message, a web page, a document.
It runs the shared `vc` command (see state.py), so whichever copy of the
engine answers that command answers the Quick Action too.
"""
import os
import plistlib
import shutil
import subprocess
import uuid

from voice_companion import state

NAME = "Read with Voice Companion"
SERVICES_DIR = os.environ.get("VC_SERVICES_DIR") or os.path.expanduser("~/Library/Services")
ACTION = "/System/Library/Automator/Run Shell Script.action"
PBS = "/System/Library/CoreServices/pbs"


def path():
    return os.path.join(SERVICES_DIR, NAME + ".workflow")


def installed():
    return os.path.isdir(path())


def command():
    """What the Quick Action runs. The selected text arrives on standard input."""
    import shlex
    return "%s say --now" % shlex.quote(state.CLI_SHIM)


def _document(script):
    arguments = {}
    defaults = (("inputMethod", 0), ("CheckedForUserDefaultShell", False), ("source", ""),
                ("COMMAND_STRING", ""), ("shell", "/bin/sh"))
    for index, (name, default) in enumerate(defaults):
        arguments[str(index)] = {"default value": default, "name": name, "required": "0",
                                 "type": "0", "uuid": str(index)}
    action = {
        "AMAccepts": {"Container": "List", "Optional": True, "Types": ["com.apple.cocoa.string"]},
        "AMActionVersion": "2.0.3",
        "AMApplication": ["Automator"],
        "AMParameterProperties": {name: {} for name, _default in defaults},
        "AMProvides": {"Container": "List", "Types": ["com.apple.cocoa.string"]},
        "ActionBundlePath": ACTION,
        "ActionName": "Run Shell Script",
        "ActionParameters": {
            "COMMAND_STRING": script,
            "CheckedForUserDefaultShell": True,
            "inputMethod": 0,  # the selection goes to standard input, never onto a command line
            "shell": "/bin/sh",
            "source": "",
        },
        "BundleIdentifier": "com.apple.RunShellScript",
        "CFBundleVersion": "2.0.3",
        "CanShowSelectedItemsWhenRun": False,
        "CanShowWhenRun": True,
        "Category": ["AMCategoryUtilities"],
        "Class Name": "RunShellScriptAction",
        "InputUUID": str(uuid.uuid4()).upper(),
        "Keywords": ["Shell", "Script", "Command", "Run", "Unix"],
        "OutputUUID": str(uuid.uuid4()).upper(),
        "UUID": str(uuid.uuid4()).upper(),
        "UnlocalizedApplications": ["Automator"],
        "arguments": arguments,
        "isViewVisible": 1,
    }
    return {
        "AMApplicationBuild": "534",
        "AMApplicationVersion": "2.10",
        "AMDocumentVersion": "2",
        "actions": [{"action": action, "isViewVisible": 1}],
        "connectors": {},
        "workflowMetaData": {
            "applicationBundleIDsByPath": {},
            "applicationPaths": [],
            "inputTypeIdentifier": "com.apple.Automator.text",
            "outputTypeIdentifier": "com.apple.Automator.nothing",
            "presentationMode": 11,
            "processesInput": False,
            "serviceInputTypeIdentifier": "com.apple.Automator.text",
            "serviceOutputTypeIdentifier": "com.apple.Automator.nothing",
            "serviceProcessesInput": False,
            "systemImageName": "NSActionTemplate",
            "useAutomaticInputType": False,
            "workflowTypeIdentifier": "com.apple.Automator.servicesMenu",
        },
    }


def _info():
    return {
        "NSServices": [{
            "NSBackgroundColorName": "background",
            "NSIconName": "NSActionTemplate",
            "NSMenuItem": {"default": NAME},
            "NSMessage": "runWorkflowAsService",
            "NSSendTypes": ["public.utf8-plain-text"],
        }],
    }


def build(folder, script=None):
    """Write the workflow bundle into `folder` and return its path."""
    bundle = os.path.join(folder, NAME + ".workflow")
    contents = os.path.join(bundle, "Contents")
    shutil.rmtree(bundle, ignore_errors=True)
    os.makedirs(contents)
    with open(os.path.join(contents, "Info.plist"), "wb") as handle:
        plistlib.dump(_info(), handle)
    with open(os.path.join(contents, "document.wflow"), "wb") as handle:
        plistlib.dump(_document(script or command()), handle)
    return bundle


def _refresh():
    """Ask macOS to read the Services folder again.

    Only for the user's own Services folder. With VC_SERVICES_DIR set, the
    folder is somewhere else (a test, a trial) and macOS has nothing to read.
    """
    if os.environ.get("VC_SERVICES_DIR"):
        return
    if os.access(PBS, os.X_OK):
        try:
            subprocess.run([PBS, "-update"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=20)
        except (OSError, subprocess.SubprocessError):
            pass


def install():
    os.makedirs(SERVICES_DIR, exist_ok=True)
    state.ensure_cli_shim()
    bundle = build(SERVICES_DIR)
    _refresh()
    return bundle


def remove():
    if not installed():
        return False
    shutil.rmtree(path(), ignore_errors=True)
    _refresh()
    return True
