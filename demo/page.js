// Page wiring. The stores, the erasure and the verifier's findings for the
// tables and files come from demo/engine.js running on the export inlined
// above. Earlier index versions, data files, raw bytes and vectors come from
// the recorded Python run and are labelled so.

const DATA = JSON.parse(document.getElementById("demo-data").textContent);
const REPO = "https://github.com/AmithChatriki/erasure-proof";
const CUSTOMERS = new Map(DATA.customers.map((c) => [c.subject_id, c]));

// Store names as the verifier reports them, in the order a reader meets them.
const STORES = [
  ["files:tickets", "Support tickets", "tickets"],
  ["lancedb:index/chunks.lance", "Search index chunks", "chunks"],
  ["sqlite:cache.sqlite/responses", "Cached answers", "cache"],
  ["files:logs", "Request log lines", "logs"],
  ["files:eval", "Eval questions", "eval_questions"],
  ["lancedb:index/ticket_summaries.lance", "Ticket summaries", "summaries"],
  ["sqlite:registry.sqlite/customers", "Identity registry", null],
];
const RECORDED = [
  ["Earlier versions of the index tables", (s) => s.includes("@v")],
  ["Lance data files, read row by row", (s) => s.endsWith(" files")],
  ["SQLite and table files, read as raw bytes", (s) => s.endsWith(" bytes")],
  ["Stored vectors that match no stored text", (s) => s.endsWith(" vectors")],
];

const $ = (id) => document.getElementById(id);
const el = (tag, attrs = {}, ...children) => {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else node.setAttribute(k, v);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
};
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const firstName = (c) => c.full_name.split(" ")[0];
// The registry's own files hold the person until the row goes; the browser table shows that row.
const sum = (counter, test) =>
  Object.entries(counter)
    .filter(([s]) => test(s) && !s.startsWith("sqlite:registry"))
    .reduce((a, [, n]) => a + n, 0);

const state = { featured: DATA.featured[0], phase: "idle", result: null, before: new Map(), ms: 0 };

async function beforeCounts(featured) {
  if (!state.before.has(featured.subject_id)) {
    const stack = new EP.Stack(DATA);
    const person = stack.customers.find((c) => c.subject_id === featured.subject_id);
    const findings = await EP.verify(stack, person, stack.customers.filter((c) => c !== person));
    state.before.set(featured.subject_id, findings);
  }
  return state.before.get(featured.subject_id);
}

function renderPeople() {
  const box = $("people");
  box.replaceChildren();
  DATA.featured.forEach((f, i) => {
    const c = CUSTOMERS.get(f.subject_id);
    const input = el("input", { type: "radio", name: "person", value: String(i), id: `person-${i}` });
    input.checked = f === state.featured;
    input.disabled = state.phase !== "idle";
    input.addEventListener("change", () => {
      state.featured = f;
      render();
    });
    const label = el("label", { class: "person", for: `person-${i}` }, input, el("strong", {}, c.full_name), el("span", {}, f.label));
    box.append(label);
  });
}

function renderFacts() {
  $("facts").textContent =
    "In the full evaluation, 90 of 90 held-out erasures leave nothing in the stores the eraser answers for, and the verifier flags the store nobody registered every time. The customers are made up.";
  const { seed, commit, model_id: model } = DATA.meta;
  const link = (href, text) => el("a", { href }, text);
  // The hashing embedder is this repo's stand-in; any other id is a pinned Hugging Face model as name@revision.
  const [name, revision] = model.split("@");
  const embedder = model.startsWith("erasure-proof/hashing")
    ? [link(`${REPO}/blob/${commit}/src/erasure_proof/hashing.py`, "the stand-in hashing embedder"), ` (${model}), not the pinned model`]
    : [link(`https://huggingface.co/${name}/tree/${revision}`, name)];
  $("build-line").replaceChildren(
    `Built from seed ${seed} at commit `,
    link(`${REPO}/commit/${commit}`, el("span", { class: "num" }, commit)),
    ". The recorded run used ",
    ...embedder,
    ".",
  );
}

function removedCell(key, result) {
  if (!result) return el("td", { class: "n num" }, "");
  if (key === "logs") return el("td", { class: "n" }, el("span", { class: "quiet" }, result.deleted.logs ? "key destroyed" : "no key"));
  if (key === null) {
    return el("td", { class: "n" }, el("span", { class: "quiet" }, result.closed.complete ? "row deleted" : "row held"));
  }
  if (!(key in result.deleted)) return el("td", { class: "n" }, el("span", { class: "quiet" }, "not registered"));
  if (key === "tickets") {
    // A ticket that also names someone else is redacted and kept, not deleted.
    const redacted = Object.keys(DATA.tickets).filter(
      (d) => d in result.stack.tickets && result.stack.tickets[d] !== DATA.tickets[d],
    ).length;
    if (redacted) {
      return el("td", { class: "n" }, el("span", { class: "num" }, String(result.deleted.tickets)), el("span", { class: "quiet" }, `, ${redacted} redacted`));
    }
  }
  return el("td", { class: "n num" }, String(result.deleted[key]));
}

function renderTables(before) {
  const result = state.result;
  const rows = $("browser-rows");
  rows.replaceChildren();
  for (const [store, name, key] of STORES) {
    const was = (before.residuals[store] ?? 0) + (before.possible[store] ?? 0);
    let now = result ? (result.findings.residuals[store] ?? 0) + (result.findings.possible[store] ?? 0) : null;
    if (result && key === null && result.closed.complete) now = 0;
    const found = now !== null && now > 0 && key !== null;
    rows.append(
      el(
        "tr",
        {},
        el("th", { scope: "row" }, el("span", { class: "store-name" }, name), el("span", { class: "store-path" }, store)),
        el("td", { class: "n num" }, String(was)),
        removedCell(key, result),
        el("td", { class: found ? "n num found" : "n num" }, now === null ? "" : String(now)),
      ),
    );
  }

  const recorded = result?.recorded;
  const featured = state.featured;
  $("recorded-note").textContent =
    "LanceDB does not run in a browser, so these checks come from the same erasure run in Python, recorded when this page was built." +
    (recorded ? ` It pruned ${plural(recorded.versions_pruned, "earlier index version")}.` : "");
  const recordedRows = $("recorded-rows");
  recordedRows.replaceChildren();
  for (const [name, test] of RECORDED) {
    const was = sum(featured.python_before, test);
    const shown = recorded ? sum(recorded.residuals, test) + sum(recorded.possible, test) : null;
    recordedRows.append(
      el(
        "tr",
        {},
        el("th", { scope: "row" }, name),
        el("td", { class: "n num" }, String(was)),
        el("td", { class: shown ? "n num found" : "n num" }, shown === null ? "" : String(shown)),
      ),
    );
  }
}

function renderCertificate(before) {
  const cert = $("certificate");
  const person = CUSTOMERS.get(state.featured.subject_id);
  const title = el("h2", {}, "Certificate of erasure");
  const sub = el("p", { class: "cert-sub" }, "Issued only when the verifier finds the customer nowhere");
  const result = state.result;
  if (!result) {
    const held = EP.BROWSER_STORES.filter((s) => (before.residuals[s] ?? 0) > 0).length;
    cert.replaceChildren(
      title,
      sub,
      el("p", { class: "cert-body" }, `${person.full_name} is in ${plural(held, "store")} the page can read. Erase them, and the verifier decides whether this certificate is issued.`),
    );
    return;
  }

  const browserStores = EP.BROWSER_STORES.length;
  const recordedStores = result.recorded.stores.filter((s) => !EP.BROWSER_STORES.includes(s)).length;
  const details = el(
    "dl",
    {},
    el("dt", {}, "Customer"),
    el("dd", { class: "num" }, `${person.subject_id.slice(0, 8)}…`),
    el("dt", {}, "Stores searched"),
    el("dd", {}, `${browserStores} here, ${recordedStores} recorded`),
    el("dt", {}, "Registry row"),
    el("dd", {}, result.closed.complete ? "deleted" : "held for review"),
    el("dt", {}, "Erase and verify here"),
    el("dd", { class: "num" }, `${Math.max(1, Math.round(state.ms))} ms`),
  );

  if (result.closed.complete) {
    const stamp = el("span", { class: "stamp verified landing" }, "Verified: found nowhere");
    cert.replaceChildren(
      title,
      sub,
      stamp,
      el("p", { class: "cert-body" }, `With the summaries table registered, the eraser reached every store, and the verifier found ${firstName(person)} in none of them. The registry row is gone, so nothing links the subject_id to a person any more.`),
      details,
    );
    return;
  }

  const left = result.closed.open_stores.filter((s) => EP.BROWSER_STORES.includes(s));
  const rows = left.reduce((n, s) => n + (result.findings.residuals[s] ?? 0) + (result.findings.possible[s] ?? 0), 0);
  const names = left.map((s) => STORES.find(([id]) => id === s)?.[1].toLowerCase() ?? s);
  cert.replaceChildren(
    title,
    sub,
    el("span", { class: "stamp refused" }, "Not issued"),
    el(
      "p",
      { class: "cert-body" },
      `The verifier still finds ${firstName(person)} in ${plural(rows, "row")} of ${names.join(" and ")}, a table the eraser was never told about. The registry row is held for review instead of deleted.`,
    ),
    details,
  );
}

async function render() {
  renderPeople();
  const before = await beforeCounts(state.featured);
  renderTables(before);
  renderCertificate(before);
  const person = CUSTOMERS.get(state.featured.subject_id);
  const erase = $("erase");
  erase.textContent = `Erase ${person.full_name}`;
  erase.hidden = state.phase !== "idle";
  $("register").hidden = state.phase !== "refused";
  $("reset").hidden = state.phase === "idle";
}

async function runMode(mode, button) {
  button.disabled = true;
  const label = button.textContent;
  button.textContent = "Erasing and verifying";
  const started = performance.now();
  try {
    state.result = await EP.run(DATA, state.featured, mode);
  } catch (error) {
    // The log lines need the browser's Web Crypto, which some contexts withhold.
    button.disabled = false;
    button.textContent = label;
    $("certificate").replaceChildren(
      el("h2", {}, "Certificate of erasure"),
      el("p", { class: "cert-body" }, `This browser could not run the erasure: ${error.message}. Opening the page over https, or in a current Chrome, Firefox or Safari, should fix it.`),
    );
    return;
  }
  state.ms = performance.now() - started;
  state.phase = state.result.closed.complete ? "verified" : "refused";
  button.disabled = false;
  await render();
  $("certificate").scrollIntoView({ block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
}

$("erase").addEventListener("click", () => runMode("registered", $("erase")));
$("register").addEventListener("click", () => runMode("with_summaries", $("register")));
$("reset").addEventListener("click", () => {
  state.phase = "idle";
  state.result = null;
  render();
  $("erase").focus();
});

renderFacts();
render();
