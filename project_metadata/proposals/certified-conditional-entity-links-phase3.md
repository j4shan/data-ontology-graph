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

- Each logical link cites the `entity_link_id` it uses and its reading, so one statement and one
  direction are chosen when a pair has several links or is a self pair.
- When the agent joins through a stated pivot, the physical layer cites that pivot's definitions
  (`D<n>`).
- The link's `condition` is carried into the AKG, so the physical layer and SQL show how the
  condition was applied to the chosen dataset.
- Claims calculated from datasets are not recorded as logical link claims.
- A join between two entities with no stated link is recorded with the existing `missing_link` gap
  (`system_design/functional.md` 2.6.1), not as a logical link.
- A physical dataset copies the grain in the form of 4.5.2, and drops the descriptor's
  `display_name`, `synonyms` and `tags` and each column's `synonyms` and `value_description`
  (`src/data_ontology_graph/akg/model.py:121–124, 133–134`). A definition's `entity_expression`
  list becomes the `expression` text (`akg/model.py:146`). A logical entity keeps its `synonyms`.
- The rule for unknown domain literals reads the column description
  (`skills/query-graph-api/references/akg-format.md:65`), and the export note no longer falls back
  to `value_description` (`src/data_ontology_graph/akg/export.py:91`).

The `query-graph-api` skill, the `data-ontology-graph-client` CLI and the AKG checker's graph
resolution follow the phase 2 endpoints and response bounds (5.2):

- The skill's workflow and API reference describe the new contracts, including the grain and
  `value_description` check at `SKILL.md:51` and the `target_identity_ids` guidance at `:79`.
- Graph resolution reads entity links and datasets under the new contracts. Today it reads the
  `get_entity_definitions` aggregated view (`akg/resolve.py:51`), pages `get_entity_links` and
  compares its `stated` block (`:53–67, 183–193`), reads `get_dataset` at its default detail
  (`:70, 320`), and exports `stated.descriptions` (`akg/export.py:61–66`).

Phase 3 artifacts:

- `resources/schema/akg.schema.json` and its validator model, and the mirrored copy
  `skills/query-graph-api/references/akg.schema.json`
- `skills/query-graph-api/references/akg-format.md`
- `project_metadata/system_design/functional.md` 2.5.2, 2.6.x (including 2.6.4) and
  `product/graph-api-skill.md` (including 3.2)
- `skills/query-graph-api/SKILL.md` (its AKG parts and the workflow steps that call the endpoints) and
  `references/graph-api.md`
- `src/data_ontology_graph/rpc/client.py`, `src/data_ontology_graph/akg/resolve.py` and
  `akg/export.py`
- AKG fixtures (`tests/fixtures/*/akg-*`) and the AKG contract tests
