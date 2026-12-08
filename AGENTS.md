# AGENTS.md

`rdflib-maplib` lets rdflib use a maplib `Model` as its storage, and adds `ml-*`
RDF formats that parse and serialize with maplib. Follow these instructions when
you write code that uses this package or change it.

Versions: rdflib ≥ 7.6.0, maplib ≥ 0.29.0, Python ≥ 3.10.

## Choosing a store

| You want to… | Write |
|---|---|
| Start a new graph | `Graph(store="maplib")` |
| Start a new dataset with named graphs | `Dataset(store="maplib")` |
| Work with an existing `maplib.Model` | `import rdflib_maplib`, then `Graph(store=model)` or `Dataset(store=model)` |
| View one named graph of a Model | `Graph(store=model, identifier=URIRef(iri))` |
| Load a saved Model and save changes back | `g = Graph(store="maplib"); g.open(path, create=True)` … `g.close()` |
| Reach maplib-only features | `g.store.model` (writes buffered additions first) |

- **Import first when you pass a Model.** `Graph(store=model)` only works once
  `rdflib_maplib` has been imported. `store="maplib"` and the `ml-*` formats
  import it automatically, but don't rely on that: put `import rdflib_maplib` at
  the top of any module that passes a Model.
- **A plain `Graph()` is the default graph.** A `Graph` with no identifier (or a
  blank node identifier) maps to maplib's default graph. Two such graphs over one
  Model are the same graph. A graph named by an IRI maps to the maplib graph
  with that IRI.
- **One store per Model.** Every `Graph` or `Dataset` over the same Model shares
  one `MaplibStore`, so they see each other's changes, including additions that
  haven't been written yet.

## Reading and writing triples

Use the normal rdflib API: `add`, `addN`, `remove`, `set`, `triples`, `value`,
`objects`, `len`, `quads`, `contexts`, `graph()`, `remove_graph()`.

- **Additions are buffered.** `add` collects triples and writes them to maplib
  in batches of `MaplibStore(batch_size=50_000)`. Any read, query, `len`,
  `remove` or `store.model` writes the batch first. Errors in added data, such as
  an ill-typed literal, surface at that point rather than at `add`.
- **Prefer bulk operations.** Each `triples()` lookup is a SPARQL query, so a
  Python loop calling `g.value(...)` per node is slow. Write one SPARQL query
  instead.
- **Blank nodes keep their identity.** A `BNode` you add comes back as the same
  `BNode`, so you can add it in one call and refer to it in a later one.

## SPARQL

- `g.query(...)` and `g.update(...)` run in maplib.
- **Scope:** they apply to the graph they're called on: a named `Graph` sees its
  own graph, and a `Dataset` sees its default graph, with `GRAPH ?g { }` for
  named graphs. With `Dataset(default_union=True)` the default graph is the
  union of all graphs.
- **Bindings and prefixes:** `initNs` and the graph's bound prefixes are added
  to the query. `initBindings` must be IRIs or literals.
- **When rdflib runs it instead:** when maplib can't parse the query, or when
  `initBindings` contains a blank node, the query runs in rdflib's engine over
  the store. That is correct but slow. Pass `MaplibStore(fallback=False)` to
  make parse errors raise instead.
- **Other errors raise, and there is no rollback.** An update that fails part
  way through may have already applied some of its changes.

## Parsers and serializers

| Format name | maplib format | Holds named graphs |
|---|---|---|
| `ml-ttl`, `ml-turtle` | turtle | no |
| `ml-nt`, `ml-ntriples` | ntriples | no |
| `ml-xml` | rdf/xml | no |
| `ml-json-ld` | json-ld | yes |
| `ml-trig` | trig | yes |
| `ml-nquads` | nquads | yes |

```python
g = Graph(store="maplib")
g.parse("big.nt", format="ml-nt")          # maplib reads straight into the store
ds = Dataset(store="maplib")
ds.parse("data.trig", format="ml-trig")    # named graphs keep their names
text = ds.serialize(format="ml-trig")
```

- **Use `ml-*` formats with a maplib-backed graph.** Parsing and serializing
  then happen entirely in maplib, which is the fast path (about 60× faster than
  rdflib's parser for N-Triples).
- **Use `ml-nquads`, never rdflib's `nquads`, to parse into a maplib-backed
  graph.** rdflib's `nquads` parser clears the default graph first, which
  deletes the existing triples of a plain `Graph(store="maplib")`.
- **Parsing into an ordinary rdflib graph also works.** maplib parses into a
  temporary Model and the triples are copied over, with new blank nodes for each
  parse. Expect canonical literals, as described below.
- **Named graphs on parse:** TriG, N-Quads and JSON-LD put the document's
  default graph into the graph `parse` is called on. Its named graphs keep their
  names.
- **Parse options:** `strict=True` raises on ill-typed literals; without it they
  are dropped with a warning. `checked`, `parallel`, `known_contexts` and
  `triples_batch_size` are passed to `Model.read`. Relative IRIs resolve against
  `publicID` or the file location.
- **What gets serialized:**
  - A `Graph` writes only itself. In `ml-trig` or `ml-nquads`, a named graph is
    written inside its graph name.
  - A `Dataset` writes all its graphs in `ml-trig`, `ml-nquads` and
    `ml-json-ld`, and only its default graph in `ml-ttl`, `ml-nt` and `ml-xml`.
  - Prefixes bound with `g.bind(...)` are used, and only the ones that appear in
    the output are written.

## Persistence

- `g.open(path, create=True)` loads `path` if it exists, written by
  `Model.serialize`. Otherwise it starts empty. Call it before adding anything:
  it raises `ValueError` on a store that already has data.
- `g.close()` and `g.store.commit()` save to that path.
  `g.store.save(other_path)` saves a copy.
- `MaplibStore(path)` opens a path in the same way.
- **Don't use maplib's `storage_folder` or `storage="disk"`/`"hybrid"`.** They
  need maplib Enterprise; the public package panics with "Contact Data Treehouse
  to try!".

## Data that comes back different

maplib stores values, not the exact text you gave it. Write tests and
comparisons with this in mind:

- **Numbers come back in canonical form:** `"01"^^xsd:integer` returns as `"1"`,
  and `"1.50"^^xsd:decimal` as `"1.5"`.
- **Language tags are lowercased:** `en-GB` returns as `en-gb`.
- **`"x"^^xsd:string` returns as the plain literal `"x"`.**
- **Lookups still match.** `(s, p, Literal("01", datatype=XSD.integer)) in g`
  is true.
- **Ill-typed literals can't be stored.** `"abc"^^xsd:integer` raises when the
  batch is written.
- **No transactions or formulae.** `rollback()` raises, and `QuotedGraph` / N3
  formulae aren't supported.
- **Empty named graphs aren't kept.** An empty graph created with
  `ds.graph(iri)` is listed only for the rest of the session and isn't saved.
- **maplib assigns its own blank node labels** to data it parses itself, through
  the `ml-*` parsers or `Model.read`.

## Working on this repository

- **Layout:**
  - `src/rdflib_maplib/__init__.py`: installs the `Graph(store=Model)` hook.
  - `store.py`: `MaplibStore`.
  - `parser.py` and `serializer.py`: the `ml-*` plugins.
  - `terms.py`: conversion between rdflib terms and N-Triples/SPARQL text and
    SPARQL JSON results.
- **Plugin registration:** plugins are registered as entry points in
  `pyproject.toml`. After adding or renaming a format, re-run
  `pip install -e .` so rdflib can find it.
- **Tests:** run `pip install -e '.[test]'`, then
  `pytest -W ignore::DeprecationWarning`. The deprecation warnings come from
  rdflib's `ConjunctiveGraph` internals.
- **CI:** `.github/workflows/ci.yml` runs on every push and pull request,
  testing Python 3.10–3.14. It runs two flake8 passes: the first fails the build
  on syntax errors and undefined names, the second reports style at
  `--max-line-length=127 --max-complexity=10` without failing. Then it runs
  `pytest --cov=rdflib_maplib`. Run the same commands locally before pushing;
  `.flake8` excludes `.venv`.
- **Releases:** pushing a tag `vX.Y.Z` (or `X.Y.Z`) runs the tests, then builds
  and uploads to PyPI with the `PYPI_ONTO_TOOL_TOKEN` secret. The tag must equal
  `version` in `pyproject.toml`, or the publish job fails. Bump the version
  before tagging.
- **Compare against rdflib's Memory store.** When you change store behaviour,
  check that the same operations give the same results on `store="default"`.
- **Write SPARQL that addresses graphs explicitly.**
  - Pass `include_graphs=[]` to `Model.query` and `Model.update`; otherwise
    maplib mixes in its transient graph.
  - Address the default graph as `GRAPH <maplib.DEFAULT_GRAPH>`, because
    `GRAPH ?g` doesn't match it.
  - Read results with `return_format="json"`. maplib's DataFrame string output
    is inconsistent: IRIs are sometimes wrapped in `<>` and sometimes not.
- **Don't write blank nodes through `Model.reads` or `INSERT DATA`.** Both give
  blank nodes new labels. `MaplibStore._insert_with_bnodes` keeps them: it
  creates the blank nodes with `map_triples` in a scratch graph, then inserts
  the triples with SPARQL that finds them by label.
