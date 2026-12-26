// Runs demo/engine.js over an export and compares it with what Python did.
// Usage: node demo/parity.mjs <dir with demo.json and parity.json>
// Prints one line per mismatch and exits 1 if there is any.

import { readFileSync } from "node:fs";
import { join } from "node:path";
import { BROWSER_STORES, MODES, Stack, run, verify } from "./engine.js";

const dir = process.argv[2] ?? "demo/data";
const data = JSON.parse(readFileSync(join(dir, "demo.json"), "utf8"));
const expected = JSON.parse(readFileSync(join(dir, "parity.json"), "utf8"));

const problems = [];
const byKey = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
const sortedEntries = (obj) => Object.entries(obj).sort(([a], [b]) => byKey(a, b));

function state(stack) {
  return {
    tickets: Object.fromEntries(sortedEntries(stack.tickets)),
    chunks: stack.index.records().map((r) => [r.chunk_id, r.is_current, r.subject_ids, r.text]),
    summaries: Object.fromEntries(sortedEntries(stack.summaries)),
    cache: stack.cache.map((r) => r.cache_key),
    log_keys: Object.keys(stack.logKeys).sort(byKey),
    eval_questions: stack.evalQuestions.length,
    registry: stack.customers.map((c) => c.subject_id),
  };
}

function compare(label, got, want) {
  for (const key of Object.keys(want)) {
    const g = JSON.stringify(key === "tickets" || key === "summaries" ? Object.fromEntries(sortedEntries(got[key])) : got[key]);
    const w = JSON.stringify(key === "tickets" || key === "summaries" ? Object.fromEntries(sortedEntries(want[key])) : want[key]);
    if (g === w) continue;
    problems.push(`${label}: ${key} differs`);
    if (typeof want[key] === "object" && !Array.isArray(want[key])) {
      const diff = Object.keys({ ...want[key], ...got[key] }).filter((k) => got[key][k] !== want[key][k]);
      for (const k of diff.slice(0, 2)) problems.push(`  ${k}: JS ${JSON.stringify(got[key][k])?.slice(0, 200)} | Python ${JSON.stringify(want[key][k])?.slice(0, 200)}`);
    } else if (Array.isArray(want[key])) {
      const i = want[key].findIndex((w, n) => JSON.stringify(w) !== JSON.stringify(got[key][n]));
      problems.push(`  first difference at ${i}: JS ${JSON.stringify(got[key][i])?.slice(0, 200)} | Python ${JSON.stringify(want[key][i])?.slice(0, 200)}`);
    } else problems.push(`  JS ${g} | Python ${w}`);
  }
}

const browserOnly = (counter) => Object.fromEntries(sortedEntries(counter).filter(([s]) => BROWSER_STORES.includes(s)));

compare("before", state(new Stack(data)), expected.before);
let runs = 0;
for (const featured of data.featured) {
  const want = expected.featured.find((f) => f.subject_id === featured.subject_id);
  const stack = new Stack(data);
  const person = stack.customers.find((c) => c.subject_id === featured.subject_id);
  const before = await verify(stack, person, stack.customers.filter((c) => c !== person));
  for (const kind of ["residuals", "possible", "settled"]) {
    compare(`${featured.segment}/before`, { [kind]: Object.fromEntries(sortedEntries(before[kind])) }, { [kind]: browserOnly(want.before[kind]) });
  }
  for (const mode of Object.keys(MODES)) {
    const label = `${featured.segment}/${mode}`;
    const got = await run(data, featured, mode);
    runs++;
    compare(label, state(got.stack), want.states[mode]);
    compare(label, { deleted: got.deleted }, { deleted: featured.python[mode].deleted });
    for (const kind of ["residuals", "possible", "settled"]) {
      compare(label, { [kind]: Object.fromEntries(sortedEntries(got.findings[kind])) }, { [kind]: browserOnly(featured.python[mode][kind]) });
    }
    compare(label, { complete: got.closed.complete }, { complete: featured.python[mode].complete });
  }
}

for (const p of problems) console.log(p);
console.log(`${runs} erasures compared, ${problems.length} mismatch line(s)`);
process.exit(problems.length ? 1 : 0);
