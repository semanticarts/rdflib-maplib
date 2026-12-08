"""rdflib serializers (``ml-ttl``, ``ml-nt``, ...) that serialize with maplib.

A graph backed by a MaplibStore is written by maplib directly. Any other graph is
first copied into a temporary maplib Model.

Which graphs are written:

* a ``Graph``: that graph (for ``ml-trig`` / ``ml-nquads`` named by its IRI);
* a ``Dataset`` / ``ConjunctiveGraph`` in ``ml-trig``, ``ml-nquads`` or
  ``ml-json-ld``: every graph; in a triples-only format, its default graph.
"""

from __future__ import annotations

import re
from typing import IO, Any, Dict, List, Optional, Union

from maplib import DEFAULT_GRAPH, Model
from rdflib.graph import DATASET_DEFAULT_GRAPH_ID, ConjunctiveGraph, Dataset, Graph
from rdflib.serializer import Serializer
from rdflib.term import BNode

from .store import BNODE_GRAPH_PREFIX, MaplibStore, _Key
from .terms import to_nt

__all__ = [
    "MaplibTurtleSerializer",
    "MaplibNTriplesSerializer",
    "MaplibNQuadsSerializer",
    "MaplibTriGSerializer",
    "MaplibRDFXMLSerializer",
    "MaplibJSONLDSerializer",
]

_PREFIX_NAME = re.compile(r"^(?:[A-Za-z][\w.-]*)?$")


class _MaplibSerializer(Serializer):
    maplib_format: str = ""
    #: The format can hold several graphs.
    quads: bool = False

    def serialize(  # type: ignore[override]
        self,
        stream: IO[bytes],
        base: Optional[str] = None,
        encoding: Optional[str] = None,
        **args: Any,
    ) -> None:
        graph = self.store
        prefixes = {
            prefix: str(ns)
            for prefix, ns in graph.namespaces()
            if _PREFIX_NAME.match(prefix)
        }
        store = graph.store
        if isinstance(store, MaplibStore):
            model = store.model
            selection = self._selection(graph, store)
        else:
            model = Model()
            selection = self._copy(graph, model)

        if isinstance(selection, list) and not selection:
            data = b""
        else:
            data = model.write_bytes(
                format=self.maplib_format, graph=selection, prefixes=prefixes
            )
        if encoding and encoding.lower().replace("_", "-") not in ("utf-8", "utf8"):
            data = data.decode("utf-8").encode(encoding)
        stream.write(data)

    def _is_dataset(self, graph: Graph) -> bool:
        return isinstance(graph, ConjunctiveGraph)

    def _selection(self, graph: Graph, store: MaplibStore) -> Union[str, List[str], None]:
        """The ``graph`` argument for maplib's write_bytes."""
        if self._is_dataset(graph):
            if not self.quads:
                return None
            graphs = [DEFAULT_GRAPH] if store.model.size() > 0 else []
            return graphs + store._named_graphs()
        key: _Key = store._key(graph)
        if not self.quads:
            return key
        return [key or DEFAULT_GRAPH] if store.model.size(key) > 0 else []

    def _copy(self, graph: Graph, model: Model) -> Union[str, List[str], None]:
        """Copy a non-maplib graph into ``model``; return what to write."""
        if self._is_dataset(graph):
            if not self.quads:
                return self._copy_graph(_default_graph(graph), None, model)
            # One N-Quads document, so blank nodes shared between graphs stay shared.
            lines: List[str] = []
            keys: Dict[Optional[str], None] = {}
            for s, p, o, ctx in graph.quads((None, None, None, None)):
                key = _ctx_key(ctx, graph)
                keys[key] = None
                g = f" <{key}>" if key else ""
                lines.append(f"{to_nt(s)} {to_nt(p)} {to_nt(o)}{g} .")
            if lines:
                model.reads("\n".join(lines) + "\n", format="nquads")
            return [key or DEFAULT_GRAPH for key in keys]
        if not self.quads:
            return self._copy_graph(graph, None, model)
        key = _ctx_key(graph, None)
        self._copy_graph(graph, key, model)
        return [key or DEFAULT_GRAPH] if model.size(key) > 0 else []

    @staticmethod
    def _copy_graph(graph: Graph, key: Optional[str], model: Model) -> Optional[str]:
        lines = [f"{to_nt(s)} {to_nt(p)} {to_nt(o)} ." for s, p, o in graph]
        if lines:
            model.reads("\n".join(lines) + "\n", format="ntriples", graph=key)
        return key


def _default_graph(dataset: Graph) -> Graph:
    if isinstance(dataset, Dataset):
        return dataset.default_graph
    return dataset.default_context  # type: ignore[attr-defined]


def _ctx_key(ctx: Any, dataset: Optional[Graph]) -> Optional[str]:
    """maplib graph IRI for an rdflib context (Graph or identifier); None for the default graph."""
    ident = getattr(ctx, "identifier", ctx)
    if ident is None or ident == DATASET_DEFAULT_GRAPH_ID:
        return None
    if isinstance(ident, BNode):
        # A Dataset's blank-node named graphs stay named; a plain Graph's
        # anonymous identifier, or a ConjunctiveGraph's default, is the default graph.
        if dataset is not None and ident != _default_graph(dataset).identifier:
            return BNODE_GRAPH_PREFIX + str(ident)
        return None
    return str(ident)


class MaplibTurtleSerializer(_MaplibSerializer):
    maplib_format = "turtle"


class MaplibNTriplesSerializer(_MaplibSerializer):
    maplib_format = "ntriples"


class MaplibRDFXMLSerializer(_MaplibSerializer):
    maplib_format = "rdf/xml"


class MaplibJSONLDSerializer(_MaplibSerializer):
    maplib_format = "json-ld"
    quads = True


class MaplibNQuadsSerializer(_MaplibSerializer):
    maplib_format = "nquads"
    quads = True


class MaplibTriGSerializer(_MaplibSerializer):
    maplib_format = "trig"
    quads = True
