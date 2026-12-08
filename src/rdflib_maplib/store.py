"""An rdflib Store backed by a maplib Model."""

from __future__ import annotations

import io
import logging
import os
import re
import weakref
from collections import defaultdict
from typing import (
    Any,
    Dict,
    Iterable,
    Iterator,
    List,
    Mapping,
    Optional,
    Tuple,
    Union,
)

import maplib
import polars as pl
from maplib import DEFAULT_GRAPH, TRANSIENT_GRAPH, Model, RDFType, SolutionMappings
from rdflib.graph import DATASET_DEFAULT_GRAPH_ID, Graph
from rdflib.namespace import XSD
from rdflib.plugins.sparql.results.jsonresults import JSONResultParser
from rdflib.query import Result
from rdflib.store import NO_STORE, VALID_STORE, Store
from rdflib.term import BNode, Literal, Node, URIRef, Variable

from .terms import json_rows, quote_string, to_maplib_binding, to_nt

__all__ = ["MaplibStore", "store_for_model"]

logger = logging.getLogger(__name__)

#: Graph used while inserting triples whose blank nodes must keep their labels.
SCRATCH_GRAPH = "urn:x-rdflib-maplib:scratch"
#: Predicate of the anchor triples in SCRATCH_GRAPH.
ANCHOR = "urn:x-rdflib-maplib:anchor"
#: maplib graph IRIs standing for rdflib named graphs identified by a blank node.
BNODE_GRAPH_PREFIX = "urn:x-rdflib-maplib:bnode-graph:"

_INTERNAL_GRAPHS = (SCRATCH_GRAPH, TRANSIENT_GRAPH)
_VALUES_CHUNK = 5_000

_PROLOGUE = re.compile(
    r"\s*(?:#[^\n]*(?:\n|$)|PREFIX\s+[^\s:]*:\s*<[^>]*>|BASE\s*<[^>]*>)",
    re.IGNORECASE,
)
_QUERY_FORM = re.compile(r"\s*(SELECT|ASK|CONSTRUCT|DESCRIBE)\b", re.IGNORECASE)
_DECLARED_PREFIX = re.compile(r"PREFIX\s+([^\s:]*):", re.IGNORECASE)
_PREFIX_NAME = re.compile(r"^(?:[A-Za-z][\w.-]*)?$")

_Key = Optional[str]  # maplib graph IRI; None is the default graph

# One store per Model, so that every Graph over a Model sees the same pending writes.
_STORES: "weakref.WeakValueDictionary[int, MaplibStore]" = weakref.WeakValueDictionary()


def store_for_model(model: Model) -> "MaplibStore":
    """Return the MaplibStore wrapping ``model``, creating it if needed."""
    store = _STORES.get(id(model))
    if store is None or store._model is not model:
        store = MaplibStore(model)
    return store


def _sparql_graph(key: _Key) -> str:
    return DEFAULT_GRAPH if key is None else key


def _query_form(query: str) -> Optional[str]:
    pos = 0
    while True:
        m = _PROLOGUE.match(query, pos)
        if not m or m.end() == pos:
            break
        pos = m.end()
    m = _QUERY_FORM.match(query, pos)
    return m.group(1).upper() if m else None


def _with_prefixes(query: str, init_ns: Optional[Mapping[str, Any]]) -> str:
    if not init_ns:
        return query
    declared = {p.lower() for p in _DECLARED_PREFIX.findall(query)}
    lines = [
        f"PREFIX {prefix}: <{ns}>"
        for prefix, ns in init_ns.items()
        if prefix.lower() not in declared and _PREFIX_NAME.match(prefix)
    ]
    return "\n".join(lines + [query]) if lines else query


def _is_parse_error(exc: Exception) -> bool:
    return "SPARQL parsing error" in str(exc)


class MaplibStore(Store):
    """rdflib Store keeping its triples in a :class:`maplib.Model`.

    * ``Graph(store="maplib")`` makes a store with a new in-memory Model.
    * ``Graph(store=model)`` (after ``import rdflib_maplib``) or
      ``Graph(store=MaplibStore(model))`` uses an existing Model.
    * ``Graph(store="maplib").open(path, create=True)`` loads the Model saved at
      ``path`` (by ``Model.serialize``) if the file exists; ``close()`` and
      ``commit()`` save the Model there.

    rdflib's default graph (and a ``Graph`` with a blank node identifier) is
    maplib's default graph; a graph named by an IRI is the maplib graph with that
    IRI. Additions are buffered and written in batches; any read flushes them.
    SPARQL queries and updates run in maplib.
    """

    context_aware = True
    graph_aware = True
    formula_aware = False
    transaction_aware = False

    def __init__(
        self,
        configuration: Union[str, os.PathLike, Model, None] = None,
        identifier: Optional[str] = None,
        *,
        fallback: bool = True,
        batch_size: int = 50_000,
    ):
        """
        :param configuration: a maplib Model to wrap, or the path of a saved Model
            to load (created on close if it does not exist).
        :param fallback: run SPARQL that maplib cannot parse with rdflib's own engine.
        :param batch_size: number of buffered additions that triggers a write to maplib.
        """
        self._model: Optional[Model] = None
        self._pristine = False  # a Model we created and have not written to yet
        self._path: Optional[str] = None
        self._pending: List[Tuple[Node, Node, Node, _Key]] = []
        self._prefix: Dict[URIRef, str] = {}
        self._namespace: Dict[str, URIRef] = {}
        self._bnode_graphs: set = set()
        self._empty_graphs: set = set()
        self._contexts: Dict[_Key, Graph] = {}
        self.fallback = fallback
        self.batch_size = batch_size
        super().__init__(None, identifier)
        if isinstance(configuration, Model):
            self._use_model(configuration)
        else:
            self._use_model(Model())
            self._pristine = True
            if configuration:
                self.open(configuration, create=True)

    # -- lifecycle -------------------------------------------------------------

    def _use_model(self, model: Model) -> None:
        self._model = model
        self._pristine = False
        _STORES[id(model)] = self

    @property
    def model(self) -> Model:
        """The maplib Model, with all buffered additions written to it."""
        self.flush()
        assert self._model is not None
        return self._model

    @property
    def path(self) -> Optional[str]:
        """Where the Model is saved on close/commit, if it was opened from a path."""
        return self._path

    def open(self, configuration: Union[str, os.PathLike, Model], create: bool = False) -> int:
        """Use a Model, or load the Model saved at a path.

        A path that does not exist gives an empty Model when ``create`` is true
        (it is written on close), and NO_STORE otherwise.
        """
        if isinstance(configuration, Model):
            self._use_model(configuration)
            return VALID_STORE
        if not self._pristine or self._pending:
            raise ValueError("MaplibStore.open(path) needs a new, empty store")
        path = os.fspath(configuration)
        if os.path.exists(path):
            self._use_model(Model.deserialize(path))
        elif not create:
            return NO_STORE
        self._path = path
        return VALID_STORE

    def close(self, commit_pending_transaction: bool = False) -> None:
        """Write buffered additions, and save the Model if it was opened from a path."""
        self.save()

    def save(self, path: Union[str, os.PathLike, None] = None) -> None:
        """Save the Model with ``Model.serialize`` to ``path`` (default: the opened path)."""
        self.flush()
        target = os.fspath(path) if path is not None else self._path
        if target is not None:
            assert self._model is not None
            self._model.serialize(target)

    def destroy(self, configuration: str) -> None:
        self._pending.clear()
        self._empty_graphs.clear()
        self._use_model(Model())

    def commit(self) -> None:
        self.save()

    def rollback(self) -> None:
        raise NotImplementedError("maplib has no transactions")

    # -- graph identifiers -----------------------------------------------------

    def _key(self, context: Any) -> _Key:
        ident = getattr(context, "identifier", context)
        if ident is None or ident == DATASET_DEFAULT_GRAPH_ID:
            return None
        if isinstance(ident, BNode):
            # Only blank-node graphs a Dataset registered are named graphs; the
            # anonymous identifier of a plain Graph() is the default graph.
            return BNODE_GRAPH_PREFIX + str(ident) if ident in self._bnode_graphs else None
        return str(ident)

    def _identifier(self, key: _Key) -> Node:
        if key is None or key == DEFAULT_GRAPH:
            return DATASET_DEFAULT_GRAPH_ID
        if key.startswith(BNODE_GRAPH_PREFIX):
            bnode = BNode(key[len(BNODE_GRAPH_PREFIX):])
            self._bnode_graphs.add(bnode)
            return bnode
        return URIRef(key)

    def _context(self, key: _Key) -> Graph:
        if key == DEFAULT_GRAPH:
            key = None
        ctx = self._contexts.get(key)
        if ctx is None:
            ctx = Graph(store=self, identifier=self._identifier(key))
            self._contexts[key] = ctx
        return ctx

    def _named_graphs(self) -> List[str]:
        rows = json_rows(
            self._query_json("SELECT DISTINCT ?g WHERE { GRAPH ?g { ?s ?p ?o } }")
        )
        return [str(r["g"]) for r in rows if str(r["g"]) not in _INTERNAL_GRAPHS]

    # -- low-level maplib access -------------------------------------------------

    def _query_json(self, query: str) -> str:
        assert self._model is not None
        return self._model.query(query, include_graphs=[], return_format="json")

    def _ask(self, query: str) -> bool:
        assert self._model is not None
        return bool(self._model.query(query, include_graphs=[]))

    # -- writes ------------------------------------------------------------------

    @staticmethod
    def _check(triple: Tuple[Node, Node, Node]) -> None:
        s, p, o = triple
        if not isinstance(s, (URIRef, BNode)):
            raise TypeError(f"Subject must be an IRI or blank node, got {s!r}")
        if not isinstance(p, URIRef):
            raise TypeError(f"Predicate must be an IRI, got {p!r}")
        if not isinstance(o, (URIRef, BNode, Literal)):
            raise TypeError(f"Object must be an IRI, blank node or literal, got {o!r}")

    def add(self, triple, context, quoted: bool = False) -> None:  # type: ignore[override]
        if quoted:
            raise NotImplementedError("MaplibStore is not formula-aware")
        self._check(triple)
        self._pristine = False
        self._pending.append((*triple, self._key(context)))
        Store.add(self, triple, context, quoted)
        if len(self._pending) >= self.batch_size:
            self.flush()

    def addN(self, quads: Iterable) -> None:  # type: ignore[override]  # noqa: N802
        self._pristine = False
        for s, p, o, c in quads:
            self._check((s, p, o))
            self._pending.append((s, p, o, self._key(c)))
            if len(self._pending) >= self.batch_size:
                self.flush()

    def flush(self) -> None:
        """Write buffered additions to the maplib Model."""
        if not self._pending:
            return
        pending, self._pending = self._pending, []
        assert self._model is not None
        self._pristine = False
        plain: Dict[_Key, List[str]] = defaultdict(list)
        with_bnodes: List[Tuple[Node, Node, Node, _Key]] = []
        for s, p, o, key in pending:
            if isinstance(s, BNode) or isinstance(o, BNode):
                with_bnodes.append((s, p, o, key))
            else:
                plain[key].append(f"{to_nt(s)} {to_nt(p)} {to_nt(o)} .")
        for key, lines in plain.items():
            self._model.reads(
                "\n".join(lines) + "\n", format="ntriples", graph=key, strict=True
            )
            self._empty_graphs.discard(key)
        if with_bnodes:
            self._insert_with_bnodes(with_bnodes)

    def _insert_with_bnodes(self, rows: List[Tuple[Node, Node, Node, _Key]]) -> None:
        # maplib gives blank nodes in parsed data and SPARQL templates new labels.
        # To keep rdflib's labels, the blank nodes are first made with map_triples,
        # which keeps labels, as subjects of anchor triples in a scratch graph. The
        # triples are then inserted with SPARQL that finds the blank nodes by label.
        assert self._model is not None
        labels = sorted(
            {str(t) for s, _, o, _ in rows for t in (s, o) if isinstance(t, BNode)}
        )
        anchors = SolutionMappings(
            pl.DataFrame({"subject": labels, "object": labels}),
            {"subject": RDFType.BlankNode, "object": RDFType.Literal(str(XSD.string))},
        )
        self._model.map_triples(anchors, predicate=ANCHOR, graph=SCRATCH_GRAPH)
        try:
            groups: Dict[Tuple[bool, bool], List[str]] = defaultdict(list)
            for s, p, o, key in rows:
                s_bnode, o_bnode = isinstance(s, BNode), isinstance(o, BNode)
                s_val = quote_string(str(s)) if s_bnode else to_nt(s)
                o_val = quote_string(str(o)) if o_bnode else to_nt(o)
                groups[(s_bnode, o_bnode)].append(
                    f"(<{_sparql_graph(key)}> {s_val} {to_nt(p)} {o_val})"
                )
                self._empty_graphs.discard(key)
            for (s_bnode, o_bnode), values in groups.items():
                s_var = "?sl" if s_bnode else "?s"
                o_var = "?ol" if o_bnode else "?o"
                anchor = []
                if s_bnode:
                    anchor.append(f"?s <{ANCHOR}> ?sl .")
                if o_bnode:
                    anchor.append(f"?o <{ANCHOR}> ?ol .")
                for i in range(0, len(values), _VALUES_CHUNK):
                    chunk = "\n".join(values[i : i + _VALUES_CHUNK])
                    self._model.update(
                        f"INSERT {{ GRAPH ?g {{ ?s ?p ?o }} }} WHERE {{\n"
                        f"VALUES (?g {s_var} ?p {o_var}) {{\n{chunk}\n}}\n"
                        f"GRAPH <{SCRATCH_GRAPH}> {{ {' '.join(anchor)} }}\n}}",
                        include_graphs=[],
                    )
        finally:
            self._model.drop_graphs([SCRATCH_GRAPH])

    def remove(self, triple, context=None) -> None:  # type: ignore[override]
        self.flush()
        assert self._model is not None
        pattern = self._pattern(triple)
        if pattern is None:
            return
        where, filters, _ = pattern
        if context is not None:
            keys: List[_Key] = [self._key(context)]
        else:
            keys = [None, *self._named_graphs()]
        for key in keys:
            if all(t is None or isinstance(t, Variable) for t in triple):
                self._model.drop_graphs([key])
                if context is not None and key is not None:
                    self._empty_graphs.add(key)
                continue
            g = _sparql_graph(key)
            self._model.update(
                f"DELETE {{ GRAPH <{g}> {{ {where} }} }} "
                f"WHERE {{ GRAPH <{g}> {{ {where} {filters} }} }}",
                include_graphs=[],
            )
        Store.remove(self, triple, context)

    # -- reads -------------------------------------------------------------------

    @staticmethod
    def _pattern(triple) -> Optional[Tuple[str, str, List[str]]]:
        """SPARQL for a triple pattern: (pattern, FILTER clause, selected variables).

        None when the pattern can match nothing in maplib.
        """
        parts, conditions, selected = [], [], []
        for term, var, allowed in zip(
            triple,
            ("s", "p", "o"),
            ((URIRef, BNode), (URIRef,), (URIRef, BNode, Literal)),
        ):
            if term is None or isinstance(term, Variable):
                parts.append(f"?{var}")
                selected.append(var)
            elif not isinstance(term, allowed):
                return None
            elif isinstance(term, BNode):
                parts.append(f"?{var}")
                conditions.append(f"isBlank(?{var}) && STR(?{var}) = {quote_string(term)}")
            else:
                parts.append(to_nt(term))
        filters = f"FILTER({' && '.join(conditions)})" if conditions else ""
        return " ".join(parts), filters, selected

    def triples(self, triple_pattern, context=None):  # type: ignore[override]
        self.flush()
        pattern = self._pattern(triple_pattern)
        if pattern is None:
            return
        where, filters, selected = pattern

        def fill(row: Mapping[str, Node]) -> Tuple[Node, Node, Node]:
            s, p, o = triple_pattern
            return (
                row["s"] if "s" in selected else s,
                row["p"] if "p" in selected else p,
                row["o"] if "o" in selected else o,
            )

        if context is not None:
            g = _sparql_graph(self._key(context))
            body = f"GRAPH <{g}> {{ {where} {filters} }}"
            if not selected:
                if self._ask(f"ASK {{ {body} }}"):
                    yield fill({}), iter([context])
                return
            query = f"SELECT {' '.join('?' + v for v in selected)} WHERE {{ {body} }}"
            for row in json_rows(self._query_json(query)):
                yield fill(row), iter([context])
            return

        excluded = ", ".join(f"<{g}>" for g in _INTERNAL_GRAPHS)
        query = (
            f"SELECT ?g {' '.join('?' + v for v in selected)} WHERE {{\n"
            f"{{ GRAPH ?g {{ {where} {filters} }} FILTER(?g NOT IN ({excluded})) }}\n"
            f"UNION {{ GRAPH <{DEFAULT_GRAPH}> {{ {where} {filters} }} "
            f"BIND(<{DEFAULT_GRAPH}> AS ?g) }}\n}}"
        )
        found: Dict[Tuple[Node, Node, Node], List[Graph]] = {}
        for row in json_rows(self._query_json(query)):
            found.setdefault(fill(row), []).append(self._context(str(row["g"])))
        for triple, contexts in found.items():
            yield triple, iter(contexts)

    def __len__(self, context=None) -> int:  # type: ignore[override]
        self.flush()
        assert self._model is not None
        if context is not None:
            return self._model.size(self._key(context))
        if not self._named_graphs():
            return self._model.size()
        excluded = ", ".join(f"<{g}>" for g in _INTERNAL_GRAPHS)
        rows = json_rows(
            self._query_json(
                "SELECT (COUNT(*) AS ?n) WHERE { SELECT DISTINCT ?s ?p ?o WHERE {\n"
                f"{{ GRAPH ?g {{ ?s ?p ?o }} FILTER(?g NOT IN ({excluded})) }}\n"
                f"UNION {{ GRAPH <{DEFAULT_GRAPH}> {{ ?s ?p ?o }} }} }} }}"
            )
        )
        return int(next(rows)["n"])

    def contexts(self, triple=None):  # type: ignore[override]
        self.flush()
        assert self._model is not None
        if triple is not None:
            seen: set = set()
            for _, contexts in self.triples(triple):
                for ctx in contexts:
                    if ctx.identifier not in seen:
                        seen.add(ctx.identifier)
                        yield ctx
            return
        if self._model.size() > 0:
            yield self._context(None)
        named = self._named_graphs()
        for key in named:
            yield self._context(key)
        for key in sorted(self._empty_graphs - set(named)):
            yield self._context(key)

    def add_graph(self, graph: Graph) -> None:
        if isinstance(graph.identifier, BNode):
            self._bnode_graphs.add(graph.identifier)
        key = self._key(graph)
        if key is not None:
            self.flush()
            assert self._model is not None
            if self._model.size(key) == 0:
                self._empty_graphs.add(key)

    def remove_graph(self, graph: Graph) -> None:
        self.flush()
        assert self._model is not None
        key = self._key(graph)
        self._model.drop_graphs([key])
        self._empty_graphs.discard(key)
        self._contexts.pop(key, None)

    # -- namespaces (same semantics as rdflib's Memory store) ----------------------

    def bind(self, prefix: str, namespace: URIRef, override: bool = True) -> None:
        bound_namespace = self._namespace.get(prefix)
        bound_prefix = self._prefix.get(namespace)
        if bound_prefix is None and bound_namespace is not None:
            bound_prefix = self._prefix.get(bound_namespace)
        if override:
            if bound_prefix is not None:
                del self._namespace[bound_prefix]
            if bound_namespace is not None:
                del self._prefix[bound_namespace]
            self._prefix[namespace] = prefix
            self._namespace[prefix] = namespace
        else:
            ns = bound_namespace if bound_namespace is not None else namespace
            pf = bound_prefix if bound_prefix is not None else prefix
            self._prefix[ns] = pf
            self._namespace[pf] = ns

    def namespace(self, prefix: str) -> Optional[URIRef]:
        return self._namespace.get(prefix)

    def prefix(self, namespace: URIRef) -> Optional[str]:
        return self._prefix.get(namespace)

    def namespaces(self) -> Iterator[Tuple[str, URIRef]]:
        yield from list(self._namespace.items())

    # -- SPARQL ------------------------------------------------------------------

    def _scope(self, query_graph: Any) -> Tuple[Optional[str], List[str]]:
        if query_graph == "__UNION__":
            return None, self._named_graphs()
        return self._key(query_graph), []

    def _bindings(self, init_bindings: Optional[Mapping[str, Node]]) -> Optional[dict]:
        if not init_bindings:
            return None
        out = {}
        for var, term in init_bindings.items():
            value = to_maplib_binding(term)
            if value is None:
                raise NotImplementedError("maplib cannot bind blank nodes")
            out[str(var)] = value
        return out

    def query(self, query, initNs, initBindings, queryGraph, **kwargs) -> Result:  # type: ignore[override]  # noqa: N803
        if not isinstance(query, str):
            raise NotImplementedError("Prepared queries run in rdflib")
        form = _query_form(query)
        if form is None:
            raise NotImplementedError("Unrecognised query form")
        self.flush()
        assert self._model is not None
        text = _with_prefixes(query, initNs)
        bindings = self._bindings(initBindings)
        graph, include = self._scope(queryGraph)
        try:
            if form in ("SELECT", "ASK"):
                raw = self._model.query(
                    text,
                    graph=graph,
                    include_graphs=include,
                    return_format="json",
                    bindings=bindings,
                )
                return JSONResultParser().parse(io.StringIO(raw))
            raw = self._model.query(
                text,
                graph=graph,
                include_graphs=include,
                return_format="turtle",
                bindings=bindings,
            )
        except maplib.MaplibException as exc:
            if self.fallback and _is_parse_error(exc):
                logger.info("maplib could not parse the query, using rdflib: %s", exc)
                raise NotImplementedError(str(exc)) from exc
            raise
        result = Result(form)
        result.graph = Graph()
        result.graph.parse(data=raw, format="turtle")
        return result

    def update(self, update, initNs, initBindings, queryGraph, **kwargs) -> None:  # type: ignore[override]  # noqa: N803
        if not isinstance(update, str):
            raise NotImplementedError("Prepared updates run in rdflib")
        self.flush()
        assert self._model is not None
        graph, include = self._scope(queryGraph)
        try:
            self._model.update(
                _with_prefixes(update, initNs),
                graph=graph,
                include_graphs=include,
                bindings=self._bindings(initBindings),
            )
        except maplib.MaplibException as exc:
            # A parse error happens before anything is changed, so rdflib can
            # safely run the update instead.
            if self.fallback and _is_parse_error(exc):
                logger.info("maplib could not parse the update, using rdflib: %s", exc)
                raise NotImplementedError(str(exc)) from exc
            raise
