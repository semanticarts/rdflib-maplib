"""rdflib parsers (``ml-ttl``, ``ml-nt``, ...) that parse with maplib.

Into a Graph backed by a MaplibStore, the data is read by maplib straight into
the target graph. Into any other store, maplib parses into a temporary Model
whose triples are then added to the rdflib graph.

maplib stores literals in canonical form (``"01"^^xsd:integer`` becomes
``"1"``) and by default drops ill-typed literals with a warning; pass
``strict=True`` to ``Graph.parse`` to raise instead.
"""

from __future__ import annotations

from typing import Any, Dict, Iterator, Optional, Tuple

from maplib import DEFAULT_GRAPH, Model, add_triples
from rdflib.graph import Graph
from rdflib.parser import InputSource, Parser
from rdflib.term import BNode, Node, URIRef

from .store import MaplibStore, _INTERNAL_GRAPHS
from .terms import json_rows

__all__ = [
    "MaplibTurtleParser",
    "MaplibNTriplesParser",
    "MaplibNQuadsParser",
    "MaplibTriGParser",
    "MaplibRDFXMLParser",
    "MaplibJSONLDParser",
]

#: Graph.parse keyword arguments passed on to maplib's Model.read.
_READ_OPTIONS = ("strict", "checked", "parallel", "known_contexts", "triples_batch_size")


def _read_bytes(source: InputSource) -> bytes:
    stream = source.getByteStream()
    if stream is None:
        stream = source.getCharacterStream()
    data = stream.read()
    return data.encode("utf-8") if isinstance(data, str) else bytes(data)


def _named_graphs(model: Model) -> list:
    raw = model.query(
        "SELECT DISTINCT ?g WHERE { GRAPH ?g { ?s ?p ?o } }",
        include_graphs=[],
        return_format="json",
    )
    return [str(r["g"]) for r in json_rows(raw) if str(r["g"]) not in _INTERNAL_GRAPHS]


def iter_model(model: Model, graph: Optional[str]) -> Iterator[Tuple[Node, Node, Node]]:
    """Iterate the triples of one graph of a Model as rdflib terms."""
    raw = model.query(
        f"SELECT ?s ?p ?o WHERE {{ GRAPH <{graph or DEFAULT_GRAPH}> {{ ?s ?p ?o }} }}",
        include_graphs=[],
        return_format="json",
    )
    for row in json_rows(raw):
        yield row["s"], row["p"], row["o"]


class _MaplibParser(Parser):
    maplib_format: str = ""
    #: The format can have named graphs.
    quads: bool = False
    #: Refuse to parse into a store that cannot keep named graphs.
    requires_context: bool = False

    def parse(self, source: InputSource, sink: Graph, **kwargs: Any) -> None:  # type: ignore[override]
        if self.requires_context and not sink.store.context_aware:
            raise ValueError(f"{self.maplib_format} needs a context-aware store")
        options: Dict[str, Any] = {k: kwargs[k] for k in _READ_OPTIONS if k in kwargs}
        options["format"] = self.maplib_format
        base = kwargs.get("base") or source.getPublicId() or source.getSystemId()
        if base:
            options["base_iri"] = str(base)
        data = _read_bytes(source)

        store = sink.store
        if isinstance(store, MaplibStore):
            self._into_maplib(store, sink, data, options)
        else:
            tmp = Model()
            tmp.read(data, **options)
            self._into_rdflib(tmp, sink)

    def _into_maplib(
        self, store: MaplibStore, sink: Graph, data: bytes, options: Dict[str, Any]
    ) -> None:
        model = store.model  # flushes pending additions first
        store._pristine = False
        target = store._key(sink)
        if not self.quads or target is None:
            # Triples go to the sink's graph; for TriG / N-Quads into the default
            # graph, named graphs are created as they appear in the document.
            model.read(data, graph=target, **options)
            store._empty_graphs.discard(target)
            return
        # Quads into a named sink graph: the document's default graph goes to the
        # sink's graph and its named graphs keep their names.
        tmp = Model()
        tmp.read(data, **options)
        add_triples(tmp, model, source_graph=None, target_graph=target)
        for name in _named_graphs(tmp):
            add_triples(tmp, model, source_graph=name, target_graph=name)
        store._empty_graphs.discard(target)

    def _into_rdflib(self, tmp: Model, sink: Graph) -> None:
        bnodes: Dict[str, BNode] = {}

        def fresh(term: Node) -> Node:
            # maplib labels restart for every parse; give each parse new BNodes.
            if isinstance(term, BNode):
                return bnodes.setdefault(str(term), BNode())
            return term

        sink.addN(
            (fresh(s), p, fresh(o), sink) for s, p, o in iter_model(tmp, None)
        )
        if not self.quads or not sink.store.context_aware:
            return
        for name in _named_graphs(tmp):
            ctx = Graph(store=sink.store, identifier=URIRef(name))
            sink.store.addN(
                (fresh(s), p, fresh(o), ctx) for s, p, o in iter_model(tmp, name)
            )


class MaplibTurtleParser(_MaplibParser):
    maplib_format = "turtle"


class MaplibNTriplesParser(_MaplibParser):
    maplib_format = "ntriples"


class MaplibRDFXMLParser(_MaplibParser):
    maplib_format = "rdf/xml"


class MaplibJSONLDParser(_MaplibParser):
    maplib_format = "json-ld"
    quads = True


class MaplibNQuadsParser(_MaplibParser):
    maplib_format = "nquads"
    quads = True
    requires_context = True


class MaplibTriGParser(_MaplibParser):
    maplib_format = "trig"
    quads = True
    requires_context = True
