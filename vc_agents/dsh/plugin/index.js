// Voice Companion in DeepSeek Harness: tells Voice Companion what happens in the harness's sessions.
//
// DeepSeek Harness runs no hook commands of its own, so this small plug-in stands in for them. It listens to the
// harness's events and hands each one that matters to Voice Companion's hook (`hook` in this plug-in's config, the
// launcher `vc dsh install` writes), as JSON on its standard input, in the shape Codex gives its hooks:
//
//   SessionStart        a session's first prompt in this run of the harness
//   UserPromptSubmit    the user sent a prompt, also one that waits behind a running turn
//   PreToolUse          the agent wrote some text and then called a tool (`update` is that text), or asked the
//                       user a question
//   PermissionRequest   the harness waits for the user to allow a call
//   PostToolUse         what waited for the user was answered
//   Stop                a turn is about to end, with `last_assistant_message`, its reply
//   Interrupt           the user stopped the turn, or it failed
//   SessionEnd          the session's agent is gone
//
// What is said, in which voice and at which level, is decided there (vc_agents/dsh/hooks.py), not here.
//
// Stop is the one event the harness waits for, for at most QUICK. When the hook answers
// {"decision": "block", "reason": TEXT}, as Codex's Stop hook may, the turn goes on with TEXT as a message to the
// agent: that is how Brief asks for a spoken version of the reply. The turn's next end is told with
// `stop_hook_active` true.
//
// Sessions of helper agents say nothing: their results come back to the session that started them. A run of the
// harness that nobody watches (the one-shot and the programmatic profiles) starts no hook at all, unless
// VC_ATTENDED says somebody listens.
//
// Nothing here may break the harness: every listener catches what it throws, a hook that does not answer is left
// behind, and a session's hooks run one after another so that they arrive in order.
import { spawn, spawnSync } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";

export const name = "voice-companion";

// On Windows there is no /bin/sh for the harness to run the hook with, and a .cmd launcher runs through cmd.exe.
const WINDOWS = process.platform === "win32";

// The kind of the message that asks the agent for a spoken version: the harness's screen shows no such message.
export const SOURCE = "voice-companion";
// How long the end of a turn waits for the hook's answer, and how long a hook may hold the ones behind it, ms.
const QUICK = 8000;
// A permission that is decided within this time was decided by a rule, and never shown to the user, ms.
const SETTLE = 300;
// The harness's tool for a question to the user.
const QUESTIONS = new Set(["ask_user_question"]);
// Profiles nobody watches: one task and its answer, or a program on the other end.
const SCRIPTED = new Set(["headless", "sdk", "sdk-minimal", "cua-mcp"]);
const ON = new Set(["1", "true", "yes", "on"]);

/** The profile the harness was started with, read from how it was started: "desktop", "web", "headless"; "" when
 *  nothing tells. */
export function profileOf(argv = process.argv) {
  const args = argv.map((arg) => String(arg));
  if (args.some((arg) => /dsh-desktop-host[\\/]lib[\\/]index\.js$/.test(arg))) return "desktop";
  const entry = args.findIndex((arg) => /[\\/]lib[\\/](?:cli|bin)\.js$/.test(arg));
  const rest = args.slice(entry < 0 ? 2 : entry + 1);
  const named = rest.indexOf("--profile");
  if (named >= 0 && rest[named + 1]) return rest[named + 1];
  const withValue = new Set(["--patch", "--from-default-profile"]);
  for (let at = 0; at < rest.length; at += 1) {
    if (withValue.has(rest[at])) at += 1;
    else if (!rest[at].startsWith("-")) return rest[at] === "plugin" ? "" : rest[at];
  }
  return "";
}

function textOf(blocks) {
  if (typeof blocks === "string") return blocks;
  if (!Array.isArray(blocks)) return "";
  return blocks
    .filter((block) => block && block.type === "text" && typeof block.text === "string")
    .map((block) => block.text)
    .join("\n\n")
    .trim();
}

function parsed(text) {
  if (text && typeof text === "object") return text;
  try {
    const value = JSON.parse(String(text ?? ""));
    return value && typeof value === "object" ? value : {};
  } catch {
    return {};
  }
}

export function apply(ctx, config = {}) {
  const environ = process.env;
  const profile = typeof config.profile === "string" ? config.profile : profileOf();
  const scripted = SCRIPTED.has(profile);
  const forced = environ.VC_ATTENDED;
  const listens = forced === undefined ? !scripted : !["0", "false", "no", "off", ""].includes(forced.trim().toLowerCase());
  if (ON.has((environ.VC_OFF ?? "").trim().toLowerCase()) || !listens) return;
  const hook = typeof config.hook === "string" && config.hook
    ? config.hook
    : join(homedir(), ".voice-companion", "dsh", WINDOWS ? "vc-hook.cmd" : "vc-hook");
  const quick = Number(config.quick) > 0 ? Number(config.quick) : QUICK;
  const settle = config.settle !== undefined && Number(config.settle) >= 0 ? Number(config.settle) : SETTLE;
  const sessions = new Map();
  let closed = false;

  function stateOf(session) {
    const id = String(session?.id ?? "");
    if (!id) return undefined;
    let state = sessions.get(id);
    if (state && state.cwd === undefined && typeof session.header?.cwd === "string") state.cwd = session.header.cwd;
    if (!state) {
      const header = session.header ?? {};
      state = {
        id,
        cwd: typeof header.cwd === "string" ? header.cwd : undefined,
        // A helper agent's session names the session that started it.
        child: Boolean(header.origin || header.parentSession),
        resumed: Number(session.seq) > 8,
        started: false,
        turn: 0,
        last: "",
        update: "",
        stops: 0,
        calls: new Map(),
        waits: new Set(),
        asks: new Map(),
        shown: new Set(),
        chain: Promise.resolve(),
      };
      sessions.set(id, state);
    }
    return state;
  }

  /** Run the hook with one event, and resolve with what it printed as JSON (undefined for nothing, or when it did
   *  not end in time). Never rejects. */
  function run(payload, wants) {
    return new Promise((resolve) => {
      let out = "";
      let over = false;
      let child;
      const finish = () => {
        if (over) return;
        over = true;
        clearTimeout(timer);
        try {
          // A process the hook left to do slow work may keep the pipe open: nothing more is read from it.
          child?.stdout?.destroy();
          if (child && child.exitCode === null && child.signalCode === null) {
            // The hook itself did not end in time: it is stopped, and nothing of it holds the harness.
            child.stdin?.destroy();
            if (WINDOWS && Number.isInteger(child.pid)) {
              // The direct child is cmd.exe running the batch launcher; killing only cmd would leave the
              // Python hook (and whatever it started) behind. /T ends that whole process tree.
              try {
                const systemRoot = environ.SystemRoot || environ.SYSTEMROOT || "C:\\Windows";
                spawnSync(join(systemRoot, "System32", "taskkill.exe"),
                  ["/PID", String(child.pid), "/T", "/F"], { windowsHide: true, stdio: "ignore", timeout: 5000 });
              } catch {
                // taskkill unavailable: child.kill below is still the fallback
              }
            }
            child.kill("SIGKILL");
            child.unref();
          }
        } catch {
          // gone already
        }
        let answer;
        if (wants && out.trim()) {
          try {
            answer = JSON.parse(out);
          } catch {
            answer = undefined;
          }
        }
        resolve(answer);
      };
      const timer = setTimeout(finish, quick);
      try {
        if (WINDOWS) {
          // cmd.exe /d /s /c reads the launcher path from an environment variable, so a folder name
          // containing %VAR% text is not expanded as part of the command line. The outer quotes are
          // cmd's rule for /c when the program itself is quoted. No shell is involved beyond this one
          // command line, and no console window shows.
          const comspec = environ.ComSpec || environ.COMSPEC || "cmd.exe";
          child = spawn(comspec, ["/d", "/s", "/c", '""%VC_DSH_HOOK_LAUNCHER%" dsh"'], {
            stdio: ["pipe", wants ? "pipe" : "ignore", "ignore"],
            env: { ...environ, VC_AGENT: "dsh", VC_DSH_HOOK_LAUNCHER: hook },
            windowsHide: true,
            windowsVerbatimArguments: true,
          });
        } else {
          child = spawn("/bin/sh", [hook, "dsh"], {
            stdio: ["pipe", wants ? "pipe" : "ignore", "ignore"],
            env: { ...environ, VC_AGENT: "dsh" },
          });
        }
      } catch {
        finish();
        return;
      }
      child.on("error", finish);
      // The hook ends at once, and what takes time goes on in a process of its own, which may keep the pipe open:
      // the hook's own end is what counts, a moment after it so that its last words have arrived.
      child.on("exit", () => setTimeout(finish, wants ? 30 : 0));
      if (wants) {
        child.stdout.on("data", (chunk) => {
          if (out.length < 65536) out += chunk;
        });
        child.stdout.on("error", () => {});
      }
      child.stdin.on("error", () => {});
      child.stdin.end(JSON.stringify(payload));
    });
  }

  /** Hand one event of a session to the hook, after the session's earlier ones. */
  function send(state, event, fields = {}, wants = false) {
    if (closed) return Promise.resolve(undefined);
    const payload = { hook_event_name: event, session_id: state.id, cwd: state.cwd, profile, ...fields };
    if (scripted) payload.scripted = true;
    const next = state.chain.then(() => run(payload, wants));
    state.chain = next.then(
      () => undefined,
      () => undefined,
    );
    return next;
  }

  const turnOf = (state, turn) => String(turn ?? state.turn ?? "");

  function start(state) {
    if (state.started) return;
    state.started = true;
    send(state, "SessionStart", { source: state.resumed ? "resume" : "startup" });
  }

  function clearWaits(state) {
    for (const timer of state.asks.values()) clearTimeout(timer);
    state.asks.clear();
    state.shown.clear();
    state.waits.clear();
    state.calls.clear();
  }

  function onSessionEvent(session, event) {
    const state = stateOf(session);
    if (!state || state.child || !event) return;
    const data = event.data ?? {};
    switch (event.type) {
      case "turn/start":
        state.turn = data.turn ?? state.turn + 1;
        state.last = "";
        state.update = "";
        state.stops = 0;
        clearWaits(state);
        break;
      case "assistant/message": {
        const blocks = data.message?.content ?? [];
        const text = textOf(blocks);
        if (Array.isArray(blocks) && blocks.some((block) => block?.type === "tool-call")) {
          // Text before a call is an update, and the work goes on: what was the reply so far is one no longer.
          state.update = text;
          state.last = "";
        } else {
          state.last = text;
          state.update = "";
        }
        break;
      }
      case "tool/call": {
        const input = parsed(data.arguments);
        state.calls.set(data.callId, { name: data.name, input });
        const asks = QUESTIONS.has(data.name);
        if (!asks && !state.update) break; // a call with nothing said before it: nothing to read
        const fields = { turn_id: turnOf(state, data.turn), tool_name: data.name, tool_input: input, tool_use_id: data.callId };
        if (state.update) {
          fields.update = state.update;
          fields.update_id = `${data.turn ?? state.turn}.${data.step ?? 0}`;
          state.update = "";
        }
        if (asks) state.waits.add(data.callId);
        start(state);
        send(state, "PreToolUse", fields);
        break;
      }
      case "tool/result": {
        const id = data.message?.toolCallId ?? data.message?.source?.callId;
        const call = state.calls.get(id);
        state.calls.delete(id);
        if (state.waits.delete(id)) {
          send(state, "PostToolUse", { turn_id: turnOf(state, data.turn), tool_name: call?.name, tool_use_id: id });
        }
        break;
      }
      case "approval/asked": {
        const call = state.calls.get(data.callId) ?? {};
        const fields = {
          turn_id: turnOf(state),
          tool_name: call.name ?? data.toolName,
          tool_input: call.input ?? {},
          tool_use_id: data.callId,
          reason: typeof data.reason === "string" ? data.reason : undefined,
        };
        const timer = setTimeout(() => {
          state.asks.delete(data.id);
          state.shown.add(data.id);
          start(state);
          send(state, "PermissionRequest", fields);
        }, settle);
        state.asks.set(data.id, timer);
        break;
      }
      case "approval/decided": {
        const timer = state.asks.get(data.id);
        if (timer !== undefined) {
          clearTimeout(timer); // decided at once: the user was never asked
          state.asks.delete(data.id);
        } else if (state.shown.delete(data.id)) {
          send(state, "PostToolUse", { turn_id: turnOf(state), answered: data.outcome });
        }
        break;
      }
      case "turn/end": {
        const kind = data.reason?.kind;
        if (kind && kind !== "completed") {
          send(state, "Interrupt", { turn_id: turnOf(state, data.turn), reason: kind });
        }
        clearWaits(state);
        break;
      }
      default:
        break;
    }
  }

  const guarded = (work) => (...args) => {
    try {
      return work(...args);
    } catch {
      return undefined;
    }
  };

  ctx.on("session/event", guarded(onSessionEvent));

  // A prompt is known when it is sent, which for one that waits behind a running turn is long before its turn.
  ctx.on(
    "agent/inbox/inserted",
    guarded((inserted) => {
      const message = inserted?.message;
      if (message?.source?.kind !== "user") return;
      const agent = inserted.agent;
      const state = sessions.get(String(agent?.id ?? "")) ?? stateOf(agent?.session ?? { id: agent?.id });
      if (!state || state.child) return;
      start(state);
      send(state, "UserPromptSubmit", { prompt: textOf(message.content) });
    }),
  );

  // The end of a turn: the harness waits here, so the hook's answer can keep the turn open.
  ctx.on("agent/turn-stopping", async (stopping) => {
    try {
      const agent = stopping?.agent;
      const state = sessions.get(String(agent?.id ?? ""));
      if (!state || state.child) return;
      const fields = {
        turn_id: turnOf(state, stopping.turn),
        last_assistant_message: state.last,
        stop_hook_active: state.stops > 0,
      };
      state.stops += 1;
      start(state);
      const answer = await send(state, "Stop", fields, true);
      const reason = answer && answer.decision === "block" && typeof answer.reason === "string" ? answer.reason.trim() : "";
      if (reason && !stopping.signal?.aborted && typeof agent.steer === "function") {
        state.last = ""; // what the agent writes next answers the request
        agent.steer({ role: "user", content: [{ type: "text", text: reason }], source: { kind: SOURCE } });
      }
    } catch {
      // the turn ends as it would have
    }
  });

  ctx.on(
    "agent/disposed",
    guarded((disposed) => {
      const id = String(disposed?.agent?.id ?? "");
      const state = sessions.get(id);
      if (!state) return;
      clearWaits(state);
      if (state.started && !state.child) send(state, "SessionEnd", { reason: "other" });
      sessions.delete(id);
    }),
  );

  ctx.on(
    "session/disposed",
    guarded((session) => {
      const state = sessions.get(String(session?.id ?? ""));
      if (state && !state.started) sessions.delete(state.id);
    }),
  );

  ctx.on(
    "dispose",
    guarded(() => {
      closed = true;
      for (const state of sessions.values()) clearWaits(state);
      sessions.clear();
    }),
  );
}
