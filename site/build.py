"""Build the LED static explorer from the RDF graphs in database/<id>/graph.ttl.

The RDF is the only source of content. This script:
  1. loads every graph.ttl into one in-memory fastrdf model,
  2. runs the SPARQL queries in queries/*.rq (each returns item, field, value, kind),
  3. renders HTML pages with the Jinja2 templates in templates/,
  4. leaves the output in _site/, ready for Pagefind to index.

Usage:  python build.py [--base /led/] [--out _site] [--limit N]
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import html
import json
import os
import re
import shutil
import sys
import time
import unicodedata
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote

import nh3
from fastrdf import Model
from jinja2 import Environment, FileSystemLoader, select_autoescape

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
REPO_URL = "https://github.com/enridaga/led"
REPO_BRANCH = "main"

LEXP = "http://data.open.ac.uk/led/lexp/"
EXCERPT_TYPE = "http://purl.org/ontology/bibo/Excerpt"

LANGUAGES = {
    "eng": "English", "rus": "Russian", "ger": "German", "deu": "German",
    "ita": "Italian", "fre": "French", "fra": "French", "pol": "Polish",
    "hun": "Hungarian", "dut": "Dutch", "nld": "Dutch", "spa": "Spanish",
}
NRS = {"A": "Higher managerial", "B": "Intermediate managerial", "C1": "Supervisory, clerical",
       "C2": "Skilled manual", "D": "Semi-skilled and unskilled manual", "E": "Casual or lowest grade"}
ISCO = {"0": "Armed forces", "1": "Managers", "2": "Professionals", "3": "Technicians and associate professionals",
        "4": "Clerical support workers", "5": "Service and sales workers", "6": "Skilled agricultural workers",
        "7": "Craft and related trades workers", "8": "Plant and machine operators", "9": "Elementary occupations"}

# Facet thresholds: values used by fewer experiences stay searchable as text but are not offered as filters.
MIN_PLACE = 20
MIN_GENRE = 10
MIN_INSTRUMENT = 10
LIST_CAP = 300  # longest list of experiences printed on an entity page


# ---------------------------------------------------------------- helpers

def slugify(text: str, maxlen: int = 50) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    return text[:maxlen].strip("-") or "item"


def short_hash(uri: str) -> str:
    return hashlib.md5(uri.encode()).hexdigest()[:6]


def local_name(uri: str) -> str:
    parts = [p for p in re.split(r"[/#]", uri.rstrip("/")) if p]
    tail = parts[-1]
    # LED IRIs often end in a numeric timestamp after the name: .../person/Henry+VIII/1385571722835
    if tail.isdigit() and len(parts) > 1 and not parts[-2].isdigit() and "." not in parts[-2]:
        tail = parts[-2]
    return unquote(tail.replace("+", " ")).replace("_", " ")


def ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def strip_tags(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def clean_html(fragment: str) -> str:
    return nh3.clean(
        fragment,
        tags={"p", "br", "em", "i", "strong", "b", "blockquote", "ul", "ol", "li", "sup", "sub", "u"},
        attributes={},
    ).strip()


def plain_to_html(text: str) -> str:
    paras = [p.strip() for p in re.split(r"\n\s*\n|\r\n\r\n", text) if p.strip()]
    return "".join(f"<p>{html.escape(p).replace(chr(10), '<br>')}</p>" for p in paras)


def snippet(text: str, n: int = 220) -> str:
    text = strip_tags(text)
    return text if len(text) <= n else text[: n].rsplit(" ", 1)[0] + "…"


def year_range(uri: str, times: dict) -> tuple[int | None, int | None]:
    """Lower and upper year of a time resource, read from its EDTF-style IRI."""
    begin = first(times.get(uri, {}).get("begin"))
    end = first(times.get(uri, {}).get("end"))
    if begin:
        lo, _ = year_range(begin, {})
        hi = year_range(end, {})[1] if end else None
        return lo, hi or lo
    m = re.search(r"/(?:edtf|day|year|month|interval)/([0-9u]{4})", uri)
    if not m:
        return None, None
    y = m.group(1)
    if y.isdigit():
        return int(y), int(y)
    m2 = re.match(r"^(\d+)(u+)$", y)
    if m2:
        lo = int(m2.group(1)) * 10 ** len(m2.group(2))
        return lo, lo + 10 ** len(m2.group(2)) - 1
    return None, None


def first(values):
    return values[0] if values else None


# ---------------------------------------------------------------- data access

class Data:
    """Query results, indexed as item -> field -> [values] (order kept, duplicates dropped)."""

    def __init__(self, model: Model):
        self.model = model
        self.tables: dict[str, dict[str, dict[str, list[str]]]] = {}
        self.iri: set[str] = set()

    def run(self, name: str):
        query = (HERE / "queries" / f"{name}.rq").read_text()
        df = self.model.query(query)
        table: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        for item, field, value, kind in df.iter_rows():
            item = item.strip("<>")
            if kind == "iri":
                self.iri.add(value)
            vals = table[item][field]
            if value not in vals:
                vals.append(value)
        self.tables[name] = table
        return table


# ---------------------------------------------------------------- the build

class Site:
    def __init__(self, data: Data, base: str, out: Path):
        self.d = data
        self.base = base
        self.out = out
        t = data.tables
        self.exp = t["experiences"]
        self.perf = t["performances"]
        self.works = t["works"]
        self.agents = t["agents"]
        self.sources = t["sources"]
        self.places = t["places"]
        self.times = t["times"]
        self.labels_raw = t["labels"]
        self.pages: dict[str, dict] = {}  # uri -> {kind, url, title}
        self.env = Environment(
            loader=FileSystemLoader(HERE / "templates"),
            autoescape=select_autoescape(["html"]),
            trim_blocks=True, lstrip_blocks=True,
        )
        self.env.globals.update(base=base, repo_url=REPO_URL, year=time.strftime("%Y"))

    # -------- labels and links

    def label(self, uri: str) -> str:
        rec = self.labels_raw.get(uri)
        if rec:
            for f in ("label", "title", "name", "nick"):
                if rec.get(f):
                    return rec[f][0].strip()
        if uri.startswith("urn:iso:std:iso:639"):
            code = uri.rsplit(":", 1)[-1]
            return LANGUAGES.get(code, code)
        if uri.startswith("urn:x-nrsuk:social:"):
            g = uri.rsplit(":", 1)[-1]
            return f"NRS social grade {g} ({NRS.get(g, '')})".replace(" ()", "")
        if uri.startswith("urn:x-isco08:"):
            g = uri.rsplit(":", 1)[-1]
            return f"ISCO-08 group {g}: {ISCO.get(g, '')}".rstrip(": ")
        name = local_name(uri)
        name = re.sub(r"^(Medium|ListeningEnvironment|SocioEconomicStatus)\.", "", name)
        return name[:1].upper() + name[1:]

    def register(self, uri: str, kind: str, title: str | None = None, url: str | None = None):
        if uri in self.pages:
            return self.pages[uri]
        title = title or self.label(uri)
        if url is None:
            url = f"{kind}/{slugify(title)}-{short_hash(uri)}/"
        self.pages[uri] = {"kind": kind, "url": url, "title": title, "uri": uri}
        return self.pages[uri]

    def link(self, uri: str) -> dict:
        page = self.pages.get(uri)
        if page:
            return {"label": page["title"], "href": self.base + page["url"], "uri": uri}
        return {"label": self.label(uri), "href": None, "uri": uri}

    def links(self, uris) -> list[dict]:
        return [self.link(u) for u in uris or []]

    # -------- model

    def prepare(self):
        exp, perf = self.exp, self.perf

        self.term_kinds = {
            "medium": ("Medium", "medium"),
            "environment": ("Listening environment", "environment"),
            "genre": ("Genre", "genre"),
            "instrument": ("Instrument", "instrument"),
            "source_type": ("Source type", "source-type"),
            "language": ("Language", "language"),
        }
        self.term_les = defaultdict(list)       # (kind, uri) -> [le]
        self.listener_les = defaultdict(list)
        self.performer_les = defaultdict(list)
        self.work_les = defaultdict(list)
        self.source_les = defaultdict(list)
        self.place_les = defaultdict(list)       # LE happened at this place
        self.within_les = defaultdict(list)      # LE happened somewhere inside this place
        self.composer_works = defaultdict(list)
        self.writer_works = defaultdict(list)
        self.author_sources = defaultdict(lambda: defaultdict(list))
        self.children = defaultdict(list)

        types = defaultdict(set)
        for s, rec in self.sources.items():
            for t in rec.get("type", []):
                types[s].add(t)

        # Experiences: resolve evidence, source, dates.
        self.les = {}
        for le, rec in exp.items():
            le_id = le.replace(LEXP, "")
            info = {"uri": le, "id": le_id}
            reported = first(rec.get("reported_in"))
            excerpt = source = None
            if reported and EXCERPT_TYPE in types.get(reported, ()):
                excerpt = reported
                source = first(self.sources.get(excerpt, {}).get("part_of"))
            elif reported:
                source = reported
            ex = self.sources.get(excerpt, {}) if excerpt else {}
            src = self.sources.get(source, {}) if source else {}
            parent = first(src.get("part_of"))
            par = self.sources.get(parent, {}) if parent else {}

            if rec.get("evidence"):
                info["evidence_html"] = plain_to_html(rec["evidence"][0])
                info["evidence_text"] = rec["evidence"][0]
            elif ex.get("text"):
                info["evidence_html"] = clean_html(ex["text"][0])
                info["evidence_text"] = strip_tags(ex["text"][0])
            else:
                info["evidence_html"] = ""
                info["evidence_text"] = ""

            info["source"] = source
            info["pages"] = first(rec.get("pages")) or first(ex.get("pages"))
            info["pages_manuscript"] = first(rec.get("pages_manuscript"))
            info["source_type"] = (src.get("source_type") or par.get("source_type") or [None])[0]
            info["language"] = (ex.get("language") or src.get("language") or par.get("language") or [None])[0]
            t = first(rec.get("time"))
            info["time"] = t
            info["date_label"] = self.label(t) if t else "Date unknown"
            lo, hi = year_range(t, self.times) if t else (None, None)
            info["year"] = lo
            info["year_hi"] = hi
            info["century"] = f"{ordinal(lo // 100 + 1)} century" if lo is not None else None
            info["reviewed"] = bool(rec.get("approved"))
            info["approved"] = (first(rec.get("approved")) or "")[:10]
            info["submitted"] = (first(rec.get("submitted")) or "")[:10]
            info["comment"] = rec.get("comment", [])
            info["medium"] = rec.get("medium", [])
            info["environment"] = rec.get("environment", [])
            info["places"] = rec.get("place", [])
            info["performances"] = rec.get("performance", [])
            listeners = list(rec.get("listener", []))
            for p in info["performances"]:
                for a in perf.get(p, {}).get("listener", []):
                    if a not in listeners:
                        listeners.append(a)
            info["listeners"] = listeners
            self.les[le] = info

        # Indexes for entity pages.
        for le, info in self.les.items():
            for a in info["listeners"]:
                self.listener_les[a].append(le)
            for m in info["medium"]:
                self.term_les[("medium", m)].append(le)
            for e in info["environment"]:
                self.term_les[("environment", e)].append(le)
            if info["source_type"]:
                self.term_les[("source_type", info["source_type"])].append(le)
            if info["language"]:
                self.term_les[("language", info["language"])].append(le)
            if info["source"]:
                self.source_les[info["source"]].append(le)
            places = set(info["places"])
            genres, instruments, works = [], [], []
            for p in info["performances"]:
                prec = perf.get(p, {})
                places.update(prec.get("place", []))
                for w in prec.get("work", []):
                    works.append(w)
                for a in prec.get("performer", []):
                    if le not in self.performer_les[a]:
                        self.performer_les[a].append(le)
                genres += prec.get("genre", [])
                instruments += prec.get("instrument", [])
            for w in works:
                if le not in self.work_les[w]:
                    self.work_les[w].append(le)
            for g in dict.fromkeys(genres):
                self.term_les[("genre", g)].append(le)
            for i in dict.fromkeys(instruments):
                self.term_les[("instrument", i)].append(le)
            within = set()
            for pl in places:
                self.place_les[pl].append(le)
                for w in self.places.get(pl, {}).get("within", []):
                    if w not in places:
                        within.add(w)
            for w in within:
                self.within_les[w].append(le)
            info["all_places"] = sorted(places | within, key=self.label)
            info["genres"] = list(dict.fromkeys(genres))
            info["instruments"] = list(dict.fromkeys(instruments))
            info["works"] = list(dict.fromkeys(works))

        for w, rec in self.works.items():
            for a in rec.get("composer", []):
                self.composer_works[a].append(w)
            for a in rec.get("writer", []):
                self.writer_works[a].append(w)

        source_uris = set(self.source_les)
        frontier = list(source_uris)
        while frontier:
            s = frontier.pop()
            for parent in self.sources.get(s, {}).get("part_of", []):
                if s not in self.children[parent]:
                    self.children[parent].append(s)
                if parent not in source_uris:
                    source_uris.add(parent)
                    frontier.append(parent)
        self.source_uris = source_uris
        for s in source_uris:
            rec = self.sources.get(s, {})
            for role in ("author", "editor", "translator"):
                for a in rec.get(role, []):
                    self.author_sources[a][role].append(s)

        # Register pages (URL + title) before rendering so links resolve.
        for le, info in self.les.items():
            info["title"] = self.le_title(info)
            self.register(le, "lexp", info["title"], f"lexp/{info['id']}/")
        agents = (set(self.listener_les) | set(self.performer_les) | set(self.composer_works)
                  | set(self.writer_works) | set(self.author_sources))
        for a in agents:
            self.register(a, "agent")
        for w in set(self.work_les) | {w for ws in self.composer_works.values() for w in ws}:
            self.register(w, "work")
        for s in source_uris:
            self.register(s, "source")
        for p in set(self.place_les) | set(self.within_les):
            self.register(p, "place")
        for (kind, uri) in self.term_les:
            self.register(uri, "term", url=f"{self.term_kinds[kind][1]}/{slugify(self.label(uri))}-{short_hash(uri)}/")
        self.agent_uris = agents

    def le_title(self, info) -> str:
        names = [self.label(a) for a in info["listeners"]][:3]
        who = ", ".join(names[:-1]) + (" and " if len(names) > 1 else "") + names[-1] if names else "Unnamed listener"
        if len(info["listeners"]) > 3:
            who += " and others"
        works = []
        for p in info["performances"]:
            for w in self.perf.get(p, {}).get("work", []):
                works.append(self.label(w))
        works = list(dict.fromkeys(works))
        if works:
            what = f"“{works[0]}”" + (" and other music" if len(works) > 1 else "")
        else:
            what = "music"
        return f"{who} listening to {what}"

    # -------- summaries

    def le_summary(self, le: str) -> dict:
        info = self.les[le]
        return {
            "href": self.base + self.pages[le]["url"],
            "title": info["title"],
            "date": info["date_label"],
            "snippet": snippet(info["evidence_text"], 200),
            "reviewed": info["reviewed"],
            "year": info["year"] if info["year"] is not None else 99999,
        }

    def le_list(self, les, cap: int = LIST_CAP):
        items = sorted((self.le_summary(le) for le in dict.fromkeys(les)), key=lambda x: (x["year"], x["title"]))
        return {"items": items[:cap], "total": len(items), "truncated": len(items) > cap}

    # -------- facets for Pagefind

    def facets(self, info) -> list[tuple[str, str]]:
        f = []
        for m in info["medium"]:
            f.append(("medium", self.label(m)))
        for e in info["environment"]:
            f.append(("environment", self.label(e)))
        if info["century"]:
            f.append(("century", info["century"]))
        else:
            f.append(("century", "Date unknown"))
        for p in info["all_places"]:
            if len(self.place_les.get(p, [])) + len(self.within_les.get(p, [])) >= MIN_PLACE:
                f.append(("place", self.label(p)))
        if info["source_type"]:
            f.append(("source type", self.label(info["source_type"])))
        for g in info["genres"]:
            if len(self.term_les[("genre", g)]) >= MIN_GENRE:
                f.append(("genre", self.label(g)))
        for i in info["instruments"]:
            if len(self.term_les[("instrument", i)]) >= MIN_INSTRUMENT:
                f.append(("instrument", self.label(i)))
        if info["language"]:
            f.append(("language", self.label(info["language"])))
        f.append(("review status", "Reviewed" if info["reviewed"] else "Not reviewed"))
        return list(dict.fromkeys(f))

    # -------- writing

    def write(self, url: str, template: str, **ctx):
        path = self.out / url / "index.html" if url.endswith("/") or url == "" else self.out / url
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.env.get_template(template).render(**ctx), encoding="utf-8")

    def render_experiences(self):
        for le, info in self.les.items():
            performances = []
            for p in info["performances"]:
                prec = self.perf.get(p, {})
                works = []
                for w in prec.get("work", []):
                    wrec = self.works.get(w, {})
                    works.append({"work": self.link(w), "composers": self.links(wrec.get("composer")),
                                  "writers": self.links(wrec.get("writer"))})
                performances.append({
                    "works": works,
                    "performers": self.links(prec.get("performer")),
                    "instruments": self.links(prec.get("instrument")),
                    "genres": self.links(prec.get("genre")),
                    "places": self.links(prec.get("place")),
                })
            src = info["source"]
            source = None
            if src:
                srec = self.sources.get(src, {})
                parent = first(srec.get("part_of"))
                source = {
                    "link": self.link(src),
                    "authors": self.links(srec.get("author")),
                    "parent": self.link(parent) if parent else None,
                    "type": self.link(info["source_type"]) if info["source_type"] else None,
                }
            self.write(
                self.pages[le]["url"], "experience.html",
                le=info, page_title=info["title"], source=source, performances=performances,
                listeners=self.links(info["listeners"]),
                places=self.links(info["places"]),
                medium=self.links(info["medium"]),
                environment=self.links(info["environment"]),
                language=self.link(info["language"]) if info["language"] else None,
                facets=self.facets(info),
                graph_url=f"{REPO_URL}/blob/{REPO_BRANCH}/database/{info['id']}/graph.ttl",
                raw_url=f"https://raw.githubusercontent.com/enridaga/led/{REPO_BRANCH}/database/{info['id']}/graph.ttl",
            )

    def render_agents(self):
        for a in self.agent_uris:
            rec = self.agents.get(a, {})
            facts = []
            def add(name, field, is_link=True):
                vals = rec.get(field, [])
                if vals:
                    facts.append((name, self.links(vals) if is_link else [{"label": v.capitalize(), "href": None} for v in vals]))
            add("Born", "birth"); add("Birthplace", "birth_place"); add("Died", "death"); add("Place of death", "death_place")
            add("Nationality", "nationality"); add("Occupation", "occupation"); add("Religion", "religion")
            add("Gender", "gender", is_link=False); add("Social status", "social_status")
            sections = []
            if self.listener_les.get(a):
                sections.append(("As listener", self.le_list(self.listener_les[a])))
            if self.performer_les.get(a):
                sections.append(("As performer", self.le_list(self.performer_les[a])))
            work_sections = []
            if self.composer_works.get(a):
                work_sections.append(("Works composed", sorted(self.links(self.composer_works[a]), key=lambda x: x["label"])))
            if self.writer_works.get(a):
                work_sections.append(("Works written (texts, libretti)", sorted(self.links(self.writer_works[a]), key=lambda x: x["label"])))
            for role, title in (("author", "Sources written"), ("editor", "Sources edited"), ("translator", "Sources translated")):
                if self.author_sources.get(a, {}).get(role):
                    work_sections.append((title, sorted(self.links(self.author_sources[a][role]), key=lambda x: x["label"])))
            external = [u for u in [a] + rec.get("same_as", []) if u.startswith("http") and "data.open.ac.uk" not in u]
            self.write(self.pages[a]["url"], "entity.html", page_title=self.pages[a]["title"], kind_label="Person or group",
                       uri=a, facts=facts, sections=sections, link_sections=work_sections, external=external,
                       notes=rec.get("comment", []) + rec.get("description", []))

    def render_works(self):
        for w in [u for u, p in self.pages.items() if p["kind"] == "work"]:
            rec = self.works.get(w, {})
            facts = []
            if rec.get("composer"):
                facts.append(("Composer", self.links(rec["composer"])))
            if rec.get("writer"):
                facts.append(("Text by", self.links(rec["writer"])))
            if rec.get("genre"):
                facts.append(("Genre", self.links(rec["genre"])))
            sections = [("Heard in", self.le_list(self.work_les.get(w, [])))] if self.work_les.get(w) else []
            self.write(self.pages[w]["url"], "entity.html", page_title=self.pages[w]["title"], kind_label="Musical work",
                       uri=w, facts=facts, sections=sections, link_sections=[], external=[], notes=[])

    def render_sources(self):
        for s in self.source_uris:
            rec = self.sources.get(s, {})
            facts = []
            for name, field in (("Author", "author"), ("Editor", "editor"), ("Translator", "translator"),
                                ("Part of", "part_of"), ("Source type", "source_type"), ("Publisher", "publisher"),
                                ("Published", "issued"), ("Date", "date"), ("Place of publication", "pub_place"),
                                ("Language", "language"), ("Status", "status")):
                if rec.get(field):
                    facts.append((name, self.links(rec[field])))
            for name, field in (("Volume", "volume"), ("Number", "number"), ("Issue", "issue"), ("ISBN", "isbn")):
                if rec.get(field):
                    facts.append((name, [{"label": v, "href": None} for v in rec[field]]))
            external = [u for u in rec.get("uri", []) + rec.get("referenced_by", []) if u.startswith("http") and "libezproxy" not in u]
            les = list(self.source_les.get(s, []))
            sections = [("Experiences reported in this source", self.le_list(les))] if les else []
            link_sections = []
            if self.children.get(s):
                link_sections.append(("Parts of this source", sorted(self.links(self.children[s]), key=lambda x: x["label"])))
            self.write(self.pages[s]["url"], "entity.html", page_title=self.pages[s]["title"], kind_label="Source",
                       uri=s, facts=facts, sections=sections, link_sections=link_sections, external=external,
                       notes=rec.get("description", []) + rec.get("comment", []))

    def render_places(self):
        for p in [u for u, pg in self.pages.items() if pg["kind"] == "place"]:
            rec = self.places.get(p, {})
            facts = []
            if rec.get("within"):
                facts.append(("Within", self.links(rec["within"])))
            sections = []
            if self.place_les.get(p):
                sections.append(("Experiences here", self.le_list(self.place_les[p])))
            if self.within_les.get(p):
                sections.append(("Experiences at places within " + self.pages[p]["title"], self.le_list(self.within_les[p])))
            external = [p] if p.startswith("http://dbpedia.org/") else []
            self.write(self.pages[p]["url"], "entity.html", page_title=self.pages[p]["title"], kind_label="Place",
                       uri=p, facts=facts, sections=sections, link_sections=[], external=external, notes=[],
                       search_filter=("place", self.pages[p]["title"]))

    def render_terms(self):
        facet_names = {"medium": "medium", "environment": "environment", "genre": "genre",
                       "instrument": "instrument", "source_type": "source type", "language": "language"}
        for (kind, uri), les in self.term_les.items():
            label, _ = self.term_kinds[kind]
            external = [uri] if uri.startswith("http://dbpedia.org/") else []
            self.write(self.pages[uri]["url"], "entity.html", page_title=self.pages[uri]["title"], kind_label=label,
                       uri=uri, facts=[], sections=[("Listening experiences", self.le_list(les))], link_sections=[],
                       external=external, notes=[], search_filter=(facet_names[kind], self.pages[uri]["title"]))

    def render_browse(self):
        groups = [
            ("listeners", "Listeners", [a for a in self.listener_les]),
            ("performers", "Performers", [a for a in self.performer_les]),
            ("composers", "Composers", [a for a in self.composer_works]),
            ("works", "Musical works", [u for u, p in self.pages.items() if p["kind"] == "work"]),
            ("sources", "Sources", [s for s in self.source_les]),
            ("places", "Places", [u for u, p in self.pages.items() if p["kind"] == "place"]),
            ("genres", "Genres", [u for (k, u) in self.term_les if k == "genre"]),
            ("instruments", "Instruments", [u for (k, u) in self.term_les if k == "instrument"]),
        ]
        counts = {}
        def count(uri):
            if uri in self.listener_les or uri in self.performer_les:
                return len(set(self.listener_les.get(uri, [])) | set(self.performer_les.get(uri, [])))
            for k in self.term_kinds:
                if (k, uri) in self.term_les:
                    return len(self.term_les[(k, uri)])
            return len(self.work_les.get(uri, []) or self.source_les.get(uri, []) or
                       (self.place_les.get(uri, []) + self.within_les.get(uri, [])))
        index = []
        for key, title, uris in groups:
            items = sorted(({"label": self.pages[u]["title"], "href": self.base + self.pages[u]["url"], "count": count(u)}
                            for u in set(uris)), key=lambda x: (x["label"].lower()))
            counts[key] = len(items)
            index.append({"key": key, "title": title, "count": len(items)})
            if len(items) <= 400:
                self.write(f"browse/{key}/", "browse.html", page_title=title, items=items, letters=None, key=key)
                continue
            by_letter = defaultdict(list)
            for it in items:
                c = unicodedata.normalize("NFKD", it["label"][:1]).encode("ascii", "ignore").decode().upper()
                by_letter[c if c.isalpha() else "#"].append(it)
            letters = sorted(by_letter)
            for c in letters:
                url = f"browse/{key}/{'0' if c == '#' else c.lower()}/"
                self.write(url, "browse.html", page_title=f"{title}: {c}", items=by_letter[c], letters=letters, key=key,
                           current=c, group_title=title)
            self.write(f"browse/{key}/", "browse.html", page_title=title, items=None, letters=letters, key=key,
                       group_title=title, sizes={c: len(by_letter[c]) for c in letters})
        self.write("browse/", "browse_index.html", page_title="Browse", groups=index)
        return counts

    def render_static_pages(self, counts):
        les = list(self.les.values())
        stats = {
            "experiences": len(les),
            "reviewed": sum(1 for i in les if i["reviewed"]),
            "listeners": len(self.listener_les),
            "sources": len(self.source_les),
            "works": sum(1 for p in self.pages.values() if p["kind"] == "work"),
            "places": sum(1 for p in self.pages.values() if p["kind"] == "place"),
        }
        centuries = defaultdict(int)
        for i in les:
            if i["year"] is not None:
                centuries[(i["year"] // 100) * 100] += 1
        century_rows = [{"label": f"{ordinal(c // 100 + 1)} century", "start": c, "count": n} for c, n in sorted(centuries.items())]
        # A stable, varied selection of experiences with substantial evidence for the home page.
        candidates = [i for i in les if 250 <= len(i["evidence_text"]) <= 900 and i["reviewed"] and i["listeners"]]
        candidates.sort(key=lambda i: hashlib.md5(i["id"].encode()).hexdigest())
        featured = [self.le_summary(i["uri"]) for i in candidates[:6]]
        media = sorted(((self.label(u), len(v)) for (k, u), v in self.term_les.items() if k == "medium"), key=lambda x: -x[1])
        self.write("", "home.html", page_title="Listening Experience Database", stats=stats, featured=featured,
                   centuries=century_rows, media=media, is_home=True)
        self.write("search/", "search.html", page_title="Search")
        self.write("about/", "about.html", page_title="About", stats=stats)
        self.write("data/", "data.html", page_title="Data", stats=stats)
        self.write("sparql/", "sparql.html", page_title="SPARQL")
        self.write("credits/", "credits.html", page_title="Credits")
        self.write("404.html", "404.html", page_title="Page not found")

    def copy_static(self):
        dest = self.out / "static"
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(HERE / "static", dest)
        (self.out / ".nojekyll").write_text("")


def load_model(limit: int | None) -> Model:
    files = sorted(glob.glob(str(REPO / "database" / "*" / "graph.ttl")))
    if limit:
        files = files[:limit]
    model = Model()
    t = time.time()
    for i, f in enumerate(files, 1):
        model.read(f, format="turtle")
        if i % 2000 == 0:
            print(f"  loaded {i}/{len(files)} graphs", flush=True)
    print(f"Loaded {len(files)} graphs in {time.time() - t:.0f}s", flush=True)
    return model


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default=os.environ.get("SITE_BASE", "/led/"), help="URL path the site is served under")
    ap.add_argument("--out", default=str(HERE / "_site"))
    ap.add_argument("--limit", type=int, default=None, help="only load the first N graphs (for quick tests)")
    args = ap.parse_args()
    base = "/" + args.base.strip("/") + "/" if args.base.strip("/") else "/"
    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    data = Data(load_model(args.limit))
    for name in ("labels", "experiences", "performances", "works", "agents", "sources", "places", "times"):
        t = time.time()
        table = data.run(name)
        print(f"Query {name}: {len(table)} items ({time.time() - t:.1f}s)", flush=True)

    site = Site(data, base, out)
    site.prepare()
    t = time.time()
    site.copy_static()
    site.render_experiences()
    site.render_agents()
    site.render_works()
    site.render_sources()
    site.render_places()
    site.render_terms()
    counts = site.render_browse()
    site.render_static_pages(counts)
    kinds = defaultdict(int)
    for p in site.pages.values():
        kinds[p["kind"]] += 1
    print(f"Rendered {sum(kinds.values())} entity pages {dict(kinds)} in {time.time() - t:.0f}s")


if __name__ == "__main__":
    sys.exit(main())
