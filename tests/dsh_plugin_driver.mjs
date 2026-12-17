// Drives the DeepSeek Harness plug-in (vc_agents/dsh/plugin/index.js) without the harness, for tests/test_dsh.py.
//
// usage: node dsh_plugin_driver.mjs PLUGIN HOOK SCRIPT.json
//
// It stands in for the harness's context: `on` keeps the listeners, and the steps of SCRIPT.json call them with
// events of the shapes DeepSeek Harness 0.2.1 sends. HOOK is a made-up hook the test wrote. What the plug-in asked
// each agent to go on with (`steer`) is printed as one JSON line at the end; what it handed the hook is in the
// hook's own log. A step is one of:
//
//   {"wait": MS}
//   {"on": "session/event", "session": {"id", "header", "seq"}, "event": {"type", "data"}}
//   {"on": "agent/inbox/inserted" | "agent/turn-stopping" | "agent/disposed", "agent": ID, ...fields}
//   {"on": "session/disposed" | "dispose", "session": {...}}
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [pluginPath, hook, scriptPath] = process.argv.slice(2);
const script = JSON.parse(readFileSync(scriptPath, "utf8"));
const plugin = await import(pathToFileURL(pluginPath).href);

if (script.profiles) {
  // Only the reading of how the harness was started is asked for.
  console.log(JSON.stringify({ profiles: script.profiles.map((argv) => plugin.profileOf(argv)) }));
  process.exit(0);
}

const listeners = new Map();
const ctx = {
  on(name, listener) {
    if (!listeners.has(name)) listeners.set(name, []);
    listeners.get(name).push(listener);
  },
};
const steers = [];
const agents = new Map();
const agentOf = (id) => {
  if (!agents.has(id)) {
    agents.set(id, {
      id,
      steer(message) {
        steers.push({ agent: id, message });
      },
    });
  }
  return agents.get(id);
};
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

plugin.apply(ctx, { hook, settle: 60, quick: 4000, ...(script.config ?? {}) });

for (const step of script.steps ?? []) {
  if (step.wait) {
    await sleep(step.wait);
    continue;
  }
  let args;
  if (step.on === "session/event") args = [step.session, step.event];
  else if (step.on === "session/disposed") args = [step.session];
  else if (step.on === "dispose") args = [];
  else {
    const { on: _on, agent, ...fields } = step;
    args = [{ ...fields, agent: agentOf(agent) }];
  }
  for (const listener of listeners.get(step.on) ?? []) await listener(...args);
}
await sleep(script.settle ?? 400);
console.log(JSON.stringify({ steers, listens: [...listeners.keys()].sort() }));
process.exit(0); // a made-up hook that never ends must not keep this driver waiting
