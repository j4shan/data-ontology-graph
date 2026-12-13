# Product requirements: object search

## 1. Object discovery and lookup

An agent can discover graph objects, inspect dataset metadata, and find datasets where selected
logical entities have physical realizations.

### Capabilities

- Search logical entities (`identity`), datasets (`dataset`), entity definitions
  (`entity_definition`), and columns (`column`) using deterministic lexical matching, optionally
  restricted by `kind`. Search indexes only bounded structured fields — never free text
  (descriptions, definition `expression`, or entity-link text) — and excludes the removed
  `entity_relationship` kind:
  - `column`: column `name`
  - `dataset`: `node_id`, `qualified_name`, and accessor `kind`, `endpoint`, label keys/values, and
    property keys/string values
  - `entity_definition`: `identity_id` and `dataset_columns` names
  - `identity`: `identity_id`, `name`, and `synonyms`
- Support `exact` and `prefix` matching across all indexed fields, plus `phrase` and `all_words`
  matching for multi-word queries against dataset `qualified_name` and logical-entity `name`.
- Return matching field values unchanged with their best match type. Order subjects by best match
  type, normalized label (`qualified_name` for datasets, `identity_id` for entity definitions,
  `name` for logical entities, `name` for columns), and key. Apply `limit` per kind and report
  omitted results via `truncated`.
- Look up a dataset (`get_dataset`) using the Phase 1 dataset shape (`node_id`, `qualified_name`,
  `description`, `accessor`, `grain`, `columns`, `entity_definitions`, `unknown_fields`). Default
  to `detail: "standard"`, which returns full `columns` and `entity_definitions` when the filtered
  item count fits within the server's dataset-item threshold, or collapses detail above the
  threshold (`column_summary` of column names and/or `entity_definition_summary` of
  `[identity_id, dataset_columns]`, marking `detail_omitted: true`), keeping full detail on a
  section only when it was filtered, individually fits the threshold, and the other section does not
  also meet both conditions. `detail: "full"` returns every
  matched column and entity definition on the named `node_id` without a service bound. Support
  optional `column_names` (exact match), `column_query` (case-insensitive substring match against
  column `name`), and `identity_ids` (registered logical entities), while reporting total
  `column_count`, `entity_definition_count`, and whether filtering was applied (`filtered`).
- Provide `get_entity_definitions` to discover datasets realizing a required primary `identity_id`,
  with two optional filters:
  - `entity_universe`: restrict qualifying primary entity definitions to selected coverage statuses.
  - `target_identity_ids`: retain datasets containing every selected logical entity (AND semantics,
    deduplicated and sorted).
- Apply filters before computing `dataset_count`, `primary_definition_count`, and
  `qualifying_definition_count`. Unknown entity IDs return resource-not-found; invalid filters
  return invalid parameters; an empty intersection returns zero counts.
- Enforce the server's fixed entity-definition threshold on `get_entity_definitions` with no
  cursors, page sizes, `view` parameter, or top-20 histogram cut:
  - Within the threshold, return all qualifying entity definitions (qualifying primary definitions
    plus definitions of selected target entities) and their `standard` dataset records in `"table"`
    or `"records"` format (`detail_omitted: false`).
  - Above the threshold, set `detail_omitted: true` and list every qualifying dataset as
    `[node_id, definition_count]` in ascending `node_id` order (where `definition_count` counts the
    qualifying definitions on that dataset), so the agent can narrow with `target_identity_ids` or
    inspect chosen datasets with `get_dataset`.

### Concepts

An **entity definition** is one dataset's physical realization of a logical entity through a
particular unordered column set. Multiple roles on one dataset count as separate entity definitions
but contribute once to the dataset count.

Multi-entity filtering identifies candidate bridge datasets. Dataset-level co-occurrence does not
establish that particular values occur together in source records or imply a stated entity link.

### Exclusions

Discovery does not provide semantic-similarity search, index free-text descriptions, read source
records, or infer cross-entity links.
