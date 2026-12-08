# LED static explorer: strategy proposal

8 Dec 2026

## Summary

We propose a build script that reads the per-experience LED RDF graphs, renders one static HTML page per entity, and indexes the pages with Pagefind for full-text search with facets. Everything runs in GitHub Actions and publishes to GitHub Pages, with no server and no database to maintain.

- **Source of truth:** the RDF graph, as the 12,380 `database/<id>/graph.ttl` files committed in the repository. The site is a disposable rendering of them.
- **Pages:** one per listening experience (12,380), plus pages for people, sources, places, works and the controlled vocabularies, all cross-linked.
- **Browse and search:** Pagefind gives free-text search plus facet filters (medium, environment, century, place, source type, genre, instrument, language, review status) entirely in the browser.
- **Linked data kept:** each page embeds its own Turtle/JSON-LD and keeps the original LED URIs, so the RDF remains reusable.
- **Look:** the LED logo and the Open University palette from the STEM research archive page.

## What the data looks like

The repository (`led`, remote `enridaga/led`) holds one N-Triples dump and a per-experience split of it. The site is built from the per-experience graphs, because the dump is too large to push and stays local.

- `archives/led-SNAPSHOT.nt`: 131 MB, 621,679 triples (8.7 MB as .bz2). Snapshot dated 12 Aug 2025, git-ignored.
- `database/<id>/graph.ttl` + `README.md`: 12,380 folders, one per listening experience, produced by SPARQL Anything (`fx`) and `bin/md.py`. Each graph is the experience plus its neighbours up to four hops.
- `database/listening-experiences.csv`: the list of experience URIs and ids.

### Main classes

| Class | Instances | Role in the site |
| --- | --- | --- |
| `led:ListeningExperience` | 12,380 | Core record, one page each |
| `mo:Performance` | 14,869 | What was heard: performers, instruments, genre, place |
| `mo:MusicalExpression` | 10,706 | The piece (title, composer) |
| `foaf:Person` / `foaf:Group` / `mo:MusicArtist` | 3,976 / 763 / 7,227 | Listeners, performers, composers, authors |
| `bibo:Excerpt` | 8,347 | Evidence text quoted from a source |
| `dbo:WrittenWork` + `bibo:Book`, `Manuscript`, letters | about 3,500 | Sources the evidence comes from |
| `geo:SpatialObject` | 2,135 | Places (DBpedia cities and LED's own venues) |
| `time:TemporalEntity` / `time:Interval` | 9,050 / 503 | EDTF dates, often fuzzy ("mid September, 1516") |

### Facet candidates

| Facet | Property path from the experience | Coverage | Distinct values (examples) |
| --- | --- | --- | --- |
| Medium | `led:has_medium` | 12,271 | Live 11,371, Playback 473, Broadcast 427 |
| Environment | `led:has_environment` (multi) | most | Accompanied, Indoor, Public, Domestic, Outdoor, Solitary |
| Date / century | `event:time` (EDTF) | 12,161 | 1300s to 2000s; peak 1800s and 1900s |
| Place | `event:place`, with `geo:sfIntersects` to the city | 11,246 | London 811, Royal Festival Hall 594, Paris 586 |
| Listener | `event:agent` | 15,149 links | Named people and groups |
| Listener gender, nationality, occupation, religion, social status | on the listener | 1,700 to 3,000 | Useful but sparse |
| Source and source type | `led:is_reported_in`, `led:hasSourceType` | 12,375 | chronicle, epistolary, memoir, published, official |
| Composer / work | `dct:subject` → performance → `mo:performance_of` → `mo:composer` | 6,173 composer links | |
| Performer | `dct:subject` → `mo:performer` | 18,194 links | |
| Genre | performance `mo:genre` | 13,333 | Opera, Classical music, Hymn, Song, Jazz |
| Instrument | performance `mo:instrument` | 22,401 | Human voice, Piano, Orchestra, Church organ |
| Language of evidence | `dct:language` | 10,370 | English 9,737, Russian 604 |
| Review status | `dct:dateApproved` present or not | 10,891 approved | 1,489 not yet reviewed |

### Data issues the build must handle

- **Evidence text lives in two places:** `led:has_evidence_text` on 4,013 experiences, and `rdf:value` on a linked `bibo:Excerpt` for most of the rest (HTML fragments).
- **Contributor accounts:** `meta:initial_graph` points at 68 user graphs named after OU usernames. These should not be published.
- **Inconsistent values:** `foaf:gender` mixes plain and typed literals; places duplicate (New_York vs New_York_City); a few malformed performance URIs. The build will normalise these for display without touching the RDF.
- **No coordinates in the dump.** Not a problem, since no map is planned.
- **Dates are fuzzy.** EDTF values with unknown digits (`18uu`) need a year range for the date facet.

## Architecture

The site is generated in four steps, each driven by SPARQL so that the page content is defined by queries over the graph, not by hand-written data files.

```
RDF graph            Load               Query              Render               Publish
12,380 graph.ttl ->  fastrdf        ->  SPARQL per     ->  Jinja2 to HTML   ->  Pagefind index
in database/         in-memory store    page type          + .ttl, JSON-LD      GitHub Pages
                     \______________ GitHub Actions runs these steps on every push ______________/
```

Editing the RDF and pushing it is the only way content changes; the HTML and search index are rebuilt from it each time.

1. **Load.** Read all `database/<id>/graph.ttl` files into one in-memory graph with Python and `fastrdf` (Rust engine, SPARQL 1.1, results as Polars DataFrames). Triples shared across files (people, places, sources) merge into one copy. Each file holds the experience plus its neighbourhood up to four hops, so everything a page needs is present.
2. **Query.** One SPARQL `CONSTRUCT` or `SELECT` per page type lives in a `queries/` folder (experience, person, source, place, work, vocabulary term, facet index). Changing what a page shows means changing a query.
3. **Render.** Jinja2 templates turn each result into HTML. Every page also gets its own `.ttl` and an embedded JSON-LD block, and keeps the original LED URI as its identifier.
4. **Index and publish.** Pagefind indexes the built HTML, reading facet values from `data-pagefind-filter` attributes and sort keys from `data-pagefind-sort`. A GitHub Actions workflow runs the build on every push and deploys to GitHub Pages.

### Page types

| Page | About | Content |
| --- | --- | --- |
| Home | 1 | Logo, project text, search box, entry points by facet, a few featured experiences |
| Search | 1 | Pagefind search with facet sidebar, result snippets, sort by date |
| Listening experience | 12,380 | Evidence text, listener, date, place, medium, environment, what was heard (work, composer, performers, instruments, genre), source and pages, review status, citation, RDF download |
| Person / group | about 12,000 | Name, life dates, nationality, occupation; experiences as listener, as performer, as composer, as author |
| Source | about 3,500 | Bibliographic record, parent collection, all experiences reported in it |
| Place | about 2,100 | Name, containing city or country, experiences there |
| Musical work | about 10,700 | Title, composer, experiences in which it was heard |
| Vocabulary term | about 30 | Medium, environment, source type, genre, instrument: definition and linked experiences |
| Browse indexes | about 10 | A–Z or count-ordered lists per facet, so the data is browsable without JavaScript and crawlable by search engines |
| About / data | 2 to 3 | Project history, credits (OU, RCM, AHRC), licence, how to cite, download of the full dump |

All pages together come to roughly 40,000 small HTML files, well within GitHub Pages limits (1 GB site). If size becomes a concern, person and work pages with a single experience can be folded into the experience page.

### Search and facets

- **Indexed for search:** experience pages only, so a hit is always a listening experience. Indexed text = evidence text, work titles, names of listener, performers and composer, source title, place.
- **Facets (filters):** medium, environment, century and decade, place (city level), country, source type, genre, instrument, language, review status. Listener and composer work better as search text or browse pages than as filters, because they have thousands of values.
- **Sorting:** by date of the experience (lower bound of the EDTF range), and by relevance.
- **Deep links:** filter state goes in the URL, so a filtered view can be shared or cited in teaching material.
- **No JavaScript:** experience pages and browse indexes still work; only the search page needs it.

### Repository layout

A `site/` folder in `enridaga/led` with `queries/`, `templates/`, `static/` (CSS, logo), `build.py` and `.github/workflows/pages.yml`. The build reads the existing `database/` folder, so no data is duplicated. The RDF is the only content; HTML is never committed.

## Look and feel

The site will follow the [OU STEM research archive page for LED](https://research-archive.stem.open.ac.uk/led/), which is the closer of the two references, and credit the [RCM project page](https://www.rcm.ac.uk/research/archivedprojects/listeningexperiencedatabase/) as the partner.

- **Logo:** the LED logo used on the OU page is a 130 × 118 px PNG in a single dark red (about #900010) on a transparent background. It is too small for a large header or for high-density screens, so a vector or larger original would be better.
- **Colours (from the OU page):** headings in OU navy #24285C, dark bands #2E2E37, light panels #F5F5F5, body text #181818 on white. The logo's red works as the accent for links and active filters.
- **Type:** headings in Arial as on the OU page, body in the system sans-serif stack. No web fonts to load.
- **RCM page:** dark navy bands (#111125, #313147), a magenta accent (#C4003E) and Futura PT. We would not copy RCM branding, only acknowledge the partnership in the footer.
- **Layout:** OU-style header with the LED logo, a simple top menu (Search, Browse, About, Data), wide content column, facet sidebar on the search page, footer with credits, licence and contact.

## Plan to Christmas

A read-only site is realistic before the break if the scope stays at experience pages, search with facets, and the main entity pages.

1. **Week of 14 Dec:** build script, experience pages, Pagefind search with the first facets (medium, environment, century, place, source type). Preview on GitHub Pages.
2. **Week of 21 Dec:** person, source, place and work pages, browse indexes, About and Data pages, styling with the logo. Review with Helen.
3. **January:** data clean-up for display, accessibility check, then curation workflow design with Jason.

## Decisions and open questions

Decided on 8 Dec 2026:

- **Unreviewed records:** published, with a visible "not reviewed" label and a review-status facet (agreed with Helen).
- **Evidence text:** shown in full for all experiences, including excerpts from in-copyright books.
- **Map:** not needed.
- **Location:** the site lives in the same repository as the data (`enridaga/led`), as a static website.
- **Scope:** read-only. No editing, no login, and nothing carried over from the earlier CMS analysis; the design starts from scratch.
- **Input data:** the per-experience `database/<id>/graph.ttl` files, not the snapshot, which is too large to push.
- **RDF library:** `fastrdf` for Python.
- **Licence:** CC BY-NC-SA 4.0 for the data and the site content.

Still open, with the default used until answered:

- [ ] **Contributor accounts:** not shown.
- [ ] **Facets:** the list above; listener attributes appear on person pages, not as filters.
- [ ] **URLs:** short paths such as `/lexp/1363621374/`, with the original LED URI shown on each page.
- [ ] **Logo:** the 130 × 118 PNG from the OU page until an SVG or larger file is available.
- [ ] **fastrdf licence:** fastrdf is under the Business Source License 1.1, which its maintainers say is not open source. Research, teaching and non-commercial use are free, but anyone reusing the build code commercially would need a licence. Is that acceptable for a fully open project? The build only uses plain SPARQL, so switching back to an open library later would be a small change.
- [ ] **Python version:** fastrdf needs Python 3.12 or newer; the GitHub Actions runner will use 3.12.
