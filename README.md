# Data Ontology Graph

A persistent knowledge graph of datasets, logical entities, entity
definitions, and relationships. Source-controlled YAML builds one read-only
current artifact. One local singleton service reads that artifact and exposes
sessionless JSON-RPC tools over a Unix-domain socket.

## Requirements

1. Model logical entities and their relationships across addressable datasets
   without assuming every dataset is a SQL table.
2. Publish one validated current offline artifact from governed YAML.
3. Provide local search, lookup, and graph-navigation evidence for agent-built
   abstract knowledge graphs.

Project decisions live under [`project_metadata/`](project_metadata/):
[product functions](project_metadata/product/functional.md) and
[qualities](project_metadata/product/non_functional.md),
[system design](project_metadata/system_design/functional.md) and its
[non-functional design](project_metadata/system_design/non_functional.md), and
[project configuration](project_metadata/project_configuration.md).

## Setup

Python 3.12+ is required. Use [uv](https://docs.astral.sh/uv/) to create the
project virtual environment and install from `uv.lock`.

```bash
uv python install 3.12
uv venv --python 3.12
source .venv/bin/activate
uv sync --extra dev
```

`uv sync` makes the `.venv` match `uv.lock`: it installs this package and its
runtime dependencies, and it removes anything in the venv that is not in the
lockfile. `--extra dev` also installs `pytest`; without it, tests will not run.

For a user-scoped installation, run this from the repository root:

```bash
uv tool install .
mkdir -p ~/.agents/skills
ln -s "$(pwd)/skills/query-graph-api" ~/.agents/skills/query-graph-api
```

Use `uv tool install --editable .` while developing the installed tool, or copy
`skills/query-graph-api` into `~/.agents/skills/` instead of symlinking it. The
isolated tool installation puts five commands on your `PATH`:
`data-ontology-graph-publish`, `data-ontology-graph-launchd`,
`data-ontology-graph-server`, `data-ontology-graph-client`, and
`data-ontology-graph-akg`. The user-scoped skill uses that same client and needs
no bundled scripts.

## YAML intermediary

The initial target build path reads a finalized YAML directory through its sibling
`directory-manifest.yaml`, assembles the logical entity and node collections deterministically,
and validates the result before ingestion. The logical-entity registry and each dataset's entity
definitions establish logical-entity membership: a definition identifies the dataset columns
that realize a registered logical entity. Definitions of the same logical entity can form a
relationship, including two definitions on one dataset. The graph groups definitions by logical
entity and gives each entity definition a snapshot-local `D<n>` ID. A relationship's `edge_id`
combines its endpoint definition IDs in ascending order, for example `D1-D8`. The ID is opaque
and valid only in the snapshot that issued it. Multiplicity, match
existence, and unknown claims follow from the definitions' `unique`, `total`, `conforms`, and
`entity_universe` properties. Sparse annotations accompany selected relationships. Build and
compact-artifact load do not enumerate every possible pair. The governed JSON Schemas are under
[`resources/schema/`](resources/schema/): `intermediary-directory.schema.json`
governs the manifest and `intermediary.schema.json` governs the assembled document. Graph tests
use the synthetic, single-file schema version `"1"` [lending fixture](tests/fixtures/lending/catalog.yaml)
and the [open-accessor fixture](tests/fixtures/open_accessor/catalog.yaml), which records datasets
in several storage providers. Neither describes a real data source.

Each dataset's `accessor` is a credential-free path of information to its data, written in the
contributor's own words. `kind` (required) names the kind of system, such as `postgresql` or
`kafka`, with no fixed vocabulary. `endpoint` (required) is where the path starts, in any form: a
server address, URI, account identifier, connector-plugin connection name, or a shared document
with connection details. `labels` (a map of strings) and `properties` (any JSON object) are
optional. The product ships no provider schemas; access requirements stay in connector plugins.
Credentials and secrets are not allowed in an accessor. The build rejects two datasets whose
`kind`, `endpoint`, and `properties` are equal. An accessor longer than 256 characters in
canonical JSON produces a build-report warning, which the publish command prints, and is still
accepted. See [graph-model.md](project_metadata/product/graph-model.md) clauses 2.3 and 2.6–2.10.
Test data sources, reviewed reference catalogs, generated catalogs, published graph artifacts,
and AKG evaluation live in the sibling [Critic](../data-ontology-agent-critic/) project.

```python
from data_ontology_graph.builder import build_snapshot_from_yaml

snapshot, report = build_snapshot_from_yaml(
    "path/to/catalog/yaml"
)
```

The build report counts datasets and entity definitions and locates unknown input claims without
listing an unknown entry for every implicit relationship. A requested relationship reports its
own derived unknown claims. The graph offers no list of all relationships.

A directory catalog has this layout:

```text
catalog/
├── directory-manifest.yaml
└── yaml/
    ├── identities.yaml
    ├── customers.yaml
    └── orders.yaml
```

The manifest uses schema version `"1"` and names every collection file relative to `yaml/`:

```yaml
schema_version: "1"
logical_identities: identities.yaml
entity_relationships: entity_relationships.yaml  # optional
nodes:
  - customers.yaml
  - orders.yaml
```

Each listed file also declares schema version `"1"` and contains exactly its named collection.
The logical entity collection has one owner file, and so does the optional cross-entity
relationship collection. Each cross-entity relationship names two logical entity IDs in
ascending order as `endpoints`, states a `multiplicity` read from the first endpoint to the
second and a two-value `match_existence` in endpoint order (`unknown` is written explicitly),
and lists one description per way they relate. One or more node files partition the single
assembled `nodes` list. Unlisted files, missing files, duplicate paths, paths outside the
YAML directory, mixed collection ownership, and conflicting schema versions block construction.
A finalized YAML directory may contain only `.yaml` and `.yml` files.

Single-file input remains available and is validated directly as an assembled intermediary.

The builder does not read SQLite catalogs, infer relationships from database keys or column
names, decompose composite primary keys, or apply overlays.

Without activating the venv:

```bash
uv sync --extra dev --python 3.12
uv run pytest -q
```

## Local graph service

The service and its files live in one private, per-user service home, `~/.data-ontology-graph`
(or `$DOG_HOME`):

| Path | Content |
| --- | --- |
| `current-graph/` | The published artifact |
| `service.plist` | The on-demand `launchd` job that runs the service |
| `graph.sock` | The service socket, present only while the service runs |
| `logs/` | Service output and error logs |

Publish the current artifact into the home, then set up the job once:

```console
data-ontology-graph-publish --yaml-dir path/to/finalized-yaml-directory
data-ontology-graph-launchd setup
```

New artifacts contain `nodes.json` for the registry and dataset definitions,
`annotations.json` for sparse relationship annotations, and `entity_relationships.json` for
cross-entity relationships between logical entities. Relationships between entity definitions
are derived from membership when requested, not stored. Publication replaces the current artifact
atomically; it warns about any file in the replaced directory that is not an artifact file, which
the replacement removes. Reload the service after publishing.

The service runs on demand. The job's property list sits in the service home,
outside `~/Library/LaunchAgents`, so it does not start at login. Start and stop
it as needed; while started, `launchd` restarts it after an unexpected failure,
and logging out stops it:

```console
data-ontology-graph-launchd start     # waits until the service answers
data-ontology-graph-launchd status
data-ontology-graph-launchd reload    # after publishing a new artifact
data-ontology-graph-launchd stop
```

`setup` and `reload` validate the published artifact. `start` boots the job
without loading the snapshot in the CLI process, then waits for the service to
answer. After a software upgrade, republish from the YAML intermediary so the
service loads a current artifact. For development,
`data-ontology-graph-server` runs the service in the foreground.

The graph API has `api_version: "1"` and exactly eight read-only, sessionless
JSON-RPC 2.0 methods over the local Unix-domain socket:

| Method | Use |
| --- | --- |
| `graph.snapshot_info` | Read the API and snapshot versions and graph counts. |
| `graph.search` | Search logical entities, datasets, definitions, relationships, and columns. |
| `graph.get_entity_links` | Inspect links around a logical entity, including stated relationships. |
| `graph.find_paths` | Find ranked logical-entity paths or participant subgraphs. |
| `graph.get_entity_definitions` | Find datasets that realize a logical entity and optional co-occurring entities. |
| `graph.get_dataset` | Read a dataset's metadata, columns, and entity definitions. |
| `graph.get_dataset_edges` | Inspect a dataset's outgoing directed relationships. |
| `graph.get_relationship` | Read one relationship between entity definitions and its directional claims. |

Explore logical entities with `search`, `get_entity_links`, and `find_paths`;
then resolve them to datasets with `get_entity_definitions`, `get_dataset`,
`get_dataset_edges`, and `get_relationship`. Dataset co-occurrence suggests a
possible bridge but does not establish row-level co-occurrence or business
meaning. The service does not generate or validate SQL. Every response carries
the snapshot's `api_version` and `version` (directly on `graph.snapshot_info`
and under `snapshot` on all other methods); compare `version` before reusing
snapshot-local IDs. Continuation cursors on paginated methods also bind to the
snapshot content. See the [graph API reference](skills/query-graph-api/references/graph-api.md)
for parameters, response shapes, and pagination.

`data-ontology-graph-client` sends one request with an ID and prints only its
`{"result": ...}` or `{"error": ...}` body. Use a method with or without the
`graph.` prefix, and pass a JSON object positionally or with `--params`:

```bash
data-ontology-graph-client snapshot_info
data-ontology-graph-client graph.search --params '{"query":"customer"}'
data-ontology-graph-client get_entity_links '{"identity_id":"customer_identity"}'
```

The client uses `--socket PATH` when supplied, otherwise `$DOG_SOCKET`, then
`$DOG_HOME/graph.sock` (or `~/.data-ontology-graph/graph.sock`). On the default
service-home socket it can start the configured `launchd` job on demand; use
`--no-auto-start` to disable this or `--auto-start` to enable it explicitly.
The client starts without importing the graph builder or server. It exits with
`0` for a result, `1` for a service or transport error, and `2` for invalid
local arguments.

Responses larger than 16 KB are stashed automatically in owner-only temporary
JSON files. The client prints a compact pointer with the file path, size,
method, and a summary of useful counts and pagination fields. Read the summary
first, then select the needed data from the file. Set `--stash-threshold BYTES`
to change the limit (`0` disables stashing), or use `--inline` to print the full
response for a particular call.

## AKG contract and the query-graph-api skill

An abstract knowledge graph (AKG) describes a resolved analytical objective in
one JSON document. Its required `logical` layer contains `entities` and directed
`links` between business terms; each link uses `realizing_node_ids` to name the
selected datasets that realize it. Its required `physical` layer contains
selected `datasets` and a flat list of named, directed `edges` between their
entity definitions. The document also requires the original `question` and a
`status` of `draft` or `final`. Optional fields include `objective`,
`graph.snapshot`, `comparisons`, and `gaps`. The AKG has no separate format
version; its schema follows the graph API version. Disconnected components are
valid when the objective calls for separate facts or the catalog has no
connecting data.

Each selected physical column carries inline `usage`: `filter` denotes a
dataset-scope restriction, while `flag` marks a criterion without filtering
rows; `predicate` can state the condition. Edge `usage` records which unmatched
side to `keep`, how to handle `aggregation`, and any `role` or `purpose`.
Structured `comparisons` align multiple anchors on one or more keys through
`align_on`. Typed `gaps` can cite `logical_entities`, `logical_links`,
`datasets`, `columns`, `edges`, and `related_catalog_datasets` without inventing
a relationship.

The [query-graph-api skill](skills/query-graph-api/SKILL.md) is a declarative,
script-free Agent Skill. It contains `SKILL.md`, the [graph API reference](skills/query-graph-api/references/graph-api.md),
the [AKG format guide](skills/query-graph-api/references/akg-format.md), and an
[AKG schema copy](skills/query-graph-api/references/akg.schema.json) identical
to the [project schema](resources/schema/akg.schema.json). Use the client to
discover logical links, resolve them to datasets and directed edges, and write
an AKG with `status: "draft"` following the format guide. Then review and
finalize it:

```bash
data-ontology-graph-akg check akg.json --socket ~/.data-ontology-graph/graph.sock
data-ontology-graph-akg finalize akg.json --socket ~/.data-ontology-graph/graph.sock
data-ontology-graph-akg export akg.json --format markdown
```

`check` reports findings without changing the file. Pass `--socket PATH` or
`--yaml PATH` to check both layers against the live service or a YAML
intermediary. `finalize` also resolves both layers, requires a clean result,
and sets `status` to `final`; without a source option it uses the service-home
socket. `export --format markdown` renders a read-only review copy to standard
output, or to a file with `--output PATH`.
