# Graph Service API Reference

This document describes graph API version `"1"`.

The service exposes **ten** read-only, sessionless JSON-RPC 2.0 methods over a local Unix-domain socket (resolved in order: `--socket PATH`, `$DOG_SOCKET`, then `graph.sock` under `$DOG_HOME` or `~/.data-ontology-graph/graph.sock`). It does not execute queries against source datasets or return source rows.

Contents: [Transport and errors](#transport-and-errors), [Shared response schemas](#shared-response-schemas), [Response bounds and detail levels](#response-bounds-and-detail-levels), [Logical-layer methods](#logical-layer-methods), [Discovery and lookup methods](#discovery-and-lookup-methods), [Dataset navigation methods](#dataset-navigation-methods), and [Examples](#examples).

## Transport and errors

Each request sends one newline-terminated JSON-RPC 2.0 object over the Unix-domain socket (max incoming line size **16 MiB**; oversized lines receive `-32600` `"Message too large"` and the server closes the connection):

```json
{"jsonrpc":"2.0","id":1,"method":"graph.get_dataset","params":{"node_id":"DATASET_ID"}}
```

The service returns `{"jsonrpc":"2.0","id":1,"result":...}` or `{"jsonrpc":"2.0","id":1,"error":{"code":-32602,"message":"Invalid params","data":...}}`. `data` is optional. Nonempty ordered JSON-RPC 2.0 batch arrays of up to **50** requests are supported across all 10 methods, returning an ordered response array in exact request order (`response[i]` corresponds to `request[i]`) where per-item errors do not abort sibling items. Empty batch arrays and batches exceeding 50 requests fail with `-32600` (`Invalid Request`). Every request requires an `id`; notifications are rejected.

### `data-ontology-graph-client` CLI

Syntax:
```text
data-ontology-graph-client [flags] <method> [params_json | -]
data-ontology-graph-client [flags] batch <items_json_array | ->
```

- For single calls, the `graph.` prefix is optional (e.g. `search` or `graph.search`), and omitted parameters default to `{}`. Positional `params_json` and `--params` are mutually exclusive; passing `-` reads JSON from stdin.
- Flags:
  - `--socket PATH`: explicit service socket (overrides `$DOG_SOCKET` / `$DOG_HOME` / `~/.data-ontology-graph/graph.sock` and disables default auto-start).
  - `--params JSON`: pass parameters (or batch JSON array / `-`) via flag instead of positionally.
  - `--inline`: always print full JSON inline without stashing.
  - `--stash-threshold N`: stash responses whose rendered, unwrapped UTF-8 CLI JSON strictly exceeds `N` bytes (default `16384`; `0` disables stashing).
  - `--stash-dir PATH`: directory for stashed responses (default: OS temp dir `dog-responses/`, e.g. `$TMPDIR/dog-responses`).
  - `--auto-start` / `--no-auto-start`: override daemon auto-start (default enabled only when neither `--socket` nor `$DOG_SOCKET` is set).
  - `--wait SECONDS`: readiness timeout for auto-start (default `30.0`).
- Output & exit codes:
  - **Single call:** prints `{"result": ...}` (or stashed pointer `{"stashed": true, "path": "...", "bytes": N, "method": "graph.<m>", "summary": {...}}` whose file holds `{"result": ...}`) on exit `0`, or `{"error": ...}` on exit `1`.
  - **Ordered batch call:** accepts 1–50 items of `{"method": "<name>", "params": {...}}` (`graph.` prefix and `params` optional) and prints `{"items": [{"index": 0, "method": "graph.<m>", "result": ... | "error": ...}, ...]}` on exit `0` (even when individual items contain RPC errors; transport or batch-level errors print `{"error": ...}` and exit `1`). When stashed, the file holds `{"items": [...]}` and stdout prints `{"stashed": true, "path": "...", "bytes": N, "method": "batch", "item_count": K, "error_count": E, "items": [{"index": i, "method": "graph.<m>", "bytes": B, "summary" | "error": ...}]}`.
  - **Exit `2`:** CLI argument-parser errors print to stderr; locally rejected JSON input, negative `--stash-threshold`, or malformed batch arrays print `{"error": {"message": "..."}}` to stdout without contacting the service.

### JSON-RPC error codes

| Code | Meaning |
| --- | --- |
| `-32700` | Invalid JSON. |
| `-32600` | Invalid request envelope: missing request `id`, empty/oversized batch (> 50), or incoming line > 16 MiB (`"Message too large"`, followed by connection close). |
| `-32601` | Unknown method. |
| `-32602` | Invalid parameters, unsupported fields, misplaced/removed parameters (returns a hint naming the replacement), `detail: "full"` without a required selector, a `get_dataset_edges` source selector matching no definition on `node_id`, or a `get_relationship` orientation selector matching no endpoint (or ambiguous same-dataset endpoints). |
| `-32603` | Internal service error. |
| `-32004` | Unknown registered dataset (`node_id`), logical entity (`identity_id`), or relationship (`edge_id`, including malformed relationship IDs). |
| `-32008` | Request cancelled (returned with no partial results on cooperative cancellation of `get_entity_definitions`, `get_entity_links`, `get_dataset_edges`, `find_paths`, `find_independent_routes`, or `find_connecting_subgraphs`). Note: server shutdown/reload closes the socket directly and surfaces a client transport error rather than `-32008`; recheck `snapshot_info` before retrying. |

All parameters below belong in `params`. Unlisted parameters are rejected (`extra="forbid"`). Required IDs are nonempty strings. Optional enum filter lists must be nonempty when supplied; raw array caps (before deduplication) are **5** for `multiplicity` and **3** for `match_existence` wherever accepted.

## Shared response schemas

Notation: `T[]` is an array, `T | null` permits null, `?` marks an optional/conditional field, `object` is an arbitrary JSON object, and `Table = {"header": string[], "rows": any[][]}`.

### Snapshot

```text
Snapshot = {
  api_version: "1",
  version: string,
  node_count: integer,
  entity_definition_count: integer,
  identity_count: integer,
  entity_relationship_count: integer,
  entity_link_count: integer
}
```

- `api_version` is `"1"`.
- `version` is the snapshot's UTC build time (`YYYY-MM-DDTHH:MM:SSZ`).
- `entity_relationship_count` counts distinct cross-entity pairs; `entity_link_count` counts distinct stated `L<n>` entity links across all pairs.
- Every successful method result includes `snapshot` except `graph.snapshot_info`, which returns `Snapshot` directly (JSON-RPC error envelopes and CLI stash pointers omit `snapshot`).
- Snapshot-local IDs are `C<n>` (columns, ascending `node_id` then YAML order), `D<n>` (entity definitions, ascending `node_id` then YAML order), `L<n>` (entity links in YAML document order), and `D<i>-D<j>` with `i < j` (canonical relationships between entity definitions). These IDs are valid only within the snapshot that issued them; detect snapshot changes via `snapshot.version`. Contributor-authored `node_id` and `identity_id` remain stable across snapshots.

### Dataset and entity metadata

```text
Dataset = {
  node_id: string,
  qualified_name: string,
  description?: string,
  accessor?: {
    kind?: string,
    endpoint?: string,
    labels?: {string: string},
    properties?: object | null
  },
  grain?: "unknown" | {
    columns: string[],
    description: string
  },
  unknown_fields?: string[],
  columns?: Column[],
  entity_definitions?: Definition[],
  distance?: integer,
  edge_count?: integer,
  edge_groups?: EdgeGroup[]
}

Column = {
  id: string,
  name: string,
  description: string
}

Definition = {
  id: string,
  identity_id: string,
  dataset_columns: string[],
  expression?: string | null,
  entity_universe?: "complete" | "partial" | "unknown",
  unique?: boolean | "unknown",
  total?: boolean | "unknown",
  conforms?: boolean | "unknown",
  unknown_fields?: string[]
}

DefinitionWithNode = { node_id: string, ...Definition... }
```

Endpoint-specific field guarantees:
- `get_dataset`: always returns `node_id`, `qualified_name`, `description`, `accessor` (including `kind`, `endpoint`, `labels`, and `properties`), `grain`, and `unknown_fields`; every returned `Column` and `Definition` is complete (without `node_id`).
- `get_entity_definitions` & `get_relationship`: return standard dataset records (`node_id`, `qualified_name`, `description`, `accessor.kind`, `accessor.endpoint`, `accessor.labels`, `grain`, `unknown_fields`) and complete `DefinitionWithNode` records (including `node_id` in both `"table"` and `"records"` formats).
- `get_dataset_edges`: at `detail: "standard"`, dataset records carry the standard fields plus `distance` and unfiltered incident `edge_count`; if `fields.entity_definition` is supplied at `standard`, definitions include only `id`, `identity_id`, `dataset_columns`, and the requested additions (plus `node_id` in `"table"` mode). At `detail: "full"`, `accessor.properties`, `columns`, and complete `entity_definitions` are included.

General semantics:
- `accessor` is a credential-free path of information (`kind` and `endpoint` are non-blank free-text strings; `labels` defaults to `{}`; `properties` defaults to `null`).
- `grain` is the dataset's row key (`{columns, description}`, where `columns` is non-empty in ascending column-position order and `description` may be `""`) or `"unknown"`.
- Every column set in every response (`grain.columns`, `dataset_columns`, pivot definitions, edge labels, echoed `from_dataset_columns`) is returned in ascending column-position order.
- `Column.description` is the column's sole text field and holds encodings, codes, and sentinel values.
- `Definition.expression` is the definition's sole free-text field (or `null`); when absent, its columns alone identify the logical entity, and a single-column definition is described by its column's `description`.
- `unknown_fields` lists typed claims whose value is `"unknown"`. Free-text fields never establish or negate typed claims.

### Collections and response format

`Collection<T>` is either:
- `"table"` (default): `Table = {"header": string[], "rows": any[][]}` where dotted header names denote nested paths (e.g., `accessor.kind`), or
- `"records"`: `T[]` when `response_format: "records"` is requested.

In detailed `get_dataset_edges` responses:
- In `"table"` format, `datasets`, `columns`, and `entity_definitions` are separate `Table` objects (`id`, then `node_id` first in column/definition tables) and top-level `edge_groups` holds `TableEdgeGroup[]` (each carrying `node_id`).
- In `"records"` format, `columns`, `entity_definitions`, and `edge_groups` (`EdgeGroup[]`, without `node_id`) nest inside the dataset records (`edge_groups` on the source `distance: 0` record only) and top-level split collections are omitted.

### Directed edges and claims

```text
EdgeGroup = {identity_id: string, entity_definitions: GroupDefinition[]}
TableEdgeGroup = {node_id: string, identity_id: string, entity_definitions: GroupDefinition[]}
GroupDefinition = {
  id: string,
  dataset_columns: string[],
  edge_count: integer,
  edges: any[][]
}
```

Each directed edge in `edges` (and `get_relationship.edge`) is an array whose positions are named by `edge_fields`, selected from:

```json
["edge","identity_id","multiplicity","match_existence","reverse_multiplicity","reverse_match_existence","from_description","to_description","annotation","edge_id"]
```

- `edge` is always first (`start_node_id[col1,col2] -> end_node_id[col1,col2]`, columns in ascending column-position order, JSON-quoting identifiers containing `,`, `[`, `]`, `"`, or `->`), and `edge_id` (`D<i>-D<j>`) is always last.
- `identity_id` is omitted from grouped edge arrays unless requested via `fields.edge`.
- `multiplicity` / `reverse_multiplicity`: `"1:1"`, `"1:many"`, `"many:1"`, `"many:many"`, or `"unknown"`.
- `match_existence` / `reverse_match_existence`: `"always"`, `"optional"`, or `"unknown"`.
- `from_description` / `to_description`: definition `expression`, else single-column `description`, else `null`.
- `annotation`: `{edge_id: string, description: string, tags: string[]} | null`.

### Certified entity link readings and hydrated pivots

```text
PivotDefinitionRef = {
  id: string,                     // snapshot-local D<n>
  dataset_columns: string[]       // ascending column-position order
}

HydratedPivot = {
  node_id: string,
  from_definition: PivotDefinitionRef,
  to_definition: PivotDefinitionRef
}

EntityLinkReadingItem = {
  entity_link_id: string,         // snapshot-local L<n>
  reading: "forward" | "reverse",
  relation: string,
  reversed_relation: boolean,     // true when reading travels object -> subject of relation
  condition: string | null,       // business-term clause read after "when", or null
  from_label: string | null,      // reading-oriented role label (required on self pairs)
  to_label: string | null,        // reading-oriented role label (required on self pairs)
  multiplicity: "1:1" | "1:many" | "many:1" | "many:many" | "unknown",
  match_existence: "always" | "optional" | "unknown",
  reverse_match_existence: "always" | "optional" | "unknown",
  unknown_fields: string[],
  pivots?: HydratedPivot[]        // included on get_entity_links at detail: "full"
}

StepLink = {
  ...EntityLinkReadingItem (without pivots)...,
  is_best: boolean,
  phase?: "to_one" | "from_one" | "either"  // included when order: "converging"
}
```

Note: `reading: "forward"` follows the catalog's stated endpoint order independently of `reversed_relation`; `reversed_relation: true` means the reading direction travels object → subject of the `relation` verb phrase.

## Response bounds and detail levels

All four neighbourhood methods (`get_entity_links`, `get_dataset_edges`, `get_entity_definitions`, `get_dataset`) follow unified breadth-first bounds with **no pagination cursors**:

- Each method enforces a fixed server item `threshold` (default **`200`**, echoed in the response).
- When the item count exceeds `threshold` (at `detail: "standard"` for methods that accept `detail`, or unconditionally on `get_entity_definitions`), the response sets `detail_omitted: true`, omits collapsed detail collections, and returns **every** drill-down selector with its count in `summary` (or `column_summary` / `entity_definition_summary` on `get_dataset`)—no value is dropped.
- The `detail` parameter (`"standard"` default, or `"full"`) is accepted **only** by `get_entity_links`, `get_dataset_edges`, and `get_dataset` (`get_entity_definitions` has no `detail` parameter—passing `detail` to it fails with `-32602`). `detail: "full"` lifts the threshold bound (the CLI stashes large responses automatically) and requires a selector where listed below. `detail: "essential"` is removed and returns `-32602`.

| Method | Threshold counts (default 200) | Above threshold | Drill-down selector | `detail` parameter |
| --- | --- | --- | --- | --- |
| `get_entity_links` | Distinct passing `L<n>` links | `summary`: `[[identity_id, link_count]]` (ascending ID) | `target_identity_ids` (≤ 50 distinct) | `"standard"` (default) or `"full"` (requires `target_identity_ids`; adds `pivots`) |
| `get_dataset_edges` | Eligible directed edges | `summary`: `[[identity_id, entity_definition_count, dataset_count]]` (`(-def_count, identity_id)`) | `target_identity_ids` (≤ 50) or `identity_id` + `from_dataset_columns` | `"standard"` (default) or `"full"` (requires selector; adds `accessor.properties`, `columns`, `entity_definitions`, `annotation`) |
| `get_entity_definitions` | Qualifying definitions | `summary`: `[[node_id, definition_count]]` (ascending `node_id`) | `target_identity_ids` (≤ 50) or `get_dataset` on chosen `node_id`s | No `detail` parameter (collapse is automatic; use `get_dataset` for full columns/definitions) |
| `get_dataset` | Matched columns + definitions | `column_summary` and/or `entity_definition_summary` | `column_names`, `column_query`, `identity_ids` | `"standard"` (default) or `"full"` (`node_id` is the selector; returns all matched columns & definitions) |

### `get_dataset_edges` projection (`detail` and `fields`)

The `fields` parameter (object mapping `"dataset"`, `"edge"`, or `"entity_definition"` to field arrays) applies **only** to `graph.get_dataset_edges`. The table below shows the `get_dataset_edges`-specific `detail` projection:

| Level | Dataset fields | Directed-edge fields |
| --- | --- | --- |
| `standard` | `node_id`, `qualified_name`, `distance`, `edge_count`, `description`, `accessor.kind`, `accessor.endpoint`, `accessor.labels`, `grain`, `unknown_fields` | `edge`, `multiplicity`, `match_existence`, `reverse_multiplicity`, `reverse_match_existence`, `from_description`, `to_description`, `edge_id` |
| `full` | Adds `accessor.properties`, `columns`, `entity_definitions` | Adds `annotation` |

Allowed caller-added `fields`:
- `dataset`: `node_id`, `qualified_name`, `distance`, `edge_count`, `description`, `accessor.kind`, `accessor.endpoint`, `accessor.labels`, `accessor.properties`, `grain`, `unknown_fields`, `columns`, `entity_definitions`.
- `edge`: `edge`, `identity_id`, `multiplicity`, `match_existence`, `reverse_multiplicity`, `reverse_match_existence`, `from_description`, `to_description`, `annotation`, `edge_id`.
- `entity_definition`: `id`, `identity_id`, `dataset_columns`, `expression`, `entity_universe`, `unique`, `total`, `conforms`, `unknown_fields`.

Requesting any `entity_definition` field automatically includes `entity_definitions` on datasets.

## Logical-layer methods

All logical-layer methods traverse **stated, certified entity links (`L<n>`) only**—shared datasets never infer links.

### `graph.get_entity_links`

List stated entity links incident to one logical entity, grouped by related entity in ascending `identity_id` order. On a self pair (`target_identity_ids` or unfiltered when a stated self pair exists), each reading (`forward` and `reverse`) is tested independently and both appear when both pass while counting the `L<n>` once in `link_count`.

| Parameter | Type | Default and constraints |
| --- | --- | --- |
| `identity_id` | string, required | Registered logical entity ID (`-32004` if unknown). |
| `detail` | `"standard"` or `"full"` | `"standard"`. `"full"` requires non-empty `target_identity_ids` and hydrates reading-oriented `pivots` on each link. |
| `multiplicity` | Array of `"1:1"`, `"1:many"`, `"many:1"`, `"many:many"`, `"unknown"` | Omitted or null: unfiltered. 1–5 raw items before deduplication. Tested per link reading from `identity_id`. |
| `match_existence` | Array of `"always"`, `"optional"`, `"unknown"` | Omitted or null: unfiltered. 1–3 raw items before deduplication. Tested on the side leaving `identity_id`. |
| `condition` | `"any"` or `"none"` | `"any"`. `"none"` keeps only unconditional links (`condition: null`). |
| `avoid_identity_ids` | string array | `[]`; max 50 distinct registered IDs; must not contain `identity_id` or overlap `target_identity_ids`. |
| `target_identity_ids` | string array | `[]`; max 50 distinct registered IDs (deduplicated/sorted; may include `identity_id` for self links; required when `detail: "full"`). |

Removed parameters (`link_kinds`, `limit`, `cursor`) and `detail: "essential"` fail with `-32602` and a hint.

Returns:

```text
{
  snapshot: Snapshot,
  identity_id: string,
  name: string,
  detail: "standard" | "full",
  related_entity_count: integer,
  link_count: integer,                     // distinct passing L<n> links
  threshold: integer,
  detail_omitted: boolean,
  groups?: [{                              // present when detail_omitted is false
    identity_id: string,
    name: string,
    link_count: integer,
    links: EntityLinkReadingItem[]
  }],
  summary?: [string, integer][]            // [identity_id, link_count] when detail_omitted is true
}
```

### Shared path-search contract (`find_paths`, `find_independent_routes`, `find_connecting_subgraphs`)

All three path-search methods share:
- Required distinct `source_identity_id` and `target_identity_id` (equal IDs return `-32602` with a hint to call `get_entity_links` with `target_identity_ids: [identity_id]`).
- Optional `avoid_identity_ids` (`[]`; max 50 distinct, disjoint from source, target, and via/participants), `condition` (`"any"` default, or `"none"`), and `limit` (default `50`, range `1–200`, no cursor).
- Removed or misplaced parameters (`participation`, `shape`, `link_kinds`, `exclude_restatements`, `cursor`, or parameters belonging to a sibling path method) return `-32602` with a hint naming the right method.
- **Ranking, `is_best`, and `phase`:** Ranking uses only link claims and conditions. Each reading is scored by `(multiplicity_class, has_condition, L<n>, reading_order)` where class is `0` for `1:1`/`many:1`/`1:many`, `1` for `many:many`, and `2` for `unknown`. Equal non-ID keys share a 0-based `tie_group`.
  - Under `order: "any"` (and in `find_connecting_subgraphs`), each step/pair takes its lowest-scoring passing link as its cost and marks it `is_best: true`.
  - Under `order: "converging"`, route ranking uses the minimum conditional-step count across any valid phase sequence (`to_one*` then `from_one*`, with `either` fitting both). `is_best: true` is then marked independently per step among readings that fit *some* valid sequence—selecting all `is_best` readings simultaneously can yield a non-converging sequence, so callers choosing one reading per step must pick a compatible `phase` sequence.
- **Search caps vs page limit:** Independent of the returned-page `limit` (1–200), each search caps at **20,000** kept results or **200,000** work units (`total_is_lower_bound: true` if either cap stops the search): `find_paths` charges priority-queue pops, `find_independent_routes` charges priority-queue pops plus leg-combination evaluations, and `find_connecting_subgraphs` charges candidate evaluations. Above `link_threshold` (default `200` distinct `L<n>` links on the returned page), `links_omitted: true` omits `links` arrays while keeping `link_count` and `excluded_link_count`.
- **Result counts and filter-report scopes:** `rank` starts at `1`, `tie_group` starts at `0`, and `tie_group_count` is computed across all kept results before slicing to `limit`. The `unfiltered_total` pass retains `avoid_identity_ids` and the method's query shape (`via_identity_ids`/`participant_identity_ids`, `max_links`/`k_unnamed`, `self_links`). `link_count` and `excluded_link_count` count distinct `L<n>` IDs on a step or pair, whereas a self-pair `links` array may contain both `forward` and `reverse` readings of one `L<n>`.
- Shared top-level response fields:

```text
{
  snapshot: Snapshot,
  source_identity_id: string,
  target_identity_id: string,
  total: integer,
  total_is_lower_bound: boolean,
  tie_group_count: integer,
  link_threshold: integer,
  distinct_link_count: integer,
  links_omitted: boolean,
  entity_names: {identity_id: name},
  results: [...],
  filter_report: {...},
  relaxations: [{method?: string, change: object, total: integer, total_is_lower_bound: boolean}]
}
```

- **Relaxations and replay:** `relaxations` omits `method` for within-method widenings (listed only when `total` increases; result cap `min(20_000, max(1_000, main_total + 1))`) and includes full JSON-RPC `method` for cross-method relaxations with `total > 0` (result cap `1_000`). All relaxation searches for one request share an **800,000**-work-unit sweep budget. Treat `change` as a **semantic delta**, not a raw dict merge: for cross-method relaxations (e.g., into `graph.find_connecting_subgraphs`, where `change` may note `match_existence: null` or `order: "any"` to indicate dropped directional filters that the destination method rejects with `-32602`), construct parameters accepted by the target `method`, apply compatible keys from `change`, and omit dropped or unsupported keys.

### `graph.find_paths`

Find single routes from `source_identity_id` to `target_identity_id`, optionally passing through 0–3 `via_identity_ids` in any order. Ranked by `(steps, unknown_steps, many:many_steps, conditional_steps, entities)`.

| Parameter | Type | Default and constraints |
| --- | --- | --- |
| `max_links` | integer | `2`; range `1–6`; must be `>= len(via_identity_ids) + 1`. |
| `via_identity_ids` | string array | `[]`; 0–3 distinct registered IDs excluding source, target, and avoided entities. |
| `multiplicity` | Array of multiplicity values | Omitted or null: unfiltered. 1–5 raw items before deduplication. Read in step direction. |
| `match_existence` | Array of `"always"`, `"optional"`, `"unknown"` | Omitted or null: unfiltered. 1–3 raw items before deduplication. Tested on departing side of each step. |
| `order` | `"any"` or `"converging"` | `"any"`. `"converging"` allows `many:1` steps then `1:many` steps (`1:1` fits either) and annotates each `StepLink` with `phase` (`"to_one"`, `"from_one"`, `"either"`). |
| `self_links` | boolean | `false`. When `true`, allows a logical entity to take one self link along the route. |

Result and `filter_report` shapes (`through_entities` is capped at 10 and excludes `source_identity_id` and `target_identity_id`):

```text
PathRouteResult = {
  rank: integer, tie_group: integer,
  entities: string[],
  steps: [{
    from_identity_id: string, to_identity_id: string,
    link_count: integer, excluded_link_count: integer,
    links?: StepLink[]
  }]
}

PathFilterReport = {
  unfiltered_total: integer, unfiltered_is_lower_bound: boolean,
  by_links: {step_count_str: integer}, fewer_links_total: integer,
  to_one_total: integer, to_one_is_lower_bound: boolean,
  from_one_total: integer, from_one_is_lower_bound: boolean,
  converging_total: integer, converging_is_lower_bound: boolean,
  always_match_total: integer, always_match_is_lower_bound: boolean,
  unconditional_total: integer, unconditional_is_lower_bound: boolean,
  through_entities: [{identity_id: string, name: string, path_count: integer}]
}
```

### `graph.find_independent_routes`

Find separate source-to-target routes (legs) through each of 2–3 `participant_identity_ids` (sorted ascending), where each leg avoids the other participants. Leg combinations with identical link sets per unordered entity pair are merged; `alternative_leg_sets` reports the number of additional merged combinations. Ranked by `(distinct_pairs, unknown_pairs, many:many_pairs, conditional_pairs, max_leg_steps, leg_entities)`.

| Parameter | Type | Default and constraints |
| --- | --- | --- |
| `participant_identity_ids` | string array, required | 2–3 distinct registered IDs excluding source, target, and avoided entities. |
| `max_links` | integer | `2`; range `2–6` per leg. |
| `multiplicity`, `match_existence`, `order`, `self_links` | Same as `find_paths` | Applied independently to each leg in that leg's direction (same raw array caps: 5 / 3). |

Result and `filter_report` shapes:

```text
IndependentRoutesResult = {
  rank: integer, tie_group: integer,
  distinct_pair_count: integer,
  alternative_leg_sets: integer,
  legs: [{participant_identity_id: string, entities: string[], steps: PathStep[]}]
}

IndependentRoutesFilterReport = {
  unfiltered_total: integer, unfiltered_is_lower_bound: boolean,
  to_one_total: integer, to_one_is_lower_bound: boolean,
  from_one_total: integer, from_one_is_lower_bound: boolean,
  converging_total: integer, converging_is_lower_bound: boolean,
  always_match_total: integer, always_match_is_lower_bound: boolean,
  unconditional_total: integer, unconditional_is_lower_bound: boolean,
  leg_counts: {participant_identity_id: integer}
}
```

### `graph.find_connecting_subgraphs`

Find undirected connected subgraphs holding `source_identity_id`, `target_identity_id`, 1–3 `participant_identity_ids`, and at most `k_unnamed` additional bridge entities (each unnamed node having degree >= 2). Ranked by `(unnamed_count, pair_count, unknown_pairs, many:many_pairs, conditional_pairs, entities)`.

| Parameter | Type | Default and constraints |
| --- | --- | --- |
| `participant_identity_ids` | string array, required | 1–3 distinct registered IDs excluding source, target, and avoided entities. |
| `k_unnamed` | integer | `0`; range `0–2`. |
| `multiplicity` | Array of multiplicity values | Omitted or null: unfiltered. 1–5 raw items before deduplication. Must be direction-symmetric (include both `"1:many"` and `"many:1"`, or neither); asymmetric sets fail with `-32602`. |

Directional parameters (`match_existence`, `order`, `max_links`, `self_links`) are rejected with `-32602` and a hint.

Result and `filter_report` shapes:

```text
ConnectingSubgraphResult = {
  rank: integer, tie_group: integer,
  entities: string[],                   // sorted ascending
  unnamed_identity_ids: string[],
  pairs: [{
    endpoints: [string, string],        // ascending [a, b]
    link_count: integer, excluded_link_count: integer,
    links?: StepLink[]                  // listed in forward reading
  }]
}

ConnectingSubgraphsFilterReport = {
  unfiltered_total: integer, unfiltered_is_lower_bound: boolean,
  unconditional_total: integer, unconditional_is_lower_bound: boolean
}
```

## Discovery and lookup methods

### `graph.snapshot_info`

Parameters: `{}` (none). Returns `Snapshot`.

### `graph.search`

Deterministic lexical search across **bounded structured fields only** (no free text, no descriptions, no definition `expression`, and no entity-link text).

| Parameter | Type | Default and constraints |
| --- | --- | --- |
| `query` | string, required | Nonempty. Normalized via NFKC, camelCase split, casefold, non-alphanumeric → space, and whitespace collapse. If `normalized_query` is `""`, returns one empty group per selected kind (`truncated: false`). |
| `kind` | Array of `"identity"`, `"dataset"`, `"entity_definition"`, `"column"` | Omitted or null searches all four; otherwise nonempty. Passing `"entity_relationship"` fails with `-32602` and a hint to search `"identity"` and call `get_entity_links`. |
| `limit` | integer | `50`; range `1–1000`, applied per kind (truncating subjects first; `match_rows` include only kept subjects). |

Returns:

```text
{
  snapshot: Snapshot,
  query: string,
  normalized_query: string,
  truncated: boolean,
  groups: [{
    kind: "column" | "dataset" | "entity_definition" | "identity",
    truncated: boolean,
    subject_row_header: string[],
    subject_rows: (string | string[] | null)[][],
    match_row_header: string[],
    match_rows: string[][]
  }]
}
```

One group is emitted per selected kind (even for zero hits) in fixed order `column`, `dataset`, `entity_definition`, `identity`. Join `subject_rows` and `match_rows` on `key`:

| Kind | Indexed fields (`match_field` labels) | Subject header | Key format |
| --- | --- | --- | --- |
| `column` | Column `name` (`column_name`) | `key`, `node_id`, `column_name` | `C<n>` |
| `dataset` | `node_id` (`node_id`), `qualified_name` (`qualified_name`), accessor `kind`/`endpoint`/label keys & values/property keys & string values (`accessor`) | `key`, `qualified_name`, `unknown_fields` | `node_id` |
| `entity_definition` | `identity_id` (`identity_id`), `dataset_columns` names (`dataset_columns`) | `key`, `expression`, `node_id`, `identity_id`, `dataset_columns`, `unknown_fields` | `D<n>` |
| `identity` | `identity_id` (`identity_id`), `name` (`name`), `synonyms` (`synonym`) | `key`, `name` | `identity_id` |

Match header: `key`, `match_type`, `match_field`, `matched_term`, `matched_value`.
- Match types (strongest first): `exact` (normalized query equals an indexed term), `prefix` (normalized query is a prefix of an indexed term), `phrase` (multi-word query matches contiguous normalized words in `dataset.qualified_name` or `identity.name`), `all_words` (every query word matches by exact/prefix in `dataset.qualified_name` or `identity.name`).
- Subjects within a group are ordered deterministically by `(best_match_type, normalized_label, key_order)` before applying `limit`; within each kept subject, match rows are ordered by `(match_type, field_priority, indexed_value_position)`.

### `graph.get_dataset`

Look up one dataset record with optional server-side column and entity-definition filtering and automatic `standard` threshold collapse.

| Parameter | Type | Default and constraints |
| --- | --- | --- |
| `node_id` | string, required | Registered dataset ID (`-32004` if unknown). Serves as the selector for `detail: "full"`. |
| `detail` | `"standard"` or `"full"` | `"standard"`. `"full"` returns all matched `columns` and `entity_definitions` without a service bound. |
| `column_names` | nonempty array of non-blank strings or null | Omitted or null: unfiltered. Exact match on column `name` (unknown names silently omitted). |
| `column_query` | nonempty non-blank string or null | Omitted or null: unfiltered. Trimmed of leading/trailing whitespace (blank-only rejected with `-32602`), then case-insensitive substring match on column `name` only (union with `column_names` when both are given). |
| `identity_ids` | nonempty string array or null | Omitted or null: unfiltered. Registered logical entity IDs (`-32004` if unknown). |

Returns:

```text
{
  snapshot: Snapshot,
  node_id: string, qualified_name: string, description: string,
  accessor: {kind: string, endpoint: string, labels: {string: string}, properties: object | null},
  grain: "unknown" | {columns: string[], description: string},
  unknown_fields: string[],
  detail: "standard" | "full",
  threshold: integer,
  detail_omitted: boolean,
  column_count: integer,                 // total columns on the dataset before filtering
  entity_definition_count: integer,      // total definitions on the dataset before filtering
  filtered: boolean,                     // true iff any column or identity filter was supplied
  columns?: Column[],
  entity_definitions?: Definition[],
  column_summary?: string[],             // column names in position order when collapsed
  entity_definition_summary?: [string, string[]][]  // [identity_id, dataset_columns] when collapsed
}
```

At `detail: "standard"`, when `len(matched_columns) + len(matched_definitions) > threshold`, `detail_omitted` is `true`: a section keeps full detail only if a filter was supplied for it, it individually fits `<= threshold`, and the other section does not also meet both conditions; any unfiltered section collapses regardless of size, as do both filtered sections if both individually fit while their combined total overflows.

### `graph.get_entity_definitions`

Discover datasets realizing a primary logical entity, optionally co-occurring with up to 50 `target_identity_ids` (AND semantics). Has **no `detail` parameter**—threshold collapse is automatic.

| Parameter | Type | Default and constraints |
| --- | --- | --- |
| `identity_id` | string, required | Primary logical entity ID (`-32004` if unknown). |
| `entity_universe` | Array of `"complete"`, `"partial"`, `"unknown"` | Omitted or null leaves primary definitions unfiltered (does not filter `target_identity_ids`). |
| `target_identity_ids` | string array | `[]`; max 50 distinct registered IDs (deduplicated/sorted). |
| `response_format` | `"table"` or `"records"` | `"table"`. |

Removed parameters (`view`, `limit`, `cursor`, `dataset_threshold`) fail with `-32602` and a hint.

Returns:

```text
{
  snapshot: Snapshot,
  identity_id: string, name: string, description: string, synonyms: string[],
  entity_universe: string[] | null, target_identity_ids: string[],
  dataset_count: integer,
  primary_definition_count: integer,       // definitions of identity_id passing entity_universe on selected datasets
  qualifying_definition_count: integer,    // primary_definition_count + target_identity_ids definitions on selected datasets
  threshold: integer, detail_omitted: boolean,
  datasets?: Collection<Dataset>,          // standard detail when detail_omitted is false
  entity_definitions?: Collection<DefinitionWithNode>, // complete definitions with node_id when detail_omitted is false
  summary?: [string, integer][]            // [node_id, qualifying_definition_count] when detail_omitted is true
}
```

### `graph.get_relationship`

Look up a canonical relationship between two entity definitions by `edge_id`, optionally oriented from one endpoint.

| Parameter | Type | Default and constraints |
| --- | --- | --- |
| `edge_id` | string, required | Canonical `D<i>-D<j>` (`i < j`) or reversed `D<j>-D<i>` (`j > i`); reversed ordinals are canonicalized server-side and canonical `edge_id` is always returned. Unknown or malformed IDs return `-32004`. |
| `from_node_id` | string or null | Omitted or null returns canonical view only (`edge` and `edge_fields` are `null`). Must match an endpoint of `edge_id` (mismatch returns `-32602`). |
| `from_dataset_columns` | Nonempty array of unique non-blank strings or null | Requires `from_node_id`; blank or duplicate names fail with `-32602`. Matched order-insensitively as a column set and echoed in ascending column-position order. Required when both endpoints lie on `from_node_id`; mismatches return `-32602`. |
| `response_format` | `"table"` or `"records"` | `"table"`. |

Returns:

```text
{
  snapshot: Snapshot, edge_id: string, identity_id: string,
  endpoint_a: {node_id: string, dataset_columns: string[]},
  endpoint_b: {node_id: string, dataset_columns: string[]},
  a_to_b: {multiplicity: string, match_existence: string},
  b_to_a: {multiplicity: string, match_existence: string},
  unknown_fields: string[], annotation: object | null,
  from_node_id: string | null, from_dataset_columns: string[] | null,
  edge_fields: string[] | null, edge: any[] | null,
  datasets: Collection<Dataset>,
  entity_definitions: Collection<DefinitionWithNode>
}
```

## Dataset navigation methods

### `graph.get_dataset_edges`

Inspect outgoing directed relationships from one dataset, grouped by logical entity (`identity_id` ascending) and source entity definition (`D<n>` ascending); edges within each group are ordered by target definition ordinal (`D<n>` ascending).

| Parameter | Type | Default and constraints |
| --- | --- | --- |
| `node_id` | string, required | Starting dataset (`-32004` if unknown). |
| `identity_id` | string or null | Optional source logical-entity filter; if `node_id` has no matching definition, fails with `-32602`. |
| `from_dataset_columns` | Nonempty array of unique non-blank strings or null | Requires `identity_id`; blank or duplicate names fail with `-32602`. Matched order-insensitively as a column set, echoed in ascending column-position order; if no source definition matches, fails with `-32602`. |
| `target_identity_ids` | string array | `[]`; max 50 distinct registered IDs (AND semantics on target datasets). |
| `detail` | `"standard"` or `"full"` | `"standard"`. `"full"` requires a selector (non-empty `target_identity_ids`, or both `identity_id` and `from_dataset_columns`). |
| `fields` | Object | `{}`; caller-added `dataset`, `edge`, or `entity_definition` fields. |
| `response_format` | `"table"` or `"records"` | `"table"`. |

Removed parameters (`view`, `limit`, `cursor`, `fan_out_threshold`) and `detail: "essential"` fail with `-32602` and a hint.

Returns:

```text
{
  snapshot: Snapshot, node_id: string,
  identity_id: string | null, from_dataset_columns: string[] | null,
  target_identity_ids: string[],
  detail: "standard" | "full", fields: {object_name: string[]},
  edge_count: integer,                     // filtered eligible directed edges returned/counted by this call
  fan_out_count: integer,                  // distinct connected external target datasets (excluding source)
  threshold: integer, detail_omitted: boolean,
  edge_fields?: string[],
  datasets?: Collection<Dataset>,          // source at distance 0, targets at distance 1; Dataset.edge_count is unfiltered
  edge_groups?: TableEdgeGroup[],          // table mode only ({node_id, identity_id, entity_definitions}); records mode nests EdgeGroup[] on the source dataset only
  columns?: Table,                         // table mode when included by detail/fields
  entity_definitions?: Table,              // table mode when included by detail/fields
  summary?: [string, integer, integer][]   // [identity_id, entity_definition_count, dataset_count] when collapsed (falls back to source dataset if only same-dataset edges overflow)
}
```

## Examples

All examples below target the `lending` fixture catalog; replace IDs with registered entities and datasets from your active snapshot.

Discover entities and datasets:

```bash
data-ontology-graph-client search '{"query":"loan","kind":["identity","dataset"],"limit":15}'
```

Inspect certified entity links with hydrated stated pivots and find logical paths:

```bash
data-ontology-graph-client get_entity_links '{"identity_id":"loan_identity","detail":"full","target_identity_ids":["account_identity"]}'
data-ontology-graph-client find_paths '{"source_identity_id":"loan_identity","target_identity_id":"region_identity","max_links":3,"multiplicity":["many:1","1:1"]}'
```

Resolve realizing datasets and batch filtered lookups in one round-trip:

```bash
data-ontology-graph-client batch '[
  {"method":"get_entity_definitions","params":{"identity_id":"account_identity","target_identity_ids":["region_identity"],"response_format":"records"}},
  {"method":"get_dataset","params":{"node_id":"sqlite:lending.loan","detail":"standard","column_query":"amount"}},
  {"method":"get_relationship","params":{"edge_id":"D1-D9","from_node_id":"sqlite:lending.loan","from_dataset_columns":["account_id"]}}
]'
```

Inspect concrete dataset joins at `detail: "full"` with a selector:

```bash
data-ontology-graph-client get_dataset_edges '{"node_id":"sqlite:lending.loan","target_identity_ids":["account_identity"],"detail":"full","response_format":"records"}'
```
