import json

import pytest
from rdflib import BNode, Dataset, Graph, Literal, URIRef
from rdflib.compare import isomorphic
from rdflib.graph import DATASET_DEFAULT_GRAPH_ID

import rdflib_maplib  # noqa: F401
from rdflib_maplib import MaplibStore

EX = "http://example.org/"
A, B = URIRef(EX + "a"), URIRef(EX + "b")
P = URIRef(EX + "p")
G1 = URIRef(EX + "g1")

TTL = f"""
@prefix ex: <{EX}> .
ex:a ex:p ex:b, "hello"@en, 42 ;
     ex:q [ ex:p "nested" ] .
"""

TRIG = f"""
@prefix ex: <{EX}> .
ex:a ex:p ex:b .
ex:g1 {{ ex:a ex:p "in g1" . }}
"""

NQUADS = f"""<{EX}a> <{EX}p> <{EX}b> .
<{EX}a> <{EX}p> "in g1" <{EX}g1> .
"""

RDFXML = f"""<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns:ex="{EX}">
  <rdf:Description rdf:about="{EX}a"><ex:p rdf:resource="{EX}b"/></rdf:Description>
</rdf:RDF>
"""

JSONLD = json.dumps({"@id": EX + "a", EX + "p": {"@id": EX + "b"}})


def reference(data, fmt):
    return Graph().parse(data=data, format=fmt)


@pytest.mark.parametrize("store", ["maplib", "default"])
@pytest.mark.parametrize(
    "ml_fmt,rdflib_fmt,data",
    [
        ("ml-ttl", "turtle", TTL),
        ("ml-turtle", "turtle", TTL),
        ("ml-nt", "nt", f"<{EX}a> <{EX}p> \"x\" .\n_:b <{EX}p> <{EX}b> .\n"),
        ("ml-ntriples", "nt", f"<{EX}a> <{EX}p> <{EX}b> .\n"),
        ("ml-xml", "xml", RDFXML),
        ("ml-json-ld", "json-ld", JSONLD),
    ],
)
def test_triple_parsers(store, ml_fmt, rdflib_fmt, data):
    g = Graph(store=store)
    g.parse(data=data, format=ml_fmt)
    assert isomorphic(g, reference(data, rdflib_fmt))


@pytest.mark.parametrize("store", ["maplib", "default"])
@pytest.mark.parametrize("ml_fmt,data", [("ml-trig", TRIG), ("ml-nquads", NQUADS)])
def test_quad_parsers(store, ml_fmt, data):
    ds = Dataset(store=store)
    ds.parse(data=data, format=ml_fmt)
    assert (A, P, B) in ds.default_graph
    assert (A, P, Literal("in g1")) in ds.graph(G1)
    assert (A, P, Literal("in g1")) not in ds.default_graph


def test_quad_parser_into_named_sink_graph():
    ds = Dataset(store="maplib")
    target = ds.graph(URIRef(EX + "target"))
    target.parse(data=TRIG, format="ml-trig")
    assert (A, P, B) in target
    assert (A, P, Literal("in g1")) in ds.graph(G1)


def test_parse_file(tmp_path):
    path = tmp_path / "data.ttl"
    path.write_text(TTL)
    g = Graph(store="maplib")
    g.parse(path, format="ml-ttl")
    assert len(g) == 5


def test_relative_iris_use_base():
    g = Graph(store="maplib")
    g.parse(data="<a> <p> <b> .", format="ml-ttl", publicID=EX)
    assert (A, P, B) in g


def test_repeated_parses_do_not_merge_bnodes():
    data = f"_:x <{EX}p> <{EX}b> .\n"
    for store in ("maplib", "default"):
        g = Graph(store=store)
        g.parse(data=data, format="ml-nt")
        g.parse(data=data, format="ml-nt")
        assert len(g) == 2, store


def test_parse_appends_to_existing(tmp_path):
    g = Graph(store="maplib")
    g.add((A, P, Literal("before")))
    g.parse(data=TTL, format="ml-ttl")
    assert (A, P, Literal("before")) in g
    assert len(g) == 6


def test_strict_option():
    bad = f'<{EX}a> <{EX}p> "abc"^^<http://www.w3.org/2001/XMLSchema#integer> .\n'
    g = Graph(store="maplib")
    g.parse(data=bad, format="ml-nt")  # maplib drops it with a warning
    assert len(g) == 0
    with pytest.raises(Exception):
        Graph(store="maplib").parse(data=bad, format="ml-nt", strict=True)


@pytest.mark.parametrize("store", ["maplib", "default"])
@pytest.mark.parametrize(
    "ml_fmt,rdflib_fmt",
    [
        ("ml-ttl", "turtle"),
        ("ml-nt", "nt"),
        ("ml-ntriples", "nt"),
        ("ml-xml", "xml"),
        ("ml-json-ld", "json-ld"),
    ],
)
def test_triple_serializers(store, ml_fmt, rdflib_fmt):
    g = Graph(store=store)
    g.parse(data=TTL, format="turtle")
    out = g.serialize(format=ml_fmt)
    assert isinstance(out, str) and out
    assert isomorphic(Graph().parse(data=out, format=rdflib_fmt), reference(TTL, "turtle"))


@pytest.mark.parametrize("store", ["maplib", "default"])
@pytest.mark.parametrize("ml_fmt,rdflib_fmt", [("ml-trig", "trig"), ("ml-nquads", "nquads")])
def test_quad_serializers(store, ml_fmt, rdflib_fmt):
    ds = Dataset(store=store)
    ds.parse(data=TRIG, format="trig")
    out = ds.serialize(format=ml_fmt)
    back = Dataset().parse(data=out, format=rdflib_fmt)
    assert (A, P, B) in back.default_graph
    assert (A, P, Literal("in g1")) in back.graph(G1)
    assert (A, P, Literal("in g1")) not in back.default_graph


def test_named_graph_trig_serialization():
    ds = Dataset(store="maplib")
    ds.graph(G1).add((A, P, B))
    ds.add((A, P, Literal("default")))
    back = Dataset().parse(data=ds.graph(G1).serialize(format="ml-trig"), format="trig")
    assert (A, P, B) in back.graph(G1)
    assert len(back.default_graph) == 0


def test_serialize_to_bytes_and_file(tmp_path):
    g = Graph(store="maplib")
    g.add((A, P, B))
    assert g.serialize(format="ml-nt", encoding="utf-8") == f"<{A}> <{P}> <{B}> .\n".encode()
    path = tmp_path / "out.nt"
    g.serialize(path, format="ml-nt")
    assert path.read_text() == f"<{A}> <{P}> <{B}> .\n"


def test_serialize_empty():
    assert Graph(store="maplib").serialize(format="ml-nt") == ""
    assert Dataset(store="maplib").serialize(format="ml-trig").strip() == ""


def test_bnodes_shared_across_graphs_in_copy():
    ds = Dataset()
    b = BNode()
    ds.add((b, P, A, G1))
    ds.add((A, P, b))
    back = Dataset().parse(data=ds.serialize(format="ml-nquads"), format="nquads")
    (b1,) = back.graph(G1).subjects(P, A)
    assert back.default_graph.value(A, P) == b1


def test_prefixes_used_in_turtle():
    g = Graph(store="maplib")
    g.bind("ex", EX)
    g.add((A, P, B))
    assert "ex:a" in g.serialize(format="ml-ttl")
