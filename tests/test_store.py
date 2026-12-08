import pytest
from maplib import Model
from rdflib import RDF, XSD, BNode, ConjunctiveGraph, Dataset, Graph, Literal, URIRef
from rdflib.graph import DATASET_DEFAULT_GRAPH_ID
from rdflib.store import NO_STORE, VALID_STORE

import rdflib_maplib  # noqa: F401  (installs the Graph(store=Model) hook)
from rdflib_maplib import MaplibStore

EX = "http://example.org/"
A, B, C = URIRef(EX + "a"), URIRef(EX + "b"), URIRef(EX + "c")
P, Q = URIRef(EX + "p"), URIRef(EX + "q")
G1, G2 = URIRef(EX + "g1"), URIRef(EX + "g2")


@pytest.fixture
def g():
    return Graph(store="maplib")


def test_store_plugin_name(g):
    assert isinstance(g.store, MaplibStore)


def test_add_contains_len(g):
    g.add((A, P, Literal("x")))
    g.add((A, P, Literal(1)))
    g.add((A, Q, B))
    assert len(g) == 3
    assert (A, P, Literal("x")) in g
    assert (A, P, Literal(1)) in g
    assert (A, P, Literal(2)) not in g
    assert set(g.objects(A, P)) == {Literal("x"), Literal(1)}


def test_duplicates_are_ignored(g):
    g.add((A, P, B))
    g.add((A, P, B))
    assert len(g) == 1


def test_literal_kinds_round_trip(g):
    lits = [
        Literal("hello", lang="en"),
        Literal("multi\nline \"quoted\" \\ text"),
        Literal(1.5),
        Literal(True),
        Literal("2020-01-01", datatype=XSD.date),
        Literal("custom", datatype=URIRef(EX + "dt")),
        Literal("ünïcødé ✓"),
    ]
    for lit in lits:
        g.add((A, P, lit))
    assert set(g.objects(A, P)) == set(lits)


def test_ill_typed_literal_raises(g):
    g.add((A, P, Literal("abc", datatype=XSD.integer)))
    with pytest.raises(Exception):
        len(g)


def test_blank_nodes_keep_identity(g):
    b = BNode()
    g.add((b, P, Literal("x")))
    g.add((A, Q, b))
    g.add((b, Q, b))
    assert set(g.subjects(P, Literal("x"))) == {b}
    assert g.value(A, Q) == b
    assert (b, Q, b) in g
    assert len(list(g.triples((b, None, None)))) == 2


def test_blank_nodes_across_flushes(g):
    b = BNode()
    g.add((b, P, Literal("x")))
    assert len(g) == 1  # flushes
    g.add((A, Q, b))
    assert g.value(A, Q) == b
    assert g.value(b, P) == Literal("x")


def test_remove(g):
    b = BNode()
    g.add((A, P, B))
    g.add((A, P, C))
    g.add((A, Q, b))
    g.add((b, P, C))
    g.remove((A, P, B))
    assert (A, P, B) not in g
    assert len(g) == 3
    g.remove((b, None, None))
    assert (b, P, C) not in g
    assert len(g) == 2
    g.remove((None, None, None))
    assert len(g) == 0


def test_set_and_value(g):
    g.set((A, P, Literal(1)))
    g.set((A, P, Literal(2)))
    assert g.value(A, P) == Literal(2)


def test_existing_model_and_shared_store():
    model = Model()
    model.reads(f"<{A}> <{P}> <{B}> .\n", format="ntriples")
    g1 = Graph(store=model)
    g2 = Graph(store=model)
    assert g1.store is g2.store
    assert (A, P, B) in g1
    g1.add((A, P, C))
    assert (A, P, C) in g2  # pending addition visible through the other Graph
    assert model.size() == 2


def test_dataset_over_existing_model():
    model = Model()
    model.reads(f"<{A}> <{P}> <{B}> .\n", format="ntriples", graph=str(G1))
    ds = Dataset(store=model)
    assert (A, P, B) in ds.graph(G1)
    assert G1 in {c.identifier for c in ds.graphs()}


def test_named_graph_view(g):
    model = g.store.model
    named = Graph(store=g.store, identifier=G1)
    named.add((A, P, B))
    assert len(named) == 1
    assert len(g) == 0
    assert model.size(str(G1)) == 1


def test_dataset_graphs():
    ds = Dataset(store="maplib")
    ds.add((A, P, B))
    ds.graph(G1).add((A, P, C))
    ds.add((A, Q, C, G2))
    ids = {c.identifier for c in ds.graphs()}
    assert {DATASET_DEFAULT_GRAPH_ID, G1, G2} <= ids
    assert set(ds.quads((A, None, None, None))) == {
        (A, P, B, DATASET_DEFAULT_GRAPH_ID),
        (A, P, C, G1),
        (A, Q, C, G2),
    }
    assert len(ds.graph(G1)) == 1
    assert len(ds) == 3  # distinct triples over all graphs, as with the Memory store
    ds.add((A, P, B, G1))
    assert len(ds) == 3
    ds.remove_graph(G1)
    assert G1 not in {c.identifier for c in ds.graphs()}


def test_empty_graph_is_listed():
    ds = Dataset(store="maplib")
    ds.graph(G1)
    assert G1 in {c.identifier for c in ds.graphs()}


def test_bnode_named_graph():
    ds = Dataset(store="maplib")
    gid = BNode()
    ds.graph(gid).add((A, P, B))
    assert gid in {c.identifier for c in ds.graphs()}
    assert (A, P, B) in ds.graph(gid)
    assert (A, P, B) not in ds.default_graph


def test_default_union():
    ds = Dataset(store="maplib", default_union=True)
    ds.graph(G1).add((A, P, B))
    ds.graph(G2).add((A, P, C))
    assert set(ds.objects(A, P)) == {B, C}


def test_conjunctive_graph():
    cg = ConjunctiveGraph(store="maplib")
    cg.get_context(G1).add((A, P, B))
    cg.add((A, P, C))
    assert set(cg.objects(A, P)) == {B, C}
    assert set(cg.contexts((A, P, B))) == {cg.get_context(G1)}


def test_contexts_of_triple():
    ds = Dataset(store="maplib")
    ds.add((A, P, B, G1))
    ds.add((A, P, B, G2))
    ds.add((A, P, C, G2))
    assert {c.identifier for c in ds.contexts((A, P, B))} >= {G1, G2}


def test_namespaces(g):
    g.bind("ex", EX)
    assert g.store.namespace("ex") == URIRef(EX)
    assert g.store.prefix(URIRef(EX)) == "ex"
    assert ("ex", URIRef(EX)) in list(g.namespaces())


def test_persistence(tmp_path):
    path = tmp_path / "graph.maplib"
    ds = Dataset(store="maplib")
    assert ds.open(str(path), create=False) == NO_STORE
    assert ds.open(str(path), create=True) == VALID_STORE
    b = BNode()
    ds.add((A, P, B))
    ds.add((b, P, Literal("x"), G1))
    ds.close()
    assert path.exists()

    ds2 = Dataset(store="maplib")
    ds2.open(str(path))
    assert (A, P, B) in ds2
    assert len(ds2.graph(G1)) == 1
    ds2.add((A, Q, B))
    ds2.close()
    assert Model.deserialize(str(path)).size() == 2


def test_store_constructor_path(tmp_path):
    path = str(tmp_path / "m.maplib")
    g = Graph(store=MaplibStore(path))
    g.add((A, P, B))
    g.close()
    assert (A, P, B) in Graph(store=MaplibStore(path))


def test_open_refuses_used_store(g, tmp_path):
    g.add((A, P, B))
    with pytest.raises(ValueError):
        g.open(str(tmp_path / "db"))


def test_rejects_quoted_and_bad_terms(g):
    with pytest.raises(TypeError):
        g.add((Literal("x"), P, B))


def test_batch_size_flushes():
    store = MaplibStore(batch_size=3)
    g = Graph(store=store)
    for i in range(7):
        g.add((A, P, Literal(i)))
    assert store._model.size() == 6  # two batches written, one pending
    assert len(g) == 7


def test_rdf_type_helpers(g):
    g.add((A, RDF.type, B))
    assert list(g.subjects(RDF.type, B)) == [A]


def test_canonical_literals_still_match(g):
    from decimal import Decimal

    g.add((A, P, Literal("01", datatype=XSD.integer)))
    g.add((A, P, Literal(Decimal("1.50"))))
    g.add((A, P, Literal("s", datatype=XSD.string)))
    g.add((A, P, Literal("hi", lang="en-GB")))
    assert (A, P, Literal("01", datatype=XSD.integer)) in g
    assert (A, P, Literal(Decimal("1.50"))) in g
    assert (A, P, Literal("s", datatype=XSD.string)) in g
    assert (A, P, Literal("hi", lang="en-GB")) in g
    g.remove((A, P, Literal(Decimal("1.50"))))
    assert len(g) == 3
