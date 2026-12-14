# Design proposal: certified, conditional entity links. Phase 3: AKG schema, skill and client

**Status:** implemented. Requirements are live in `project_metadata/product/` and
`project_metadata/system_design/`.

**Set:** the [overview](certified-conditional-entity-links.md) (sections 1–3: problem, evidence and principles),
[phase 1](certified-conditional-entity-links-phase1.md) (section 4), [phase 2](certified-conditional-entity-links-phase2.md) (section 5),
[phase 3](certified-conditional-entity-links-phase3.md) (section 6) and the [appendix](certified-conditional-entity-links-appendix.md) (A.1–A.8). Section
numbers are shared across the set, so a reference such as 5.2 always means one place.

## 6. Phase 3: AKG schema, skill and client

The AKG v2 contract is revised in place (`system_design/functional.md` 2.6.1, 2.6.3). Phase 3 updates it to match the certified, conditional entity link and Phase 1/2 dataset shapes:

- Each `logical.links[]` entry cites the snapshot-local `entity_link_id` (`L<n>`, always required—no local-slug fallback) and its `reading` (`forward` or `reverse`), plus required `from_identity_id` and `to_identity_id` (from `EntityLinkGroup` / `PathStep` / pair endpoints), and the Phase 2 `EntityLinkReadingItem` / `StepLink` fields (`relation`, `reversed_relation`, `condition`, reading-oriented `from_label` and `to_label`—required as two distinct non-blank labels on self-pair readings—`multiplicity`, `match_existence`, `reverse_match_existence`, `unknown_fields`) plus required `realizing_node_ids` (`[]` when unmapped) and optional `usage`. Entries are unique on `(entity_link_id, reading)` so a pair can cite several links and a self pair can cite both readings.
- Stated pivot realizations are cited in an optional Layer-2 `physical.pivots[]` collection (`entity_link_id`, `reading`, `node_id`, reading-oriented `from_definition` / `to_definition` with `D<n>` IDs and `dataset_columns` in ascending column-position order, and optional `usage`), unique by `(entity_link_id, reading, node_id, from_definition.id, to_definition.id)`, as hydrated by `graph.get_entity_links` at `detail: "full"`. Every cited pivot's `node_id` must appear in `physical.datasets[]` and in the referenced logical link's `realizing_node_ids`.
- The link's `condition` is carried verbatim into the AKG (an omitted or null AKG condition mismatches a non-null catalog condition). On a `resolved` AKG, citing a conditional link without documenting condition handling in `logical.links[].usage.note` or a `physical.pivots[].usage.note` with the same `(entity_link_id, reading)` emits a `draft` warning that blocks `finalize`.
- Claims calculated from datasets are not recorded as logical link claims.
- A join between two entities with no stated link is recorded with the existing `missing_link` gap (`system_design/functional.md` 2.6.1), not as a logical link. `gaps[*].logical_links[]` keeps `{from_identity_id, to_identity_id}` required and accepts optional paired `entity_link_id` (`L<n>`) and `reading` (`forward` | `reverse`).
- Layer-3 `transformation.join_proofs` retains its four closed proof tags (`direct_edge`, `conformed_identity`, `polymorphic_guard`, `domain_range`).
- A physical dataset matches the Phase 1/2 `get_dataset` shape: top-level `qualified_name` and optional `description`, `grain` as `{columns, description}` (required non-empty `columns` in ascending column-position order, optional/possibly-empty `description`) or `"unknown"` (4.5.2), `columns` as `{id?, name, description?, note?}`, and `entity_definitions` with `expression` in place of `entity_expression`, `entity_metadata`, `description`, and `effective_description`, dropping the `descriptor` wrapper (`display_name`, `synonyms`, `tags`) and column `synonyms` and `value_description` (`src/data_ontology_graph/akg/model.py`). A logical entity keeps its `synonyms`.
- The rule for unknown domain literals reads the column `description` (`skills/query-graph-api/references/akg-format.md`, Layer 3 `param_bindings`), and the export note no longer falls back to `value_description` (`src/data_ontology_graph/akg/export.py`, Columns table).

The `query-graph-api` skill and the AKG checker's graph resolution follow the implemented Phase 2
endpoints and response bounds (5.1–5.3). (`src/data_ontology_graph/rpc/client.py` stash summary keys
and `system_design/functional.md` 2.6.4 were already updated in Phase 2 so client tests stay green
against the Phase 2 server; Phase 3 only touches the client if AKG CLI or skill changes require it.)

- **Skill (`skills/query-graph-api/SKILL.md` and `references/graph-api.md`):** document all 10
  methods and all live parameters/bounds (`snapshot_info` with `api_version: "1"` and
  `entity_link_count`; `search` without `entity_relationship` or free-text indexing; `get_dataset`
  with `standard`/`full`, `column_names`, `column_query`, `identity_ids`, and per-section
  `column_summary`/`entity_definition_summary`; `get_entity_definitions` with `entity_universe`,
  `target_identity_ids`, `response_format`, `detail_omitted`, and dataset `summary`;
  `get_relationship` with `response_format`; `get_dataset_edges` with `standard`/`full` selector
  rule, `fields`, `response_format`, and `summary`; `get_entity_links` with `multiplicity`,
  `match_existence`, `condition`, `avoid_identity_ids`, `target_identity_ids`, `groups`,
  reading-oriented labels and `pivots`, and `summary`; the three path-search methods `find_paths`,
  `find_independent_routes`, and `find_connecting_subgraphs` with `entities`, `entity_names`,
  `links_omitted`, `filter_report`, and cross-method `relaxations`; and rejection of removed params
  and `detail: "essential"`). Update the grain and `value_description` check (`SKILL.md`, Pass 1) to
  column `description` and `{columns, description}` / `"unknown"` grain, and update the
  `target_identity_ids` guidance (`SKILL.md`, Managing Large Responses) for up to 50 distinct
  entities and `detail: "full"` selectors, plus `-32008` cancellation handling.
- **Graph resolution (`src/data_ontology_graph/akg/resolve.py` and `akg/export.py`):** migrate away
  from removed Phase 1/pre-Phase-2 contracts:
  - `get_entity_definitions`: drop `view`, `limit`, `cursor`, `dataset_threshold`; read entity
    metadata from the response header regardless of `detail_omitted`.
  - `get_entity_links`: drop `limit`, `cursor`, `link_kinds`, and the legacy `stated` block; query
    from `from_identity_id` with `target_identity_ids` (chunked ≤ 50) at `detail: "full"` (avoiding
    `standard` threshold collapse and always hydrating stated `pivots`), match the `to_identity_id`
    group, and verify `entity_link_id`, `reading`, `relation`, `reversed_relation`, `condition`,
    labels, claims, `unknown_fields`, and stated `pivots` (plus optional gap link citations).
  - `get_dataset`: pass `detail: "full"` whenever validating full dataset columns and definitions
    (filters narrow the match set but do not prevent `standard` from collapsing above the server
    `threshold`, default `200`); compare Phase 1 `qualified_name`, `description`, `accessor`,
    `grain`, `columns`, and `entity_definitions` (with `expression`), dropping the legacy
    `descriptor` comparator branch.
  - `get_relationship`: require `from_definition_id` on directed edges and verify canonical/directed
    endpoint keys, `from_definition_id`/`to_definition_id`, directional claims, endpoint role
    descriptions, and `annotation` (`graph.get_dataset_edges` is not called by AKG resolution; its
    parameter changes affect the skill docs only).
  - `akg/export.py`: replace `stated.descriptions` export (`export_markdown` logical links) with the
    cited `entity_link_id`, `reading`, `relation`, `condition`, labels, claims, `realizing_node_ids`,
    and stated pivots.

Phase 3 artifacts:

- `resources/schema/akg.schema.json` and its validator model (`src/data_ontology_graph/akg/model.py`),
  and the mirrored copy `skills/query-graph-api/references/akg.schema.json`
- `skills/query-graph-api/references/akg-format.md`
- `project_metadata/system_design/functional.md` 2.6.1, 2.6.3 (2.6.4 aligned in Phase 2),
  `product/graph-api-skill.md` (including 3.1, 3.2), and `product/functional.md` (2.4.1, 3.5.1,
  3.5.3, 3.5.5)
- `skills/query-graph-api/SKILL.md` (its AKG parts and the workflow steps that call the endpoints) and
  `references/graph-api.md`
- `src/data_ontology_graph/akg/model.py`, `src/data_ontology_graph/akg/check.py`,
  `src/data_ontology_graph/akg/resolve.py`, and `src/data_ontology_graph/akg/export.py`
  (`src/data_ontology_graph/rpc/client.py` stash summary keys already aligned in Phase 2)
- AKG fixtures (`tests/fixtures/*/akg-*`) and the AKG/skill contract & export tests
  (`tests/test_akg_contract.py`, `tests/test_akg_export.py`, `tests/test_skill_scripts.py`)
