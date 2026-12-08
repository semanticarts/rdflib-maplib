import logging

import pytest
from rdflib import BNode, Dataset, Graph, Literal, URIRef, Variable

import rdflib_maplib  # noqa: F401
from rdflib_maplib.store import _query_form

EX = "http://example.org/"
A, B, C = URIRef(EX + "a"), URIRef(EX + "b"), URIRef(EX + "c")
P, Q = URIRef(EX + "p"), URIRef(EX + "q")
G1 = URIRef(EX + "g1")


@pytest.fixture
def g():
    g = Graph(store="maplib")
    g.bind("ex", EX)
    g.add((A, P, B))
    g.add((A, P, C))
    g.add((B, Q, Literal(5)))
    return g


def run_without_rdflib_engine(monkeypatch):
    """Make the rdflib SPARQL engine fail, so a passing test proves maplib ran it."""
    from rdflib.plugins.sparql import processor

    def boom(*a, **k):
        raise AssertionError("rdflib SPARQL engine was used")

    monkeypatch.setattr(processor.SPARQLProcessor, "query", boom)
    monkeypatch.setattr(processor.SPARQLUpdateProcessor, "update", boom)


def test_select_runs_in_maplib(g, monkeypatch):
    run_without_rdflib_engine(monkeypatch)
    res = g.query("SELECT ?o WHERE { ex:a ex:p ?o } ORDER BY ?o")
    assert [row.o for row in res] == [B, C]
    assert res.vars == [Variable("o")]


def test_select_literals_and_aggregates(g):
    res = list(g.query("SELECT (SUM(?v) AS ?total) WHERE { ?s ex:q ?v }"))
    assert res[0][0] == Literal(5)


def test_ask(g):
    assert g.query("ASK { ex:a ex:p ex:b }").askAnswer is True
    assert bool(g.query("ASK { ex:a ex:p ex:q }")) is False


def test_construct(g):
    res = g.query("CONSTRUCT { ?o ex:inv ?s } WHERE { ?s ex:p ?o }")
    assert set(res.graph) == {(B, URIRef(EX + "inv"), A), (C, URIRef(EX + "inv"), A)}


def test_init_bindings(g):
    res = g.query("SELECT ?o WHERE { ?s ex:p ?o }", initBindings={"s": A})
    assert {row.o for row in res} == {B, C}


def test_bnode_binding_falls_back_to_rdflib(g):
    b = BNode()
    g.add((b, P, A))
    res = g.query("SELECT ?o WHERE { ?s ex:p ?o }", initBindings={"s": b})
    assert [row.o for row in res] == [A]


def test_query_scoped_to_named_graph():
    ds = Dataset(store="maplib")
    ds.add((A, P, B))
    ds.graph(G1).add((A, P, C))
    named = ds.graph(G1)
    assert {r.o for r in named.query(f"SELECT ?o WHERE {{ <{A}> <{P}> ?o }}")} == {C}
    assert {r.o for r in ds.query(f"SELECT ?o WHERE {{ <{A}> <{P}> ?o }}")} == {B}
    res = ds.query(f"SELECT ?g ?o WHERE {{ GRAPH ?g {{ <{A}> <{P}> ?o }} }}")
    assert {(r.g, r.o) for r in res} == {(G1, C)}


def test_default_union_query():
    ds = Dataset(store="maplib", default_union=True)
    ds.add((A, P, B))
    ds.graph(G1).add((A, P, C))
    assert {r.o for r in ds.query(f"SELECT ?o WHERE {{ <{A}> <{P}> ?o }}")} == {B, C}


def test_update_runs_in_maplib(g, monkeypatch):
    run_without_rdflib_engine(monkeypatch)
    g.update("INSERT { ?o ex:inv ?s } WHERE { ?s ex:p ?o }")
    assert (B, URIRef(EX + "inv"), A) in g
    g.update("DELETE DATA { ex:a ex:p ex:b }")
    assert (A, P, B) not in g


def test_update_named_graph():
    ds = Dataset(store="maplib")
    named = ds.graph(G1)
    named.update(f"INSERT DATA {{ <{A}> <{P}> <{B}> }}")
    assert (A, P, B) in named
    assert (A, P, B) not in ds.default_graph


def test_update_sees_pending_additions(g):
    g.add((C, P, A))
    g.update("DELETE WHERE { ex:c ex:p ?o }")
    assert (C, P, A) not in g


def test_query_errors_propagate(g):
    with pytest.raises(Exception):
        g.query("SELECT ?x WHERE { ?x ex:p ")


def test_query_form_detection():
    assert _query_form("PREFIX a: <x#y>\n# comment\nSELECT * {}") == "SELECT"
    assert _query_form("base <http://x/> construct {} where {}") == "CONSTRUCT"
    assert _query_form("ASK{}") == "ASK"
    assert _query_form("INSERT DATA {}") is None
