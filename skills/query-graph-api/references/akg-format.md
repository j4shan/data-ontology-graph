# Three-Layer AKG Format (Schema v2 — Pilot)

The bundled [JSON Schema](akg.schema.json) defines the Abstract Knowledge Graph (AKG v2) contract. An AKG expresses the evidence chain and transformation blueprint for one analytical objective across three linked layers:

1. **`logical`** — business-term logical entities (`identity_id`) and directed entity links (common-dataset links and/or stated cross-entity relationships `X<n>`), linked to selected realizing datasets via `realizing_node_ids`.
2. **`physical`** — pure catalog-grounded realizing datasets (`node_id`, `accessor`, **required `grain`**, selected `columns` with catalog metadata, and `entity_definitions`) and flat named directed edges (`edge_id`) between entity definitions. Zero SQL execution hints (`keep`, `aggregation`, `predicate`) live in Layer 2.
3. **`transformation`** — proof-tagged, dialect-neutral ANSI SQL `WITH` CTEs (`sqlglot`-validated) closed strictly over Layers 1 & 2, paired with `join_proofs`, `param_bindings`, `cte_grains`, and `outputs`.

An AKG may have disconnected components on Layers 1 and 2. The graph service supplies no data statistics.

## Top-Level Document

Required fields:
- `status`: `"draft"` or `"final"` (author as `"draft"`; only graph-aware validation sets `"final"`).
- `resolution`: `"resolved"` or `"unresolved"` (orthogonal to `status`).
  - When `"resolved"`: `transformation` is **required** and `unresolved_reasons` must be omitted.
  - When `"unresolved"`: `transformation` is **forbidden** (no partial DAG/SQL; keep verified partial evidence in Layers 1 & 2) and `unresolved_reasons` is **required** (`minItems: 1`).
- `question`: nonempty string stating the original analytical question.
- `logical`: `{entities: [...], links: [...]}` (both arrays required; may be `[]`).
- `physical`: `{datasets: [...], edges: [...]}` (both arrays required; may be `[]`).

Optional / conditional fields:
- `objective`: concise restatement of the analytical objective.
- `graph.snapshot`: `{api_version, version}` from `graph.snapshot_info` (omit when authoring from raw YAML without a live service).
- `transformation`: required when `resolution == "resolved"`, forbidden when `"unresolved"`.
- `unresolved_reasons`: required (`string[]`, `minItems: 1`) when `resolution == "unresolved"`. Flexible natural-language justification statements explaining why the question cannot be validly answered from catalog evidence; may cite `gaps` keys, datasets, columns, edges, or blocking `unknown`s.
- `gaps`: keyed data gaps (`missing_link`, `missing_concept`, `polymorphic_link`, `metadata_unknown`, `domain_unknown`, `ambiguous_requirement`).

## Minimalism & Layer-Hygiene Rules

- **Keep layers pure:**
  - `logical.*.usage.note` describes **business semantics only** (no table names, column names, or `D<n>` IDs).
  - `physical` contains **only catalog-verifiable evidence** (no SQL join types, pre-aggregation hints, or `WHERE` predicates—put all relational execution logic in Layer 3 `transformation`).
- **Required `Dataset.grain`:** Every dataset in `physical.datasets[]` MUST include `grain` — either the verbatim catalog object (`{description, components}`) or explicit `"unknown"`.
- **Dead-column pruning:** On `resolved` AKGs, only list columns in `physical.datasets[].columns` that are referenced by `transformation.sql`, `physical.edges`, or `grain`.
- **No spurious hub/coincidence edges:** Never bridge unrelated facts through ubiquitous scoping/audit entities (`user`, `company`, `tenant`). Multi-fact drill-across belongs in Layer 3 `transformation` using `conformed_identity` + `domain_range` / `polymorphic_guard` proofs at an explicit conformed grain.
- **Evidence-backed `unresolved` is a high-quality answer:** Never fabricate an unbacked join, guess across a missing link, or sum across a `multiplicity: "unknown"` edge or `grain: "unknown"` joined dataset.

## Layer 1: `logical`

### `logical.entities[]`
- Required: `identity_id`, `name`.
- Optional: `description`, `synonyms`, `usage: {role, note}` where `role` is `"subject"`, `"detail"`, `"dimension"`, `"filter"`, or `"bridge"`.

### `logical.links[]`
- Required: `from_identity_id`, `to_identity_id`, `realizing_node_ids` (`[]` if stated-only / unmapped).
- Optional: `multiplicities`, `match_existences`, `common_dataset_count`, `stated: {id, descriptions, multiplicity, match_existence, reverse_match_existence, unknown_fields}`, `usage: {note}`. Do **not** set `"stated": null` when the graph holds a stated relationship.

## Layer 2: `physical`

### `physical.datasets[]`
- Required: `node_id`, `qualified_name`, `accessor` (`kind`, `endpoint`, optional `labels`, `properties`), **`grain`** (verbatim catalog `{description, components}` or `"unknown"`).
- Optional: `descriptor`, `unknown_fields`, `columns` (`{id?, name, description?, value_description?, synonyms?, note?}`), `entity_definitions`, `usage: {role, note}`.

### `physical.edges[]`
- Required: `edge_id` (`D<i>-D<j>` verbatim in live graph sessions; local slug when authoring from raw YAML), `identity_id`, `from_node_id`, `from_columns`, `to_node_id`, `to_columns`, `multiplicity`, `match_existence`, `reverse_multiplicity`, `reverse_match_existence`.
- Optional: `from_definition_id` (`D<n>`, include in live graph sessions), `to_definition_id`, `from_description`, `to_description`, `annotation`, `usage: {role?, note?}` (role disambiguation only, e.g., `"from_fiscal_year"`).

## Layer 3: `transformation` (Required when `resolution == "resolved"`)

Expresses general connectivity (multi-column composite joins, conformed-dimension drill-across, conditional/polymorphic guards, temporal range joins, explicit join types) and analytical computation strictly over Layer 2.

- `sql`: Dialect-neutral ANSI SQL using `WITH` CTEs.
  - Reference Layer-2 datasets by their short table name (e.g., `sales_invoice`, `budget`) or `schema.table` (avoid unquoted hyphens in catalog prefixes). Every referenced base table and base column must exist in Layer 2 (`sqlglot`-verified).
  - Represent unknown catalog domain literals (when `value_description` lacks exact codes) as `:param` bind placeholders (e.g., `:production_run_type`) and declare each in `param_bindings`.
- `join_proofs[]`: Mandatory catalog proof for every non-`CROSS` `JOIN` in `sql`. Each entry specifies `{cte, left, right, proof, edge_id?, identity_id?, columns?, note?}` where `proof` is one of four closed tags:
  1. `"direct_edge"`: requires `edge_id` matching a Layer-2 `physical.edges[].edge_id`.
  2. `"conformed_identity"`: requires `identity_id` matching a Layer-1 entity defined on both joined datasets in Layer 2 (for multi-fact drill-across; aggregate to conformed grain to prevent chasm-trap fan-out).
  3. `"polymorphic_guard"`: requires `columns` citing the polymorphic discriminator + key columns documented in Layer 2 (e.g., `party_type = 'Customer' AND party = customer.name`).
  4. `"domain_range"`: requires `columns` citing compatible ordered temporal/numeric columns (e.g., `posting_date BETWEEN from_fy.year_start_date AND to_fy.year_end_date`); never used for equality between unlinked IDs.
- `param_bindings[]`: Required declaration `{param, meaning, gap_id?}` for every `:param` used in `sql`. Cite a Layer-2/top-level `domain_unknown` `gap_id` whenever exact catalog codes are missing.
- `cte_grains[]`: Explicit `{cte, keys, description?}` for grain-establishing or grain-changing CTEs (`keys: []` for a 1-row scalar total; `"unknown"` if unverified).
- `outputs[]` (`minItems: 1`): Named analytical outputs `{name, cte, grain, description?}` (supports multi-grain objectives by exposing multiple CTEs; use `"final"` for the outermost `SELECT`).

### Grain & `unknown` Safety Gate
- Additive aggregation (`SUM`, `COUNT`, `AVG`) across a `direct_edge` with `multiplicity: "unknown"` (or `reverse_multiplicity: "unknown"`) OR across a joined dataset whose `grain` is `"unknown"` is **forbidden** — declare `resolution: "unresolved"` with `unresolved_reasons` citing the blocking `unknown`.

## Data Gaps (`gaps`)

Keyed by an agent-chosen ID; each entry requires `description` and optionally includes `kind` (`"missing_link"`, `"missing_concept"`, `"polymorphic_link"`, `"metadata_unknown"`, `"domain_unknown"`, `"ambiguous_requirement"`), `logical_entities`, `logical_links`, `datasets`, `columns`, `edges`, `related_catalog_datasets`.
- **Blocking gaps** (`missing_link`, `missing_concept`, unguarded `polymorphic_link`, critical `metadata_unknown` on join multiplicity or dataset grain) force `resolution: "unresolved"`.
- **Non-blocking gaps** (`domain_unknown`, `ambiguous_requirement`) may coexist with `resolution: "resolved"` when explicitly isolated via `:param` in `param_bindings`, unless the missing domain knowledge makes valid query formulation impossible.
