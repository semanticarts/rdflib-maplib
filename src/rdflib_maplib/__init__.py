"""maplib as an rdflib storage layer, plus maplib-backed ``ml-*`` parsers and serializers.

Usage::

    import rdflib_maplib  # needed only for Graph(store=<maplib.Model>)
    from rdflib import Graph, Dataset

    g = Graph(store="maplib")
    g.parse("data.ttl", format="ml-ttl")
    ds = Dataset(store=existing_model)
"""

from __future__ import annotations

import functools

from maplib import Model
from rdflib.graph import Graph

from .store import MaplibStore, store_for_model

__all__ = ["MaplibStore", "store_for_model", "install"]
__version__ = "0.1.0"


def install() -> None:
    """Let ``Graph``, ``ConjunctiveGraph`` and ``Dataset`` take a maplib Model as ``store``.

    rdflib looks up any ``store`` that is not a Store instance as a plugin name, so
    ``Graph.__init__`` is wrapped to turn a Model into its MaplibStore first. This
    runs when ``rdflib_maplib`` is imported, which also happens the first time
    ``store="maplib"`` or an ``ml-*`` format is used.
    """
    original = Graph.__init__
    if getattr(original, "_rdflib_maplib", False):
        return

    @functools.wraps(original)
    def __init__(self, store="default", *args, **kwargs):  # noqa: N807
        if isinstance(store, Model):
            store = store_for_model(store)
        original(self, store, *args, **kwargs)

    __init__._rdflib_maplib = True  # type: ignore[attr-defined]
    Graph.__init__ = __init__  # type: ignore[method-assign]


install()
