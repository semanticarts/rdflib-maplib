"""Conversion between rdflib terms and the text forms maplib reads and returns."""

from __future__ import annotations

import json
from typing import Any, Dict, Iterator, List, Optional

from rdflib.term import BNode, Literal, Node, URIRef

_ECHAR = str.maketrans(
    {
        "\\": "\\\\",
        '"': '\\"',
        "\n": "\\n",
        "\r": "\\r",
        "\t": "\\t",
        "\b": "\\b",
        "\f": "\\f",
    }
)


def quote_string(value: str) -> str:
    """Quote a string as an N-Triples / SPARQL string literal."""
    return '"' + value.translate(_ECHAR) + '"'


def to_nt(term: Node) -> str:
    """Serialize an rdflib term in N-Triples syntax, which is also valid SPARQL."""
    if isinstance(term, URIRef):
        return f"<{term}>"
    if isinstance(term, BNode):
        return f"_:{term}"
    if isinstance(term, Literal):
        lexical = quote_string(str(term))
        if term.language:
            return f"{lexical}@{term.language}"
        if term.datatype is not None:
            return f"{lexical}^^<{term.datatype}>"
        return lexical
    raise TypeError(f"Cannot store {type(term).__name__} {term!r} in maplib")


def from_json(binding: Dict[str, Any]) -> Node:
    """Convert one SPARQL 1.1 JSON results term to an rdflib term."""
    kind = binding["type"]
    value = binding["value"]
    if kind == "uri":
        return URIRef(value)
    if kind == "bnode":
        return BNode(value)
    if kind in ("literal", "typed-literal"):
        lang = binding.get("xml:lang")
        if lang:
            return Literal(value, lang=lang)
        datatype = binding.get("datatype")
        return Literal(value, datatype=URIRef(datatype) if datatype else None)
    raise ValueError(f"Unknown SPARQL JSON term type {kind!r}")


def json_rows(result: str) -> Iterator[Dict[str, Node]]:
    """Iterate the rows of a SPARQL 1.1 JSON SELECT result as {var: term} dicts."""
    doc = json.loads(result)
    for row in doc["results"]["bindings"]:
        yield {var: from_json(b) for var, b in row.items()}


def json_vars(result: str) -> List[str]:
    return list(json.loads(result)["head"].get("vars", []))


def to_maplib_binding(term: Node) -> Optional[Any]:
    """Convert an rdflib term to a value accepted by maplib's ``bindings=`` argument.

    Returns None for terms maplib cannot bind (blank nodes).
    """
    import maplib

    if isinstance(term, URIRef):
        return maplib.IRI(str(term))
    if isinstance(term, Literal):
        if term.language:
            return maplib.Literal(str(term), language=term.language)
        if term.datatype is not None:
            return maplib.Literal(str(term), data_type=maplib.IRI(str(term.datatype)))
        return maplib.Literal(str(term))
    return None
