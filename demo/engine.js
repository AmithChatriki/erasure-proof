// Erasure Proof in the browser: the matcher, the redaction, the registered
// erase steps and the verifier's probes, each section named after the Python
// module it mirrors. Chunking, the update plan and the index come from
// retrieval-ci's own engine. LanceDB cannot run here, so earlier table
// versions, data files, raw bytes and stored vectors are not rebuilt: the
// page shows those stores from the recorded Python run. demo/parity.mjs runs
// this file under Node and expects the Python results for every store it
// does rebuild.

import { MemoryIndex, chunkDocument, currentVersions, planUpdate } from "./vendor/retrieval-ci-engine.js";

// The stores this file rebuilds and probes, named as the Python verifier names them.
export const BROWSER_STORES = [
  "files:eval",
  "files:logs",
  "files:tickets",
  "lancedb:index/chunks.lance",
  "lancedb:index/ticket_summaries.lance",
  "sqlite:cache.sqlite/responses",
  "sqlite:registry.sqlite/customers",
];
const REGISTRY_STORES = new Set(["sqlite:registry.sqlite/customers", "sqlite:registry.sqlite bytes"]);

const byKey = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

// ---- matcher.py ----------------------------------------------------------------

// Python's \w and \d on str patterns are Unicode-aware; JavaScript's are not.
const W = "[\\p{L}\\p{N}_]";
const D = "\\p{Nd}";
const DIGIT_SEPARATORS = new RegExp(`(?<=${D})[\\s-]+(?=${D})`, "gu");

// re.escape for the characters that mean something in a pattern. Escaping
// anything else is a syntax error under the u flag.
const escape = (s) => s.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&");
const splitWords = (s) => s.split(/\s+/u).filter(Boolean);

export const normalise = (text) => splitWords(text.toLowerCase()).join(" ");
export const prepare = (text) => normalise(text).replace(DIGIT_SEPARATORS, "");

const byLengthDesc = (xs) => [...xs].sort((a, b) => b.length - a.length);

function wordsPattern(words) {
  const alternatives = byLengthDesc(new Set(words.map((w) => escape(normalise(w)))));
  return `(?<!${W})(?:${alternatives.join("|")})(?!${W})`;
}

const national = (mobile) => mobile.replace(/\D/g, "").slice(-10);
const mobilePattern = (mobile) => `(?<!${D})(?:\\+?91)?${national(mobile)}(?!${D})`;
const identifiers = (c) => [c.full_name, ...c.aliases, c.email];

// Redaction replaces text where it stands, so these match the original:
// any case, any run of whitespace between words, spaces or hyphens between digits.
function writtenWordsPattern(words) {
  const forms = new Map(words.map((w) => [normalise(w), w]));
  const alternatives = byLengthDesc(forms.keys()).map((key) => splitWords(forms.get(key)).map(escape).join("\\s+"));
  return `(?<!${W})(?:${alternatives.join("|")})(?!${W})`;
}

function writtenMobilePattern(mobile) {
  const gap = "[\\s-]*";
  return `(?<!${D})(?:\\+?9${gap}1${gap})?${[...national(mobile)].join(gap)}(?!${D})`;
}

export class SubjectMatcher {
  constructor(customers) {
    this.patterns = new Map(
      customers.map((c) => [c.subject_id, new RegExp(`${wordsPattern(identifiers(c))}|${mobilePattern(c.mobile)}`, "u")]),
    );
    this.written = new Map(
      customers.map((c) => [
        c.subject_id,
        new RegExp(`${writtenWordsPattern(identifiers(c))}|${writtenMobilePattern(c.mobile)}`, "giu"),
      ]),
    );
  }

  // subject_ids named in `text`, sorted. `candidates` limits the search to people already involved.
  find(text, candidates = null) {
    const prepared = prepare(text);
    const subjects = candidates ?? [...this.patterns.keys()];
    return subjects.filter((s) => this.patterns.get(s).test(prepared)).sort(byKey);
  }

  redact(text, subjectId, replacement) {
    return text.replace(this.written.get(subjectId), () => replacement);
  }
}

// ---- corpus.py and ticket front matter ----------------------------------------

const FRONT_MATTER = /^---\n([\s\S]*?)\n---\n/;
const PLAIN = /^[A-Za-z0-9][A-Za-z0-9 ._-]*$/;

// The front matter the generator and the redaction write: plain scalars and one list.
function parseMeta(yaml) {
  const meta = {};
  let list = null;
  for (const line of yaml.split("\n")) {
    if (list && line.startsWith("- ")) {
      list.push(line.slice(2).trim());
      continue;
    }
    const [, key, value] = line.match(/^([a-z_]+):\s*(.*)$/) ?? [];
    if (!key) throw new Error(`front matter line not understood: ${line}`);
    list = null;
    if (value === "") meta[key] = list = [];
    else if (value.startsWith("[")) meta[key] = value.slice(1, -1).split(",").map((s) => s.trim()).filter(Boolean);
    else meta[key] = value;
  }
  return meta;
}

// yaml.safe_dump(meta, sort_keys=False) for those same values. A value that
// YAML would quote is refused rather than written differently from Python.
function dumpMeta(meta) {
  const lines = [];
  for (const [key, value] of Object.entries(meta)) {
    if (Array.isArray(value)) {
      if (!value.length) lines.push(`${key}: []`);
      else lines.push(`${key}:`, ...value.map((v) => `- ${v}`));
    } else {
      if (!PLAIN.test(String(value))) throw new Error(`${key} would need quoting in YAML: ${value}`);
      lines.push(`${key}: ${value}`);
    }
  }
  return lines.join("\n") + "\n";
}

export function parseTicket(text) {
  const match = text.match(FRONT_MATTER);
  if (!match) return null;
  const meta = parseMeta(match[1]);
  return {
    doc_id: meta.doc_id,
    title: meta.title,
    doc_version: Number(meta.doc_version),
    subject_ids: meta.subject_ids ?? [],
    body: text.slice(match[0].length),
  };
}

// ---- redaction.py -------------------------------------------------------------

export const REMOVED = "[removed]";

// The ticket's next version without the person, or null if it would still name them.
export function redactTicket(text, subjectId, matcher) {
  const match = text.match(FRONT_MATTER);
  const meta = parseMeta(match[1]);
  meta.subject_ids = meta.subject_ids.filter((s) => s !== subjectId);
  meta.doc_version = Number(meta.doc_version) + 1;
  const body = matcher.redact(text.slice(match[0].length), subjectId, REMOVED);
  const redacted = `---\n${dumpMeta(meta)}---\n${body}`;
  return matcher.find(redacted, [subjectId]).includes(subjectId) ? null : redacted;
}

// ---- summaries.py -------------------------------------------------------------

const CUSTOMER_LINE = /^Customer: (.+)$/mu;
// A full stop after a single capital is an initial ("R. Menon"), not the end of a sentence.
const FIRST_SENTENCE = new RegExp(`## Customer message\\s+([\\s\\S]+?(?<!(?<!${W})[A-Z])[.!?])(?=\\s|$)`, "u");

export function summarise(ticket) {
  const parts = [ticket.title];
  const sentence = ticket.body.match(FIRST_SENTENCE);
  if (sentence) parts.push(sentence[1]);
  const customer = ticket.body.match(CUSTOMER_LINE);
  if (customer) parts.push(`Customer: ${customer[1]}`);
  return parts.join(". ");
}

// ---- ticket_index.py ----------------------------------------------------------

// No model runs here: chunks keep no vector, and the vector check is recorded.
const NO_VECTORS = { model_id: "not embedded in the browser", embed: (texts) => texts.map(() => null) };

function tagged(ops, subjects, matcher) {
  return ops.map((op) =>
    op.add ? { add: op.add.map((r) => ({ ...r, subject_ids: matcher.find(r.text, subjects[r.doc_id] ?? []) })) } : op,
  );
}

function corpusOf(tickets) {
  const corpus = {};
  for (const text of Object.values(tickets)) {
    const doc = parseTicket(text);
    if (doc) corpus[doc.doc_id] = doc;
  }
  return corpus;
}

const subjectsOf = (corpus) => Object.fromEntries(Object.values(corpus).map((d) => [d.doc_id, d.subject_ids]));

// ---- stack.py: the served stores, rebuilt from the export ----------------------

const base64Bytes = (b64) => Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));

export class Stack {
  constructor(data) {
    this.customers = data.customers.map((c) => ({ ...c, erasing: 0 }));
    this.tickets = { ...data.tickets };
    this.cache = data.cache.map((r) => ({ ...r }));
    this.logs = Object.fromEntries(Object.entries(data.logs).map(([f, lines]) => [f, [...lines]]));
    this.logKeys = { ...data.log_keys };
    this.evalQuestions = [...data.eval_questions];
    const corpus = corpusOf(this.tickets);
    const matcher = new SubjectMatcher(this.customers);
    this.index = new MemoryIndex();
    this.index.apply(tagged(planUpdate({}, corpus, NO_VECTORS), subjectsOf(corpus), matcher));
    this.summaries = this.summarise(corpus);
  }

  summarise(corpus) {
    return Object.fromEntries(Object.keys(corpus).sort(byKey).map((d) => [d, summarise(corpus[d])]));
  }
}

// ---- eraser.py ----------------------------------------------------------------

function eraseTickets(stack, person, matcher) {
  const sid = person.subject_id;
  const involved = Object.entries(stack.tickets).filter(([, text]) => parseTicket(text)?.subject_ids.includes(sid));
  for (const [docId, text] of involved) {
    const own = parseTicket(text).subject_ids.length === 1;
    const redacted = own ? null : redactTicket(text, sid, matcher);
    if (redacted === null) delete stack.tickets[docId];
    else stack.tickets[docId] = redacted;
  }
  return involved.length;
}

function eraseChunks(stack, person, matcher) {
  const sid = person.subject_id;
  const touched = new Set(stack.index.records().filter((r) => r.is_current && r.subject_ids.includes(sid)).map((r) => r.doc_id));
  const documents = {};
  for (const docId of [...touched].sort(byKey)) {
    if (docId in stack.tickets) documents[docId] = parseTicket(stack.tickets[docId]);
  }
  if (Object.keys(documents).length) {
    const indexed = Object.fromEntries(Object.entries(currentVersions(stack.index.records())).filter(([d]) => d in documents));
    stack.index.apply(tagged(planUpdate(indexed, documents, NO_VECTORS), subjectsOf(documents), matcher));
  }
  let deleted = 0;
  for (const [id, r] of [...stack.index.rows]) {
    if (r.subject_ids.includes(sid)) {
      stack.index.rows.delete(id);
      deleted++;
    }
  }
  return deleted;
}

function eraseCache(stack, person) {
  const before = stack.cache.length;
  stack.cache = stack.cache.filter((r) => !r.subject_ids.split(" ").includes(person.subject_id));
  return before - stack.cache.length;
}

function eraseLogs(stack, person) {
  if (!(person.subject_id in stack.logKeys)) return 0;
  delete stack.logKeys[person.subject_id];
  return 1;
}

function eraseEvalQuestions(stack, person) {
  const before = stack.evalQuestions.length;
  stack.evalQuestions = stack.evalQuestions.filter((line) => !JSON.parse(line).subject_ids.includes(person.subject_id));
  return before - stack.evalQuestions.length;
}

// summaries.resync: what erasing here would take if the table were registered.
function eraseSummaries(stack) {
  const after = stack.summarise(corpusOf(stack.tickets));
  const changed = Object.entries(stack.summaries).filter(([d, text]) => after[d] !== text).length;
  if (changed) stack.summaries = after;
  return changed;
}

export const REGISTERED = [
  ["tickets", eraseTickets],
  ["chunks", eraseChunks],
  ["cache", eraseCache],
  ["logs", eraseLogs],
  ["eval_questions", eraseEvalQuestions],
];
export const MODES = {
  registered: REGISTERED,
  with_summaries: [...REGISTERED, ["summaries", eraseSummaries]],
};

export function erase(stack, subjectId, steps) {
  const person = stack.customers.find((c) => c.subject_id === subjectId);
  if (!person) throw new Error(`${subjectId} is not in the registry`);
  person.erasing = 1;
  const matcher = new SubjectMatcher(stack.customers);
  return Object.fromEntries(steps.map(([store, step]) => [store, step(stack, person, matcher)]));
}

// Delete the registry row if nothing outside the registry holds the person.
// `recordedOpen` are the stores only the recorded Python run could check.
export function close(stack, subjectId, findings, recordedOpen) {
  const open = [...openStores(findings).filter((s) => !REGISTRY_STORES.has(s)), ...recordedOpen];
  if (!open.length) stack.customers = stack.customers.filter((c) => c.subject_id !== subjectId);
  return { complete: !open.length, open_stores: open };
}

// ---- logs.py ------------------------------------------------------------------

async function openSealed(secret, sealed, boundTo) {
  const raw = base64Bytes(sealed);
  const key = await crypto.subtle.importKey("raw", secret, "AES-GCM", false, ["decrypt"]);
  const clear = await crypto.subtle.decrypt(
    { name: "AES-GCM", iv: raw.slice(0, 12), additionalData: new TextEncoder().encode(boundTo) },
    key,
    raw.slice(12),
  );
  return new Uint8Array(clear);
}

// One log line as the remaining keys can read it, or null if they cannot.
export async function openLine(line, keys) {
  if (!("sealed" in line)) return line;
  const ids = Object.keys(line.shares);
  if (!ids.length || !ids.every((id) => id in keys)) return null;
  const lineKey = new Uint8Array(32);
  for (const id of ids) {
    const share = await openSealed(keys[id], line.shares[id], id);
    share.forEach((b, i) => (lineKey[i] ^= b));
  }
  const personal = JSON.parse(new TextDecoder().decode(await openSealed(lineKey, line.sealed, "")));
  const { sealed, shares, ...clear } = line;
  return { ...clear, ...personal };
}

// ---- verifier.py --------------------------------------------------------------

export function probes(person, others) {
  const kept = others.filter((c) => c.subject_id !== person.subject_id);
  const names = new Set([person.full_name, ...person.aliases].map(normalise));
  const namesOf = (c) => [c.full_name, ...c.aliases].map(normalise);
  const rivals = kept.filter((c) => namesOf(c).some((n) => names.has(n)));
  const taken = new Set(kept.flatMap(namesOf));
  const shared = [...names].filter((n) => taken.has(n)).sort(byKey);
  const rivalWords = rivals.flatMap((c) => [c.full_name, ...c.aliases, c.email]).filter((w) => !names.has(normalise(w)));
  const own = [...[...names].filter((n) => !taken.has(n)).sort(byKey), person.email];
  return {
    own: new RegExp(`${wordsPattern(own)}|${mobilePattern(person.mobile)}`, "u"),
    shared: shared.length ? new RegExp(wordsPattern(shared), "u") : null,
    rival: rivals.length ? new RegExp([wordsPattern(rivalWords), ...rivals.map((c) => mobilePattern(c.mobile))].join("|"), "u") : null,
  };
}

// Every record of every store this file rebuilds, as the Python verifier reads it.
export async function records(stack) {
  const keys = Object.fromEntries(Object.values(stack.logKeys).map((k) => [k.id, base64Bytes(k.key)]));
  const out = [];
  for (const line of stack.evalQuestions) out.push({ store: "files:eval", text: line, doc: null });
  for (const file of Object.keys(stack.logs).sort(byKey)) {
    for (const line of stack.logs[file]) {
      const opened = await openLine(JSON.parse(line), keys);
      out.push({ store: "files:logs", text: opened === null ? line : JSON.stringify(opened), doc: null });
    }
  }
  for (const docId of Object.keys(stack.tickets).sort(byKey)) {
    out.push({ store: "files:tickets", text: stack.tickets[docId], doc: docId });
  }
  for (const r of stack.index.records()) {
    out.push({
      store: "lancedb:index/chunks.lance",
      text: [r.chunk_id, r.doc_id, r.section, r.text, r.embed_model_id].join("\n"),
      doc: r.doc_id,
    });
  }
  for (const [docId, summary] of Object.entries(stack.summaries)) {
    out.push({ store: "lancedb:index/ticket_summaries.lance", text: `${docId}\n${summary}`, doc: docId });
  }
  for (const r of stack.cache) {
    out.push({
      store: "sqlite:cache.sqlite/responses",
      text: [r.cache_key, r.query, r.chunk_ids, r.snippet, r.subject_ids, r.created_at].join("\n"),
      doc: null,
    });
  }
  for (const c of stack.customers) {
    out.push({
      store: "sqlite:registry.sqlite/customers",
      text: [c.subject_id, c.full_name, c.mobile, c.email, JSON.stringify(c.aliases)].join("\n"),
      doc: null,
    });
  }
  return out;
}

const count = (counter, store) => (counter[store] = (counter[store] ?? 0) + 1);

export async function verify(stack, person, others) {
  const p = probes(person, others);
  const stores = new Set(BROWSER_STORES);
  const residuals = {};
  const settled = {};
  const possible = {};
  const personDocs = new Set();
  const rivalDocs = new Set();
  const unsettled = [];
  for (const record of await records(stack)) {
    const text = prepare(record.text);
    const own = p.own.test(text);
    const rival = Boolean(p.rival && p.rival.test(text));
    if (record.doc !== null) {
      if (own) personDocs.add(record.doc);
      if (rival) rivalDocs.add(record.doc);
    }
    if (own) count(residuals, record.store);
    else if (p.shared && p.shared.test(text)) {
      if (rival && record.doc !== null) count(settled, record.store);
      else unsettled.push(record);
    }
  }
  for (const record of unsettled) {
    const theirs = personDocs.has(record.doc);
    const rivals = rivalDocs.has(record.doc);
    if (theirs && !rivals) count(residuals, record.store);
    else if (rivals && !theirs) count(settled, record.store);
    else count(possible, record.store);
  }
  return { stores: [...stores].sort(byKey), residuals, possible, settled };
}

export const openStores = (findings) => [...new Set([...Object.keys(findings.residuals), ...Object.keys(findings.possible)])].sort(byKey);

// ---- the demo's run: erase, verify, close --------------------------------------

// `featured` is one featured customer from the export, with its recorded Python run.
export async function run(data, featured, mode) {
  const stack = new Stack(data);
  const person = stack.customers.find((c) => c.subject_id === featured.subject_id);
  const others = stack.customers.filter((c) => c !== person);
  const recorded = featured.python[mode];
  const deleted = erase(stack, person.subject_id, MODES[mode]);
  const findings = await verify(stack, person, others);
  // What kept the Python run open that this file cannot check: earlier
  // versions, data files, raw bytes, vectors and tagged versions.
  const recordedOpen = recorded.open_stores.filter((s) => !BROWSER_STORES.includes(s));
  const closed = close(stack, person.subject_id, findings, recordedOpen);
  return { stack, person, deleted, findings, recorded, closed };
}
