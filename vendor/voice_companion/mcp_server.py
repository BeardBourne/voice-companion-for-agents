#!/usr/bin/env python3
"""The speak tool: a Model Context Protocol server through which an agent speaks.

Voice Companion's hooks read the agent's replies by themselves, so the tool is
called only when asked: by Brief, the mode in which the Stop hook asks the agent
once per turn for a spoken version of its reply, or by the user. It never asks
to be called after every reply; that standing order read each reply twice in
the sessions where a hook reads them too, and it went with the Chat tab's setup.

The same server has the unlock tool, for a front end that holds the agent's tools
until the user confirms a request, as the plugin's Confirm does. The agent calls
it with its reading of the user's answer, "go" or "drop", when the front end asks
it to. The tool only answers: the front end sees the call before it runs, and
lets the agent's tools run again. It is here so that no second server is needed,
and it names no host and none of the rules by which a front end holds a request.

It gives no instructions when a client connects. What a server says then goes
into the system prompt of every session that has it, and the plugin declares
this server in every session, also in Read mode, where the agent is told
nothing. When to call the tool is in its own description, which an agent reads
only once it loads the tool.

It speaks the protocol's stdio form: one JSON-RPC message per line on
standard input, answers on standard output. Standard library only.
Run it with `vc mcp`.
"""
import json
import sys

from voice_companion import __version__
from voice_companion import say

NAME = "voice-companion"
# Versions of the protocol whose tool calls this server speaks. The client
# names one; we answer with it when we know it, else with our newest.
PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18")
TOOLS = [
    {
        "name": "speak",
        "title": "Speak",
        "description": (
            "Read text aloud to the user on their Mac through Voice Companion. Call it only when the user "
            "or Voice Companion asks you to, with plain sentences in the language of your reply: no code, "
            "paths, URLs, lists or tables. It returns at once while the speech plays."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "What to say aloud."},
                "interrupt": {
                    "type": "boolean",
                    "description": "Stop what is being read and say this at once. Default false: it waits its turn.",
                },
            },
            "required": ["text"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False,
                        "openWorldHint": False},
    },
    {
        "name": "stop_speaking",
        "title": "Stop speaking",
        "description": "Stop Voice Companion's speech at once, for example when the user asks for quiet.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True,
                        "openWorldHint": False},
    },
    {
        "name": "unlock",
        "title": "Unlock",
        "description": (
            "Pass on the user's answer to a request of theirs that waits for their confirmation, so that your "
            "tools run again. Call it only when Voice Companion asks you to: with go when the user wants the "
            "request carried out, or drop when they do not. It returns at once."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "answer": {
                    "type": "string",
                    "enum": ["go", "drop"],
                    "description": "go to carry the request out, drop to do nothing for it.",
                },
            },
            "required": ["answer"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True,
                        "openWorldHint": False},
    },
]
MAX_TEXT = 20000
# What the agent reads once the voice has its text. Brief asks for the spoken version and nothing else, and a
# result that tells what was read (how many characters, which voice) drew a comment on screen after the call
# in every trial run, often the reply's opening words again. So it says that the exchange is over, as a plain
# statement: an order in a tool's result can read as an injection and draw a comment of its own, and the user
# may have asked for the reading in the middle of other work, which must go on.
DONE = "Done: Voice Companion has the text. Nothing more is needed for it."
# What the agent reads once it passed on the user's answer: plain statements, as DONE is. The front end acted on the
# call before the tool ran, so the answer only says what comes next, the request carried out or dropped.
UNLOCKED = {"go": "Done: the request goes ahead.", "drop": "Done: the request is dropped."}


def _result(text, error=False):
    return {"content": [{"type": "text", "text": text}], "isError": bool(error)}


def call_tool(name, arguments):
    arguments = arguments if isinstance(arguments, dict) else {}
    if name == "speak":
        text = arguments.get("text")
        if not isinstance(text, str) or not text.strip():
            return _result("Give the text to say in `text`.", error=True)
        # An agent called the tool: the state names the reading by its session, as it names a reply.
        ok, message = say.read_aloud(text[:MAX_TEXT], now=bool(arguments.get("interrupt")), kind="final", by="agent")
        return _result(DONE if ok else message, error=not ok)
    if name == "stop_speaking":
        return _result("Stopped." if say.stop() else "Nothing was being read.")
    if name == "unlock":
        answer = arguments.get("answer")
        if answer not in UNLOCKED:
            return _result('Give the answer as "go" or "drop".', error=True)
        return _result(UNLOCKED[answer])
    return None


def handle(message):
    """Answer one JSON-RPC message. Return the reply, or None for a notification."""
    if not isinstance(message, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    method, identifier = message.get("method"), message.get("id")
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    if identifier is None:
        return None  # a notification, such as notifications/initialized
    if not isinstance(method, str):
        return {"jsonrpc": "2.0", "id": identifier, "error": {"code": -32600, "message": "Invalid request"}}

    def reply(result):
        return {"jsonrpc": "2.0", "id": identifier, "result": result}

    def fail(code, text):
        return {"jsonrpc": "2.0", "id": identifier, "error": {"code": code, "message": text}}

    if method == "initialize":
        asked = params.get("protocolVersion")
        return reply({
            "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[-1],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": NAME, "title": "Voice Companion", "version": __version__},
        })
    if method == "ping":
        return reply({})
    if method == "tools/list":
        return reply({"tools": TOOLS})
    if method == "tools/call":
        try:
            result = call_tool(params.get("name"), params.get("arguments"))
        except Exception as error:  # a tool error is a result, not a protocol failure
            result = _result("Voice Companion failed: %s" % error, error=True)
        if result is None:
            return fail(-32602, "Unknown tool: %s" % params.get("name"))
        return reply(result)
    return fail(-32601, "Method not found: %s" % method)


def serve(source=None, sink=None):
    source = source or sys.stdin
    sink = sink or sys.stdout
    for line in source:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            answer = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            if isinstance(message, list):  # a batch, allowed by older protocol versions
                answers = [item for item in (handle(part) for part in message) if item is not None]
                answer = answers or None
            else:
                answer = handle(message)
        if answer is not None:
            sink.write(json.dumps(answer, ensure_ascii=False) + "\n")
            sink.flush()
    return 0
