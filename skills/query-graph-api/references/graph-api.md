# Graph Service API Reference

This document describes graph API version `"1"`.

The service exposes eight read-only, sessionless JSON-RPC 2.0 methods over a local Unix-domain socket (`~/.data-ontology-graph/graph.sock`, or `$DOG_SOCKET` / `$DOG_HOME`). It does not execute queries against source datasets or return source rows.

Contents: [Transport and errors](#transport-and-errors), [Shared schemas](#shared-response-schemas), [Navigation detail and fields](#navigation-detail-and-fields), [Logical-layer methods](#logical-layer-methods), [Discovery and lookup methods](#discovery-and-lookup-methods), [Dataset navigation methods](#dataset-navigation-methods), and [Examples](#examples).

## Transport and errors

Each request sends one newline-terminated JSON-RPC 2.0 object over the Unix-domain socket:

```json
{"jsonrpc":"2.0","id":1,"method":"graph.get_dataset","params":{"node_id":"DATASET_ID"}}
```

The service returns `{"jsonrpc":"2.0","id":1,"result":...}` or `{"jsonrpc":"2.0","id":1,"error":{"code":-32602,"message":"Invalid params","data":...}}`. `data` is optional. Nonempty ordered JSON-RPC 2.0 batch arrays of up to **50** requests are also accepted across all methods, returning an ordered response array in the exact request order (`response[i]` corresponds to `request[i]`) where per-item errors do not abort sibling items. Empty batch arrays and batches exceeding 50 requests fail with `-32600` (`Invalid Request`). Every request requires an `id`; notifications are rejected.

When invoked via `data-ontology-graph-client`:
- **Single call:** unwraps the envelope and prints `{"result": ...}` (or a stashed pointer `{"stashed": true, "path": "...", "bytes": N, "method": "graph.<m>", "summary": {...}}` whose stashed file holds `{"result": ...}`) on exit `0`, or `{"error": ...}` on exit `1`.
- **Ordered batch call (`data-ontology-graph-client batch '<JSON array>'` or `batch -` for stdin):** accepts 1–50 items of `{"method": "<name>", "params": {...}}` (`graph.` prefix and `params` optional) and prints `{"items": [{"index": 0, "method": "graph.<m>", "result": ... | "error": ...}, ...]}` in exact input order on exit `0` (even when individual items contain RPC errors; transport or batch-level errors exit `1`). When the rendered batch exceeds `--stash-threshold`, the stashed file holds `{"items": [...]}` and stdout prints `{"stashed": true, "path": "...", "bytes": N, "method": "batch", "item_count": K, "error_count": E, "items": [{"index": i, "method": "graph.<m>", "bytes": B, "summary" | "error": ...}]}`.
- Local argument errors exit `2` without calling the service.

| Code | Meaning |
| --- | --- |
| `-32700` | Invalid JSON. |
| `-32600` | Invalid request envelope, including a missing request ID. |
| `-32601` | Unknown method. |
| `-32602` | Invalid parameters, unsupported fields, bounds, or invalid cursor. |
| `-32603` | Internal service error. |
| `-32004` | Unknown dataset, logical entity, or relationship. |

All parameters below belong in `params`. Unlisted parameters are rejected (`extra="forbid"`). Required IDs are nonempty strings. Optional enum filter lists must be nonempty when supplied.

## Shared response schemas

Notation: `T[]` is an array, `T | null` permits null, `?` marks an optional field, and `object` is an arbitrary JSON object.

### Snapshot

```text
Snapshot = {
  api_version: "1",
  version: string,
  node_count: integer,
  entity_definition_count: integer,
  identity_count: integer,
  entity_relationship_count: integer
}
```

- `api_version` is `"1"`.
- `version` is the snapshot's UTC build time (`YYYY-MM-DDTHH:MM:SSZ`).
- Every response includes `snapshot` (except `snapshot_info`, which returns `Snapshot` directly).
- Snapshot-local IDs are `D<n>` (entity definitions), `C<n>` (columns), `X<n>` (cross-entity relationships), and `D<i>-D<j>` with `i < j` (canonical relationships between entity definitions). These IDs are opaque and valid only within the snapshot that issued them; detect snapshot changes via `snapshot.version`. Contributor-authored `node_id` and `identity_id` remain stable across snapshots.

### Dataset and entity metadata

```text
Dataset = {
  node_id: string,
  qualified_name: string,
  accessor?: {
    kind?: string,
    endpoint?: string,
    labels?: {string: string},
    properties?: object | null
  },
  grain?: "unknown" | {
    components: [{dataset_columns: string[], identity_id: string | null, description: string}],
    description: string
  },
  descriptor?: {
    display_name?: string,
    description?: string,
    synonyms?: string[],
    tags?: string[]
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
  description: string,
  value_description: string,
  synonyms: string[]
}

Definition = {
  id: string,
  identity_id: string,
  dataset_columns: string[],
  entity_universe?: "complete" | "partial" | "unknown",
  unique?: boolean | "unknown",
  total?: boolean | "unknown",
  conforms?: boolean | "unknown",
  entity_expression?: string[],
  entity_metadata?: object,
  description?: string,
  effective_description?: string | null,
  description_source?: "entity" | "column" | null,
  unknown_fields?: string[]
}
```

- `accessor` is a credential-free path of information (`kind` and `endpoint` are free-text strings; `labels` defaults to `{}`; `properties` defaults to `null`).
- `grain` defines the dataset's record boundary (or `"unknown"`).
- `entity_universe` (`complete` / `partial` / `unknown`) describes key coverage; `unique`, `total`, and `conforms` (`true` / `false` / `"unknown"`) drive derived relationship multiplicity and match existence.
- `effective_description` resolves to the definition's own `description` (`"entity"`), else its single unmodified column's description (`"column"`), else `null`.
- `unknown_fields` lists typed claims whose value is `"unknown"`. Free-text descriptions never assert or negate typed claims.

### Collections and response format

`Collection<T>` is either:
- `"table"` (default): `{"header": string[], "rows": any[][]}` where dotted header names denote nested paths (e.g., `accessor.kind`), or
- `"records"`: `T[]` when `response_format: "records"` is requested.

In detailed `get_dataset_edges` responses:
- In `"table"` format, `datasets`, `columns`, `entity_definitions` are separate tables (`id`, then `node_id` first in column/definition tables) and `edge_groups` sits at top level with `node_id`.
- In `"records"` format, `columns`, `entity_definitions`, and `edge_groups` nest inside each dataset record and top-level split collections are omitted.

### Directed edges and claims

```text
Navigation = {
  detail: "essential" | "standard" | "full",
  fields: {object_name: string[]},
  edge_fields: string[],
  datasets: Collection<Dataset>,
  truncated: boolean,
  edge_groups?: [{node_id: string, identity_id: string, entity_definitions: GroupDefinition[]}],
  columns?: Table,
  entity_definitions?: Table
}
EdgeGroup = {identity_id: string, entity_definitions: GroupDefinition[]}
GroupDefinition = {
  id: string,
  dataset_columns: string[],
  edge_count: integer,
  truncated: boolean,
  edges: any[][]
}
```

Each directed edge in `edges` (and `get_relationship.edge`) is an array whose positions are named by `edge_fields`, selected from:

```json
["edge","identity_id","multiplicity","match_existence","reverse_multiplicity","reverse_match_existence","from_description","to_description","annotation","edge_id"]
```

- `edge` is always first (`start_node_id[col1,col2] -> end_node_id[col1,col2]`, JSON-quoting identifiers containing `,`, `[`, `]`, `"`, or `->`), and `edge_id` (`D<i>-D<j>`) is always last.
- `identity_id` is omitted from grouped edge arrays unless requested via `fields.edge`.
- `multiplicity` / `reverse_multiplicity`: `"1:1"`, `"1:many"`, `"many:1"`, `"many:many"`, or `"unknown"`.
- `match_existence` / `reverse_match_existence`: `"always"` (every record matches), `"optional"` (zero matches permitted), or `"unknown"`. Multiplicity and match existence are independent.
- `from_description` / `to_description`: effective endpoint descriptions (`string | null`).
- `annotation`: `{edge_id: string, description: string, tags: string[]} | null`.

### Stated cross-entity claims

```text
StatedClaims = {
  id: string,                           // snapshot-local X<n>
  descriptions: string[],               // one per way the two logical entities relate
  multiplicity: "1:1" | "1:many" | "many:1" | "many:many" | "unknown",
  match_existence: "always" | "optional" | "unknown",
  reverse_match_existence: "always" | "optional" | "unknown",
  unknown_fields: string[]
}
```

Stated claims are contributor-authored business facts read in the direction of travel (`from_identity_id -> to_identity_id` or from the requested `identity_id`). They never alter derived dataset claims; both keep their own values.

## Navigation detail and fields

These presentation parameters apply only to `graph.get_dataset_edges`:

| Parameter | Type | Default | Effect |
| --- | --- | --- | --- |
| `response_format` | `"table"` or `"records"` | `"table"` | Dataset, metadata, and histogram representation. |
| `detail` | `"essential"`, `"standard"`, or `"full"` | `"standard"` | Selects fields; never changes result bounds or view. |
| `fields` | Object mapping `dataset`, `edge`, or `entity_definition` to string arrays | `{}` | Adds fields to the chosen detail level. Unknown keys fail with `-32602`. |

Cumulative detail levels:

| Level | Dataset fields | Directed-edge fields |
| --- | --- | --- |
| `essential` | `node_id`, `qualified_name`, `accessor.kind`, `distance`, `edge_count` | `edge`, `multiplicity`, `match_existence`, `edge_id` |
| `standard` | Adds `accessor.endpoint`, `accessor.labels`, `grain`, `descriptor.description`, `unknown_fields` | Adds `reverse_multiplicity`, `reverse_match_existence`, `from_description`, `to_description` |
| `full` | Adds `descriptor.display_name`, `descriptor.synonyms`, `descriptor.tags`, `accessor.properties`, `columns`, `entity_definitions` | Adds `annotation` |

Allowed caller-added fields:
- `dataset`: `node_id`, `qualified_name`, `distance`, `edge_count`, `accessor.kind`, `accessor.endpoint`, `accessor.labels`, `grain`, `descriptor.description`, `unknown_fields`, `descriptor.display_name`, `descriptor.synonyms`, `descriptor.tags`, `accessor.properties`, `columns`, `entity_definitions`.
- `edge`: `edge`, `identity_id`, `multiplicity`, `match_existence`, `reverse_multiplicity`, `reverse_match_existence`, `from_description`, `to_description`, `annotation`, `edge_id`.
- `entity_definition`: `id`, `identity_id`, `dataset_columns`, `entity_universe`, `unique`, `total`, `conforms`, `entity_expression`, `entity_metadata`, `description`, `effective_description`, `description_source`, `unknown_fields`.

Requesting any `entity_definition` field automatically includes `entity_definitions` on datasets.

## Logical-layer methods

### `graph.get_entity_links`

List the entity links leaving one logical entity, ordered by the other logical entity's ID. An entity link joins two logical entities that share a common dataset (derived) or have a stated cross-entity relationship (`X<n>`), or both. A self-link appears once.

| Parameter | Type | Default and constraints |
| --- | --- | --- |
| `identity_id` | string, required | Registered logical entity ID (`-32004` if unknown). |
| `link_kinds` | `"all"` or `"stated"` | `"all"`. `"stated"` keeps only links with a stated cross-entity relationship. |
| `multiplicity` | Array of `"1:1"`, `"1:many"`, `"many:1"`, `"many:many"`, `"unknown"` | Omitted or null: unfiltered. Otherwise at least one pivot (common dataset or stated) must match, read from `identity_id`. |
| `match_existence` | Array of `"always"`, `"optional"`, `"unknown"` | Omitted or null: unfiltered. |
| `avoid_identity_ids` | string array | `[]`; max 50 nonempty IDs; must not include `identity_id` or overlap `target_identity_ids`. |
| `target_identity_ids` | string array | `[]`; max 50 nonempty registered logical entity IDs (deduplicated and sorted; `-32004` if unknown; must be disjoint from `avoid_identity_ids`; may include `identity_id` to inspect a self-link). When non-empty, restricts returned links to those targets and is bound into `cursor`. |
| `limit` | integer | 200; range 1–1000 per page. |
| `cursor` | string or null | Stateless continuation bound to snapshot and request scope. |

Returns:

```text
{
  snapshot: Snapshot,
  identity_id: string,
  name: string,
  limit: integer,
  link_count: integer,
  links: [{
    identity_id: string,
    name: string,
    dataset_count: integer,
    multiplicities: string[],
    match_existences: string[],
    common_dataset_count: integer,
    stated: StatedClaims | null
  }],
  truncated: boolean,
  next_cursor: string | null
}
```

### `graph.find_paths`

Find entity-link paths or participant subgraphs between two logical entities under caller filters. Returns all results within bounds, ranked deterministically with explicit tie groups, plus `filter_report` and `relaxations`. Returns logical entities and entity links only (no datasets). Accepts no `detail`, `fields`, or `response_format`.

| Parameter | Type | Default and constraints |
| --- | --- | --- |
| `source_identity_id` | string, required | Starting logical entity. Equal to `target_identity_id` finds a self-link. |
| `target_identity_id` | string, required | Target logical entity. |
| `max_links` | integer | 2; range 1–6. Bounds the path, or each whole leg when participants are given. |
| `link_kinds` | `"all"` or `"stated"` | `"all"`. |
| `multiplicity` | Array of `"1:1"`, `"1:many"`, `"many:1"`, `"many:many"`, `"unknown"` | Omitted or null: unfiltered. Read in direction of travel; forbidden with `participation: "closed"`. |
| `order` | `"any"` or `"converging"` | `"any"`. `"converging"` allows `many:1` links followed by `1:many` links (`1:1` fits either); forbidden with `participation: "closed"`. |
| `match_existence` | Array of `"always"`, `"optional"`, `"unknown"` | Omitted or null: unfiltered; forbidden with `participation: "closed"`. |
| `avoid_identity_ids` | string array | `[]`; max 50; must exclude source, target, and participants. |
| `participant_identity_ids` | string array | `[]`; max 3 distinct IDs; must exclude source and target. |
| `participation` | `"legs"` or `"closed"` | `"legs"`: each participant lies on a source-to-target path. `"closed"`: induced subgraph of source, target, participants, and up to `k_unnamed` other entities (requires participants). |
| `shape` | `"both"`, `"independent"`, or `"shared_chain"` | `"both"` (legs only). `"independent"` requires at least 2 participants. |
| `k_unnamed` | integer | 0; range 0–2; allowed only with `participation: "closed"`. |
| `exclude_restatements` | boolean | `true`. Drops paths where every realization passes two consecutive dataset links through one entity definition of the middle entity (stated links never restate). |
| `self_links` | boolean | `false`. When `true`, allows a logical entity to take one self-link inside a path. |
| `limit` | integer | 50; range 1–200 results per page. |
| `cursor` | string or null | Stateless continuation bound to snapshot and request scope. |

Returns:

```text
{
  snapshot: Snapshot,
  source_identity_id: string,
  target_identity_id: string,
  total: integer,
  total_is_lower_bound: boolean,
  tie_group_count: integer,
  results: [{
    rank: integer,
    tie_group: integer,
    shape: "path" | "shared_chain" | "independent" | "closed",
    entities: [{identity_id: string, name: string, dataset_count: integer}],
    links: [{
      from_identity_id: string,
      to_identity_id: string,
      multiplicities: string[],
      match_existences: string[],
      common_dataset_count: integer,
      stated: StatedClaims | null
    }],
    legs: {participant_id: string[]} | null,
    unnamed_identity_ids: string[] | null
  }],
  filter_report: {
    unfiltered_total: integer,
    unfiltered_is_lower_bound: boolean,
    by_links: {link_count: integer},
    fewer_links_total: integer,
    unknown_multiplicity_total: integer,
    to_one_total: integer,
    to_one_is_lower_bound: boolean,
    from_one_total: integer,
    from_one_is_lower_bound: boolean,
    converging_total: integer,
    converging_is_lower_bound: boolean,
    always_match_total: integer,
    always_match_is_lower_bound: boolean,
    through_entities: [{identity_id: string, name: string, path_count: integer, dataset_count: integer}],
    leg_counts: {participant_id: integer} | null
  },
  relaxations: [{change: object, total: integer, total_is_lower_bound: boolean}],
  leg_counts: {participant_id: integer} | null,
  next_cursor: string | null
}
```

Ranking uses deterministic metadata only: fewer links (and fewer unnamed entities for `closed`), then fewer links whose multiplicity is unknown on every pivot, then shape and logical entity IDs. Equal keys share a `tie_group`. `relaxations` lists every single filter change whose count (capped at 1,000) exceeds `total`. Enumeration stops at 20,000 paths and marks `*_is_lower_bound: true`.

## Discovery and lookup methods

### `graph.snapshot_info`

Parameters: `{}` (none). Returns `Snapshot`.

### `graph.search`

Deterministic lexical search across indexed names, IDs, descriptions (excluding whole-value placeholders like `N/A`/`TBD`), synonyms, tags, accessor fields, column metadata, entity-definition metadata, and cross-entity relationship descriptions.

| Parameter | Type | Default and constraints |
| --- | --- | --- |
| `query` | string, required | Nonempty. |
| `kind` | Array of `"identity"`, `"dataset"`, `"entity_definition"`, `"entity_relationship"`, `"column"` | Omitted or null searches all five; otherwise nonempty. |
| `limit` | integer | 50; range 1–1000, applied per kind. |

Returns:

```text
{
  snapshot: Snapshot,
  query: string,
  normalized_query: string,
  truncated: boolean,
  groups: [{
    kind: string,
    truncated: boolean,
    subject_row_header: string[],
    subject_rows: (string | string[] | null)[][],
    match_row_header: string[],
    match_rows: string[][]
  }]
}
```

Groups appear in order `column`, `dataset`, `entity_definition`, `entity_relationship`, `identity`. Join `subject_rows` and `match_rows` on `key`.

| Kind | Subject header | Key format |
| --- | --- | --- |
| `column` | `key`, `node_id`, `column_name` | `C<n>` |
| `dataset` | `key`, `qualified_name`, `unknown_fields` | `node_id` |
| `entity_definition` | `key`, `entity_expression`, `node_id`, `identity_id`, `dataset_columns`, `unknown_fields` | `D<n>` |
| `entity_relationship` | `key`, `endpoints` | `X<n>` |
| `identity` | `key`, `name` | `identity_id` |

Match header: `key`, `match_type`, `match_field`, `matched_term`, `matched_value`. Match types (strongest first): `exact`, `prefix`, `phrase`, `all_words` (`phrase` and `all_words` apply to dataset qualified/display names and logical-entity names).

### `graph.get_dataset`

Look up one dataset record with optional detail projection and server-side column/entity-definition filtering.

| Parameter | Type | Default and constraints |
| --- | --- | --- |
| `node_id` | string, required | Registered dataset ID (`-32004` if unknown). |
| `detail` | `"essential"`, `"standard"`, or `"full"` | `"full"`. Uses the same dataset field sets as navigation (`essential`: `node_id`, `qualified_name`, `accessor.kind`; `standard`: adds `accessor.endpoint`, `accessor.labels`, `grain`, `descriptor.description`, `unknown_fields`; `full`: adds `descriptor.display_name`, `descriptor.synonyms`, `descriptor.tags`, `accessor.properties`, `columns`, `entity_definitions`), omitting navigation-only `distance`, `edge_count`, `edge_groups`. |
| `column_names` | nonempty string array or null | Omitted or null: unfiltered. Returns full catalog fields for matching column names (unknown names are silently omitted). Supplying `column_names` includes filtered `columns` even when `detail` is `"essential"` or `"standard"`. |
| `column_query` | nonempty non-blank string or null | Omitted or null: unfiltered. Case-insensitive substring match against column `name`, `description`, `value_description`, and `synonyms`. Supplying `column_query` includes filtered `columns` even at `"essential"`/`"standard"` detail. When both `column_names` and `column_query` are supplied, columns matching either are returned (union). |
| `identity_ids` | nonempty string array or null | Omitted or null: unfiltered. Registered logical entity IDs (`-32004` if unknown). Returns full catalog fields for matching `entity_definitions`, including `entity_definitions` even at `"essential"`/`"standard"` detail. |

Returns a `Dataset` record (with only the fields selected by `detail` and any active column/identity filters) plus:

```text
{
  snapshot: Snapshot,
  ...Dataset fields selected by detail/filters...,
  column_count: integer,              // total columns on the dataset before filtering
  entity_definition_count: integer,   // total entity definitions on the dataset before filtering
  filtered: boolean                   // true if detail != "full" or any filter is applied
}
```

### `graph.get_entity_definitions`

Discover datasets realizing a primary logical entity, optionally co-occurring with up to four `target_identity_ids` (AND semantics). Useful both to locate entity datasets and to resolve an entity link `(A, B)` to candidate bridge datasets.

| Parameter | Type | Default and constraints |
| --- | --- | --- |
| `identity_id` | string, required | Primary logical entity ID. |
| `entity_universe` | Array of `"complete"`, `"partial"`, `"unknown"` | Omitted or null leaves primary definitions unfiltered; applies only to primary definitions. |
| `target_identity_ids` | string array | `[]`; max 4 distinct registered IDs (sorted and deduplicated). |
| `view` | `"auto"`, `"aggregated"`, or `"detailed"` | `"auto"` (returns `aggregated` when `dataset_count > dataset_threshold`). |
| `dataset_threshold` | integer | 200; range 1–10000. |
| `limit` | integer | 100; range 1–1000 datasets per detailed page. |
| `response_format` | `"table"` or `"records"` | `"table"`. |
| `cursor` | string or null | Max 4096 chars; invalid with `view: "aggregated"`. |

Common selection fields in both views:

```text
{
  snapshot: Snapshot, identity_id: string, name: string,
  description: string, synonyms: string[],
  entity_universe: string[] | null, target_identity_ids: string[],
  limit: integer, dataset_threshold: integer,
  dataset_count: integer, primary_definition_count: integer,
  view: "aggregated" | "detailed"
}
```

- `aggregated` adds `histogram: Collection<{identity_id, name, entity_definition_count, dataset_count}>` (top 20 non-primary entities across all matching datasets), `logical_entity_count: integer`, and `truncated: boolean`.
- `detailed` adds `datasets: Collection<Dataset>` (standard detail), `entity_definitions: Collection<Definition with node_id>` (qualifying primary definitions + all target definitions on the page), `truncated: boolean`, and `next_cursor: string | null`. Use `next_cursor === null` to detect completion.

### `graph.get_relationship`

Look up a canonical relationship by `edge_id`, optionally oriented from one endpoint.

| Parameter | Type | Default and constraints |
| --- | --- | --- |
| `edge_id` | string, required | Canonical `D<i>-D<j>` (`i < j`) or reversed `D<j>-D<i>` (`j > i`); reversed ordinals are canonicalized server-side and the response always returns canonical `edge_id`. |
| `from_node_id` | string or null | Omitted or null returns canonical view only (`edge` and `edge_fields` are null). |
| `from_dataset_columns` | Nonempty string array or null | Requires `from_node_id`; required to disambiguate same-dataset self-relationships. |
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
  datasets: Collection<Dataset>, entity_definitions: Collection<Definition with node_id>
}
```

## Dataset navigation methods

### `graph.get_dataset_edges`

Inspect outgoing directed relationships from one dataset, grouped by logical entity and source entity definition.

| Parameter | Type | Default and constraints |
| --- | --- | --- |
| `node_id` | string, required | Starting dataset. |
| `limit` | integer | 200; range 1–1000 directed edges per source definition per page. |
| `identity_id` | string or null | Optional source logical-entity filter. |
| `from_dataset_columns` | Nonempty string array or null | Requires `identity_id`; selects one source definition. |
| `target_identity_ids` | string array | `[]`; connected datasets must contain at least one definition of every listed entity (AND semantics). |
| `view` | `"auto"`, `"aggregated"`, or `"detailed"` | `"auto"` (returns `aggregated` when `fan_out_count > fan_out_threshold`). |
| `fan_out_threshold` | integer | 200; range 1–10000. |
| `response_format` | `"table"` or `"records"` | `"table"`. |
| `detail` | `"essential"`, `"standard"`, or `"full"` | `"standard"`. |
| `fields` | Object | `{}`; caller-added `dataset`, `edge`, or `entity_definition` fields. |
| `cursor` | string or null | Max 4096 chars; invalid with `view: "aggregated"`. |

Common selection fields in both views:

```text
{
  snapshot: Snapshot, node_id: string, limit: integer,
  identity_id: string | null, from_dataset_columns: string[] | null,
  target_identity_ids: string[], fan_out_count: integer,
  fan_out_threshold: integer, view: "aggregated" | "detailed"
}
```

- `aggregated` adds `detail`, `fields`, `histogram: Collection<{identity_id, name, entity_definition_count, dataset_count}>` (top 20 entities across distinct connected datasets excluding the source), `logical_entity_count`, and `truncated`.
- `detailed` adds `Navigation` (`detail`, `fields`, `edge_fields`, `datasets`, `edge_groups`, optional `columns`/`entity_definitions`, `truncated`) and `next_cursor: string | null`. Source is at `distance: 0`; connected targets are at `distance: 1`. Same-dataset self-relationships appear in detail when the source meets target filters but do not contribute to `fan_out_count` or the histogram. Use `next_cursor === null` to detect completion.

## Examples

Discover entities and stated relationships:

```bash
data-ontology-graph-client search '{"query":"order","kind":["identity","entity_relationship","dataset"]}'
```

Inspect entity links and find logical paths (`many:1` or `1:1` links):

```bash
data-ontology-graph-client get_entity_links '{"identity_id":"loan_identity"}'
data-ontology-graph-client find_paths '{"source_identity_id":"loan_identity","target_identity_id":"region_identity","max_links":3,"multiplicity":["many:1","1:1"]}'
```

Resolve a logical link `(account_identity, region_identity)` to realizing datasets:

```bash
data-ontology-graph-client get_entity_definitions '{"identity_id":"account_identity","target_identity_ids":["region_identity"],"view":"detailed","response_format":"records"}'
```

Batch multiple filtered lookups in one round-trip:

```bash
data-ontology-graph-client batch '[
  {"method":"get_dataset","params":{"node_id":"sqlite:lending.loan","detail":"standard","column_query":"amount"}},
  {"method":"get_entity_links","params":{"identity_id":"account_identity","target_identity_ids":["loan_identity","region_identity"]}},
  {"method":"get_relationship","params":{"edge_id":"D8-D1","from_node_id":"sqlite:lending.loan"}}
]'
```

Inspect concrete dataset joins with `records` format and added columns:

```bash
data-ontology-graph-client get_dataset_edges '{"node_id":"sqlite:lending.loan","target_identity_ids":["account_identity"],"view":"detailed","detail":"standard","response_format":"records","fields":{"dataset":["columns"]}}'
```
