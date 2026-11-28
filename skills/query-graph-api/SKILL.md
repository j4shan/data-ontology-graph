---
name: query-graph-api
description: Query the local Data Ontology Graph service across its logical (business-term) and dataset layers, and express the resolved analytical solution as a two-layer Abstract Knowledge Graph (AKG).
---

# Query the Graph API

Use this skill to discover business entities, explore cross-entity and dataset-level relationships in the local Data Ontology Graph service, and express the resolved data blueprint for an analytical question as a **two-layer Abstract Knowledge Graph (AKG)**.

This skill does not generate or execute SQL, and the graph service does not read source data or serve row-level statistics.

## Setup and Tool Invocation

Prerequisites:
- `data-ontology-graph-client` on `PATH` (installed via `uv tool install`).
- Local graph service configured in `~/.data-ontology-graph` (or `$DOG_HOME`).

Call any graph RPC method directly through `data-ontology-graph-client`:

```bash
data-ontology-graph-client snapshot_info
data-ontology-graph-client search '{"query":"loan","kind":["identity","dataset","entity_relationship"]}'
data-ontology-graph-client get_entity_links '{"identity_id":"loan_identity"}'
data-ontology-graph-client find_paths '{"source_identity_id":"loan_identity","target_identity_id":"region_identity","max_links":3}'
data-ontology-graph-client get_entity_definitions '{"identity_id":"account_identity","target_identity_ids":["region_identity"]}'
data-ontology-graph-client get_dataset '{"node_id":"sqlite:lending.account"}'
data-ontology-graph-client get_dataset_edges '{"node_id":"sqlite:lending.loan","view":"auto"}'
data-ontology-graph-client get_relationship '{"edge_id":"D1-D8","from_node_id":"sqlite:lending.loan","from_dataset_columns":["account_id"]}'
```

Invocation behavior:
- The `graph.` prefix is optional (`search` and `graph.search` are equivalent).
- Pass parameters as a positional JSON object or via `--params '{...}'`.
- The default socket is `$DOG_SOCKET`, else `$DOG_HOME/graph.sock` (`~/.data-ontology-graph/graph.sock`). Pass `--socket PATH` to target an alternate socket.
- When using the default service-home socket, `data-ontology-graph-client` automatically starts the on-demand `launchd` daemon if it is stopped (`--no-auto-start` disables this). You can also run `data-ontology-graph-launchd status` or `data-ontology-graph-launchd start`.
- Exit codes: `0` for `{"result": ...}` (or a stashed pointer), `1` for a service or transport error `{"error": ...}`, and `2` for invalid local CLI arguments.

Read [references/graph-api.md](references/graph-api.md) for the complete 8-method catalog, parameter bounds, response schemas, and field selection rules.

## Two-Layer Analytical Workflow

The graph models knowledge on two linked layers. Work **top-down from the logical layer to the dataset layer**, verifying every claim before writing the AKG.

### Layer 1: Business-Term Logical Exploration

1. **Discover logical entities and stated relationships (`search`):**
   - Start by searching business terms from the question (`kind: ["identity", "entity_relationship", "dataset", "column"]`).
   - Collect canonical `identity_id` values and note any stated cross-entity relationships (`X<n>`) matching the question's semantics.
   - Use `snapshot_info` once to capture `api_version` and `version` for `graph.snapshot`.

2. **Inspect logical neighborhood (`get_entity_links`):**
   - For key logical entities, list linked entities with their derived `multiplicities`, `match_existences`, `common_dataset_count`, and `stated` cross-entity descriptions/claims.
   - Use `link_kinds: "stated"` to focus on explicitly documented business relationships, or `"all"` (default) to include dataset-inferred entity links.
   - Note that a stated link with `common_dataset_count: 0` is documented business knowledge that no dataset in the catalog currently realizes—a candidate data gap.

3. **Plan multi-hop logical connectivity (`find_paths`):**
   - Find paths or participant subgraphs between two logical entities (`source_identity_id`, `target_identity_id`).
   - Start with explicit filters matching the question's semantics (for example, `multiplicity: ["many:1", "1:1"]` or `order: "converging"` when two fact entities meet at a shared dimension, `avoid_identity_ids` to exclude ubiquitous entities like `tenant` or `user`, `participant_identity_ids` with `participation: "legs"` or `"closed"`, and `self_links: true` for hierarchies such as employee-to-manager).
   - Always inspect `filter_report` and `relaxations` on every response (even when `total > 0`): if a single relaxation dramatically widens the result, verify you did not filter out the true business route.
   - `find_paths` returns logical entities and entity links only—never datasets.

### Layer 2: Dataset Realization and Relationship Verification

4. **Resolve logical entities and links to candidate datasets (`get_entity_definitions`):**
   - To find datasets realizing a logical entity—or candidate bridge datasets realizing an entity link `(A, B)`—call `get_entity_definitions` with `identity_id: A` and `target_identity_ids: [B]` (up to 4 targets, AND semantics).
   - Check the returned `view`. Under `view: "auto"`, >200 matching datasets returns an `aggregated` top-20 histogram of co-occurring entities; add `target_identity_ids` or `entity_universe` filters, or pass `view: "detailed"` and follow `next_cursor` until `null` (`truncated` can stay `true` on the final page).
   - Co-occurrence on a dataset is only a candidate bridge—inspect column descriptions, `effective_description` (roles such as placement date vs. ship date), `grain`, and relationship claims before selecting it.

5. **Inspect dataset metadata and concrete directed edges (`get_dataset`, `get_dataset_edges`, `get_relationship`):**
   - Call `get_dataset` on candidate datasets to verify full `accessor`, `grain`, `columns`, `entity_definitions`, and `unknown_fields`.
   - Call `get_dataset_edges` to inspect concrete outgoing directed edges (`edge_id`, directional `multiplicity` and `match_existence`, reverse claims, and endpoint effective descriptions). Under `view: "auto"`, high fan-out (>200 connected datasets) returns an `aggregated` histogram; narrow with `identity_id` / `from_dataset_columns` (source role) and `target_identity_ids` (required entities on connected datasets), then request `view: "detailed"`.
   - **High-fan-out shortcut:** Once `get_dataset` gives you the exact snapshot-local `D<n>` IDs on two target datasets for a shared `identity_id`, call `get_relationship` directly with `edge_id: "D<i>-D<j>"` (`i < j`) and `from_node_id`/`from_dataset_columns` instead of scanning all edges with `get_dataset_edges`—this returns a tiny, exact payload (~3 KB).
   - Remember: stated cross-entity claims describe the business pair, while derived entity-definition claims describe the physical dataset join. Both keep their own values and may differ. Never hide a stated relationship by writing `"stated": null` when the graph holds one.

## Managing Large Responses

Resolving a business question on a large catalog can generate lengthy API payloads. Keep raw noise out of working context:
- Prefer compact API shapes during discovery: `view: "auto"` or `"aggregated"`, `detail: "essential"` or `"standard"`, `response_format: "table"`, and bounded `limit`.
- By default, `data-ontology-graph-client` automatically stashes responses larger than 16 KB to a temporary JSON file and prints a compact pointer:
  ```json
  {
    "stashed": true,
    "path": "/tmp/.../dog-responses/....json",
    "bytes": 94210,
    "method": "graph.get_dataset_edges",
    "summary": { "...": "..." }
  }
  ```
- Read `summary` first (`view`, counts, `truncated`, `next_cursor`, `filter_report`, `relaxations`). To extract only the relevant items from `path`, slice it with a short `python3` or `jq` one-liner rather than loading the entire file into context.
- Pass `--inline` when you intentionally want raw JSON piped directly to stdout (for example, `data-ontology-graph-client ... --inline | jq ...`).

## Expressing the Solution as a Two-Layer AKG

Write the resolved AKG as JSON following [references/akg-format.md](references/akg-format.md) and [references/akg.schema.json](references/akg.schema.json):
- Record the business-term structure in `logical` (`entities` and `links`, with `realizing_node_ids` linking each logical link to the dataset(s) that realize it).
- Record the selected datasets and concrete directed edges in `physical` (`datasets` and `edges`).
- Preserve graph facts, IDs (`identity_id`, `X<n>`, `node_id`, `C<n>`, `D<n>`, `D<i>-D<j>`), and explicit `unknown` claims unchanged. Never invent relationships to bridge disconnected components—record missing realizations in `gaps`.
- Record `status: "draft"` until validated. When `data-ontology-graph-akg` is available on `PATH`, run `data-ontology-graph-akg check <file>` or `data-ontology-graph-akg finalize <file>` to verify both layers against the live service.
