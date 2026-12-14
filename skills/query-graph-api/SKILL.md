---
name: query-graph-api
description: Query the local Data Ontology Graph service across its logical (business-term) and dataset layers, and express the resolved analytical solution as a three-layer Abstract Knowledge Graph (AKG v2).
---

# Query the Graph API

Use this skill to discover business entities, explore certified cross-entity links and dataset-level relationships in the local Data Ontology Graph service, and express the evidence chain and analytical transformation for a business question as a **three-layer Abstract Knowledge Graph (AKG v2)**.

The graph service does not execute SQL, read source data, or serve row-level statistics.

## Setup and Tool Invocation

Prerequisites:
- `data-ontology-graph-client` on `PATH` (queries the local graph service).
- `data-ontology-graph-akg` on `PATH` (checks, finalizes, and exports AKG documents).
- Local graph service socket resolved in order: `--socket PATH`, then `$DOG_SOCKET`, then `graph.sock` under `$DOG_HOME` or `~/.data-ontology-graph/graph.sock`. Omit `--socket` (and leave `$DOG_SOCKET` unset) in normal use so `data-ontology-graph-client` auto-starts the local daemon on demand; pass `--socket PATH` only to target a non-default socket (explicit sockets disable default auto-start).

Call any of the 10 graph RPC methods directly through `data-ontology-graph-client`, or execute up to 50 independent calls in one ordered round-trip with `batch` (illustrative IDs below come from the `lending` fixture catalog; replace them with registered IDs from your active snapshot):

```bash
data-ontology-graph-client snapshot_info
data-ontology-graph-client search '{"query":"loan","kind":["identity","dataset"],"limit":15}'
data-ontology-graph-client get_entity_links '{"identity_id":"loan_identity","detail":"full","target_identity_ids":["account_identity"]}'
data-ontology-graph-client find_paths '{"source_identity_id":"loan_identity","target_identity_id":"region_identity","max_links":3}'
data-ontology-graph-client find_independent_routes '{"source_identity_id":"account_identity","target_identity_id":"region_identity","participant_identity_ids":["customer_identity","holder_identity"],"max_links":3}'
data-ontology-graph-client find_connecting_subgraphs '{"source_identity_id":"loan_identity","target_identity_id":"region_identity","participant_identity_ids":["customer_identity"],"k_unnamed":1}'
data-ontology-graph-client get_entity_definitions '{"identity_id":"account_identity","target_identity_ids":["region_identity"]}'
data-ontology-graph-client get_dataset '{"node_id":"sqlite:lending.loan","detail":"standard","column_query":"amount","identity_ids":["loan_identity"]}'
data-ontology-graph-client get_dataset_edges '{"node_id":"sqlite:lending.loan","target_identity_ids":["account_identity"]}'
data-ontology-graph-client get_relationship '{"edge_id":"D1-D9","from_node_id":"sqlite:lending.loan","from_dataset_columns":["account_id"]}'
data-ontology-graph-client batch '[{"method":"get_dataset","params":{"node_id":"sqlite:lending.loan","detail":"full"}},{"method":"get_relationship","params":{"edge_id":"D1-D9","from_node_id":"sqlite:lending.loan","from_dataset_columns":["account_id"]}}]'
```

To target an alternate socket explicitly:

```bash
data-ontology-graph-client --socket /path/to/graph.sock snapshot_info
```

Read [references/graph-api.md](references/graph-api.md) for the complete 10-method catalog, CLI flags, ordered batching, threshold bounds, selectors, cancellation (`-32008`), and response schemas.

## Three-Layer Iterative Spiral Workflow (`max_iterations = 2`)

Build the AKG in a bounded two-phase spiral (**up to 2 iterations**):

### Pass 1: Evidence Discovery (Layers 1 & 2 — Catalog Grounding)

Work **top-down from `logical` to `physical`**, verifying every claim before writing the AKG:

1. **Discover logical entities (`snapshot_info`, `search`):**
   - Batch `snapshot_info` together with initial `search` calls using narrow `kind` (`["identity"]` first, adding `"dataset"`, `"entity_definition"`, or `"column"` only when needed) and `limit: 10`–`15`.
   - `search` matches bounded structured fields only (IDs, names, synonyms on `identity`, `qualified_name` and accessor metadata on `dataset`, `identity_id`/`dataset_columns` on `entity_definition`, column `name` on `column`)—never free text or descriptions. Find entities with `search`, then read their links via `get_entity_links`.
   - Capture `api_version` and `version` from `snapshot_info` for `graph.snapshot`.
2. **Inspect certified entity links and logical connectivity (`get_entity_links`, `find_paths`, `find_independent_routes`, `find_connecting_subgraphs`):**
   - All entity links are certified, stated links (`L<n>`), never inferred from shared datasets.
   - Start with `get_entity_links` at `detail: "standard"` (default) for breadth. If `detail_omitted: true`, read `summary` (`[[identity_id, link_count]]`) and drill in with `target_identity_ids` (up to 50 distinct). Call `detail: "full"` with `target_identity_ids` to hydrate stated `pivots` (`node_id`, reading-oriented `from_definition`/`to_definition` with `D<n>` IDs and ascending column-position `dataset_columns`).
   - Choose the path-search method matching the question:
     - `find_paths` for one route from source to target (optionally through 0–3 `via_identity_ids`).
     - `find_independent_routes` for separate source-to-target legs through each of 2–3 `participant_identity_ids`.
     - `find_connecting_subgraphs` for an undirected connected set holding source, target, 1–3 `participant_identity_ids`, and up to `k_unnamed` (0–2) bridge entities.
   - Use `avoid_identity_ids` (up to 50) to exclude ubiquitous scoping/audit hubs (`user`, `company`, `tenant`, `currency`). Inspect `filter_report` and `relaxations` (including cross-method relaxations) on every path-search response. If `links_omitted: true`, narrow filters and inspect step links via `get_entity_links` at `detail: "full"`.
   - **Distinguish absence from filtering before recording `missing_link`:** Treat capped (`total_is_lower_bound: true`) or filtered/avoided path searches as evidence about that query's bounds only. Before declaring a blocking `missing_link`, verify the direct entity pair via `get_entity_links` with `target_identity_ids` and no `multiplicity`, `match_existence`, or `condition: "none"` filters.
   - Record each cited link's `entity_link_id` (`L<n>`), `reading` (`"forward"` | `"reverse"`), `relation`, `reversed_relation`, `condition`, reading-oriented `from_label`/`to_label` (required as two distinct non-blank labels on self pairs), claims, `unknown_fields`, and `realizing_node_ids`. Never fabricate a logical link.
3. **Resolve realizing datasets, mandatory row-key `grain`, stated pivots, and concrete directed edges (`get_entity_definitions`, `get_dataset`, `get_dataset_edges`, `get_relationship`):**
   - Batch independent `get_dataset`, `get_entity_definitions`, and `get_relationship` calls into one `batch` invocation.
   - Call `get_dataset` on every candidate dataset to verify `qualified_name`, `description`, `accessor`, **mandatory row-key `grain`** (`{columns, description}` in ascending column-position order, or explicit `"unknown"`), `columns` (`{id, name, description}` — encodings, codes, and sentinel values live in `description`; keep `C<n>` IDs so offline column-order checks run), `entity_definitions` (`id`, `identity_id`, `dataset_columns`, `expression`, `entity_universe`, `unique`, `total`, `conforms`, `unknown_fields`), and `unknown_fields`.
   - When citing a stated pivot from `get_entity_links` (`detail: "full"`), copy the matching `D<n>` records into that dataset's `entity_definitions[]`, record the reading-oriented `from_definition` and `to_definition` in `physical.pivots[]`, and include `node_id` in the logical link's `realizing_node_ids`.
   - Call `get_dataset_edges` or `get_relationship` (`edge_id: "D<i>-D<j>"`; reversed `D<j>-D<i>` is canonicalized server-side) to verify directional `multiplicity`, `match_existence`, `reverse_multiplicity`, `reverse_match_existence`, and endpoint role descriptions. Always record `from_definition_id` (`D<n>`, mandatory for graph resolution) and `to_definition_id` (`D<n>`)—read them from `get_dataset_edges` (`edge_groups`/`entity_definitions`) or by matching `(node_id, identity_id, dataset_columns)` in `get_relationship`'s `entity_definitions` collection.
4. **Pass-1 Short-Circuit to `unresolved`:**
   - If Pass 1 confirms a **blocking catalog gap**—no certified business link (`missing_link`), absent business concept (`missing_concept`), unguarded polymorphic link (`polymorphic_link`), unsatisfiable link `condition` (neither the chosen dataset—via catalog evidence that it already satisfies the condition or filterable columns—nor another verified realization can satisfy it), or a blocking `unknown`—**stop immediately**.
   - **Blocking `unknown` scope:** Analytically, never aggregate additively over an unknown join multiplicity or unknown dataset grain. In addition, the AKG validator enforces this safety gate document-wide: if `transformation.sql` contains *any* `SUM`, `AVG`, or `COUNT`, no cited `direct_edge` may have `multiplicity: "unknown"` or `reverse_multiplicity: "unknown"`, no `conformed_identity` join may use an entity with `unique: "unknown"`, and no joined dataset (including those reached through pass-through CTEs) may have `grain: "unknown"`.
   - Emit Layers 1 & 2 with verified partial evidence + `gaps`, set `"resolution": "unresolved"`, provide one or more clear `"unresolved_reasons"`, and **omit `transformation`** (skip Pass 2).

### Pass 2: Transformation Synthesis (Layer 3 — Closed Over Layers 1 & 2)

Using **only** the datasets, columns, grains, entity definitions, pivots, and edges established in Layers 1 & 2:

5. **Draft `transformation` (`sql`, `join_proofs`, `param_bindings`, `cte_grains`, `outputs`):**
   - Write dialect-neutral ANSI SQL using `WITH` CTEs referencing Layer-2 datasets by short table name or `schema.table`.
   - Attach one closed `join_proofs` entry (`direct_edge`, `conformed_identity`, `polymorphic_guard`, or `domain_range`) to **every** `JOIN` (except a `CROSS JOIN` against a verified 1-row scalar total). Never invent an unbacked equality join.
   - Apply every cited logical link's `condition` to the chosen dataset(s) alongside the dataset's row-key `grain` (or confirm the dataset already satisfies the condition). For **every** cited conditional link (`condition` non-null) on a `resolved` AKG, document how the condition is handled in a non-blank `logical.links[].usage.note` or in a non-blank `physical.pivots[].usage.note` with the same `(entity_link_id, reading)` (warning `undocumented_condition` in `check`; error in `finalize`).
   - Pre-aggregate independent facts to their conformed grain before drill-across joins to avoid chasm traps.
   - Use `:param` bind placeholders for unknown domain literals (when column `description` lacks exact codes) and declare each in `param_bindings` linked to a `domain_unknown` `gap_id`.
   - Declare explicit `cte_grains` on grain-establishing/changing CTEs and list all required output grains in `outputs[]`.
6. **Spiral Refinement (at most 1 backtrack → `max_iterations = 2`):**
   - If Pass 2 uncovers a missing column, lookup table, or filter attribute not yet in Layers 1 & 2, return to Pass 1 to query the graph:
     - If found → add the verified delta to Layers 1 & 2 and finalize Layer 3.
     - If confirmed absent or blocking `unknown` → record the `gap`, remove `transformation`, and emit `"resolution": "unresolved"` with `"unresolved_reasons"`.
   - Prune any unused columns from `physical.datasets[].columns` on `"resolved"` AKGs (`finalize` promotes unused-column warnings to errors).

## Managing Large Responses & Token Efficiency

- **Prefer ordered batching:** Combine up to 50 independent calls across methods into one `data-ontology-graph-client batch '[...]'` (or `batch -` via stdin) to minimize round-trips.
- **Breadth first with selectors and automatic threshold collapse:**
  - `search`: Pass narrow `kind` (`identity`, `dataset`, `entity_definition`, `column`) and `limit: 10`–`15`.
  - All four neighbourhood methods (`get_entity_links`, `get_dataset_edges`, `get_entity_definitions`, `get_dataset`) have no cursors and collapse automatically above a fixed server `threshold` (default `200`). When `detail_omitted: true`, inspect `summary` (or `column_summary` / `entity_definition_summary` on `get_dataset`) and drill in with selectors (`target_identity_ids` up to 50 distinct, source `identity_id` + `from_dataset_columns`, or `column_names` / `column_query` / `identity_ids`).
  - `detail` (`"standard"` default, or `"full"`) is accepted by `get_entity_links`, `get_dataset_edges`, and `get_dataset` (`get_entity_definitions` has no `detail` parameter; use `get_dataset` on selected `node_id`s for full columns/definitions). Pass a required selector with `detail: "full"` on `get_entity_links` (`target_identity_ids`) and `get_dataset_edges` (`target_identity_ids` or `identity_id` + `from_dataset_columns`).
  - Use direct `get_relationship` lookups once endpoint definition IDs (`D<i>-D<j>`) are known.
- **Cancellation (`-32008`) vs server restart:** Navigation methods return JSON-RPC error `-32008` (`Request cancelled`) with no partial results when cooperatively cancelled, whereas a server shutdown or reload closes the Unix socket and surfaces a client transport error. In either case, recheck `snapshot_info` before reusing snapshot-local IDs (`C<n>`, `D<n>`, `L<n>`, `D<i>-D<j>`) and retry cleanly.
- **Stashed `>16 KB` responses:** When the UTF-8 byte length of the rendered, unwrapped CLI JSON strictly exceeds `--stash-threshold` (default `16384`; `0` or `--inline` disables stashing), `data-ontology-graph-client` writes the full output under `--stash-dir` (default: OS temp dir `dog-responses/`, e.g. `$TMPDIR/dog-responses`) and prints a compact pointer whose `path` is authoritative:
  - Single call pointer: `{"stashed": true, "path": "...", "bytes": N, "method": "graph.<m>", "summary": {...}}`; stashed file holds `{"result": ...}`.
  - Batch pointer: `{"stashed": true, "path": "...", "bytes": N, "method": "batch", "item_count": K, "error_count": E, "items": [{"index": i, "method": "graph.<m>", "bytes": B, "summary"|"error": ...}]}`; stashed file holds `{"items": [{"index": i, "method": "graph.<m>", "result"|"error": ...}]}`.
  - Read `summary` / `items` first and slice only needed fields from `path` with `python3` or `jq`.

## Validation (`data-ontology-graph-akg`)

Write the AKG as JSON (or YAML) following [references/akg-format.md](references/akg-format.md) and [references/akg.schema.json](references/akg.schema.json) with `status: "draft"`. Findings and a one-line summary print to stdout; exit codes are `0` (success), `1` (validation/export error), and `2` (CLI argument error). `--socket` and `--yaml` are mutually exclusive.

| Command | Behavior |
| --- | --- |
| `data-ontology-graph-akg check <file>` | Offline schema + structural check (`L<n>`/`D<n>` IDs, pivot alignment, condition notes, Layer-3 `sqlglot` closure, `join_proofs`, `param_bindings`, unknown safety gate). Exits `0` even with warnings. |
| `data-ontology-graph-akg check <file> --socket PATH` | Same offline checks plus live graph resolution against `PATH` (or use `--yaml PATH` for a YAML catalog file/directory). Graph resolution runs only when offline checks report zero errors; re-run after fixing structural errors to surface `graph_mismatch`. |
| `data-ontology-graph-akg finalize <file>` | Promotes all warnings to errors, resolves against the default service socket (`$DOG_SOCKET` → `$DOG_HOME/graph.sock` → `~/.data-ontology-graph/graph.sock`; override with `--socket PATH` or `--yaml PATH`), accepts either `resolved` or `unresolved`, and rewrites `<file>` in place with `status: "final"`. |
| `data-ontology-graph-akg export <file> [--format markdown] [--output PATH]` | Renders deterministic Markdown for any `draft` or `final` AKG with zero structural errors; writes to stdout unless `--output PATH` is supplied. |
