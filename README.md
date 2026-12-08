# rdflib-maplib

[![CI](https://github.com/semanticarts/rdflib-maplib/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/semanticarts/rdflib-maplib/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/rdflib-maplib.svg)](https://pypi.org/project/rdflib-maplib/)
[![Python versions](https://img.shields.io/pypi/pyversions/rdflib-maplib.svg)](https://pypi.org/project/rdflib-maplib/)
[![PyPI downloads](https://img.shields.io/pypi/dm/rdflib-maplib.svg)](https://pypistats.org/packages/rdflib-maplib)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/semanticarts/rdflib-maplib/blob/main/LICENSE)

[maplib](https://github.com/DataTreehouse/maplib) as a storage layer for
[rdflib](https://github.com/RDFLib/rdflib), plus `ml-*` RDF formats that parse and
serialize with maplib.

## Installation

Requires Python ≥ 3.10. Installing the package also installs rdflib ≥ 7.6.0 and
maplib ≥ 0.29.0.

```bash
pip install rdflib-maplib
```

The package registers itself with rdflib when it's installed, so
`Graph(store="maplib")` and the `ml-*` formats work without any setup.

### From source

```bash
git clone https://github.com/semanticarts/rdflib-maplib.git
cd rdflib-maplib
pip install -e '.[test]'    # editable install with pytest, pytest-cov and flake8
pytest
```

## Store

```python
from rdflib import Graph, Dataset
from maplib import Model
import rdflib_maplib  # only needed for store=<Model>; see below

g = Graph(store="maplib")          # new in-memory maplib Model
g.parse("data.ttl", format="ml-ttl")
g.query("SELECT ?s WHERE { ?s a ?type }")   # runs in maplib

model = Model()
model.read("data.trig")
ds = Dataset(store=model)          # wrap an existing Model
g.store.model                      # the Model behind a graph
```

- **Graphs.** rdflib's default graph is maplib's default graph. A graph named by
  an IRI is the maplib graph with that IRI. A plain `Graph()` (blank node
  identifier) is the default graph, so `Graph(store=model)` sees the Model's
  default graph and `Graph(store=model, identifier=iri)` a named graph.
  `Dataset`, `ConjunctiveGraph`, `default_union`, `contexts()` and
  `remove_graph()` all work.
- **Writes are buffered.** `add` collects triples and writes them in batches
  (`MaplibStore(batch_size=50_000)`). Any read, query or `store.model` writes
  them first. All `Graph`s over one Model share one store, so they see each
  other's pending writes.
- **Blank nodes keep their identity.** A `BNode` you add is stored under its own
  label and comes back as the same `BNode`.
- **SPARQL runs in maplib.** `Graph.query` and `Graph.update` are sent to
  maplib, scoped to the graph they're called on. `initNs` and `initBindings`
  are passed along. If maplib can't parse a query, or `initBindings` binds a
  blank node, rdflib's own engine runs it over the store instead. Set
  `MaplibStore(fallback=False)` to make parse errors raise instead.
- **Persistence.** `g.open(path, create=True)` loads a Model saved with
  `Model.serialize` if `path` exists, and `g.close()` / `g.commit()` save it
  back. `MaplibStore(path)` does the same, and `store.save(other_path)` saves a
  copy. (maplib's on-disk `storage_folder` modes are maplib Enterprise only.)

### `store=<maplib.Model>`

rdflib looks up a non-Store `store` argument as a plugin name. Importing
`rdflib_maplib` wraps `Graph.__init__` so that a `maplib.Model` is wrapped in its
`MaplibStore` first. The package is also imported the first time `store="maplib"`
or an `ml-*` format is used, so the import is only needed when `store=<Model>`
comes before any of those.

## Formats

| rdflib format            | maplib format |
|--------------------------|---------------|
| `ml-ttl`, `ml-turtle`    | turtle        |
| `ml-nt`, `ml-ntriples`   | ntriples      |
| `ml-nquads`              | nquads        |
| `ml-trig`                | trig          |
| `ml-xml`                 | rdf/xml       |
| `ml-json-ld`             | json-ld       |

Each name works for both `Graph.parse` and `Graph.serialize`.

- **Parsing into a maplib-backed graph** is done by maplib directly into the
  target graph, with no Python per triple. For TriG / N-Quads, the document's
  default graph goes to the graph `parse` is called on, and its named graphs keep
  their names. Into any other store, maplib parses into a temporary Model and
  the triples are added to the rdflib graph.
- **Parse options:** `strict=True` raises on ill-typed literals instead of
  dropping them with a warning. `checked`, `parallel`, `known_contexts` and
  `triples_batch_size` are passed through to `Model.read`. Relative IRIs resolve
  against `publicID` / the source location.
- **Serializing** a maplib-backed graph is done by maplib directly. Any other graph
  is copied into a temporary Model first. A `Graph` writes itself (in TriG /
  N-Quads, named by its IRI). A `Dataset` writes all its graphs in `ml-trig`,
  `ml-nquads` and `ml-json-ld`, and its default graph in the triples-only
  formats. Prefixes bound on the graph are used.

Rough numbers for 100k N-Triples with 50k blank nodes, parse + `len`:

| format → store         | time  |
|------------------------|-------|
| `nt` → Memory          | 5.6 s |
| `nt` → maplib          | 4.9 s |
| `ml-nt` → maplib       | 0.08 s |

SPARQL over the same data was about 4× faster in maplib.

## Differences from rdflib's Memory store

- **Literals are stored in canonical form.** `"01"^^xsd:integer` comes back as
  `"1"`, `"1.50"^^xsd:decimal` as `"1.5"`, language tags are lowercased, and
  `"x"^^xsd:string` comes back as the plain literal `"x"`. Lookups with
  rdflib's (default) normalized literals still match.
- **Ill-typed literals** (`"abc"^^xsd:integer`) can't be stored. `add` raises
  when the batch is written; the `ml-*` parsers drop them with a warning unless
  `strict=True`.
- **No transactions or formulae.** `rollback()` raises, and `QuotedGraph` /
  N3 formulae aren't supported.
- **Empty named graphs** aren't kept by maplib. One created with `ds.graph(iri)`
  is listed until the session ends, but isn't saved.
- **rdflib's built-in `nquads` parser** clears the default graph before parsing.
  With the Memory store that only affects a `Dataset`. Here it also clears a
  plain `Graph`, because a plain `Graph` *is* the default graph. Use
  `ml-nquads`, which doesn't do this.
- **Blank node labels** in data read by maplib (parsers, `Model.read`) are
  assigned by maplib.

## License

MIT. See [LICENSE](https://github.com/semanticarts/rdflib-maplib/blob/main/LICENSE).
