// Faceted search over the Pagefind index. State lives in the URL so any view can be shared.
const base = document.querySelector('meta[name="led-base"]').content;
const pagefind = await import(`${base}pagefind/pagefind.js`);
await pagefind.options({ baseUrl: base, excerptLength: 40 });
pagefind.init();

const FACETS = ["review status", "medium", "environment", "century", "place", "source type", "genre", "instrument", "language"];
const SHOW = 8;
const PAGE = 20;
const CENTURY_ORDER = (v) => (v === "Date unknown" ? 999 : parseInt(v, 10));

const els = {
  form: document.getElementById("search-form"),
  q: document.getElementById("search-q"),
  sort: document.getElementById("sort"),
  facets: document.getElementById("facets"),
  results: document.getElementById("results"),
  summary: document.getElementById("summary"),
  more: document.getElementById("more"),
  active: document.getElementById("active-filters"),
};
const expanded = new Set();
let state = readUrl();
let current = null;
let shown = 0;
let allFilters = null;
let runSeq = 0; // each run() takes a number; a run that is no longer the latest stops after its next await
const termChecks = new Map();

// Mirror Pagefind's normalisation closely enough to compare words: no diacritics, lower case, letters and digits only.
const norm = (s) =>
  s.normalize("NFD").replace(/\p{M}/gu, "").toLocaleLowerCase().replace(/&[a-z0-9#]+;/g, "").replace(/[^\p{L}\p{N}]/gu, "");

// When no indexed word starts with a query term, Pagefind silently searches for the longest indexed word
// that is a prefix of the term instead ("zappa" becomes "z"). Detect that per term: the top result only
// highlights words that are strict prefixes of the term, and an exact search for the term finds nothing.
// Prefix searches while typing ("moschel") and stemmed forms ("listens" -> "listen") still count as known.
function isKnownTerm(term) {
  if (!termChecks.has(term)) {
    termChecks.set(term, (async () => {
      const s = await pagefind.search(term);
      if (!s || !s.results.length) return true; // nothing found at all: the main search is empty anyway
      const marks = markedWords(await s.results[0].data());
      if (!marks.length || marks.some((w) => !(w.length < term.length && term.startsWith(w)))) return true;
      const exact = await pagefind.search(`"${term}"`);
      return Boolean(exact && exact.results.length);
    })());
  }
  return termChecks.get(term);
}

const markedWords = (d) => [...d.excerpt.matchAll(/<mark>(.*?)<\/mark>/g)].map((m) => norm(m[1])).filter(Boolean);

// top: the first result of the main search. A term counts as found when a highlighted word in it starts with
// the term, which covers most searches without any extra work. Only the other terms get the separate check,
// because a separate search for a very common word ("music", "the") can take over a second.
async function hasUnknownTerm(q, top) {
  if (!q || !top || /^\s*".+"\s*$/.test(q)) return false; // quoted queries are exact searches: no fallback
  const terms = [...new Set(q.split(/\s+/).map(norm).filter(Boolean))];
  const marks = markedWords(await top.data());
  const unsure = terms.filter((t) => !marks.some((w) => w.startsWith(t)));
  const known = await Promise.all(unsure.map(isKnownTerm));
  return known.includes(false);
}

function zeroCounts(counts) {
  return Object.fromEntries(
    Object.entries(counts || {}).map(([f, vals]) => [f, Object.fromEntries(Object.keys(vals).map((v) => [v, 0]))]),
  );
}

function readUrl() {
  const p = new URLSearchParams(location.search);
  const filters = {};
  for (const f of FACETS) {
    const vals = p.getAll(f);
    if (vals.length) filters[f] = vals;
  }
  return { q: p.get("q") || "", sort: p.get("sort") || "", filters };
}

function writeUrl() {
  const p = new URLSearchParams();
  if (state.q) p.set("q", state.q);
  if (state.sort) p.set("sort", state.sort);
  for (const [f, vals] of Object.entries(state.filters)) for (const v of vals) p.append(f, v);
  const qs = p.toString();
  history.replaceState(null, "", qs ? `?${qs}` : location.pathname);
}

function effectiveSort() {
  if (state.sort === "date-asc") return { year: "asc" };
  if (state.sort === "date-desc") return { year: "desc" };
  if (state.sort === "relevance") return undefined;
  return state.q ? undefined : { year: "asc" };
}

async function run() {
  const seq = ++runSeq;
  writeUrl();
  els.q.value = state.q;
  els.sort.value = state.sort || (state.q ? "relevance" : "date-asc");
  const filters = {};
  for (const [f, vals] of Object.entries(state.filters)) filters[f] = { any: vals };
  const hasFilters = Object.keys(filters).length > 0;
  setBusy(true);
  els.summary.textContent = "Searching…";
  if (!allFilters) allFilters = await pagefind.filters(); // also loads the filter index, needed for counts
  const search = await pagefind.search(state.q || null, { filters, sort: effectiveSort() });
  if (seq !== runSeq) return; // a newer search has started
  const unknown = search && (await hasUnknownTerm(state.q, search.results[0]));
  if (seq !== runSeq) return;
  if (search && unknown) {
    search.results = [];
    search.filters = zeroCounts(search.filters || allFilters);
  }
  current = search;
  shown = 0;
  renderFacets(search && search.filters ? search.filters : allFilters);
  renderActive();
  if (!search || (!state.q && !hasFilters && !effectiveSort())) {
    els.results.innerHTML = "";
    els.summary.textContent = "";
    els.more.hidden = true;
    setBusy(false);
    return;
  }
  // The previous results stay on screen, dimmed, until the new ones have loaded.
  if (!(await showMore(seq, true))) return;
  const n = search.results.length;
  const what = state.q ? ` for “${state.q}”` : "";
  els.summary.textContent = n
    ? `${n.toLocaleString()} listening experience${n === 1 ? "" : "s"}${what}`
    : `No listening experiences${what}`;
  setBusy(false);
}

// Spinner next to the summary, and old results dimmed, while a search is loading.
function setBusy(on) {
  els.summary.classList.toggle("busy", on);
  els.results.classList.toggle("loading", on);
  els.results.setAttribute("aria-busy", on ? "true" : "false");
}

// Loads the next page of results. With replace, swaps out the whole list. Returns false if a newer search took over.
async function showMore(seq = runSeq, replace = false) {
  const batch = current.results.slice(shown, shown + PAGE);
  if (!replace) {
    els.more.disabled = true;
    els.more.classList.add("busy");
  }
  const data = await Promise.all(batch.map((r) => r.data()));
  els.more.disabled = false;
  els.more.classList.remove("busy");
  if (seq !== runSeq) return false; // results were replaced while these loaded
  const items = data.map(resultItem);
  if (replace) els.results.replaceChildren(...items);
  else els.results.append(...items);
  shown += batch.length;
  els.more.hidden = shown >= current.results.length;
  return true;
}

function resultItem(d) {
  const li = document.createElement("li");
  const a = document.createElement("a");
  a.className = "le-title";
  a.href = d.url;
  a.textContent = d.meta.title;
  const meta = document.createElement("span");
  meta.className = "le-meta";
  meta.textContent = d.meta.date || "";
  const unreviewed = (d.filters["review status"] || []).includes("Not reviewed");
  if (unreviewed) {
    const b = document.createElement("span");
    b.className = "badge badge-unreviewed";
    b.textContent = "Not reviewed";
    meta.append(" · ", b);
  }
  const p = document.createElement("p");
  p.className = "le-snippet";
  p.innerHTML = d.excerpt; // Pagefind escapes the text and adds <mark> around matches.
  li.append(a, meta, p);
  return li;
}

function renderFacets(counts) {
  els.facets.innerHTML = "";
  for (const f of FACETS) {
    const values = counts[f] || (allFilters && allFilters[f]) || {};
    const selected = state.filters[f] || [];
    let entries = Object.entries(values).filter(([v, n]) => n > 0 || selected.includes(v));
    if (!entries.length) continue;
    if (f === "century") entries.sort((a, b) => CENTURY_ORDER(a[0]) - CENTURY_ORDER(b[0]));
    else entries.sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
    const box = document.createElement("div");
    box.className = "facet";
    const h = document.createElement("h3");
    h.textContent = f;
    box.appendChild(h);
    const ul = document.createElement("ul");
    const limit = expanded.has(f) || f === "century" ? entries.length : SHOW;
    entries.forEach(([v, n], i) => {
      if (i >= limit && !selected.includes(v)) return;
      const li = document.createElement("li");
      const label = document.createElement("label");
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = selected.includes(v);
      cb.addEventListener("change", () => toggle(f, v));
      const txt = document.createElement("span");
      txt.textContent = v;
      const cnt = document.createElement("span");
      cnt.className = "n";
      cnt.textContent = n.toLocaleString();
      label.append(cb, txt, cnt);
      li.appendChild(label);
      ul.appendChild(li);
    });
    box.appendChild(ul);
    if (entries.length > SHOW && f !== "century") {
      const t = document.createElement("button");
      t.type = "button";
      t.className = "toggle";
      t.textContent = expanded.has(f) ? "Show fewer" : `Show all ${entries.length}`;
      t.addEventListener("click", () => {
        expanded.has(f) ? expanded.delete(f) : expanded.add(f);
        renderFacets(counts);
      });
      box.appendChild(t);
    }
    els.facets.appendChild(box);
  }
}

function renderActive() {
  els.active.innerHTML = "";
  for (const [f, vals] of Object.entries(state.filters)) {
    for (const v of vals) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip";
      b.textContent = `${v} ×`;
      b.title = `Remove filter ${f}: ${v}`;
      b.addEventListener("click", () => toggle(f, v));
      els.active.appendChild(b);
    }
  }
}

function toggle(f, v) {
  const vals = new Set(state.filters[f] || []);
  vals.has(v) ? vals.delete(v) : vals.add(v);
  if (vals.size) state.filters[f] = [...vals];
  else delete state.filters[f];
  run();
}

els.form.addEventListener("submit", (e) => {
  e.preventDefault();
  clearTimeout(timer); // otherwise the pending debounced search runs again on top of this one
  state.q = els.q.value.trim();
  run();
});
let timer;
const MIN_TYPED = 3; // one or two letters match thousands of words and are slow; Enter still searches them
els.q.addEventListener("input", () => {
  clearTimeout(timer);
  const q = els.q.value.trim();
  if (q && q.length < MIN_TYPED) return;
  if (q) pagefind.preload(q); // start fetching the index chunks for these words while the user types
  timer = setTimeout(() => {
    state.q = els.q.value.trim();
    run();
  }, 300);
});
els.sort.addEventListener("change", () => {
  state.sort = els.sort.value;
  run();
});
els.more.addEventListener("click", () => showMore());

run();
