# Design proposal: certified, conditional entity links

**Status:** draft for review. This is a proposal, not a requirement. Requirements stay in
`project_metadata/product/`, and nothing here takes effect until they are changed there.

**Scope:** entity links between two logical entities (including a self pair) and their claims,
multiplicity and match existence. Relationships between two definitions of the *same* logical
entity (`product/graph-model.md` 3.1–3.5) and dataset-level discovery are out of scope.

## 1. Problem statement

Entity links are meant to carry logical-layer knowledge: how business entities relate,
independently of any table. Today they don't, for four reasons.

1. **The layers are mixed.** The graph service builds entity-link claims by lifting each
   dataset's `unique`, `total` and `conforms` flags up to the logical layer. Those flags describe
   how one table's rows were built, not a business rule.
2. **Disagreements are hidden, not resolved.** Stated and calculated claims are returned together
   as a union. A claim filter passes a link if any one source passes, and nothing records which
   source that was.
3. **Whether a table follows the rule depends on a condition, and that condition is never
   recorded.** A dataset often follows the logical rule only as of a point in time, for its
   current version, or for a subset of rows. Neither the catalog flags nor the stated relationship
   can express that.
4. **One claim set covers every way a pair relates.** A pair may have several descriptions, but
   only one multiplicity and one match existence cover all of them, so claims that differ by
   description are lost.

Example. The logical rule is *an apple is contained in at most one basket once the basket is
sold*. A warehouse table `apple_basket_hist` is an SCD Type 2 history: the same apple appears with
two baskets at different times, each row valid over `[valid_from, valid_to)`, because it was moved
between unsold baskets before one was sold. Taken as a whole, the table is `many:many`. It follows
`many:1` at any one instant, and across history only for rows whose basket was sold. Today an agent is told the link is both
`many:1` (stated) and `many:many` (table), passes a to-one filter through the stated value, is sent
to `apple_basket_hist` as the realizing dataset, and joins on `apple_id` with no date or status
filter. A join on the natural key alone returns every version of the row and over-counts.

## 2. Evidence

### 2.1 Current requirements

| Source | What it says |
| --- | --- |
| `product/graph-model.md` 3.11 | A cross-entity relationship has a list of descriptions, "one for each way the logical entities relate", each with an action verb and reading direction. "There is no separate verb or per-description identity." Example: `order`–`calendar_day`, "placed on" and "shipped on … once it ships". |
| `product/graph-model.md` 3.14, 3.15 | One multiplicity and one pair of match existence values per relationship, "covering all descriptions together". In the 3.11 example, "placed on" is `always` for every order but "shipped on" is `optional`, so one value can't state both. |
| `product/graph-model.md` 3.16, 3.17 | An entity link has, *on each common dataset*, claims calculated from the two definitions' flags. Derived and stated claims "each keep their own value". |
| `product/graph-navigation.md` | An entity link joins two entities with definitions on a common dataset (inferred) or a stated relationship (stated). Cross-entity relationships never filter dataset-level discovery. |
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

### 2.3 Reproduction on a committed fixture

Catalog: `tests/fixtures/stated_relationships/catalog.yaml`.

- Stated: `[click_identity, hashed_id_identity]`, `many:1`, `match_existence: [always, optional]`
  ("A click is identified by the hashed ID of the viewer who clicked.").
- Dataset `stated:ads.fact_click`: `click_id` → click (`unique: true`, `total: true`,
  `entity_universe: complete`); `hashed_id` → hashed_id (`unique: false`, `total: false`).

`EntityLinks.options("click_identity", "hashed_id_identity")` returns:

```
Pivot(node_id='stated:ads.fact_click', source_columns=('click_id',), target_columns=('hashed_id',),
      multiplicity=many:1, match_existence=optional)
Pivot(node_id=None, source_columns=(), target_columns=(),
      multiplicity=many:1, match_existence=always)
```

`get_entity_links(identity_id="click_identity", ...)` lists click → hashed_id in all four cases:

| `link_kinds` | `match_existence` filter | Listed | Source that passed |
| --- | --- | --- | --- |
| all | `[always]` | yes | stated |
| all | `[optional]` | yes | dataset |
| stated | `[always]` | yes | stated |
| stated | `[optional]` | yes | dataset, though the caller asked for stated links |

Two filters that exclude each other both return the same link, and the caller can't tell which
source was used.

### 2.4 External grounding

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
   entities relate, with its own claims and condition. This replaces one claim set per pair
   covering all descriptions.
2. **Entity links are certified knowledge only.** The graph never infers an entity link from
   datasets. Every entity link is stated in the catalog YAML. Knowledge implied by datasets, such as
   two entities appearing on one table, is pre-processed into stated YAML and reviewed before it
   enters the graph.
3. **Information flows down.** An entity link's claims are authoritative. A dataset never
   contributes a rival claim.
4. **Structured fields, free-text values.** The consumers are AI agents, which read text well. Each
   link has a fixed set of fields, so it can be filtered, cited and validated, but the relation and
   condition are free text, so authors can capture realistic business meaning without a predicate
   language. This balances flexibility against schema complexity.
5. **States are conditions, not entities.** A state such as "sold" is a condition on a link: `basket`
   is the logical entity, and "only baskets that have been sold" is the condition.

The change is delivered in two phases. **Phase 1** changes the data model and data structures: the
catalog YAML, its schema and validator models, the snapshot and its indexes, and build validation.
**Phase 2** refactors the service endpoints and the consumer contracts that describe them: request
and response contracts, path search and the skill's API reference. **Phase 3** revises the AKG
schema.

## 4. Phase 1: data model and data structures

### 4.1 The entity link

| Field | Required | Meaning |
| --- | --- | --- |
| `entity_link_id` | yes | Sequence number, unique within the catalog, authored in the YAML (4.3). |
| `relation` | yes | One statement of how the entities relate, in active voice with an action verb (as `graph-model.md` 3.11 already recommends for descriptions). |
| `condition` | no | Free text, in business terms: when the claims hold. Absent means they hold unconditionally. |
| `dataset_ids` | no | Datasets where this link can be found. A pointer to help discovery: the claims and condition don't depend on which dataset is used. Absent means none are named. |
| `multiplicity` | yes | Read from `endpoints[0]` to `endpoints[1]`; `unknown` allowed. |
| `match_existence` | yes | Two values, one per endpoint in endpoint order; `unknown` allowed. |

**Direction comes from endpoint order.** Endpoints are written in ascending order of logical entity
ID (`graph-model.md` 3.10), and claims are read from `endpoints[0]` to `endpoints[1]`, as 3.14 and
3.15 already do. The relation text may name either endpoint as its grammatical subject; the claims
always follow endpoint order. A self pair keeps 3.14's rule: `endpoints[0]` is the subject of the
relation.

Illustrative catalog shape:

```yaml
entity_relationships:
- endpoints: [calendar_day, order]
  links:
  - entity_link_id: 1
    relation: An order is placed on one calendar day.
    multiplicity: 1:many               # calendar_day → order
    match_existence: [optional, always] # calendar_day, order
    dataset_ids: [sales.fact_order]
  - entity_link_id: 2
    relation: An order is shipped on one calendar day once it ships.
    condition: Only orders that have shipped.
    multiplicity: 1:many
    match_existence: [optional, optional]
    dataset_ids: [sales.fact_order, logistics.shipment]
- endpoints: [apple, basket]
  links:
  - entity_link_id: 3
    relation: An apple is sold in one basket.
    condition: Only baskets that have been sold.
    multiplicity: many:1               # apple → basket
    match_existence: [optional, always]
    dataset_ids: [wh.apple_basket_hist, sales.basket_sale_item]
  - entity_link_id: 4
    relation: An apple is held in one basket.
    condition: At any one point in time.
    multiplicity: many:1
    match_existence: [optional, optional]
    dataset_ids: [wh.apple_basket_hist]
```

The apple pair carries two links with different conditions. "Sold" is a condition on the `basket`
entity, not a separate `sold_basket` entity.

### 4.2 Writing a condition

A condition is written in business terms, not as a predicate on one table's columns, because it
belongs to the link and not to any dataset. The agent maps it onto the columns of whichever dataset
it uses. For example, "at any one point in time" becomes `valid_from <= t AND t < valid_to` on an
SCD Type 2 table, or nothing at all on a current-state table.

| Kind | Meaning | Example |
| --- | --- | --- |
| None | The claims always hold | (omit `condition`) |
| Point in time | The claims hold at any one instant, not across history | "At any one point in time." |
| Subset or state | The claims hold for instances in a given state, or another subset | "Only baskets that have been sold." |
| Population | Match existence holds for a subset of one entity | "Only orders that have shipped." |

"Point in time" is separate from "subset or state" because it takes a parameter: a current-version
filter gives one instant, while the condition says the claims hold at every instant, which a
historical query needs.

### 4.3 Link identity

`entity_link_id` is a sequence number written in the YAML, not assigned at build time.

- **One place assigns it.** A build reads exactly one cross-entity relationship collection file
  (`resources/schema/intermediary-directory.schema.json`; `product/functional.md` 2.2.2), so the
  next number is one more than the largest in that file. The graph is immutable and maps every
  object from YAML fields, so no service or counter is needed.
- **Collisions are caught.** If two authors or pre-processing runs pick the same number on separate
  branches, build validation rejects the duplicate, and a merge of the file usually shows it first.
- **Not assigned by position.** Numbering links by their position at build time would renumber them
  whenever a link is added or removed. Authoring the number keeps it stable across builds, so AKGs
  and path results can cite it.
- **Not reused.** A deleted link's number is not given to a new link, so an earlier citation never
  points to a different statement.

### 4.4 Snapshot and indexes

- The cross-entity relationship index maps each unordered pair to its list of links, and each
  `entity_link_id` to its link.
- The index exposes the number of entity links as well as the number of pairs. Reporting it in
  `snapshot_info` (today `entity_relationship_count`, which counts pairs) is a contract change and
  belongs to phase 2.
- The structures that infer entity links from datasets are not part of the published knowledge.
  They are removed from the query layer in phase 2 (5.2).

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
- `tests/fixtures/*`: stated links added for every pair that is linked today only by inference
  (`lending` and `open_accessor` have none stated), and the model and validation tests

## 5. Phase 2: service endpoints

### 5.1 Behaviour

- **No inferred links.** `get_entity_links` and `find_paths` use only stated links. Entities that
  merely share a dataset are no longer linked. They can still be reached physically through
  `get_dataset_edges` and `get_entity_definitions`, which this proposal doesn't change.
- **Responses list links, not merged claims.** `get_entity_links` returns, for each related
  entity, the links that pass the filters, each with its `entity_link_id`, `relation`, `condition`,
  claims and `dataset_ids`. Calculated table claims are no longer reported on entity links.
- **Filters test each link's own claims**, read in the direction of travel (mirrored when travelling
  from `endpoints[1]`). A link passes when its claims pass, and only passing links are listed, so
  the caller sees exactly which statement matched. `link_kinds` is no longer needed.
- **`find_paths` results are identified and counted by their ordered entities.** A result is one
  route through logical entities. Each step lists every link between those two entities that passes
  the filters, and the agent chooses among them from their relation and condition. Several links at
  a step don't create extra results, so `total`, `limit`, ranking, tie groups and cursors count
  routes, as today (`system_design/functional.md` 2.3.6). A route is kept when every step has at
  least one passing link. With the `converging` order, which spans steps, a step lists only links
  that fit some converging ordering of the whole route.

### 5.2 Removed

- Pivots, the `EntityLinks` structure that infers links from shared datasets, and the claim
  calculation for entity links (`step_multiplicity`, `step_match_existence`). The calculation for
  relationships between definitions of one entity (`graph-model.md` 3.2, 3.3) stays.
- Restatement exclusion (`exclude_restatements`), pending the open question in 7.2.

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

- Each logical link cites the `entity_link_id` it uses, so one statement (for example "placed on" or
  "shipped on") is chosen when a pair has several.
- The link's `condition` is carried into the AKG, so the agent's physical layer and SQL show how the
  condition was applied to the chosen dataset.
- Claims calculated from datasets are no longer recorded as logical link claims.

Phase 3 artifacts:

- `resources/schema/akg.schema.json` and its validator model, and the mirrored copy
  `skills/query-graph-api/references/akg.schema.json`
- `skills/query-graph-api/references/akg-format.md` and the AKG parts of `SKILL.md`
- `project_metadata/system_design/functional.md` 2.6.x and `product/graph-api-skill.md`
- AKG fixtures (`tests/fixtures/*/akg-*`) and the AKG contract tests

## 7. Decisions and open questions

### 7.1 Decided

| Topic | Decision |
| --- | --- |
| Migration | Not a constraint. This is internal development; fixtures, schemas, contracts and code can all change. |
| Free-text values | By design. Consumers are AI agents; structured fields with free-text `relation` and `condition` balance flexibility and complexity. No predicate language is planned. |
| Link identity | `entity_link_id`, a sequence number authored in the single cross-entity relationship file, unique and never reused (4.3). |
| Direction | Taken from endpoint order: claims read from `endpoints[0]` to `endpoints[1]`. |
| Condition and datasets | Independent. `dataset_ids` says where the link can be found; the condition doesn't depend on it. |
| Link count | Growth in the number of links as entities are added, up to quadratic in the number of entities, is acceptable. |
| Provenance | Not recorded in the current release. |
| States and roles | A state such as "sold" is a condition on a link, not a separate logical entity. |
| `find_paths` results | Identified and counted by their ordered entities; each step lists its passing links (5.1). |
| Phasing | Phase 1: data model and data structures. Phase 2: service endpoints and their contracts. Phase 3: AKG schema. |

### 7.2 Open

Each open question states a recommended answer and its reasoning.

1. **Restatement exclusion in `find_paths`.** Today `exclude_restatements` (default on) drops a path
   whose consecutive steps meet on the same entity definition of one dataset, because that path
   covers the same records as a shorter one.

   **Recommendation:** remove it in phase 2, with its entry in `relaxations`, and add no
   replacement.

   **Reasoning:**
   - The rule is about rows, so it needs dataset pivots. `dataset_ids` only says where a link can be
     found, so it can't support the rule.
   - In the logical layer, a two-step route has a shorter equivalent only when a direct link exists,
     and that direct route already ranks first because fewer links rank first.
   - Whether two joins collapse onto the same rows is decided when the agent chooses datasets and
     writes SQL, which belongs to the physical layer.
