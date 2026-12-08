# LED static site

A read-only website for the Listening Experience Database, generated from the RDF graphs in `../database/<id>/graph.ttl`. The RDF is the only content: change the graphs, push, and the site is rebuilt.

## How it works

1. `build.py` loads every `graph.ttl` into one in-memory graph with [fastrdf](https://pypi.org/project/fastrdf/).
2. Each file in `queries/` is a SPARQL query that returns rows of `(item, field, value, kind)`. The `VALUES` block at the top of each query decides which properties a page shows and under which field name.
3. Jinja2 templates in `templates/` render one page per listening experience, person or group, musical work, source, place and vocabulary term, plus browse indexes.
4. [Pagefind](https://pagefind.app/) indexes the experience pages. Facets come from `data-pagefind-filter` attributes in `templates/experience.html`; `static/search.js` is the faceted search page.

## Build locally

Requires Python 3.12 or newer (fastrdf).

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r site/requirements.txt
python site/build.py --base / --out site/_site     # about 2 minutes; --limit 500 for a quick test
python -m pagefind --site site/_site
python -m http.server --directory site/_site 8000  # then open http://localhost:8000/
```

## Publishing

`.github/workflows/pages.yml` builds and deploys to GitHub Pages on every push to `main` that touches `database/` or `site/`. In the repository settings, set Pages to deploy from GitHub Actions.

## Licences

LED data and site content: CC BY-NC-SA 4.0. fastrdf is distributed under the Business Source License 1.1 (free for research, teaching and non-commercial use).
