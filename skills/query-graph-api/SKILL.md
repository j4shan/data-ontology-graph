---
name: query-graph-api
description: Query the local Data Ontology Graph service across its logical (business-term) and dataset layers, and express the resolved analytical solution as a three-layer Abstract Knowledge Graph (AKG v2).
---

# Query the Graph API

Use this skill to discover business entities, explore cross-entity and dataset-level relationships in the local Data Ontology Graph service, and express the evidence chain and analytical transformation for a business question as a **three-layer Abstract Knowledge Graph (AKG v2)**.

The graph service does not execute SQL, read source data, or serve row-level statistics.

## Setup and Tool Invocation

Prerequisites:
- `data-ontology-graph-client` on `PATH` (or via the configured experiment environment).
- Local graph service socket (default `$DOG_SOCKET` or `~/.data-ontology-graph/graph.sock`; pass `--socket PATH` to target an alternate socket).

Call any graph RPC method directly through `data-ontology-graph-client`, or execute up to 50 independent calls in one ordered round-trip with `batch`:

```bash
data-ontology-graph-client --socket "$DOG_SOCKET" snapshot_info
data-ontology-graph-client --socket "$DOG_SOCKET" search '{"query":"budget","kind":["identity","dataset","entity_relationship"]}'
data-ontology-graph-client --socket "$DOG_SOCKET" get_entity_links '{"identity_id":"account_identity","target_identity_ids":["cost_center_identity","fiscal_year_identity"]}'
data-ontology-graph-client --socket "$DOG_SOCKET" find_paths '{"source_identity_id":"budget_identity","target_identity_id":"fiscal_year_identity","max_links":3}'
data-ontology-graph-client --socket "$DOG_SOCKET" get_entity_definitions '{"identity_id":"account_identity","target_identity_ids":["cost_center_identity"]}'
data-ontology-graph-client --socket "$DOG_SOCKET" get_dataset '{"node_id":"sql-database:frappe-erp.accounts.budget","detail":"standard","column_query":"amount","identity_ids":["account_identity"]}'
data-ontology-graph-client --socket "$DOG_SOCKET" get_dataset_edges '{"node_id":"sql-database:frappe-erp.accounts.budget","view":"auto"}'
data-ontology-graph-client --socket "$DOG_SOCKET" get_relationship '{"edge_id":"D1-D8","from_node_id":"...","from_dataset_columns":["..."]}'
data-ontology-graph-client --socket "$DOG_SOCKET" batch '[{"method":"get_dataset","params":{"node_id":"...","detail":"standard"}},{"method":"get_relationship","params":{"edge_id":"D1-D8","from_node_id":"..."}}]'
```

Read [references/graph-api.md](references/graph-api.md) for the complete 8-method catalog, ordered batching, parameter bounds, response schemas, and field selection rules.

## Three-Layer Iterative Spiral Workflow (`max_iterations = 2`)

Build the AKG in a bounded two-phase spiral (**up to 2 iterations**):

### Pass 1: Evidence Discovery (Layers 1 & 2 — Catalog Grounding)

Work **top-down from `logical` to `physical`**, verifying every claim before writing the AKG:

1. **Discover logical entities and stated relationships (`search`, `snapshot_info`):**
   - Batch `snapshot_info` together with initial business-term `search` calls using narrow `kind` (e.g., `["identity", "entity_relationship"]`, adding `"dataset"` or `"column"` only when needed) and `limit: 10`–`15` rather than the default `limit: 50` per kind.
   - Capture `api_version` and `version` from `snapshot_info`.
2. **Inspect logical neighborhood & multi-hop connectivity (`get_entity_links`, `find_paths`):**
   - Check both `stated` (`X<n>`) and dataset-inferred entity links.
   - Use `avoid_identity_ids` to exclude ubiquitous scoping/audit entities (`user`, `company`, `tenant`, `currency`) when searching for business paths—**never treat a hub-only coincidence path as a valid business solution**.
   - Inspect `filter_report` and `relaxations` on every `find_paths` response.
3. **Resolve to datasets, mandatory `grain`, and concrete directed edges (`get_entity_definitions`, `get_dataset`, `get_dataset_edges`, `get_relationship`):**
   - Batch independent `get_dataset`, `get_entity_definitions`, and `get_relationship` calls into one `batch` invocation instead of issuing one command per object.
   - Call `get_dataset` on every candidate dataset to verify `accessor`, **mandatory `grain`** (verbatim `{description, components}` or explicit `"unknown"`), `columns` (including `value_description`), `entity_definitions`, and `unknown_fields`. On wide tables, pass `detail: "standard"` together with `column_query`/`column_names` and/or `identity_ids` to inspect only the relevant slice inline without stashing.
   - Call `get_dataset_edges` or the `get_relationship` shortcut (`edge_id: "D<i>-D<j>"`; reversed `D<j>-D<i>` is also accepted and returns canonical `edge_id`) to verify directional `multiplicity` and `match_existence`.
4. **Pass-1 Short-Circuit to `unresolved`:**
   - If Pass 1 confirms a **blocking catalog gap**—a required business concept/measure does not exist, no business-valid path connects required entities (only ubiquitous hub traps remain), a polymorphic link lacks catalog discriminator support, or a required join has `multiplicity: "unknown"` / joined dataset has `grain: "unknown"` upstream of additive aggregation—**stop immediately**.
   - Emit Layers 1 & 2 with all verified partial evidence + `gaps`, set `"resolution": "unresolved"`, provide one or more clear `"unresolved_reasons"`, and **omit `transformation`** (skip Pass 2). An evidence-backed `"unresolved"` is a high-quality answer.

### Pass 2: Transformation Synthesis (Layer 3 — Closed Over Layers 1 & 2)

Using **only** the datasets, columns, grains, entity definitions, and edges already established in Layers 1 & 2:

5. **Draft `transformation` (`sql`, `join_proofs`, `param_bindings`, `cte_grains`, `outputs`):**
   - Write dialect-neutral ANSI SQL using `WITH` CTEs referencing Layer-2 datasets by short table name (e.g., `budget`, `gl_entry`).
   - Attach one closed `join_proofs` entry (`direct_edge`, `conformed_identity`, `polymorphic_guard`, or `domain_range`) to **every** non-`CROSS` `JOIN`. Never invent an unbacked equality join.
   - Pre-aggregate independent facts to their conformed grain before drill-across joins to avoid chasm traps.
   - Use `:param` bind placeholders for unknown domain literals (e.g., `:production_run_type`) and declare each in `param_bindings` linked to a Layer-2 `domain_unknown` `gap_id`.
   - Declare explicit `cte_grains` on grain-establishing/changing CTEs and list all required output grains in `outputs[]`.
6. **Spiral Refinement (at most 1 backtrack → `max_iterations = 2`):**
   - If Pass 2 discovers a missing column, lookup table (e.g., `fiscal_year`), or filter attribute not yet in Layers 1 & 2, return to Pass 1 to query the graph:
     - If found in the catalog → add the verified delta to Layers 1 & 2 and finalize Layer 3.
     - If confirmed absent or blocking `unknown` → record the `gap`, remove `transformation`, and emit `"resolution": "unresolved"` with `"unresolved_reasons"`.
   - Prune any unused columns from `physical.datasets[].columns` on `"resolved"` AKGs.

## Managing Large Responses & Token Efficiency

- **Prefer large heterogeneous ordered batching:** Combine independent calls across methods (`snapshot_info`, `search`, `get_entity_links`, `get_entity_definitions`, `get_dataset`, `get_relationship`) into a single `data-ontology-graph-client batch '[...]'` (or `batch -` via stdin, up to 50 items) to minimize LLM round-trips and cached-context re-reads.
- **Filter payloads server-side to avoid bloated responses (especially inside batches):**
  - `search`: Always pass narrow `kind` (e.g., `["identity", "entity_relationship"]` first, `"dataset"`/`"column"` only when needed) and `limit: 10`–`15` instead of the default `limit: 50` per kind.
  - `get_dataset`: Default to `detail: "standard"` combined with `column_names`, `column_query`, and/or `identity_ids` during discovery and verification; fall back to unfiltered `detail: "full"` only on narrow tables or when a targeted column query misses.
  - `get_entity_links`: Pass `target_identity_ids` when checking links to specific candidate entities on high-degree hubs.
  - Navigation (`get_dataset_edges`, `get_entity_definitions`): Prefer `view: "auto"` or `"aggregated"`, `detail: "essential"` or `"standard"`, `response_format: "table"`, and bounded `limit`.
- **Omit optional cosmetic AKG fields:** When authoring AKGs, omit optional descriptive arrays (`descriptor.synonyms`, `descriptor.tags`, `columns[].synonyms`) unless needed for disambiguation—never guess or copy partial slices into those fields.
- **Stashed `>16 KB` responses:** When output exceeds `--stash-threshold` (default 16,384 bytes), `data-ontology-graph-client` writes the full JSON to `/tmp/...` and prints a compact wrapper:
  - Single call wrapper keys: `{"stashed": true, "path": "...", "bytes": N, "method": "graph.<m>", "summary": {...}}`; the stashed file contains `{"result": ...}`.
  - Batch wrapper keys: `{"stashed": true, "path": "...", "bytes": N, "method": "batch", "item_count": K, "error_count": E, "items": [{"index": i, "method": "graph.<m>", "bytes": B, "summary"|"error": ...}]}`; the stashed file contains `{"items": [{"index": i, "method": "graph.<m>", "result"|"error": ...}]}`.
  - Read `summary` / `items` first and slice only needed fields from `path` with `python3` or `jq`.

## Validation

Write the AKG as JSON following [references/akg-format.md](references/akg-format.md) and [references/akg.schema.json](references/akg.schema.json) with `status: "draft"`, then run:
- `data-ontology-graph-akg check <file> --socket "$DOG_SOCKET"` (checks schema, Layer-3 `sqlglot` closure, `join_proofs`, `param_bindings`, `unknown` grain/multiplicity safety gate, and live graph facts).
- `data-ontology-graph-akg finalize <file> --socket "$DOG_SOCKET"` (promotes to `status: "final"` once error-free).
