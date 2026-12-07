# Data Ontology Graph

Data Ontology Graph is a local, read-only knowledge graph for discovering how business entities are represented across datasets. Maintainers publish a validated YAML catalog as one offline snapshot. Engineers and AI agents explore its logical entities, physical datasets, and relationship evidence through a shared local service. An agent can turn that evidence into a two-layer abstract knowledge graph (AKG) for an analytical question.

The graph describes datasets; it does not open them, read source rows, store credentials, or generate or execute SQL. A dataset may be a table, stream, document, or another addressable resource. The catalog records what maintainers know, including what they have **not** established.

## Ontology mental model

### Two connected layers

The **logical layer** names storage-independent business entities with contributor-authored `identity_id` values. Maintainers may state a cross-entity relationship between two logical entities, including descriptions and directional claims. It receives a snapshot-local `X<n>` ID and remains valid even if no dataset realizes it.

The **physical layer** describes addressable datasets with contributor-authored `node_id` values, credential-free accessors, explicit grain, and physical columns. An entity definition connects a dataset's columns to one logical entity. Its identity is `(node_id, identity_id, dataset_columns)`, so a dataset can define the same entity in different roles. Each definition receives a snapshot-local `D<n>` ID. Definitions that share a logical entity can form a physical relationship, including definitions on the same dataset. The graph derives that relationship when requested; it does not store every possible pair.

![Logical entities and physical datasets remain separate but connect through entity definitions](resources/img/two-layer-ontology.png)

Stated logical claims and derived physical claims are independent. A business relationship can exist without a realizing dataset; a shared logical entity can connect two datasets without proving that their rows co-occur or that a particular business relationship holds.

### Typed claims and unknowns

An entity definition records `unique`, `total`, `conforms`, and `entity_universe`. For a relationship between two definitions, the graph derives directional **multiplicity** from both endpoints' `unique` values. It derives directional **match_existence** from `total`, `conforms`, `entity_universe`, and optional explicit containment evidence. For example, a total definition whose keys conform to an entity population has an `always` match into a definition known to cover that complete population. A nullable key permits an `optional` match. When the evidence establishes neither, the result is `unknown`.

![Multiplicity and match existence derive from different evidence, with unknown preserved](resources/img/claim-derivation.png)

Multiplicity describes how many records may correspond; match existence describes whether a record must find a match. They are orthogonal. `unknown` is a first-class typed value, and responses also surface unresolved fields in `unknown_fields`. Sparse sidecar annotations add descriptive notes and tags to selected physical relationships without altering structural claims or expanding the graph into an all-pairs edge list. Descriptive text never substitutes for a typed claim.

### Identifier scope

Contributors choose opaque `identity_id` and `node_id` values; consumers should not parse meaning from their spelling. The build assigns deterministic `D<n>` entity-definition IDs, `C<n>` column IDs, and `X<n>` stated-relationship IDs. A physical relationship has an `edge_id` such as `D1-D8`, with definition IDs in ascending order. These generated IDs are valid only for the snapshot identified by `snapshot.version`. Check that version before reusing an ID or paginated cursor after publication.

## Major design choices

| Choice | Benefit |
| --- | --- |
| **One local shared daemon.** A user-owned `launchd` job serves JSON-RPC 2.0 over the owner-only Unix socket `~/.data-ontology-graph/graph.sock`. It holds one immutable snapshot and static `marisa-trie` search index for all workspaces and agents. | No network listener or network dependency; concurrent, read-only, sessionless queries share one loaded graph. The job starts on demand, never at login, and `launchd` restarts it after a crash while the job is loaded. |
| **Lazy physical relationships.** The artifact stores entity membership, stated cross-entity relationships, and sparse annotations, then derives `D<i>-D<j>` pairs on request. | Ubiquitous entities do not create a quadratic clique of stored edges. |
| **Governed YAML and atomic publication.** Schema validation gates a deterministic whole-artifact build before promotion. | Catalogs are reviewable and reproducible. A failed build or replacement preserves the previous current artifact. |
| **Progressive, context-aware navigation.** Eight read-only API methods move from business terms to dataset definitions and exact relationships. The unified client starts the default daemon when needed and stashes large responses. | Agents can request evidence in small steps, avoid high-fan-out output, and keep bulky JSON out of working context. |

![Agent navigation through the shared daemon, unified CLI, and two-layer AKG](resources/img/agent-native-api.png)

## User Setup

Install [uv](https://docs.astral.sh/uv/) and Python 3.12 or later. From a checkout of this repository, install the five commands into an isolated user tool environment and expose the declarative Agent Skill to your agent:

```bash
uv tool install .
mkdir -p ~/.agents/skills
ln -s "$(pwd)/skills/query-graph-api" ~/.agents/skills/query-graph-api
```

You may copy `skills/query-graph-api` instead of linking it. The installed commands are `data-ontology-graph-publish`, `data-ontology-graph-launchd`, `data-ontology-graph-server`, `data-ontology-graph-client`, and `data-ontology-graph-akg`.

Publish a finalized catalog, configure the local job once, and verify the service:

```bash
data-ontology-graph-publish --yaml-dir path/to/catalog/yaml
data-ontology-graph-launchd setup
data-ontology-graph-launchd start
data-ontology-graph-client snapshot_info
```

`start` waits until the daemon answers. After publishing a replacement artifact, run `data-ontology-graph-launchd reload` so the service loads it. After upgrading the installed software, republish from YAML before reloading.

## Authoring and publishing catalogs

A directory catalog has a `directory-manifest.yaml` beside a `yaml/` directory. The manifest names each collection file relative to `yaml/`:

```text
catalog/
├── directory-manifest.yaml
└── yaml/
    ├── identities.yaml
    ├── entity_relationships.yaml   # optional
    ├── customers.yaml
    └── orders.yaml
```

```yaml
schema_version: "1"
logical_identities: identities.yaml
entity_relationships: entity_relationships.yaml  # omit if absent
nodes:
  - customers.yaml
  - orders.yaml
```

Every listed file declares `schema_version: "1"` and owns its named collection. The manifest has one logical-entity file, at most one stated cross-entity relationship file, and one or more dataset node files. Missing or unlisted files, duplicate or escaping paths, mixed collection ownership, and conflicting versions stop construction. A single-file assembled YAML catalog is also supported; see the [synthetic lending fixture](tests/fixtures/lending/catalog.yaml) and [open-accessor fixture](tests/fixtures/open_accessor/catalog.yaml).

Each dataset includes a credential-free `accessor`. Its required `kind` names the system type without a fixed provider vocabulary, and its required `endpoint` describes where access begins. Optional `labels` and `properties` provide further locator context. The graph ships no provider schemas and rejects credentials in accessors. Accessors whose canonical JSON exceeds 256 characters produce a soft build-report warning; they remain valid. Each dataset also states its grain and relevant columns and entity definitions as known. A stated cross-entity relationship names its two `identity_id` endpoints in ascending order and records descriptions, multiplicity, and two match-existence values; `unknown` must be explicit where appropriate.

`data-ontology-graph-publish` validates the governed [directory](resources/schema/intermediary-directory.schema.json) and [assembled intermediary](resources/schema/intermediary.schema.json) schemas, builds a compact snapshot, reports counts and located unknown input claims, and atomically replaces the current artifact. The artifact contains `nodes.json`, `annotations.json`, and `entity_relationships.json`; it contains no all-pairs physical edge file. Publication stays offline. A failed publication leaves the previous artifact available.

## Local Graph Service and navigation API

The private service home is `~/.data-ontology-graph`, or `$DOG_HOME` when set:

| Path | Purpose |
| --- | --- |
| `current-graph/` | Published snapshot |
| `service.plist` | On-demand `launchd` job configuration |
| `graph.sock` | Owner-only Unix socket while the service runs |
| `logs/` | Service output and error logs |

The plist stays in the service home, outside `~/Library/LaunchAgents`, so it does not start at login. Use `data-ontology-graph-launchd status`, `start`, `reload`, and `stop` to manage the loaded job. `setup` and `reload` validate the artifact; `stop` unloads the job. The service opens no network listener.

The service exposes exactly eight read-only, sessionless JSON-RPC 2.0 methods with `api_version: "1"`:

| Logical layer | Purpose |
| --- | --- |
| `graph.snapshot_info` | Read API and snapshot versions and graph counts. |
| `graph.search` | Find logical entities, stated relationships, datasets, definitions, and columns. |
| `graph.get_entity_links` | Inspect stated and dataset-derived links around a logical entity. |
| `graph.find_paths` | Find ranked logical paths or participant subgraphs; inspect `filter_report` and `relaxations` to see how filters affected discovery. |

| Dataset and discovery | Purpose |
| --- | --- |
| `graph.get_entity_definitions` | Find datasets that realize a logical entity and optional co-occurring entities. |
| `graph.get_dataset` | Inspect one dataset, its columns, grain, accessor, and definitions. |
| `graph.get_dataset_edges` | Explore directed physical relationships from a dataset. |
| `graph.get_relationship` | Fetch one exact `D<i>-D<j>` relationship and its directional claims. |

Explore business terms first, then resolve them to datasets and inspect the exact physical edges. In `view: "auto"`, `get_entity_definitions` switches to a top-20 co-occurring-entity histogram above 200 matching datasets; `get_dataset_edges` does likewise above a fan-out of 200 connected datasets. Narrow the request or ask for `view: "detailed"` and follow its stateless `next_cursor`. Dataset-edge detail levels are cumulative: `essential`, `standard` (default), and `full`. If you already know the two `D<n>` IDs, `get_relationship` fetches their edge directly without scanning a high-fan-out neighborhood. The [API reference](skills/query-graph-api/references/graph-api.md) gives exact parameters, bounds, and response shapes.

Use `data-ontology-graph-client` from any workspace. It accepts a method with or without the `graph.` prefix and a positional JSON object or `--params`:

```bash
data-ontology-graph-client snapshot_info
data-ontology-graph-client search '{"query":"customer"}'
data-ontology-graph-client get_entity_links '{"identity_id":"customer_identity"}'
```

The stdlib-only client selects `--socket PATH`, then `$DOG_SOCKET`, then `$DOG_HOME/graph.sock` (or the default home socket). On the default service-home socket it starts the configured daemon if needed; `--no-auto-start` disables this. It prints the `{"result": ...}` or `{"error": ...}` body and exits with `0` for a result, `1` for a service or transport error, and `2` for invalid local arguments.

Responses over 16 KB are written to an owner-only temporary JSON file. The printed pointer gives its path, size, method, and a compact summary, including useful counts and pagination fields. Read the summary before extracting only the needed records from the file. Use `--inline` for a full response or `--stash-threshold BYTES` to change the threshold (`0` disables stashing).

## Agent Skill and two-layer AKG workflow

The [query-graph-api Agent Skill](skills/query-graph-api/SKILL.md) is script-free: it instructs an agent to call the installed client, inspect logical links, resolve datasets, and verify physical relationships. Its [AKG format guide](skills/query-graph-api/references/akg-format.md) explains how to express the answer as one JSON document governed by the [AKG schema](resources/schema/akg.schema.json).

An AKG requires `status` (`draft` or `final`), the original `question`, `logical.entities` and `logical.links`, and `physical.datasets` and `physical.edges`. A logical link's `realizing_node_ids` names the selected datasets that realize it; an empty list can express a stated relationship with no selected realization. Physical edges are directed and carry the selected entity definitions and their graph claims. Optional `objective` and `graph.snapshot` retain intent and provenance. Structured `comparisons` use `align_on` for multi-anchor alignment. Typed `gaps` record missing or uncertain knowledge, with `related_catalog_datasets` for relevant datasets that are not selected into the physical layer.

Column `usage.as` distinguishes a dataset-scope `filter`, which restricts rows, from a `flag`, which marks a criterion without filtering rows. Directed edge `usage` records which unmatched side to `keep`, when `aggregation` occurs, and any `role` or `purpose`. These are analytical choices in the AKG, not claims inferred by the graph. Keep an AKG as `draft` while resolving it, then check and finalize it:

```bash
data-ontology-graph-akg check akg.json --socket ~/.data-ontology-graph/graph.sock
data-ontology-graph-akg finalize akg.json --socket ~/.data-ontology-graph/graph.sock
data-ontology-graph-akg export akg.json --format markdown
```

`check` reports findings without editing the AKG. Supply `--socket PATH` or `--yaml PATH` to check both layers against a live snapshot or YAML intermediary. `finalize` requires a clean resolution and sets `status` to `final`; without a source option it uses the service-home socket. `export` renders a read-only Markdown review copy to standard output or `--output PATH`.

## Development Setup

Contributors use a repository virtual environment, separate from the user-scoped tool installation:

```bash
uv python install 3.12
uv venv --python 3.12
uv sync --extra dev
uv run pytest -q
```

`uv sync` installs the locked package and runtime dependencies; `--extra dev` adds `pytest`. To exercise the installed tools while editing this checkout, run `uv tool install --editable .`. For foreground service work, run `data-ontology-graph-server`; the deployed job and foreground server use the same socket interface.

Tests use synthetic catalog fixtures under `tests/fixtures/<catalog>/`, one catalog per directory. Fixture `node_id` and `edge_id` values belong to that catalog only. This repository contains the graph core, skill, schemas, and unit fixtures. Test data sources, reviewed reference catalogs and AKGs, generated catalogs, published graph artifacts, and evaluation criteria and results live in a sibling evaluation project. Do not add vendored databases or generated artifacts here.

## Project Structure

```text
src/data_ontology_graph/
├── model/          # Ontology objects, typed claims, IDs, and derivation
├── builder/        # YAML assembly, validation, reports, and publication
├── store/          # Published snapshot loading
├── query/          # Entity, path, definition, and edge discovery
├── service/        # Read-only indexed graph views and search
├── rpc/            # JSON-RPC server, client, and launchd lifecycle
├── akg/            # AKG model, resolution, validation, CLI, and export
└── home.py         # Service-home paths
skills/query-graph-api/ # Script-free Agent Skill and API/AKG guides
resources/
├── schema/         # YAML intermediary and AKG JSON Schemas
├── img/            # Ontology and architecture diagrams
└── img_prompt/     # Figure generation briefs
tests/              # Unit tests and synthetic catalog fixtures
project_metadata/   # Internal product, design, and configuration records
```

The [ontology model](src/data_ontology_graph/model/) defines datasets, entity definitions, relationships, IDs, and claim derivation. The [builder](src/data_ontology_graph/builder/) and [store](src/data_ontology_graph/store/) create and load snapshots. [Query](src/data_ontology_graph/query/), [service](src/data_ontology_graph/service/), [RPC](src/data_ontology_graph/rpc/), and [service-home paths](src/data_ontology_graph/home.py) implement navigation and the local daemon. [AKG tooling](src/data_ontology_graph/akg/) checks and exports resolved plans. The [Agent Skill](skills/query-graph-api/) contains its workflow and reference guides; [schemas](resources/schema/), [diagrams](resources/img/), [figure prompts](resources/img_prompt/), and [tests](tests/) support the public contracts.

### Internal Design Documents

Formal product and architecture records live in `project_metadata/`, rather than in this public manual. Start with [product functions](project_metadata/product/functional.md), [product qualities](project_metadata/product/non_functional.md), and the [graph model](project_metadata/product/graph-model.md). The focused product records cover [graph navigation](project_metadata/product/graph-navigation.md), [object search](project_metadata/product/object-search.md), the [Agent Skill](project_metadata/product/graph-api-skill.md), and [knowledge quality validation](project_metadata/product/quality-validator.md) (planned). Implementation and operational decisions are in [functional system design](project_metadata/system_design/functional.md), [non-functional system design](project_metadata/system_design/non_functional.md), and [project configuration](project_metadata/project_configuration.md).
