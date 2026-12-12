# Design proposal: certified, conditional entity links. Phase 3: AKG schema, skill and client

**Status:** proposal. Requirements stay in `project_metadata/product/`, and nothing here takes effect
until they are changed there.

**Set:** the [overview](certified-conditional-entity-links.md) (sections 1–3: problem, evidence and principles),
[phase 1](certified-conditional-entity-links-phase1.md) (section 4), [phase 2](certified-conditional-entity-links-phase2.md) (section 5),
[phase 3](certified-conditional-entity-links-phase3.md) (section 6) and the [appendix](certified-conditional-entity-links-appendix.md) (A.1–A.8). Section
numbers are shared across the set, so a reference such as 5.2 always means one place.

## 6. Phase 3: AKG schema, skill and client

The AKG's `logical` layer records entity links (`system_design/functional.md` 2.6.1). Phase 3
revises it to match the new entity link:

- Each logical link cites the `entity_link_id` (`L<n>`) it uses and its `reading` (`forward` or
  `reverse`), matching `EntityLinkReadingItem` / `StepLink` from Phase 2 (`relation`,
  `reversed_relation`, `condition`, reading-oriented `from_label` and `to_label`, `multiplicity`,
  `match_existence`, `reverse_match_existence`, `unknown_fields`), so one statement and one
  direction are chosen when a pair has several links or is a self pair.
- When the agent joins through a stated pivot, the physical layer cites that pivot's reading-oriented
  definitions (`from_definition.id` / `to_definition.id` as `D<n>`, and `dataset_columns` in
  ascending column-position order) as hydrated by `graph.get_entity_links` at `detail: "full"`.
- The link's `condition` is carried into the AKG, so the physical layer and SQL show how the
  condition was applied to the chosen dataset.
- Claims calculated from datasets are not recorded as logical link claims.
- A join between two entities with no stated link is recorded with the existing `missing_link` gap
  (`system_design/functional.md` 2.6.1), not as a logical link.
- A physical dataset matches the Phase 1/2 `get_dataset` shape: top-level `qualified_name` and
  `description`, `grain` as `{columns, description}` or `"unknown"` (4.5.2), `columns` as `{id,
  name, description}`, and `entity_definitions` with `expression` in place of `entity_expression`
  and `entity_metadata`, dropping the `descriptor` wrapper (`display_name`, `synonyms`, `tags`) and
  column `synonyms` and `value_description` (`src/data_ontology_graph/akg/model.py`). A logical
  entity keeps its `synonyms`.
- The rule for unknown domain literals reads the column `description`
  (`skills/query-graph-api/references/akg-format.md:65`), and the export note no longer falls back
  to `value_description` (`src/data_ontology_graph/akg/export.py:91`).

The `query-graph-api` skill and the AKG checker's graph resolution follow the implemented Phase 2
endpoints and response bounds (5.1–5.3). (`src/data_ontology_graph/rpc/client.py` stash summary keys
and `system_design/functional.md` 2.6.4 were already updated in Phase 2 so client tests stay green
against the Phase 2 server; Phase 3 only touches the client if AKG CLI or skill changes require it.)

- **Skill (`skills/query-graph-api/SKILL.md` and `references/graph-api.md`):** document all 10
  methods (`snapshot_info` with `api_version: "1"` and `entity_link_count`; `search` without
  `entity_relationship` or free-text indexing; `get_dataset` with `standard`/`full` and per-section
  `column_summary`/`entity_definition_summary`; `get_entity_definitions` with `detail_omitted` and
  dataset `summary`; `get_relationship`; `get_dataset_edges` with `standard`/`full` selector rule
  and `summary`; `get_entity_links` with `groups`, reading-oriented labels and `pivots`, `condition`,
  and `summary`; and the three path-search methods `find_paths`, `find_independent_routes`, and
  `find_connecting_subgraphs` with `entities`, `entity_names`, `links_omitted`, `filter_report`, and
  cross-method `relaxations`). Update the grain and `value_description` check (`SKILL.md:51`) to
  column `description` and `{columns, description}` / `"unknown"` grain, and update the
  `target_identity_ids` guidance (`SKILL.md:79`) for up to 50 distinct entities and `detail: "full"`
  selectors, plus `-32008` cancellation handling.
- **Graph resolution (`src/data_ontology_graph/akg/resolve.py` and `akg/export.py`):** migrate away
  from removed Phase 1/pre-Phase-2 contracts:
  - `get_entity_definitions`: drop `view`, `limit`, `cursor`, `dataset_threshold`; handle
    `detail_omitted` + `summary` (`[[node_id, definition_count]]`) or narrow with
    `target_identity_ids` (up to 50 distinct).
  - `get_entity_links`: drop `limit`, `cursor`, `link_kinds`, and the legacy `stated` block; read
    `groups` (`[{identity_id, name, link_count, links}]`), use `detail: "full"` with
    `target_identity_ids` when verifying stated `pivots`, and validate `entity_link_id`, `reading`,
    `relation`, `condition`, and claims directly.
  - `get_dataset`: pass `detail: "full"` (or explicit `column_names` / `identity_ids`) when
    validating full dataset columns and definitions, since `detail: "standard"` now collapses above
    the fixed server `threshold` (`200`).
  - `get_dataset_edges` and `get_relationship`: drop `view`, `limit`, `cursor`, `fan_out_threshold`,
    and `descriptor` reads; read Phase 1 `qualified_name`, `grain`, and `expression`.
  - `akg/export.py`: replace `stated.descriptions` export (`akg/export.py:61–66`) with the cited
    `entity_link_id`, `reading`, `relation`, `condition`, and claims.

Phase 3 artifacts:

- `resources/schema/akg.schema.json` and its validator model (`src/data_ontology_graph/akg/model.py`),
  and the mirrored copy `skills/query-graph-api/references/akg.schema.json`
- `skills/query-graph-api/references/akg-format.md`
- `project_metadata/system_design/functional.md` 2.6.1, 2.6.3 (2.6.4 already updated in Phase 2) and
  `product/graph-api-skill.md` (including 3.2)
- `skills/query-graph-api/SKILL.md` (its AKG parts and the workflow steps that call the endpoints) and
  `references/graph-api.md`
- `src/data_ontology_graph/akg/resolve.py`, `src/data_ontology_graph/akg/export.py`, and
  `src/data_ontology_graph/akg/validate.py` (`src/data_ontology_graph/rpc/client.py` stash summary
  keys already aligned in Phase 2)
- AKG fixtures (`tests/fixtures/*/akg-*`) and the AKG contract/export tests
  (`tests/test_akg_contract.py`, `tests/test_akg_export.py`)
