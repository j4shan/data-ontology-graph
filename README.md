# Data Ontology Graph

Data Ontology Graph is a local, read-only knowledge graph that captures how business entities and certified relationships map onto physical datasets. Maintainers publish a reviewed YAML catalog as an offline snapshot; AI agents and engineers query it through a shared local service to ground analytical questions in verified evidence instead of guessing from raw schemas.

The service runs locally with no network listener. It describes datasets and relationships—it never connects to source systems, reads source rows, serves row-level statistics, or executes SQL. Accessors are authored credential-free; maintainers must keep secrets and credentials out of catalog metadata.

## Why an AI agent needs certified knowledge

Agents that write analytical SQL directly from DDL or table descriptions run into three structural failure modes that Data Ontology Graph helps agents avoid:

- **Guessed joins vs. certified business links.** A DDL-only agent infers joins from matching column names or shared keys. Here, every cross-entity business link is explicitly authored and reviewed, and a shared entity between two datasets never fabricates a business relationship on its own.
- **Hidden fan-out and unapplied conditions vs. explicit grain and conditions.** Business relationships often hold only under a condition (for example, an order links to a calendar day as its ship date only *when the order has shipped*), and joining across an unverified multiplicity or unknown row grain silently corrupts totals. Here, link conditions, dataset row grains, and typed multiplicity/match-existence claims are explicit—agents must establish a safe grain and honor every condition, while AKG validation checks for documented condition handling and blocks additive aggregation across joins with `unknown` edge multiplicity, `unknown` conformed-identity uniqueness, or `unknown` joined-dataset grain.
- **Silent hallucination vs. evidence-backed `unresolved` outcomes.** A guessing agent cannot distinguish *"no business link exists"* from *"I didn't find one."* Here, `unknown` is a first-class value, and confirmed blockers produce a typed gap and an explicit `unresolved` answer rather than speculative SQL.

## Fundamental concepts and layered architecture

Business knowledge lives in a **two-layer catalog** (published by maintainers) and powers a **three-layer Abstract Knowledge Graph (AKG v2)** (authored per question by an AI agent):

```mermaid
flowchart TB
  subgraph Catalog["Published Catalog (Maintainer-Authored YAML)"]
    direction TB
    L1["Logical layer<br/>Business entities (identity_id) &amp; certified conditional links (L&lt;n&gt;)"]
    L2["Physical layer<br/>Datasets (node_id), row-key grain, columns &amp; entity definitions (D&lt;n&gt;)"]
    L1 -. "stated pivots &amp; entity realizations" .-> L2
    L2 -. "lazy physical relationships (D&lt;i&gt;-D&lt;j&gt;)" .-> L2
  end

  subgraph AKG["Per-Question AKG v2 (Agent-Authored Answer)"]
    direction LR
    A1["1. logical<br/>Cited entities &amp; L&lt;n&gt; readings"]
    A2["2. physical<br/>Verified datasets, pivots &amp; edges"]
    A3["3. transformation (resolved)<br/>Proof-tagged ANSI SQL CTEs"]
    A4["gaps &amp; unresolved_reasons<br/>(unresolved; transformation omitted)"]
    A1 --> A2
    A2 -- "supported" --> A3
    A2 -- "blocked" --> A4
  end

  Catalog -- "Local read-only service" --> AKG
```

### Logical layer: business entities and certified links

The **logical layer** defines storage-independent business entities (`identity_id`) and **certified, conditional entity links** (`L<n>`). A pair of entities—including a self pair such as `employee` → `employee`—can carry multiple distinct links. Each link states a `relation` verb phrase, optional business-term `condition`, optional reading-oriented role `labels` (two distinct labels are required on self pairs), directional multiplicity and match-existence claims, and optional stated `pivots` naming realizing definitions on datasets. Links are valid even before any dataset realizes them.

### Physical layer: datasets, grain, and derived relationships

The **physical layer** describes addressable datasets (`node_id`, `qualified_name`, credential-free `accessor`, mandatory row-key `grain` or explicit `unknown`, and catalog `columns` whose `description` carries codes and encodings). An **entity definition** (`D<n>`) binds a dataset's columns to one logical entity, with an optional `expression` and four typed claims: `unique`, `total`, `conforms`, and `entity_universe`.

Definitions that share a logical entity form concrete physical relationships (`D<i>-D<j>`) derived on demand from those endpoint claims—never pre-materialized as an all-pairs edge list:
- **Multiplicity** derives from both endpoints' `unique` values (`1:1`, `1:many`, `many:1`, `many:many`, or `unknown`).
- **Match existence** derives from `total`, `conforms`, and `entity_universe` (`always`, `optional` meaning zero matches are permitted without claiming an unmatched row was observed, or `unknown`).

### Typed claims and first-class unknowns

Multiplicity and match existence are orthogonal, and `unknown` is preserved rather than filled in with defaults. Free-text descriptions and sparse relationship annotations add human context without ever establishing or overriding a typed claim.

### From catalog to answer: the three-layer AKG v2

When an AI agent answers an analytical question, it writes one transient, per-snapshot **AKG v2** document (neither a service response nor a published artifact) spanning three layers:
1. **`logical`** — cited business entities and certified `L<n>` link readings with their realizing dataset IDs.
2. **`physical`** — catalog-grounded datasets (with row-key `grain`), optional stated `pivots`, and concrete directed `edges`.
3. **`transformation`** — dialect-neutral, proof-tagged ANSI SQL CTEs strictly closed over Layers 1 and 2 when `resolution` is `"resolved"`; omitted altogether when a confirmed blocker forces `resolution: "unresolved"` with typed `gaps` and `unresolved_reasons`.

For example, for *"total revenue of shipped orders by ship date"*, an agent follows the certified link `order` → `calendar_day` (*is shipped on*, conditioned on *"the order has shipped"*), resolves the realizing dataset's `grain`, columns, and definitions, and checks whether the catalog supplies both the ship-date realization and the revenue measure. When it does, the agent records a proof-tagged transformation with a condition-handling note; when required evidence is missing (as in the minimal YAML snippet below, which defines `order_identity` and `shipped_on` but lacks a `calendar_day_identity` definition and revenue column), the agent stops with a typed gap and an explicit `unresolved` answer.

### Identifier scope

Contributors choose opaque `identity_id` and `node_id` values. Each published build assigns deterministic snapshot-local IDs for identical input: `C<n>` (columns), `D<n>` (entity definitions), `L<n>` (entity links), and `D<i>-D<j>` (canonical physical relationships). Column sets returned in `grain.columns`, `dataset_columns`, pivot definitions, and edge labels appear in ascending column-position order. Because generated IDs are valid only within one snapshot, callers check `snapshot_info` to detect reloads and rediscover generated IDs after any known publication or reload (even if the 1-second UTC `snapshot.version` matches).

---

## For users

### Prerequisites and installation

Install [uv](https://docs.astral.sh/uv/) and Python 3.12+. From a checkout of this repository, install the user CLI tools:

```bash
uv tool install .
```

This puts five commands on `PATH`: `data-ontology-graph-publish`, `data-ontology-graph-launchd`, `data-ontology-graph-server`, `data-ontology-graph-client`, and `data-ontology-graph-akg`.

> **Platform note:** The managed background daemon (`data-ontology-graph-launchd`) uses macOS `launchd`. On Linux and other Unix-like systems, run `data-ontology-graph-server` in the foreground against the same Unix socket.

### 1. Catalog maintainers: author, publish, and start the service

#### Input schema at a glance

A catalog is either a finalized directory (`directory-manifest.yaml` beside a `yaml/` directory holding one logical-entity file, an optional `entity_relationships` file, and one or more dataset node files) or a single assembled YAML file. Both formats are governed by the [directory schema](resources/schema/intermediary-directory.schema.json) and [assembled intermediary schema](resources/schema/intermediary.schema.json).

```yaml
schema_version: "1"
logical_identities:
  order_identity:
    name: Order
  calendar_day_identity:
    name: Calendar day
entity_relationships:
  - endpoints: [calendar_day_identity, order_identity]   # ascending lexical order
    links:
      - relation: is shipped on
        reverse: true                                    # read as Order -> Calendar day
        condition: the order has shipped
        multiplicity: many:1
        match_existence: [always, optional]
nodes:
  - node_id: dw:sales.orders
    qualified_name: sales.orders
    accessor:
      kind: postgres
      endpoint: dw.internal/sales
    grain:
      columns: [order_id]                                # or: grain: unknown
    columns:
      - name: order_id
        description: Primary key of an order.
      - name: shipped_on
        description: Shipment date (YYYY-MM-DD); null until shipped.
    entity_definitions:                                  # optional (defaults to [])
      - identity_id: order_identity
        dataset_columns: [order_id]
        entity_universe: complete
        unique: true
        total: true
        conforms: true
```

Key authoring rules:
- State `unknown` explicitly wherever a grain or typed claim is not established.
- List `entity_relationships[].endpoints` in ascending lexical order; on a self pair, omit `reverse` and supply two distinct non-blank `labels`.
- Column sets in YAML (`grain.columns`, `dataset_columns`) are unordered sets; published responses normalize them to ascending column-position order.
- See the bundled [lending](tests/fixtures/lending/catalog.yaml), [stated relationships](tests/fixtures/stated_relationships/catalog.yaml), and [open accessor](tests/fixtures/open_accessor/catalog.yaml) fixtures for complete examples.

#### Publish and start the local service

Try onboarding right away with the bundled synthetic `lending` fixture (or replace the path with your own `path/to/catalog/yaml` directory or assembled YAML file):

```bash
# 1. Validate and publish the catalog snapshot (prints the artifact path to stdout and any warnings to stderr)
data-ontology-graph-publish --yaml-dir tests/fixtures/lending/catalog.yaml

# 2. Configure and start the local macOS daemon (or run `data-ontology-graph-server` on Linux/Unix)
data-ontology-graph-launchd setup
data-ontology-graph-launchd start

# 3. Confirm served snapshot counts
data-ontology-graph-client snapshot_info
```

`data-ontology-graph-publish` validates a complete candidate snapshot before promoting it into `~/.data-ontology-graph/current-graph/` and restores the previous artifact if promotion fails. After publishing a new catalog, reload the service: on macOS run `data-ontology-graph-launchd reload`; when running the foreground `data-ontology-graph-server` on Linux or other Unix-like systems, restart the server process (it loads the snapshot once at startup). After a software upgrade, republish from YAML before reloading or restarting.

Day-2 operations live under the private per-user service home `~/.data-ontology-graph` (override with `$DOG_HOME`): `current-graph/` holds the published snapshot, `service.plist` holds the on-demand job config (kept outside `~/Library/LaunchAgents` so it never starts at login), `graph.sock` is the active Unix socket, and `logs/` stores daemon logs. Use `status`, `start`, `reload`, and `stop` on `data-ontology-graph-launchd`; to remove the managed job completely, run `data-ontology-graph-launchd stop` and delete `~/.data-ontology-graph/service.plist`.

### 2. Agent users: install the skill and query the graph

Expose the declarative, script-free [query-graph-api skill](skills/query-graph-api/SKILL.md) to your AI agent and verify the client and AKG commands are available on `PATH`:

```bash
mkdir -p ~/.agents/skills
ln -s "$(pwd)/skills/query-graph-api" ~/.agents/skills/query-graph-api   # or copy the directory
data-ontology-graph-client search '{"query":"loan","kind":["identity","dataset"],"limit":15}'
```

#### Service capabilities (`data-ontology-graph-client`)

The local service exposes ten read-only capabilities over the default Unix socket (starting the configured daemon on demand when needed):

| Capability | Method | What it does |
| --- | --- | --- |
| Snapshot | `graph.snapshot_info` | Check API version, snapshot version, and catalog object counts. |
| Structured search | `graph.search` | Find logical entities, datasets, entity definitions, and columns by structured identifiers and names. |
| Certified links | `graph.get_entity_links` | Inspect certified links around an entity and hydrate stated dataset pivots. |
| Logical pathfinding | `graph.find_paths` | Find ranked single routes between two entities, with filter diagnostics and suggested relaxations. |
| Multi-leg routing | `graph.find_independent_routes` | Find separate source-to-target legs through multiple participant entities. |
| Subgraph discovery | `graph.find_connecting_subgraphs` | Find undirected connected subgraphs linking source, target, and participant entities. |
| Entity realizations | `graph.get_entity_definitions` | Discover datasets that realize a logical entity and optional co-occurring entities. |
| Dataset inspection | `graph.get_dataset` | Inspect one dataset's grain, accessor, columns, and entity definitions with optional filtering. |
| Dataset neighbourhood | `graph.get_dataset_edges` | Explore outgoing physical relationships from a dataset. |
| Direct relationship | `graph.get_relationship` | Look up one exact `D<i>-D<j>` relationship, its claims, endpoints, and optional annotation. |

What to expect when querying:
- **Summary-first exploration:** Large neighbourhoods automatically collapse above a server bound into complete drill-down summaries so you can narrow with selectors without paging cursors.
- **Ordered batching:** Combine up to 50 independent calls in one round-trip with `data-ontology-graph-client batch '[...]'`.
- **Context-safe large responses:** Oversized CLI responses are written automatically to a temporary file with a compact summary pointer printed to stdout.

See [skills/query-graph-api/references/graph-api.md](skills/query-graph-api/references/graph-api.md) for the complete request/response contract, parameters, bounds, and CLI flags.

#### Query agent skill and AKG workflow (`data-ontology-graph-akg`)

With the [query-graph-api skill](skills/query-graph-api/SKILL.md) installed, an agent follows a bounded discovery-and-synthesis workflow:
1. Discover logical entities, inspect certified links, and resolve realizing datasets, row grains, stated pivots, and concrete edges—stopping early with an evidence-backed `unresolved` AKG if a blocking gap or unsafe `unknown` is confirmed.
2. Otherwise synthesize a closed, proof-tagged SQL transformation, document how every conditional link's condition is handled, and prune unused columns.
3. Validate, finalize, and optionally export a human-readable Markdown review copy:

```bash
data-ontology-graph-akg check akg.json                                     # offline structural & SQL checks
data-ontology-graph-akg check akg.json --yaml tests/fixtures/lending/catalog.yaml  # or --yaml path/to/catalog/yaml / --socket PATH
data-ontology-graph-akg finalize akg.json                                  # resolves against default socket (or --yaml / --socket) and marks final
data-ontology-graph-akg export akg.json --format markdown                  # read-only Markdown review copy
```

See the [AKG format guide](skills/query-graph-api/references/akg-format.md) and [AKG JSON Schema](resources/schema/akg.schema.json) for the complete AKG v2 contract and catalog-verified worked examples.

---

## For developers

### Development setup and isolated local loop

Use a repository virtual environment separate from any user-scoped `uv tool` install:

```bash
uv python install 3.12
uv venv --python 3.12
uv sync --extra dev
uv run pytest -q
```

To exercise a foreground server without colliding with your personal `~/.data-ontology-graph` daemon, publish a bundled fixture to an isolated artifact directory and run on a dedicated socket:

```bash
# Terminal 1: publish to a temp artifact and serve on a temp socket (--yaml-dir accepts a yaml/ directory or an assembled YAML file)
uv run data-ontology-graph-publish --yaml-dir tests/fixtures/lending/catalog.yaml --artifact-dir /tmp/dog-dev-graph
uv run data-ontology-graph-server --snapshot-dir /tmp/dog-dev-graph --socket /tmp/dog-dev.sock

# Terminal 2: query the isolated dev socket
uv run data-ontology-graph-client --socket /tmp/dog-dev.sock snapshot_info
```

### Project modules

| Module | Code entry points | Responsibility |
| --- | --- | --- |
| **Data model** | [model/](src/data_ontology_graph/model/) ([dataset.py](src/data_ontology_graph/model/dataset.py), [entity_relationship.py](src/data_ontology_graph/model/entity_relationship.py), [enums.py](src/data_ontology_graph/model/enums.py), [claims.py](src/data_ontology_graph/model/claims.py), [derivation.py](src/data_ontology_graph/model/derivation.py), [ids.py](src/data_ontology_graph/model/ids.py), [snapshot.py](src/data_ontology_graph/model/snapshot.py)) | Datasets, grains, accessors, certified entity links (`EntityLinkIndex`), `MembershipIndex` ordinals, claim derivation, snapshot-local IDs, and snapshot validation. |
| **Graph builder** | [builder/](src/data_ontology_graph/builder/) ([intermediary.py](src/data_ontology_graph/builder/intermediary.py), [report.py](src/data_ontology_graph/builder/report.py), [publish.py](src/data_ontology_graph/builder/publish.py)) & [store/snapshot_store.py](src/data_ontology_graph/store/snapshot_store.py) | YAML directory/file ingestion, Pydantic catalog validation (governed by the checked-in JSON Schemas), `ExplicitBuildReport`, and offline snapshot persistence (`nodes.json`, `annotations.json`, `entity_relationships.json`). |
| **Graph service** | [service/](src/data_ontology_graph/service/) ([read.py](src/data_ontology_graph/service/read.py), [contracts.py](src/data_ontology_graph/service/contracts.py), [views.py](src/data_ontology_graph/service/views.py), [search.py](src/data_ontology_graph/service/search.py)) & [query/](src/data_ontology_graph/query/) ([entity_paths.py](src/data_ontology_graph/query/entity_paths.py), [entity_definitions.py](src/data_ontology_graph/query/entity_definitions.py), [edge_discovery.py](src/data_ontology_graph/query/edge_discovery.py)) | Indexed read service, Pydantic request/response contracts, detail/table projections, `marisa-trie` structured search, best-first path/route search, bounded connecting-subgraph enumeration, and lazy edge discovery. |
| **API endpoints** | [rpc/](src/data_ontology_graph/rpc/) ([protocol.py](src/data_ontology_graph/rpc/protocol.py), [server.py](src/data_ontology_graph/rpc/server.py), [client.py](src/data_ontology_graph/rpc/client.py), [launchd.py](src/data_ontology_graph/rpc/launchd.py)) & [home.py](src/data_ontology_graph/home.py) | JSON-RPC 2.0 method registration and ordered batching (1–50), async Unix-socket server with cooperative cancellation (`-32008`), stdlib CLI client with auto-start/stashing, macOS `launchd` lifecycle, and service-home path resolution. |
| **AKG skill & tooling** | [skills/query-graph-api/](skills/query-graph-api/SKILL.md) ([SKILL.md](skills/query-graph-api/SKILL.md), [graph-api.md](skills/query-graph-api/references/graph-api.md), [akg-format.md](skills/query-graph-api/references/akg-format.md)) & [akg/](src/data_ontology_graph/akg/) ([model.py](src/data_ontology_graph/akg/model.py), [check.py](src/data_ontology_graph/akg/check.py), [resolve.py](src/data_ontology_graph/akg/resolve.py), [export.py](src/data_ontology_graph/akg/export.py), [cli.py](src/data_ontology_graph/akg/cli.py)) | Declarative Agent Skill, mirrored [AKG v2 schema](resources/schema/akg.schema.json), Pydantic AKG model, `sqlglot`-backed structural/closure checker, live/YAML graph resolver, Markdown exporter, and `data-ontology-graph-akg` CLI. |

### Key engineering choices

- **Lazy physical relationships:** `MembershipIndex` stores entity-definition ordinals rather than precomputing all-pairs edges, preventing quadratic storage on hub entities.
- **In-memory indexes:** `EntityLinkIndex` (slotted tuple indexed by `L<n>`) and a static `marisa-trie` `RecordTrie` serve concurrent read-only queries with bounded navigation concurrency.
- **Fast CLI startup:** `data-ontology-graph-client` imports no third-party dependencies at startup (standard library plus the stdlib-only `home` module), keeping interactive agent tool calls low-latency across workspaces.

### Testing and repository boundary

Unit tests and synthetic fixtures live under [tests/](tests/) (`tests/fixtures/<catalog>/`, one catalog per directory; every `node_id` and `edge_id` is scoped to that catalog only). Do not add vendored databases, generated artifacts, or evaluation outputs to this repository—external data sources, reference catalogs, published artifacts, and evaluation results live in the sibling evaluation repository.

### Design reading list

- [Graph model](project_metadata/product/graph-model.md) — logical entities, certified conditional links, datasets, and claim derivation rules.
- [Product functional requirements](project_metadata/product/functional.md) — capabilities, knowledge lifecycle, and AKG v2 requirements.
- [Graph API skill requirements](project_metadata/product/graph-api-skill.md) — skill packaging, workflow, and context-efficiency principles.
- [Functional system design](project_metadata/system_design/functional.md) — RPC contracts, search/path algorithms, snapshot storage, and AKG validation rules.
- [Certified, conditional entity links redesign overview](project_metadata/proposals/certified-conditional-entity-links.md) — architectural rationale across Phases 1–3.
