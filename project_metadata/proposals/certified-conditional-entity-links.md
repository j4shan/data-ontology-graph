# Design proposal: certified, conditional entity links

**Status:** proposal. Requirements stay in `project_metadata/product/`, and nothing here takes effect
until they are changed there.

**Companion:** the [appendix](certified-conditional-entity-links-appendix.md) holds the evidence and
examples behind this design, referenced below by section (A.1–A.6).

**Scope:** entity links between two logical entities (including a self pair) and their claims,
multiplicity and match existence. Relationships between two definitions of the *same* logical
entity (`product/graph-model.md` 3.1–3.5) and dataset-level discovery are out of scope. Fixtures,
schemas, contracts and code are all internal and change freely; no migration path is provided.

## 1. Problem statement

Entity links are meant to carry logical-layer knowledge: how business entities relate,
independently of any table. Today they don't, for four reasons.

1. **The layers are mixed.** The graph service builds entity-link claims by lifting each
   dataset's `unique`, `total` and `conforms` flags up to the logical layer. Those flags describe
   how one table's rows were built, not a business rule.
2. **Disagreements are hidden, not resolved.** Stated and calculated claims are returned together
   as a union. A claim filter passes a link if any one source passes, and nothing records which
   source that was (A.2).
3. **Whether a table follows the rule depends on a condition, and that condition is never
   recorded.** A dataset often follows the logical rule only at a point in time, for its current
   version, or for a subset of rows. Neither the catalog flags nor the stated relationship can
   express that, and agents join such tables without the condition and get wrong results (A.1).
4. **One claim set covers every way a pair relates.** A pair may have several descriptions, but
   only one multiplicity and one match existence cover all of them, so claims that differ by
   description are lost (A.3).

## 2. Evidence

### 2.1 Current requirements

| Source | What it says |
| --- | --- |
| `product/graph-model.md` 3.11 | A cross-entity relationship has a list of descriptions, "one for each way the logical entities relate". "There is no separate verb or per-description identity." |
| `product/graph-model.md` 3.14, 3.15 | One multiplicity and one pair of match existence values per relationship, "covering all descriptions together". |
| `product/graph-model.md` 3.16, 3.17 | An entity link has, *on each common dataset*, claims calculated from the two definitions' flags. Derived and stated claims "each keep their own value". |
| `product/graph-navigation.md` | An entity link joins two entities with definitions on a common dataset (inferred) or a stated relationship (stated). |
| `system_design/functional.md` 2.3.7 | "Each way to make an entity link is a pivot … A link is usable when … some pivot passes the claim filters." |
| `system_design/functional.md` 2.3.12 | `get_entity_links`: "A link passes a claim filter when one pivot (2.3.7) passes it." |
| `resources/schema/intermediary.schema.json` | Neither an entity definition nor a cross-entity relationship has a field for a condition. |

The term "pivot" is defined only in the system design, but it appears in agent-facing text
(`skills/query-graph-api/references/graph-api.md:312`, "unknown on every pivot").

### 2.2 Current implementation

| Location | Behaviour |
| --- | --- |
| `src/data_ontology_graph/query/entity_paths.py:108` `EntityLinks.neighbours` | Candidate links are the union of entities sharing a dataset and stated partners. |
| `entity_paths.py:125` `options`, `:138` `pivots` | One dataset pivot per pair of definitions on a common dataset, plus one stated pivot (`node_id=None`). |
| `src/data_ontology_graph/model/derivation.py:58` `step_multiplicity`, `:68` `step_match_existence` | Dataset pivot claims come only from the definitions' flags, with no condition. |
| `entity_paths.py:191` `_Links.usable` | `link_kinds: "stated"` only checks that a stated relationship exists. The claim filter then accepts **any** pivot, dataset pivots included. |
| `entity_paths.py:228` `realisable` | Path search checks that some combination of pivots passes and doesn't record which. |
| `src/data_ontology_graph/service/read.py:414` `_link_claims` | Dataset pivots are collapsed into deduplicated `multiplicities` and `match_existences` sets, losing which dataset gave which value, next to a separate `stated` block. |

### 2.3 External grounding

- In an entity model, cardinalities encode business rules. In a dimensional model, joins are paths
  for navigating data, not statements of business rules
  ([Packt, *Data Modeling with Snowflake*](https://packtpub.com/en-ch/product/data-modeling-with-snowflake-9781837634453/chapter/chapter-8-putting-logical-modeling-into-practice-10/section/cementing-the-relationships-ch10lvl1sec65)).
- A fact table's grain is set by "the physical realities of the source of the data"
  ([Kimball University](https://www.informationweek.com/it-sectors/kimball-university-keep-to-the-grain-in-dimensional-modeling)).
- SCD Type 2 keeps one row per version, with effective and end dates and often a current flag
  ([Microsoft Fabric](https://learn.microsoft.com/en-us/fabric/data-factory/slowly-changing-dimension-type-two);
  [Wikipedia](https://www.wikipedia.org/wiki/Slowly_changing_dimension)).
  A point-in-time join filters the Type 2 table by its dates before joining on the natural key;
  joining on the natural key alone returns every version
  ([InformationWeek](https://www.informationweek.com/data-management/slowly-changing-dimensions-are-not-always-as-easy-as-1-2-3)).

## 3. Principles

1. **Every entity pair may have several entity links.** Each link is one statement of how the two
   entities relate, with its own claims and condition. The number of links may grow up to
   quadratically with the number of entities.
2. **Entity links are certified knowledge only.** The graph never infers an entity link from
   datasets. Every entity link is stated in the catalog YAML. Knowledge implied by datasets, such as
   two entities appearing on one table, is pre-processed into stated YAML and reviewed before it
   enters the graph.
3. **Information flows down.** An entity link's claims are authoritative. A dataset never
   contributes a rival claim.
4. **Structured fields, free-text values.** The consumers are AI agents, which read text well. Each
   link has a fixed set of fields, so it can be filtered, cited and validated, but the relation and
   condition are free text, so authors can capture realistic business meaning without a predicate
   language.
5. **States are conditions, not entities.** A state such as "sold" is a condition on a link: `basket`
   is the logical entity, and "only baskets that have been sold" is the condition.

The change is delivered in three phases:

| Phase | Covers |
| --- | --- |
| 1 | Data model and data structures: the catalog YAML, its schema and validator models, the snapshot and its indexes, and build validation (section 4) |
| 2 | Service endpoints and their contracts: request and response contracts, path search and the skill's API reference (section 5) |
| 3 | AKG schema (section 6) |

## 4. Phase 1: data model and data structures

### 4.1 The entity link

| Field | Required | Meaning |
| --- | --- | --- |
| `entity_link_id` | yes | Sequence number, unique within the catalog, authored in the YAML (4.3). |
| `relation` | yes | One statement of how the entities relate, in active voice with an action verb. |
| `condition` | no | Free text, in business terms: when the claims hold. Absent means they hold unconditionally. |
| `dataset_ids` | no | Datasets where this link can be found. A pointer to help discovery: the claims and condition don't depend on which dataset is used. Absent means none are named. |
| `multiplicity` | yes | Read from `endpoints[0]` to `endpoints[1]`; `unknown` allowed. |
| `match_existence` | yes | Two values, one per endpoint in endpoint order; `unknown` allowed. |

A link records no provenance (who wrote or reviewed it) in this release.

**Direction comes from endpoint order.** Endpoints are written in ascending order of logical entity
ID (`graph-model.md` 3.10), and claims are read from `endpoints[0]` to `endpoints[1]`. The relation
text may name either endpoint as its grammatical subject; the claims always follow endpoint order. In
a self pair, `endpoints[0]` is the subject of the relation.

The catalog shape is shown in A.3.

### 4.2 Conditions

A condition is written in business terms, not as a predicate on one table's columns, because it
belongs to the link and not to any dataset. The agent maps it onto the columns of whichever dataset
it uses (A.4).

| Kind | Meaning |
| --- | --- |
| None | The claims always hold (`condition` omitted) |
| Point in time | The claims hold at any one instant, not across history |
| Subset or state | The claims hold for instances in a given state, or another subset |
| Population | Match existence holds for a subset of one entity |

"Point in time" is separate from "subset or state" because it takes a parameter: a current-version
filter gives one instant, while the condition says the claims hold at every instant, which a
historical query needs.

### 4.3 Link identity

`entity_link_id` is a sequence number written in the YAML, not assigned at build time.

- **One place assigns it.** A build reads exactly one cross-entity relationship collection file
  (`resources/schema/intermediary-directory.schema.json`; `product/functional.md` 2.2.2), so the
  next number is one more than the largest in that file. The graph is immutable and maps every
  object from YAML fields, so no service or counter is needed.
- **Collisions are rejected.** If two authors or pre-processing runs pick the same number on
  separate branches, build validation rejects the duplicate.
- **Stable across builds.** The number is authored, not derived from a link's position, so adding
  or removing a link never renumbers others, and AKGs and path results can cite it.
- **Never reused.** A deleted link's number is not given to a new link, so an earlier citation never
  points to a different statement.

### 4.4 Snapshot and indexes

- The cross-entity relationship index maps each unordered pair to its list of links, and each
  `entity_link_id` to its link.
- The index exposes the number of entity links as well as the number of pairs.

### 4.5 Build validation

- Every link has `entity_link_id`, `relation`, `multiplicity` and `match_existence`.
- `entity_link_id` values are unique across the catalog.
- Relations are distinct within a pair, and a pair appears once.
- Each `dataset_ids` entry names an existing dataset that holds entity definitions of both
  endpoints.

### 4.6 Pre-processing implied knowledge

Knowledge that the graph infers today becomes an input to authoring, not a graph feature. A
pre-processing step outside graph build proposes candidate links, for example from pairs of
entities that share a dataset and from their definitions' flags. A person reviews each candidate,
writes its relation, condition and claims, and adds it to the YAML. Only reviewed links are built.

### 4.7 Phase 1 artifacts

- `project_metadata/product/graph-model.md` 3.10–3.17
- `resources/schema/intermediary.schema.json` and its validator models
- `src/data_ontology_graph/model/entity_relationship.py` and the snapshot that builds its index
- Build validation
- `tests/fixtures/*`: stated links for every pair that is linked today only by inference
  (`lending` and `open_accessor` have none stated), and the model and validation tests

## 5. Phase 2: service endpoints

### 5.1 Behaviour

- **Only stated links.** `get_entity_links` and `find_paths` use only stated links. Entities that
  merely share a dataset are not linked. They remain reachable physically through
  `get_dataset_edges` and `get_entity_definitions`, which are unchanged.
- **Responses list links, not merged claims.** `get_entity_links` returns, for each related
  entity, the links that pass the filters, each with its `entity_link_id`, `relation`, `condition`,
  claims and `dataset_ids`.
- **Filters test each link's own claims**, read in the direction of travel (mirrored when travelling
  from `endpoints[1]`). A link passes when its claims pass, and only passing links are listed, so
  the caller sees exactly which statement matched.
- **`find_paths` results are identified and counted by their ordered entities.** A result is one
  route through logical entities. Each step lists every link between those two entities that passes
  the filters, and the agent chooses among them from their relation and condition. Several links at
  a step don't create extra results, so `total`, `limit`, ranking, tie groups and cursors count
  routes (A.5). A route is kept when every step has at least one passing link. With the `converging`
  order, which spans steps, a step lists only links that fit some converging ordering of the whole
  route.
- `snapshot_info` reports the number of entity links.

### 5.2 Removed

- **Inferred links:** pivots, the `EntityLinks` structure that infers links from shared datasets,
  the claim calculation for entity links (`step_multiplicity`, `step_match_existence`), and
  `link_kinds`. The calculation for relationships between definitions of one entity
  (`graph-model.md` 3.2, 3.3) stays.
- **Restatement exclusion:** `exclude_restatements` and its entry in `relaxations`, with no
  replacement.
  - The rule removes duplicate routes that inference creates. Every pair of entities on one table
    is linked, so a wide table makes a clique whose two-step routes all read one row (A.6.2).
    Stated links don't form cliques automatically.
  - Dropping a restating path is safe only if the shorter path is returned instead. Under stated
    links that is never guaranteed, because the shorter link exists only if it is stated (A.6.3).
  - The rule is about rows and needs dataset pivots. `dataset_ids` only says where a link can be
    found, so it can't support the rule. Whether two joins collapse onto the same rows is decided
    when the agent chooses datasets and writes SQL, in the physical layer.
  - The meaning the rule gives self joins today (the manager's site rather than the employee's own)
    is carried by stated links and applied by the agent when it writes the self join (A.6.4).

### 5.3 Phase 2 artifacts

- `project_metadata/product/graph-navigation.md` (entity links, path and link filters)
- `project_metadata/system_design/functional.md` 2.3.1, 2.3.6, 2.3.7, 2.3.12, 2.4.8;
  `non_functional.md` 1.5
- `src/data_ontology_graph/query/entity_paths.py`, `src/data_ontology_graph/model/derivation.py`
  (entity-link functions only), `src/data_ontology_graph/service/contracts.py`,
  `src/data_ontology_graph/service/read.py`, `src/data_ontology_graph/rpc/`
- `skills/query-graph-api/` (SKILL.md workflow steps that call these endpoints, and
  `references/graph-api.md`)
- Response fixtures (`tests/fixtures/*/responses.jsonl`) and the entity link and path tests

## 6. Phase 3: AKG schema

The AKG's `logical` layer records entity links (`system_design/functional.md` 2.6.1). Phase 3
revises it to match the new entity link:

- Each logical link cites the `entity_link_id` it uses, so one statement is chosen when a pair has
  several.
- The link's `condition` is carried into the AKG, so the physical layer and SQL show how the
  condition was applied to the chosen dataset.
- Claims calculated from datasets are not recorded as logical link claims.

Phase 3 artifacts:

- `resources/schema/akg.schema.json` and its validator model, and the mirrored copy
  `skills/query-graph-api/references/akg.schema.json`
- `skills/query-graph-api/references/akg-format.md` and the AKG parts of `SKILL.md`
- `project_metadata/system_design/functional.md` 2.6.x and `product/graph-api-skill.md`
- AKG fixtures (`tests/fixtures/*/akg-*`) and the AKG contract tests
