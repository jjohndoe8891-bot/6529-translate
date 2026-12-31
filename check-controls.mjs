import { readFileSync, writeFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import assert from "node:assert/strict";
const file = "test/dictionary.test.mjs";
for (const [path, from, to] of [
  ["site/strings/de-DE.json", "{languages}", "{wrong}"],
  ["site/views.mjs", 't("copy")', 't("copyTypo")'],
]) {
  const original = readFileSync(path, "utf8");
  assert(original.includes(from));
  try {
    for (const changed of [false, true]) {
      writeFileSync(path, changed ? original.replace(from, to) : original);
      const run = spawnSync(process.execPath, ["--test", "--test-name-pattern=Each language", file], { encoding: "utf8" });
      console.log(path, changed, run.status, run.stdout.match(/error: .*/)?.[0] ?? "");
      if (run.status !== Number(changed)) process.exitCode = 1;
    }
  } finally {
    writeFileSync(path, original);
  }
}
