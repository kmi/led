# LED: Listening Experience Database

Open data from the [Listening Experience Database](https://research-archive.stem.open.ac.uk/led/) (LED): 12,380 documented experiences of listening to music, taken from diaries, letters, memoirs and other sources from the 14th to the 21st century. LED is run by the Open University's Music Department (FASS) and the Knowledge Media Institute (KMi).

The RDF graphs are the only source of content. A static website for browsing and searching them is generated from these graphs.

## Contents

| Path | What it is |
|---|---|
| `database/<id>/graph.ttl` | One Turtle file per listening experience, with its listener, music, performance, place, time, source and evidence text |
| `database/listening-experiences.csv` | Index of all experience identifiers |
| `site/` | Static website generator (Python, fastrdf, Jinja2, Pagefind). See [site/README.md](site/README.md) |
| `fx/` | SPARQL Anything queries that split the full archive into per-experience graphs |
| `bin/` | Helper scripts |
| `docs/` | Design notes for the static site |

The data is also available as linked data at [data.open.ac.uk](https://data.open.ac.uk/), with a SPARQL endpoint at `https://data.open.ac.uk/sparql` (graph `http://data.open.ac.uk/context/led`).

## Regenerating the graphs

The full archive `archives/led-SNAPSHOT.nt` is too large for the repository and is kept locally. Use [SPARQL Anything](https://sparql-anything.cc/) (`fx`) to regenerate the graphs from it:

```bash
fx -q fx/listening-experiences.sparql -l archives/led-SNAPSHOT.nt -o database/listening-experiences.csv
fx -q fx/types.sparql -l archives/led-SNAPSHOT.nt -o database/types.csv
fx -q fx/generate-turtles.sparql -l archives/led-SNAPSHOT.nt -v database/listening-experiences.csv -p database/?id/graph.ttl
```

## Website

`site/build.py` turns the graphs into a read-only website with faceted search. GitHub Actions rebuilds and publishes it to GitHub Pages whenever `database/` or `site/` changes on `main`. Build instructions are in [site/README.md](site/README.md).

## Licence

The data and the site content are licensed under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/).
