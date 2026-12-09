// SPARQL query page. Queries go to the data.open.ac.uk endpoint and are always restricted to the LED graph:
// the graph is sent as default-graph-uri and named-graph-uri, which by the SPARQL 1.1 Protocol take precedence
// over any FROM / FROM NAMED clauses in the query text.
const ENDPOINT = "https://data.open.ac.uk/sparql";
const GRAPH = "http://data.open.ac.uk/context/led";
const LEXP = "http://data.open.ac.uk/led/lexp/";
const base = document.querySelector('meta[name="led-base"]').content;

const PREFIXES = `PREFIX led:   <http://led.kmi.open.ac.uk/term/>
PREFIX rdfs:  <http://www.w3.org/2000/01/rdf-schema#>
PREFIX dct:   <http://purl.org/dc/terms/>
PREFIX event: <http://purl.org/NET/c4dm/event.owl#>
PREFIX mo:    <http://purl.org/ontology/mo/>
`;

const EXAMPLES = [
  {
    title: "Count listening experiences by medium",
    query: `${PREFIXES}
SELECT ?medium (COUNT(?le) AS ?experiences)
WHERE {
  ?le a led:ListeningExperience ;
      led:has_medium ?medium .
}
GROUP BY ?medium
ORDER BY DESC(?experiences)`,
  },
  {
    title: "Listeners with the most experiences",
    query: `${PREFIXES}
SELECT ?listener (SAMPLE(?name) AS ?label) (COUNT(?le) AS ?experiences)
WHERE {
  ?le a led:ListeningExperience ;
      event:agent ?listener .
  OPTIONAL { ?listener rdfs:label ?name }
}
GROUP BY ?listener
ORDER BY DESC(?experiences)
LIMIT 25`,
  },
  {
    title: "Experiences of broadcast music, with their dates",
    query: `${PREFIXES}
SELECT ?le ?date ?evidence
WHERE {
  ?le a led:ListeningExperience ;
      led:has_medium led:Medium.Broadcast ;
      event:time ?t .
  ?t rdfs:label ?date .
  OPTIONAL { ?le led:has_evidence_text ?evidence }
}
LIMIT 50`,
  },
  {
    title: "Composers whose works were heard most often",
    query: `${PREFIXES}
SELECT ?composer (SAMPLE(?name) AS ?label) (COUNT(DISTINCT ?le) AS ?experiences)
WHERE {
  ?le a led:ListeningExperience ;
      dct:subject ?performance .
  ?performance mo:performance_of ?work .
  ?work mo:composer ?composer .
  OPTIONAL { ?composer rdfs:label ?name }
}
GROUP BY ?composer
ORDER BY DESC(?experiences)
LIMIT 25`,
  },
  {
    title: "Experiences not yet reviewed",
    query: `${PREFIXES}
SELECT ?le ?submitted
WHERE {
  ?le a led:ListeningExperience ;
      dct:dateSubmitted ?submitted .
  FILTER NOT EXISTS { ?le dct:dateApproved ?approved }
}
ORDER BY DESC(?submitted)
LIMIT 50`,
  },
];

const els = {
  editor: document.getElementById("sparql-query"),
  run: document.getElementById("sparql-run"),
  examples: document.getElementById("sparql-examples"),
  status: document.getElementById("sparql-status"),
  results: document.getElementById("sparql-results"),
  csv: document.getElementById("sparql-csv"),
  open: document.getElementById("sparql-open"),
};
let lastJson = null;

for (const [i, ex] of EXAMPLES.entries()) {
  const o = document.createElement("option");
  o.value = i;
  o.textContent = ex.title;
  els.examples.appendChild(o);
}
const fromUrl = new URLSearchParams(location.search).get("query");
els.editor.value = fromUrl || EXAMPLES[0].query;
updateOpenLink();

els.examples.addEventListener("change", () => {
  if (els.examples.value === "") return;
  els.editor.value = EXAMPLES[+els.examples.value].query;
  updateOpenLink();
});
els.editor.addEventListener("input", updateOpenLink);
els.editor.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
    e.preventDefault();
    run();
  }
  if (e.key === "Tab") {
    e.preventDefault();
    const { selectionStart: s, selectionEnd: t, value } = els.editor;
    els.editor.value = value.slice(0, s) + "  " + value.slice(t);
    els.editor.selectionStart = els.editor.selectionEnd = s + 2;
  }
});
els.run.addEventListener("click", run);
els.csv.addEventListener("click", downloadCsv);

function params(query) {
  const p = new URLSearchParams();
  p.set("query", query);
  p.set("default-graph-uri", GRAPH);
  p.set("named-graph-uri", GRAPH);
  return p;
}

function updateOpenLink() {
  els.open.href = `${ENDPOINT}?${params(els.editor.value)}`;
}

async function run() {
  const query = els.editor.value;
  history.replaceState(null, "", `?${new URLSearchParams({ query })}`);
  els.status.className = "sparql-status";
  els.status.textContent = "Running…";
  els.results.innerHTML = "";
  els.csv.hidden = true;
  const t0 = performance.now();
  try {
    const r = await fetch(ENDPOINT, {
      method: "POST",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
        Accept: "application/sparql-results+json, application/json;q=0.9",
      },
      body: params(query),
    });
    const text = await r.text();
    if (!r.ok) throw new Error(`The endpoint answered ${r.status}.\n${text.slice(0, 1500)}`);
    let json;
    try {
      json = JSON.parse(text);
    } catch {
      throw new Error("The endpoint did not return SPARQL JSON results. CONSTRUCT and DESCRIBE queries can be opened on data.open.ac.uk instead.");
    }
    lastJson = json;
    render(json, performance.now() - t0);
  } catch (err) {
    els.status.className = "sparql-status error";
    els.status.textContent = String(err.message || err);
  }
}

function render(json, ms) {
  if (typeof json.boolean === "boolean") {
    els.status.textContent = `Answer: ${json.boolean}`;
    return;
  }
  const vars = json.head.vars;
  const rows = json.results.bindings;
  els.status.textContent = `${rows.length.toLocaleString()} result${rows.length === 1 ? "" : "s"} in ${(ms / 1000).toFixed(2)} s`;
  const table = document.createElement("table");
  table.className = "results";
  const thead = table.createTHead().insertRow();
  for (const v of vars) {
    const th = document.createElement("th");
    th.textContent = v;
    thead.appendChild(th);
  }
  const tbody = table.createTBody();
  for (const b of rows) {
    const tr = tbody.insertRow();
    for (const v of vars) tr.insertCell().appendChild(cell(b[v]));
  }
  const wrap = document.createElement("div");
  wrap.className = "table-wrap";
  wrap.appendChild(table);
  els.results.appendChild(wrap);
  els.csv.hidden = rows.length === 0;
}

function cell(term) {
  const frag = document.createDocumentFragment();
  if (!term) return frag;
  if (term.type === "uri") {
    const a = document.createElement("a");
    a.textContent = term.value;
    a.href = term.value.startsWith(LEXP) ? `${base}lexp/${term.value.slice(LEXP.length)}/` : term.value;
    frag.appendChild(a);
  } else {
    frag.append(term.value);
    const meta = term["xml:lang"] ? `@${term["xml:lang"]}` : "";
    if (meta) {
      const s = document.createElement("span");
      s.className = "lit-meta";
      s.textContent = ` ${meta}`;
      frag.appendChild(s);
    }
  }
  return frag;
}

function downloadCsv() {
  if (!lastJson || !lastJson.head) return;
  const vars = lastJson.head.vars;
  const esc = (s) => `"${String(s ?? "").replace(/"/g, '""')}"`;
  const lines = [vars.map(esc).join(",")];
  for (const b of lastJson.results.bindings) lines.push(vars.map((v) => esc(b[v] && b[v].value)).join(","));
  const blob = new Blob([lines.join("\n")], { type: "text/csv" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "led-query-results.csv";
  a.click();
  URL.revokeObjectURL(a.href);
}
