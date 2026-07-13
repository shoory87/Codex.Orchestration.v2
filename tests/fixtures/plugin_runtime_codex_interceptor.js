const { spawnSync } = require("node:child_process");
const { writeFileSync } = require("node:fs");
const { resolve } = require("node:path");

if (
  process.env.PLUGIN_RUNTIME_LOCAL_CODEX
  && resolve(process.execPath) === resolve(process.env.PLUGIN_RUNTIME_LOCAL_CODEX)
  && process.env.PLUGIN_RUNTIME_LOCAL_MARKER
) {
  writeFileSync(process.env.PLUGIN_RUNTIME_LOCAL_MARKER, "invoked", "utf8");
}
process.env.PLUGIN_RUNTIME_INTERCEPTED_EXECUTABLE = process.execPath;

const status = spawnSync(
  process.env.PLUGIN_RUNTIME_PYTHON,
  [process.env.PLUGIN_RUNTIME_STUB, "exec", ...process.argv.slice(1)],
  { stdio: "inherit" },
).status;
process.exit(status ?? 1);
