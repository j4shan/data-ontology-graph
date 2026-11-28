# Two-Layer AKG Format (Schema v1)

The bundled [JSON Schema](akg.schema.json) defines the Abstract Knowledge Graph (AKG) contract. An AKG expresses the resolved data blueprint for one analytical objective across two linked layers:

1. **`logical`** — business-term logical entities (`identity_id`) and directed entity links (common-dataset links and/or stated cross-entity relationships `X<n>`), linked to selected realizing datasets via `realizing_node_ids`.
2. **`physical`** — realizing datasets (`node_id`, `accessor`, `grain`, selected `columns` with inline `usage`, and `entity_definitions`) and flat named directed edges (`edge_id`) between entity definitions.

An AKG may have disconnected components on either layer. The service currently supplies no data statistics.

## Top-Level Document

Required fields:
- `status`: `"draft"` or `"final"` (author as `"draft"`; only graph-aware validation sets `"final"`).
- `question`: nonempty string stating the original analytical question.
- `logical`: `{entities: [...], links: [...]}` (both arrays required; may be `[]`).
- `physical`: `{datasets: [...], edges: [...]}` (both arrays required; may be `[]`).

Optional fields:
- `objective`: concise restatement of the resolved analytical objective.
- `graph.snapshot`: `{api_version, version}` from `graph.snapshot_info`. Under `--socket`, resolution verifies both `api_version` and `version`; under `--yaml`, it compares only `api_version`.
- `comparisons`: keyed multi-anchor alignments (e.g., conformed-dimension comparison, date-range alignment, or conditional polymorphic comparison).
- `gaps`: keyed data gaps (missing links, polymorphic links, metadata unknowns, domain unknowns, or ambiguous requirements).

## Minimalism & Layer-Hygiene Rules

- **Keep notes layer-pure:** `logical.*.usage.note` describes **business semantics only** (no table names, column names, or `D<n>` IDs). Put SQL-level join, grain, filter, and disambiguation notes in `physical.*.usage.note` or `comparisons.*.note`.
- **Omit empty/redundant fields:** Omit null fields, empty strings (`""`), empty lists/maps (`[]`, `{}`), `entity_expression` when it adds no transformation beyond `dataset_columns` (including bracket- or quote-wrapped forms such as `["[col]"]`), and `EntityDefinition.description` when identical to `effective_description`. Preserve verbatim subfields inside `grain` (such as `description: ""`). Omit `logical.entities[].description`/`synonyms` unless needed to disambiguate a business term.
- **Audit every listed column:** Only include columns in `physical.datasets[].columns` that are used by the objective (each carrying its inline `usage`) or required as join keys. Unused PK columns cited only by `entity_definitions` or `grain` may be omitted from `columns`.
- **Rejected alternative edges:** Never put rejected multi-role edges (for example, `to_payment_id` when `payment_id` is the intended join) into `physical.edges`. Cite the rejected `edge_id` in the chosen edge's `usage.note`.
- **No spurious hub/cycle edges:** When `comparisons` aligns anchors on conformed dimensions, omit fact-to-fact hub edges (such as `company` connecting unrelated anchors) and reserve `purpose: "dimension_context"` for edges to dimension tables or non-compared context. Do not add optional cycle edges (such as linking a fact directly to a `fiscal_year` node already role-played as `from`/`to` bounds).

## Layer 1: `logical`

### `logical.entities[]`

- Required: `identity_id`, `name`.
- Optional graph fields: `description`, `synonyms`.
- Optional reasoning: `usage` with `role` (`"subject"`, `"detail"`, `"dimension"`, `"filter"`, `"bridge"`) and `note`. Use `"detail"` for child-fact / sub-grain entities holding primary measures.

### `logical.links[]`

One entry per selected directed business link `(from_identity_id, to_identity_id)` discovered via `get_entity_links` or `find_paths`:
- Required: `from_identity_id`, `to_identity_id`, `realizing_node_ids` (the **selected** subset of `physical.datasets` realizing this link, even if `common_dataset_count` is larger; use `[]` when the link is stated-only / unmapped).
- Optional derived graph claims (copied verbatim in the link's direction): `multiplicities`, `match_existences`, `common_dataset_count`.
- Optional stated cross-entity relationship (`stated`): `{id, descriptions, multiplicity, match_existence, reverse_match_existence, unknown_fields}` where `id` is `X<n>`. Do **not** set `"stated": null` when the graph holds a stated relationship (`resolve` rejects hiding stated claims); either include it or omit the key if not inspected.
- Optional reasoning: `usage: {note}`.

## Layer 2: `physical`

### `physical.datasets[]`

- Required: `node_id`, `qualified_name`, `accessor` (`kind`, `endpoint`, optional `labels`, `properties`).
- Optional graph fields: `grain`, `descriptor`, `unknown_fields`, `columns`, `entity_definitions`.
- Optional dataset reasoning: `usage: {role, note}` where `role` is `"anchor"`, `"detail"` (child-fact / allocation table), `"dimension"` (grouping or lookup table), `"filter"`, or `"bridge"`.
- **Inline column reasoning (`columns[].usage`):**
  - `as`: one `ColumnUse` or a nonempty list of `ColumnUse` values from `"measure"`, `"count"`, `"group"`, `"filter"`, `"flag"`, `"time"`, `"absence"`, `"join"`, `"output"`.
    - Use `"filter"` **only** for dataset-scope `WHERE` restrictions (e.g., `docstatus = 1`, `is_cancelled = 0`).
    - Use `"flag"` for non-filtering sub-question criteria/highlights (e.g., `quantity_not_available > 0` or `action_if_annual_budget_exceeded IN ('Warn', 'Ignore')`) so downstream queries do not drop rows needed by outer joins or aggregations.
  - `predicate`: optional explicit predicate expression (e.g., `"= 1"`, `"> 0"`, `"IS NOT NULL"`, `"IN ('Warn', 'Ignore')"`).
  - `note`: optional reasoning note.

### `physical.edges[]`

Flat list of selected concrete directed joins between two entity definitions of the same logical entity:
- Required: `edge_id` (`D<i>-D<j>`), `identity_id`, `from_node_id`, `from_definition_id` (`D<n>`), `from_columns`, `to_node_id`, `to_columns`, `multiplicity`, `match_existence`, `reverse_multiplicity`, `reverse_match_existence`.
- Optional graph fields: `to_definition_id` (`D<n>`), `from_description`, `to_description`, `annotation`.
- Optional reasoning (`usage`):
  - `keep`: `"from"`, `"to"`, `"both"`, or `"none"` (which side's unmatched rows must survive; unambiguous even on self-joins).
  - `aggregation`: `"none"`, `"before_join"`, `"after_downstream"` (fan-out table must join downstream before aggregating), or `"keep_detail"`. When using `"before_join"`, do not mark child-PK columns as scalar `"output"` at the parent grain.
  - `role`: optional alias/role name when joining the same target dataset multiple times (e.g., `"from_fiscal_year"`, `"to_fiscal_year"`, `"manager"`).
  - `purpose`: `"join"` (default active join), `"lookup"`, or `"dimension_context"` (non-joining shared dimension context).
  - `note`: optional reasoning note (including any rejected alternative `edge_id`s).

## Comparisons and Data Gaps

### `comparisons`

Keyed by an agent-chosen ID; use when two or more anchors align on multiple shared keys, date ranges, or conditional predicates rather than a single direct edge:
- Required: `anchors` (at least 2 `node_id`s), `align_on` (nonempty list of `{columns: [{node_id, column, role?}, ...], identity_id?, condition?, predicate?, note?}`), `comparison` (`"coverage"`, `"difference"`, `"co_occurrence"`).
  - Use `role` on a column reference when pointing to a role-played dimension edge (`from_fiscal_year`, `to_fiscal_year`).
  - Use `condition` for a guard applied **alongside** equality (e.g., `"party_type = 'Customer'"`), and `predicate` when **replacing** default equality (e.g., fiscal date-range or month-truncation alignment).
- Optional: `note` (describing compared metrics or aggregation alignment).

### `gaps`

Keyed by an agent-chosen ID; each entry requires `description` and optionally includes:
- `kind`: `"missing_link"`, `"polymorphic_link"`, `"metadata_unknown"`, `"domain_unknown"`, or `"ambiguous_requirement"`.
- `logical_entities`: `identity_id[]`.
- `logical_links`: `[{from_identity_id, to_identity_id}]` — endpoints must exist in `logical.entities`, and the pair may name either an unmapped stated link OR a missing link absent from `logical.links`.
- `datasets`: `node_id[]` (in `physical.datasets`).
- `columns`: `[{node_id, column}]` (in `physical.datasets[].columns`).
- `edges`: `[{from_definition_id, edge_id}]` (in `physical.edges`).
- `related_catalog_datasets`: `node_id[]` — catalog datasets mentioned as gap context (e.g., an unlinked polymorphic bridge table) without adding them to `physical.datasets`; verified against the live graph during resolution.
