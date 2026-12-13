# Design proposal: certified, conditional entity links. Phase 3: AKG contract, checker and skill

**Status:** proposal. It lists the changes that make the AKG contract, the AKG checker and the
`query-graph-api` skill compatible with the Phase 1 data model and the Phase 2 API, both implemented
on `main`. The requirement documents named in section 6.9 change to match.

**Set:** the [overview](certified-conditional-entity-links.md) (sections 1–3: problem, evidence and principles),
[phase 1](certified-conditional-entity-links-phase1.md) (section 4), [phase 2](certified-conditional-entity-links-phase2.md) (section 5),
[phase 3](certified-conditional-entity-links-phase3.md) (section 6) and the [appendix](certified-conditional-entity-links-appendix.md) (A.1–A.8). Section
numbers are shared across the set, so a reference such as 5.2 always means one place.

**Basis:** on `main`, the Phase 1 model and the Phase 2 API are implemented, and the client's
handling of oversized responses already matches Phase 2 (`rpc/client.py`, SD 2.6.4). The AKG contract
and the skill still describe the old model: links inferred from shared datasets, `X<n>` stated
relationships, grain `components`, `descriptor`, and column `value_description`. As a result, all 16
graph-resolution tests in `tests/test_akg_contract.py` fail.

## 6. Phase 3: AKG contract, checker and skill

### 6.0 Final design

An AKG is still one JSON document per analytical objective, built by the answering agent, with three
layers, a `resolution` and typed `gaps`. Phase 3 keeps that structure and the SQL third layer. It
changes what the first layer cites and adds how a link's condition reaches the SQL.

**Document.** `status` (`draft` or `final`) and `resolution` (`resolved` or `unresolved`) are
independent. A `resolved` AKG has a `transformation`. An `unresolved` AKG has none and gives
`unresolved_reasons`; its logical and physical layers keep the evidence that was verified. `graph.snapshot`
records the snapshot when the AKG was written against the service, and is absent when it was written from
the YAML alone.

**Layer 1, `logical`: business meaning.** It lists the logical entities the objective uses and the
entity links relating them. Each link is a citation of one stated link read in one direction: its
relation, its condition, and its claims as they read in that direction. A cited link relates its two
entities without any dataset. Its `realizations` name the datasets, if any, whose rows pair the two
entities, and say whether each one is a reviewed pivot or an unreviewed co-location. The layer holds no
table or column reasoning beyond those references.

**Layer 2, `physical`: catalog evidence.** It lists the datasets the objective uses, in the shape the
service returns them (accessor, grain as a row key or `unknown`, the columns used, entity definitions with
`expression`), and the directed edges between definitions of one logical entity, with their claims. It
holds no predicates, join types or aggregations.

**Layer 3, `transformation`: the query blueprint.** It is unchanged in kind: dialect-neutral ANSI SQL
written as `WITH` CTEs, parsed and checked to read only Layer 2 datasets and columns. Every non-`CROSS`
JOIN carries one of four proof tags (`direct_edge`, `conformed_identity`, `polymorphic_guard`,
`domain_range`). Every `:param` is declared, grain-changing CTEs declare their grain, and named `outputs`
allow several grains. Phase 3 adds `condition_applications`. For each conditional link on each dataset
the SQL reads, it records how the condition was applied: as a filter, as already true of the dataset, as
a parameter, as an as-of selection, or as unmapped with a gap. An unmapped condition makes the dataset
count as unknown grain for the aggregation check.

**Gaps.** The typed gaps stay. `unrealized_link` is added for a cited link that no dataset realizes, and
a gap can name the stated links it rejects, with reasons.

**Checking.** The checker validates the document offline, against the YAML intermediary, or against the
service. Without a snapshot it matches links and definitions by content rather than by `L<n>`/`D<n>`. It
reports every finding in one run. Finalize, given a graph or YAML source, fills missing claim copies and
marks the document `final`. Export renders a Markdown review copy, reading each link as "subject relation
object when condition".

**Skill.** The `query-graph-api` skill documents the ten Phase 2 methods. Its two-pass workflow stays.
Pass 1 discovers entities, cited links and their realizations, then datasets, grain and edges, and stops
at `unresolved` on a blocking gap. Pass 2 writes the SQL over Layers 1 and 2 with join proofs and condition
applications, and may return once to Pass 1. The skill also covers authoring without the service and a
self-review before the check.

### 6.1 Principles

1. A logical link in an AKG cites one stated entity link, read in one direction. The AKG never
   records a link the catalog does not state, and never works out link claims from datasets.
2. In the logical layer, a cited stated link relates two logical entities on its own, with no dataset
   behind it (PRD graph-model 3.13); a link may be cited with no realization. When the SQL moves
   between two different logical entities, it does so through a realization: one dataset that holds a
   definition of each, so each of its rows pairs an instance of one with an instance of the other. A SQL
   JOIN between datasets compares key values, so it only connects two definitions of the same logical
   entity; key values of different logical entities are not comparable (PRD graph-model 1.5).
3. A link's condition belongs to the link. The AKG records how the condition was applied on each
   dataset the SQL reads, and the `physical` layer stays free of predicates.
4. The checker enforces only what it can decide from the document, the YAML intermediary or the graph
   service. Anything that depends on how the question is read is skill guidance.
5. An AKG can be written without the service. Its identity is then its content (logical entity IDs,
   relation, condition, dataset columns), not snapshot-local IDs.

### 6.2 Changes to the logical layer

| # | Change |
| --- | --- |
| L1 | A logical link cites one reading of one entity link. Required fields: `entity_link_id`, `reading` (`forward` or `reverse`), `from_identity_id`, `to_identity_id`, `relation`, `reversed_relation`, and `condition` (copied word for word, `null` when the link has none). On a self pair, `from_label` and `to_label` are also required. |
| L2 | The pair (`entity_link_id`, `reading`) appears at most once per AKG. A pair of logical entities may be cited through several of its links. When the same link plays several roles, the AKG records them as several realizations, not repeated citations. |
| L3 | Claim copies (`multiplicity`, `match_existence`, `reverse_match_existence`, the labels, `unknown_fields`) follow the reading direction. The author may leave them out. Finalize fills the missing ones. A copy that is present must equal the value from the graph. |
| L4 | These fields are removed: `multiplicities`, `match_existences`, `common_dataset_count`, `stated` (with `X<n>`), and `realizing_node_ids`. A document that still carries one fails with an error that names the field replacing it. |
| L5 | Keys copied from a service response (`is_best`, `phase`, `pivots`) raise a warning, and finalize drops them. The warning on `pivots` points to `realizations`. |
| L6 | `realizing_node_ids` becomes `realizations`, each entry `{node_id, from_columns, to_columns, basis, from_definition_id?, to_definition_id?, note?}`. Entries follow the reading direction: a YAML pivot used for a reverse reading is listed flipped. |
| L7 | The columns identify the definitions. `D<n>` IDs are allowed only when the AKG records a snapshot, and they must then agree with the columns. |
| L8 | `basis` is `stated_pivot` or `co_located`. A `stated_pivot` realization must match a stated pivot of the cited link. A `co_located` realization requires a `note`, and is flagged when it actually matches the link's own pivot. Using the stated pivot of a different link on the same pair is an error, as in the ship-date and order-date definitions of PRD graph-model 3.21. |
| L9 | Both definitions of a realization appear in that dataset's `physical` entry. On a self pair, the two column sets differ. A cited link with no realization has `realizations: []`. |
| L10 | Logical entities keep `identity_id`, `name`, `description`, `synonyms` and `usage`. |

### 6.3 Changes to the physical layer

| # | Change |
| --- | --- |
| P1 | Datasets take the shape `get_dataset` returns: `node_id`, `qualified_name`, `description`, `accessor`, `grain` as `{columns, description}` or `"unknown"`, `unknown_fields`, `columns` and `entity_definitions`. `descriptor` is removed. |
| P2 | Columns are `{id?, name, description?, note?}`, without `value_description` or `synonyms`. |
| P3 | Entity definitions carry `expression` in place of `entity_expression`, `description` and `effective_description`. Their other claims (`entity_universe`, `unique`, `total`, `conforms`, `unknown_fields`) are unchanged. |
| P4 | A directed edge keeps its shape and claims. `from_description` and `to_description` are each the endpoint's role description, as the service returns it. |
| P5 | Every rule that reads a grain (column closure, the aggregation check, unused-column pruning) reads `grain.columns`. |

### 6.4 Changes to the transformation layer

| # | Change |
| --- | --- |
| T1 | New `transformation.condition_applications[]`, keyed by (`entity_link_id`, `node_id`). There is one entry for each conditional cited link on each of its realizing datasets that the SQL reads. |
| T2 | The method is one of: `filter` (cites columns on that dataset and the CTE that applies them), `dataset_satisfies` (requires a justification note), `param` (cites a `param_bindings` entry), `as_of` (for conditions that hold at any one instant; cites columns or a parameter), or `unmapped` (cites a `metadata_unknown` gap that names the link and the dataset). |
| T3 | Under `unmapped`, the link's statement and claims are not established on that dataset. Every CTE that reads the dataset treats it as having `grain: "unknown"`, so additive aggregation after it is an error. Listing-only use passes, and `unmapped` alone never makes a document `unresolved`. |
| T4 | Join-proof tags are unchanged. `direct_edge` and `conformed_identity` join definitions of one logical entity. `polymorphic_guard` and `domain_range` never relate two different logical entities without a cited link (6.1 principle 2). |
| T5 | The aggregation check keeps its scope: additive aggregation across a `multiplicity: "unknown"` edge, or a joined dataset whose grain is `"unknown"`, is an error. T3 extends the second case. Link multiplicity does not trigger the check. |

### 6.5 Changes to gaps

| # | Change |
| --- | --- |
| G1 | New gap kind `unrealized_link`. In a `resolved` AKG, the SQL relating the entities of a cited link that has no realization is an error. In an `unresolved` AKG, the gap cites the link in `logical_links`. |
| G2 | Resolution rejects an `unrealized_link` gap when the link has a stated pivot. When the pair only has datasets holding definitions of both entities, it warns, unless the gap names those datasets in `related_catalog_datasets` with a reason. |
| G3 | References in `gaps[].logical_links` gain an optional `entity_link_id` and `reading`. |
| G4 | New `rejected_entity_links: [{entity_link_id or content key, reason}]` on a gap. A `missing_link` gap on a pair that has stated links is a resolution error, unless each of those links is listed as rejected. |
| G5 | Resolution warns when the SQL reads a dataset carrying a stated pivot of a conditional link that the AKG neither cites nor rejects. The link's condition is then bypassed. |

### 6.6 Changes to checking, finalize and export

| # | Change |
| --- | --- |
| V1 | Checking has three levels: offline, against the YAML intermediary, and against the graph service. Offline, every check that needs the catalog reports "not verified", never a pass. |
| V2 | Without a recorded snapshot, a link is matched by its content key (pair, `relation`, `reversed_relation`, `condition`), which PRD graph-model 3.11 makes unique within a pair. Definitions, columns and edges are matched by `node_id` and dataset columns. `entity_link_id` is then a key local to the document and must not look like `L<n>`. |
| V3 | With a snapshot, IDs and content keys must agree. When the served snapshot differs from the recorded one, the result is a single `snapshot_mismatch` error, and the checks on content still run. |
| V4 | A cited link is resolved in its reading direction, with pivots at `detail: "full"`. A dataset is resolved for exactly the columns and definitions the AKG lists. A column the AKG lists but the dataset lacks is reported as unknown. |
| V5 | One run reports every finding, each with its JSON location and severity. A cancelled or unavailable service is reported as retryable, never as a pass. |
| V6 | New warning: a cited link in a `resolved` AKG whose realizations the SQL never reads. |
| V7 | Finalize needs a graph or YAML source. It fills missing claim copies without overwriting, records which copies it filled, and drops copied response keys. |
| V8 | Export renders each link as "subject relation object when condition" in reading order. It lists each realization with its `basis` (marking `co_located` as unreviewed) and each condition application. |

### 6.7 Changes to the schema

| # | Change |
| --- | --- |
| S1 | The AKG keeps its "v2 pilot" label. The schema title and description change so documents of the two shapes can be told apart. |
| S2 | Schema conditionals (`if`/`then`) only express conditions within one object, such as a method's required fields. Rules that compare fields across objects or depend on the snapshot belong to the checker. |
| S3 | `resources/schema/akg.schema.json` and the skill's copy stay identical. |

### 6.8 Changes to the skill

| # | Change |
| --- | --- |
| K1 | `references/graph-api.md` becomes the reference for all ten methods, with an index by method: `standard`/`full` detail, thresholds and `detail_omitted`, `summary`, reading-oriented links and pivots, the three path-search methods with `filter_report` and `relaxations`, and `-32008` cancellation. The skill drops `view`, `essential`, `cursor`, `link_kinds`, the `entity_relationship` search kind and `X<n>`. |
| K2 | `SKILL.md` stays focused on the workflow and points to the section for each method. Its steps add three things: look up pivots at `detail: "full"` (and again when `links_omitted` is set) before choosing `basis`; turn a `find_paths` step into a citation and its realizations; and record one condition application per conditional link and dataset. |
| K3 | `references/akg-format.md` describes the contract in 6.2–6.5, with worked examples: a conditional link, a reverse reading, a pivot realization, a self pair, an `unmapped` condition, and an AKG written without the service. |
| K4 | The skill's guidance covers what the checker does not decide. Claims hold only under the condition. An optional side that must keep unmatched rows takes an outer join with the filter in the join condition. Conditions that hold at any one instant take `as_of`. Sums come only after reducing to the measure's grain. A link with a condition that matches the question is preferred over an unconditional link on the same pair. |
| K5 | The skill describes authoring without the service: no `graph` block, local link keys, identity by columns, YAML pivots flipped to reading order, and checking against the YAML. |
| K6 | The skill's self-review lists the rules of 6.2–6.5 and runs one check, handling retryable findings and `snapshot_mismatch`. |

### 6.9 Requirement documents that follow

| # | Change |
| --- | --- |
| R1 | `product/functional.md` 3.5 holds the AKG's product requirements: link citation, realization, condition application, checking levels and validation results. Its description of the logical layer drops inferred links and stated cross-entity relationships. |
| R2 | `product/graph-api-skill.md` describes the ten-method API, the workflow in K2, authoring without the service, self-review and guidance. It no longer mentions aggregated or essential views, `descriptor` fields or inferred links. |
| R3 | `product/graph-model.md` 3.18 says that AKG realizations list pivot definitions in reading order. |
| R4 | `system_design/functional.md` 2.6.1 and 2.6.3 describe this contract and these checking levels. The "stated-relationship slugs" of graph-free mode become local link keys. |

### 6.10 Test fixtures and tests

| # | Change |
| --- | --- |
| F1 | The `lending` fixture catalog gains the following, using lending IDs only: a conditional link, a pair with two links, a reverse-reading pivot, a self pair, and a dataset holding definitions of both entities without a pivot. |
| F2 | The lending AKG fixtures move to the new shape. They add an AKG written without the service and an `unmapped` case. |
| F3 | `akg-check-cases.yaml` drops its `realizing_node_ids` cases. It gains one failing case per new rule: legacy field, repeated citation, self pair without labels, `basis` that does not match, reuse of another link's pivot, missing condition application, `unmapped` before aggregation, `L<n>`-shaped local key, and ID that disagrees with its content key. |
| F4 | The contract and export tests cover resolution against YAML and against the service, `snapshot_mismatch`, and a stale `L<n>`. |

### 6.11 Phase 3 artifacts

- `src/data_ontology_graph/akg/model.py`, `check.py`, `resolve.py`, `export.py` and `cli.py`
- `resources/schema/akg.schema.json` and `skills/query-graph-api/references/akg.schema.json`
- `skills/query-graph-api/SKILL.md`, `references/graph-api.md` and `references/akg-format.md`
- `project_metadata/product/functional.md` 3.5, `product/graph-api-skill.md`, `product/graph-model.md` 3.18, and `system_design/functional.md` 2.6.1 and 2.6.3
- `tests/fixtures/lending/` (catalog, AKG fixtures, check cases), `tests/test_akg_contract.py` and `tests/test_akg_export.py`
- `src/data_ontology_graph/rpc/client.py` and SD 2.6.4 are not Phase 3 changes; Phase 2 already aligned them.
