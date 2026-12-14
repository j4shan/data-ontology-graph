# Three-Layer AKG Format (Schema v2)

The bundled [JSON Schema](akg.schema.json) defines the Abstract Knowledge Graph (AKG v2) contract. An AKG expresses the evidence chain and transformation blueprint for one analytical objective across three linked layers:

1. **`logical`** — business-term logical entities (`identity_id`) and certified, conditional entity link readings cited by snapshot-local `entity_link_id` (`L<n>`) and `reading` (`"forward"` | `"reverse"`), linked to selected realizing datasets via `realizing_node_ids`. Dataset-derived claims are never recorded as logical link claims.
2. **`physical`** — pure catalog-grounded realizing datasets (`node_id`, `qualified_name`, optional `description`, `accessor`, **required row-key `grain`**, selected `columns` with catalog `description`, and `entity_definitions` with `expression`), optional stated `pivots` citing reading-oriented definition pairs (`D<n>` and ascending column-position `dataset_columns`), and flat named directed `edges` (`edge_id`). Zero executable SQL hints live in Layer 2.
3. **`transformation`** — proof-tagged, dialect-neutral ANSI SQL `WITH` CTEs (`sqlglot`-validated) closed strictly over Layers 1 & 2, paired with `join_proofs`, `param_bindings`, `cte_grains`, and `outputs`.

An AKG is a transient, per-snapshot expression. It may have disconnected components on Layers 1 and 2. The graph service supplies no data statistics.

## Top-Level Document

Required fields:
- `status`: `"draft"` or `"final"` (author as `"draft"`; only graph-aware `finalize` sets `"final"`).
- `resolution`: `"resolved"` or `"unresolved"` (orthogonal to `status`).
  - **Authored contract:** when `"resolved"`, include `transformation` and omit `unresolved_reasons`; when `"unresolved"`, omit `transformation` (no partial SQL; keep verified partial evidence in Layers 1 & 2) and include `unresolved_reasons` (at least one non-blank string).
  - **Schema vs checker note:** the JSON Schema permits nullable `transformation`/`unresolved_reasons` and arbitrary extension keys (unknown keys, including removed legacy fields, are retained and reported as `info` rather than hard schema errors); `data-ontology-graph-akg check` enforces cross-layer invariants (accepting `null` `transformation` on `"unresolved"` and `null`/`[]` `unresolved_reasons` on `"resolved"`, while rejecting blank `unresolved_reasons`). Follow omission as the canonical authoring form.
- `question`: nonempty string stating the original analytical question.
- `logical`: `{entities: [...], links: [...]}` (both arrays required; may be `[]`).
- `physical`: `{datasets: [...], edges: [...], pivots?: [...]}` (`datasets` and `edges` required; `pivots` optional, defaults to `[]`).

Optional / conditional fields:
- `objective`: concise restatement of the analytical objective.
- `graph`: `{"snapshot": {"api_version": "1", "version": "<UTC timestamp>"}}` from `graph.snapshot_info`.
- `transformation`: required when `resolution == "resolved"`, omitted when `"unresolved"`.
- `unresolved_reasons`: required (`string[]`, at least one non-blank entry) when `resolution == "unresolved"`. Natural-language justification statements citing `gaps` keys, datasets, columns, edges, unsatisfiable link conditions, or blocking `unknown`s.
- `gaps`: keyed data gaps (`missing_link`, `missing_concept`, `polymorphic_link`, `metadata_unknown`, `domain_unknown`, `ambiguous_requirement`).

## Minimalism, Verbatim Fidelity & Layer-Hygiene Rules

- **Copy catalog text verbatim or omit optional fields:** Graph resolution compares every supplied catalog-sourced field (`logical.entities[].name|description|synonyms`, link `relation`/`condition`/`from_label`/`to_label`, dataset `qualified_name`/`description`/`accessor`/`grain`, column `description`, definition `expression` and typed claims) for exact equality with the served snapshot. Paraphrasing causes a `graph_mismatch` error. Put agent-authored reasoning only in `usage.note` and column `note`, which graph resolution ignores.
- **Keep layers pure:**
  - `logical` stays free of table names, column names, and `D<n>` IDs (except dataset `realizing_node_ids` on `logical.links[]`).
  - `physical` contains **only catalog-verifiable evidence**, stated pivot citations (with optional condition-handling notes), and role disambiguation—put all SQL join types, executable link-condition predicates, filters, and aggregations in Layer 3 `transformation`.
- **Required row-key `Dataset.grain` & column-position order:** Every dataset in `physical.datasets[]` MUST include `grain` — either `{columns, description?}` (non-empty `columns` in ascending column-position order; `description` optional/possibly `""`) or explicit `"unknown"`. Preserve the graph service's ascending column-position order across `grain.columns`, `entity_definitions[].dataset_columns`, `physical.pivots[].*_definition.dataset_columns`, and `physical.edges[].from_columns`/`to_columns`. Blank or duplicate column names are rejected offline; retaining catalog `C<n>` IDs on `columns[]` enables offline ordinal-order checking whenever all columns in a set appear with `C<n>` IDs, while graph-aware resolution verifies exact ordered lists against the snapshot.
- **Document every conditional link on `resolved` AKGs (`undocumented_condition`):** If a `logical.links[]` entry has a non-null `condition` on a `resolved` AKG, you MUST provide a **non-blank** note (whitespace is trimmed) explaining how the condition is handled (via a Layer-3 predicate or why the chosen dataset already satisfies it) in `logical.links[].usage.note` or in a `physical.pivots[].usage.note` with the same `(entity_link_id, reading)`. Omitting it emits warning `undocumented_condition` in `check` and **blocks `finalize`**. (The checker verifies note presence for the matching reading; ensuring the SQL actually honors the condition remains the author's responsibility.)
- **Dead-column pruning:** On `resolved` AKGs, only list columns in `physical.datasets[].columns` referenced by `transformation.sql`, `physical.edges`, `physical.pivots`, or `grain.columns` (unused columns warn in `check` and **block `finalize`**).
- **No fabricated logical links or hub coincidence paths:** Joining two entities with no certified link is recorded as a `missing_link` gap, never as a `logical.links[]` entry. Multi-fact drill-across belongs in Layer 3 `transformation` using `conformed_identity` + `domain_range` / `polymorphic_guard` proofs at an explicit conformed grain.
- **Evidence-backed `unresolved` is a high-quality answer:** Never fabricate an unbacked join, guess across a missing link or unsatisfiable condition, or aggregate across a blocking `unknown`.

## Layer 1: `logical`

### `logical.entities[]`
- Required: `identity_id`, `name` (verbatim from catalog).
- Optional: `description`, `synonyms` (verbatim if supplied), `usage: {role, note}` where `role` is `"subject"`, `"detail"`, `"dimension"`, `"filter"`, or `"bridge"`.

### `logical.links[]`
Keyed uniquely by `(entity_link_id, reading)`—one entity pair may cite multiple distinct links (`L1`, `L2`) and a self pair may cite both `forward` and `reverse` readings.

- Required:
  - `from_identity_id`, `to_identity_id` (populated in reading direction from `get_entity_links` request/group headers, `PathStep.from_identity_id`/`to_identity_id`, or `SubgraphPair.endpoints`).
  - `entity_link_id`: canonical snapshot-local `L<n>` matching `^L[1-9][0-9]{0,17}$` (always required; no local slugs).
  - `reading`: `"forward"` or `"reverse"`.
  - `relation`: non-blank verb phrase (verbatim from catalog).
  - `reversed_relation`: boolean (`true` when reading travels object → subject of `relation`).
  - `multiplicity`: `"1:1"` | `"1:many"` | `"many:1"` | `"many:many"` | `"unknown"`.
  - `match_existence`, `reverse_match_existence`: `"always"` | `"optional"` | `"unknown"`.
  - `realizing_node_ids`: array of selected `physical.datasets` `node_id`s realizing this link (`[]` if unmapped). Every listed dataset must appear in `physical.datasets[]` and define both endpoint entities (or at least two distinct definitions of the entity on a self link).
- Optional:
  - `condition`: business-term clause (or `null`/omitted). **Bidirectional verbatim check:** omitted and `null` are equivalent; dropping a non-null catalog `condition` fails graph resolution, and supplying a non-null `condition` when the catalog has `null` also fails. Non-null values must be non-blank offline.
  - `from_label`, `to_label`: reading-oriented role labels (**required as two distinct non-blank labels on self pairs**). Same bidirectional verbatim check as `condition`.
  - `unknown_fields`: array of unknown claim names (omitted is treated as `[]` and mismatches a non-empty catalog list).
  - `usage: {note}`: business reasoning and/or condition-handling explanation (non-blank note satisfies `undocumented_condition`).
- **Dual-reading consistency:** When both `"forward"` and `"reverse"` readings of the same `L<n>` are cited, offline checks verify swapped endpoints, swapped `from_label` ↔ `to_label` (forward `from_label` equals reverse `to_label`, and forward `to_label` equals reverse `from_label`), inverted `reversed_relation`, mirrored `multiplicity` (`1:many` ↔ `many:1`), swapped `match_existence` ↔ `reverse_match_existence`, and identical `relation` and `condition`. Copy both readings directly from RPC output.

Dataset-derived claims (`multiplicities`, `match_existences`, `common_dataset_count`) and legacy nested `stated` (`X<n>`) blocks are outside the v2 contract (if present, the schema retains them as unchecked extension keys reported as `info`).

## Layer 2: `physical`

### `physical.datasets[]`
Matches the `graph.get_dataset` response shape:
- Required: `node_id`, `qualified_name`, `accessor` (`kind`, `endpoint`, optional `labels`, `properties`), **`grain`** (`{columns, description?}` with `columns` in ascending column-position order, or `"unknown"`).
- Optional: `description`, `unknown_fields`, `columns` (`{id?, name, description?, note?}` where `id` is catalog `C<n>` — unconstrained string in schema, parsed as `C<n>` for offline ordinal checks — and `note` is agent prose), `entity_definitions` (`{id?, identity_id, dataset_columns, expression?, entity_universe?, unique?, total?, conforms?, unknown_fields?}`), `usage: {role?, note?}` where **`DatasetRole` is `"anchor"`, `"detail"`, `"dimension"`, `"filter"`, or `"bridge"`** (`"anchor"` replaces Layer-1 `"subject"`).
- Removed legacy fields (`descriptor` wrapper with `display_name`/`synonyms`/`tags`, column `synonyms`, `value_description`, definition `entity_expression`/`entity_metadata`/`effective_description`) are outside the contract and reported as unchecked `info` extensions if supplied.

### `physical.pivots[]` *(optional)*
Cites stated pivot realizations hydrated by `graph.get_entity_links` at `detail: "full"`, in reading orientation. Keyed uniquely by `(entity_link_id, reading, node_id, from_definition.id, to_definition.id)`.
- Required:
  - `entity_link_id` (`^L[1-9][0-9]{0,17}$`) and `reading` (`"forward"` | `"reverse"`) matching a `logical.links[]` entry.
  - `node_id`: must appear in `physical.datasets[]` AND in the cited logical link's `realizing_node_ids` (else `unaligned_pivot`).
  - `from_definition`: `{id: "D<n>", dataset_columns: string[]}` (`^D[1-9][0-9]{0,17}$`, columns in ascending column-position order) resolving to **exactly one** entry in `node_id`'s `entity_definitions[]` with matching `id`, matching `from_identity_id`, and exact ordered `dataset_columns`.
  - `to_definition`: `{id: "D<n>", dataset_columns: string[]}` resolving to **exactly one** entry in `node_id`'s `entity_definitions[]` with matching `id`, matching `to_identity_id`, and exact ordered `dataset_columns` (distinct from `from_definition.id` on self pairs).
- Optional: `usage: {note}` (non-blank note satisfies `undocumented_condition` for the matching `(entity_link_id, reading)`).

### `physical.edges[]`
Keyed uniquely by `(from_definition_id, edge_id)`.
- Required: `edge_id` (canonical ascending-ordinal `D<i>-D<j>` in live/YAML graph sessions; an offline local slug is accepted by structural check **only** when `from_definition_id` is omitted), `identity_id`, `from_node_id`, `from_columns` (ascending column-position order), `to_node_id`, `to_columns` (ascending column-position order), `multiplicity`, `match_existence`, `reverse_multiplicity`, `reverse_match_existence`.
- Optional in schema, **`from_definition_id` required for graph resolution (`--socket` and `--yaml`):**
  - `from_definition_id` (`D<n>`): when supplied, must name the directed start endpoint of a canonical numeric `D<i>-D<j>` `edge_id`. Obtain `from_definition_id` and `to_definition_id` from `get_dataset_edges` (`edge_groups`/`entity_definitions`) or by matching `(node_id, identity_id, dataset_columns)` in `get_relationship`'s `entity_definitions` collection.
  - `to_definition_id` (`D<n>`), `from_description`, `to_description`, `annotation`, `usage: {role?, note?}` (`role` is free-text disambiguation).

## Layer 3: `transformation` (Required when `resolution == "resolved"`)

Expresses general connectivity (multi-column composite joins, conformed-dimension drill-across, conditional/polymorphic guards, temporal range joins, link-condition filters, explicit join types) and analytical computation strictly over Layer 2.

Schema-required fields in `transformation`: **`sql`** and non-empty **`outputs`** (`minItems: 1`). `join_proofs`, `param_bindings`, and `cte_grains` default to `[]` in the schema and are enforced by authoring and checker rules below:

- `sql` *(required)*: Dialect-neutral ANSI SQL using `WITH` CTEs.
  - Reference Layer-2 datasets by short table name or `schema.table` (explicit qualifiers must match a Layer-2 dataset). Every referenced base table and base column must exist in Layer 2 (`sqlglot`-verified against `columns` and `grain.columns`).
  - Represent unknown catalog domain literals (when column `description` lacks exact codes) as `:param` bind placeholders and declare each in `param_bindings`.
- `join_proofs[]` *(default `[]`; required for every `JOIN` except a `CROSS JOIN` against a verified 1-row scalar total)*: Each entry specifies `{cte, left, right, proof, edge_id?, identity_id?, columns?, note?}` where `proof` is one of four closed tags:
  1. `"direct_edge"`: requires `edge_id` matching a Layer-2 `physical.edges[].edge_id` connecting the joined datasets (and matching join key columns when both operands are direct base tables).
  2. `"conformed_identity"`: requires `identity_id` matching a Layer-1 entity explicitly defined in `entity_definitions` on both joined datasets in Layer 2 (aggregate to conformed grain to prevent chasm-trap fan-out; during additive aggregation, `unique` must be explicitly known, not omitted or `"unknown"`).
  3. `"polymorphic_guard"`: cite `columns` naming the polymorphic discriminator + key columns present on the joined Layer-2 operands (omitting `columns` warns `missing_proof_columns` in `check` and blocks `finalize`; nonexistent columns fail offline checks).
  4. `"domain_range"`: cite `columns` naming compatible ordered temporal/numeric columns present on the joined Layer-2 operands (omitting `columns` warns `missing_proof_columns` in `check` and blocks `finalize`; nonexistent columns fail offline checks); never use for equality between unlinked IDs.
  - *Checker scope:* matches declared proofs to each required SQL `JOIN` in its CTE scope, verifies distinct in-scope aliases, checks `direct_edge` dataset endpoints and `conformed_identity` `entity_definitions` evidence, and validates cited `polymorphic_guard`/`domain_range` columns against the joined operands. Ensuring each SQL predicate semantically implements its proof tag remains an authoring obligation.
- `param_bindings[]` *(default `[]`)*: Required declaration `{param, meaning, gap_id?}` for every `:param` used in `sql`. When `gap_id` is supplied, it **must** reference a top-level `gaps` entry with `kind: "domain_unknown"` (`ambiguous_requirement` is rejected as a `param_bindings[].gap_id`).
- `cte_grains[]` *(default `[]`; authoring obligation on grain-establishing/changing CTEs)*: `{cte, keys, description?}` where `keys` is `string[]` (`[]` for a 1-row scalar total) or `"unknown"` (`description` optional). The checker validates syntax and CTE names but does not infer omitted CTE grains.
- `outputs[]` *(required, `minItems: 1`)*: Named analytical outputs `{name, cte, grain, description?}` where `grain` is `string[]` (`[]` for a scalar total) or `"unknown"`, and `"final"` names the outermost `SELECT`.

### Grain & `unknown` Safety Gate
- **Analytic rule:** Never aggregate additively across an unknown join multiplicity or unknown dataset grain.
- **Conservative document-wide checker trigger:** If `transformation.sql` contains *any* `SUM`, `AVG`, or `COUNT` anywhere in the document (even in a separate CTE), the checker rejects:
  1. any `direct_edge` cited by a join proof with `multiplicity: "unknown"` or `reverse_multiplicity: "unknown"`,
  2. any `conformed_identity` join whose shared entity has `unique: "unknown"` on either joined dataset (including through pass-through CTEs), and
  3. any joined base dataset (including those reached through pass-through CTEs) whose `grain` is `"unknown"`.
- Whenever a required aggregation hits any of these, declare `resolution: "unresolved"` with `unresolved_reasons` citing the blocking `unknown`.

## Data Gaps (`gaps`)

Keyed by an agent-chosen ID; each entry requires `description` and optionally includes:
- `kind`: `"missing_link"`, `"missing_concept"`, `"polymorphic_link"`, `"metadata_unknown"`, `"domain_unknown"`, or `"ambiguous_requirement"`.
- `logical_entities`: `identity_id[]`.
- `logical_links`: array supporting two forms:
  - **Pair-only** (natural for `missing_link`): `{"from_identity_id": "...", "to_identity_id": "..."}` — omit **both** `entity_link_id` and `reading` (explicit `null` is rejected).
  - **Reading citation**: `{"from_identity_id": "...", "to_identity_id": "...", "entity_link_id": "L<n>", "reading": "forward"|"reverse"}` — supply both non-null keys together (verified against the snapshot during resolution even if omitted from `logical.links[]`; if also present in `logical.links[]`, oriented endpoints must agree).
- `datasets`: `node_id[]` (datasets cited in `physical.datasets[]`).
- `columns`: `[{"node_id": "...", "column": "...", "role"?: "..."}]`.
- `edges`: `[{"edge_id": "...", "from_definition_id"?: "D<n>"}]`.
- `related_catalog_datasets`: `node_id[]` referencing catalog datasets **not** listed in `physical.datasets[]`.
- **Blocking vs non-blocking:** Blocking gaps (`missing_link`, `missing_concept`, unguarded `polymorphic_link`, unsatisfiable link condition, critical `metadata_unknown` on join multiplicity or dataset grain) force `resolution: "unresolved"`. Non-blocking `domain_unknown` gaps may coexist with `resolution: "resolved"` and bind `:param` entries via `param_bindings[].gap_id`; `ambiguous_requirement` gaps may also coexist with `"resolved"` as standalone entries in `gaps` (never referenced from `param_bindings[].gap_id`).

## Worked Examples

Both complete AKG examples below match the bundled `lending` fixture catalog verbatim and pass both offline `finalize` checks and YAML-backed graph resolution. Omit `graph` in catalog-independent fixtures, or set `"graph": {"snapshot": {"api_version": "1", "version": "<snapshot.version>"}}` from `graph.snapshot_info` in live sessions.

### Minimal `resolved` AKG (stated pivot, `direct_edge`, `cte_grains`, `outputs`)

*(When a cited link carries a non-null `condition`, add a non-blank `usage.note` on that `logical.links[]` entry or on a `physical.pivots[]` entry with the same `(entity_link_id, reading)` explaining how Layer 3 honors the condition.)*

```json
{
  "status": "draft",
  "resolution": "resolved",
  "question": "What is the total approved loan amount per repayment account?",
  "objective": "Sum approved loan amounts grouped by repayment account.",
  "logical": {
    "entities": [
      {
        "identity_id": "loan_identity",
        "name": "Loan identity",
        "usage": { "role": "subject", "note": "Loans summed per account." }
      },
      {
        "identity_id": "account_identity",
        "name": "Account identity",
        "usage": { "role": "dimension", "note": "Repayment account grouping key." }
      }
    ],
    "links": [
      {
        "from_identity_id": "loan_identity",
        "to_identity_id": "account_identity",
        "entity_link_id": "L3",
        "reading": "reverse",
        "relation": "repays",
        "reversed_relation": true,
        "multiplicity": "many:1",
        "match_existence": "always",
        "reverse_match_existence": "optional",
        "unknown_fields": [],
        "realizing_node_ids": ["sqlite:lending.loan"]
      }
    ]
  },
  "physical": {
    "datasets": [
      {
        "node_id": "sqlite:lending.loan",
        "qualified_name": "lending.main.loan",
        "accessor": {
          "kind": "sqlite",
          "endpoint": "/srv/fixtures/lending.sqlite",
          "properties": { "host": "localhost", "schema": "main", "object": "loan" }
        },
        "grain": { "columns": ["loan_id"], "description": "" },
        "columns": [
          { "id": "C12", "name": "loan_id", "description": "the id of the loan" },
          { "id": "C13", "name": "account_id", "description": "the account that repays the loan" },
          { "id": "C14", "name": "amount", "description": "approved loan amount" }
        ],
        "entity_definitions": [
          {
            "id": "D8",
            "identity_id": "loan_identity",
            "dataset_columns": ["loan_id"],
            "entity_universe": "unknown",
            "unique": true,
            "total": true,
            "conforms": "unknown",
            "unknown_fields": ["conforms", "entity_universe"]
          },
          {
            "id": "D9",
            "identity_id": "account_identity",
            "dataset_columns": ["account_id"],
            "entity_universe": "partial",
            "unique": false,
            "total": true,
            "conforms": true
          }
        ],
        "usage": { "role": "anchor" }
      },
      {
        "node_id": "sqlite:lending.account",
        "qualified_name": "lending.main.account",
        "accessor": {
          "kind": "sqlite",
          "endpoint": "/srv/fixtures/lending.sqlite",
          "properties": { "host": "localhost", "schema": "main", "object": "account" }
        },
        "grain": { "columns": ["account_id"], "description": "" },
        "columns": [
          { "id": "C1", "name": "account_id", "description": "the id of the account" }
        ],
        "entity_definitions": [
          {
            "id": "D1",
            "identity_id": "account_identity",
            "dataset_columns": ["account_id"],
            "entity_universe": "complete",
            "unique": true,
            "total": true,
            "conforms": true
          }
        ],
        "usage": { "role": "dimension" }
      }
    ],
    "pivots": [
      {
        "entity_link_id": "L3",
        "reading": "reverse",
        "node_id": "sqlite:lending.loan",
        "from_definition": { "id": "D8", "dataset_columns": ["loan_id"] },
        "to_definition": { "id": "D9", "dataset_columns": ["account_id"] }
      }
    ],
    "edges": [
      {
        "edge_id": "D1-D9",
        "identity_id": "account_identity",
        "from_node_id": "sqlite:lending.loan",
        "from_definition_id": "D9",
        "from_columns": ["account_id"],
        "to_node_id": "sqlite:lending.account",
        "to_definition_id": "D1",
        "to_columns": ["account_id"],
        "multiplicity": "many:1",
        "match_existence": "always",
        "reverse_multiplicity": "1:many",
        "reverse_match_existence": "optional"
      }
    ]
  },
  "transformation": {
    "sql": "WITH loan_base AS (\n  SELECT loan_id, account_id, amount\n  FROM loan\n)\nSELECT a.account_id, SUM(lb.amount) AS total_amount\nFROM loan_base AS lb\nJOIN account AS a ON lb.account_id = a.account_id\nGROUP BY a.account_id",
    "join_proofs": [
      { "cte": "final", "left": "lb", "right": "a", "proof": "direct_edge", "edge_id": "D1-D9" }
    ],
    "cte_grains": [
      { "cte": "loan_base", "keys": ["loan_id"] },
      { "cte": "final", "keys": ["account_id"] }
    ],
    "outputs": [
      { "name": "loan_amount_by_account", "cte": "final", "grain": ["account_id"] }
    ]
  }
}
```

### Minimal `unresolved` AKG (`missing_link` gap and `unresolved_reasons`)

```json
{
  "status": "draft",
  "resolution": "unresolved",
  "question": "What is the total loan amount per disbursement region?",
  "logical": {
    "entities": [
      { "identity_id": "loan_identity", "name": "Loan identity", "usage": { "role": "subject" } },
      { "identity_id": "region_identity", "name": "Region identity", "usage": { "role": "dimension" } }
    ],
    "links": []
  },
  "physical": {
    "datasets": [
      {
        "node_id": "sqlite:lending.loan",
        "qualified_name": "lending.main.loan",
        "accessor": {
          "kind": "sqlite",
          "endpoint": "/srv/fixtures/lending.sqlite",
          "properties": { "host": "localhost", "schema": "main", "object": "loan" }
        },
        "grain": { "columns": ["loan_id"], "description": "" },
        "columns": [
          { "id": "C14", "name": "amount", "description": "approved loan amount" }
        ],
        "entity_definitions": [
          {
            "id": "D8",
            "identity_id": "loan_identity",
            "dataset_columns": ["loan_id"],
            "entity_universe": "unknown",
            "unique": true,
            "total": true,
            "conforms": "unknown",
            "unknown_fields": ["conforms", "entity_universe"]
          }
        ],
        "usage": { "role": "anchor" }
      }
    ],
    "edges": []
  },
  "unresolved_reasons": [
    "No certified link records loan disbursement region (see gap `disbursement-region`); loan -> account -> region reflects opening-branch region."
  ],
  "gaps": {
    "disbursement-region": {
      "kind": "missing_link",
      "description": "No certified link connects loan_identity to region_identity for disbursement.",
      "logical_entities": ["loan_identity", "region_identity"],
      "logical_links": [
        { "from_identity_id": "loan_identity", "to_identity_id": "region_identity" }
      ],
      "datasets": ["sqlite:lending.loan"],
      "related_catalog_datasets": ["sqlite:lending.account", "sqlite:lending.region"]
    }
  }
}
```
