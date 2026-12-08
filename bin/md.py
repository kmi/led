from rdflib import Graph, URIRef
from rdflib.namespace import RDF, RDFS
import sys
import os
import re

id = sys.argv[1]

g = Graph()
g.parse("database/" + id + "/graph.ttl")

ListeningExperience = URIRef("http://led.kmi.open.ac.uk/term/ListeningExperience")

def label(n):
    for s, p, o in g.triples((n, RDFS.label, None)):
        return o
    if type(n) == URIRef:
        if '#' in str(n):
            return str(n).rpartition('#')[-1]
        return os.path.basename(str(n)) 
    else:
        return str(n)

def ilink(s):
    anc = re.sub(r"[\s,:]+", "-", str(s))
    return anc

def anchor(u):
    return "<a id=\"" + ilink(str(u)) + "\"></a>"

def field(p):
    return label(p)

def value(o):
    global sections
    if type(o) == URIRef and o in sections:
        return '[' + label(o) + '](#' + ilink(label(o)) + ')' 
    elif type(o) == URIRef:
        return '*' + label(o) + '*' 
    return label(o)


def printSection(u):
    global MD
    plist = []
    for s, p, o in g.triples((u, None, None)):
        plist.append(p)
    plist = set(plist)
    for p in plist:
        MD = MD + ["### " + field(p)]
        values = []
        for ss, pp, o in g.triples((u, p, None)):
            values.append(o)
        values = set(values)
        pref = (" - " if (len(values) > 1) else "\n")
        for v in values:
            MD = MD + [pref + value(v)]

sections = []
for s, p, o in g.triples((None, None, None)):
    sections.append(s)

sections = set(sections)
MD = ["# Listening Experience " + id]
for le, p, o in g.triples((None, RDF.type, ListeningExperience)):
    sections.remove(le)
    printSection(le)

for su in sections:
    if su == le:
        continue
    MD = MD + ["## " + label(su)]
    printSection(su)

outputFile = "database/" + id + "/README.md"

with open(outputFile, "w") as f:
    f.write("\n\n".join(MD))




