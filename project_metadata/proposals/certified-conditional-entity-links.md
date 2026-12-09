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

Example. The logical rule is *each apple is contained in at most one sold basket*. A warehouse
table `apple_basket_hist` is an SCD Type 2 history: the same apple appears with two baskets at
different times, each row valid over `[valid_from, valid_to)`. Taken as a whole, the table is
`many:many`. As of any one instant, it follows `many:1`. If it also holds unsold baskets, it
follows the rule only for rows where the basket was sold. Today an agent is told the link is both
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

## 3. Proposed change

### 3.1 Principles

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

### 3.2 The entity link

| Field | Required | Meaning |
| --- | --- | --- |
| `entity_link_id` | yes | Stable unique ID, authored in the YAML: a short GUID or a monotonically increasing sequence number. Never reused or reassigned, so AKGs, path results and cursors can cite it across builds. |
| `relation` | yes | One statement of how the entities relate, in active voice with an action verb (as `graph-model.md` 3.11 already recommends for descriptions). |
| `condition` | no | Free text, in business terms: when the claims hold. Absent means they hold unconditionally. |
| `dataset_ids` | no | Datasets where this link can be found. A pointer to help discovery: the claims and condition don't depend on which dataset is used. Absent means none are named; datasets can still be found through their entity definitions. |
| `multiplicity` | yes | Read from `endpoints[0]` to `endpoints[1]`; `unknown` allowed. |
| `match_existence` | yes | Two values, one per endpoint in endpoint order; `unknown` allowed. |

**Direction comes from endpoint order.** Endpoints are written in ascending order of logical entity
ID (`graph-model.md` 3.10), and claims are read from `endpoints[0]` to `endpoints[1]`, as 3.14 and
3.15 already do. The relation text may name either endpoint as its grammatical subject; the claims
always follow endpoint order. A self pair keeps 3.14's rule: `endpoints[0]` is the subject of the
relation.

Illustrative catalog shape (the 3.11 example plus the apple example):

```yaml
entity_relationships:
- endpoints: [calendar_day, order]
  links:
  - entity_link_id: el_7Kq2
    relation: An order is placed on one calendar day.
    multiplicity: 1:many               # calendar_day → order
    match_existence: [optional, always] # calendar_day, order
    dataset_ids: [sales.fact_order]
  - entity_link_id: el_9Xm4
    relation: An order is shipped on one calendar day once it ships.
    condition: Only orders that have shipped.
    multiplicity: 1:many
    match_existence: [optional, optional]
    dataset_ids: [sales.fact_order, logistics.shipment]
- endpoints: [apple, sold_basket]
  links:
  - entity_link_id: el_3Pw8
    relation: An apple is sold in at most one basket.
    condition: At any one point in time.
    multiplicity: many:1               # apple → sold_basket
    match_existence: [optional, always]
    dataset_ids: [wh.apple_basket_hist]
```

### 3.3 Writing a condition

A condition is written in business terms, not as a predicate on one table's columns, because it
belongs to the link and not to any dataset. The agent maps it onto the columns of whichever dataset
it uses. For example, "at any one point in time" becomes `valid_from <= t AND t < valid_to` on an
SCD Type 2 table, or nothing at all on a current-state table.

These kinds cover the cases seen so far and can guide authors:

| Kind | Meaning | Example |
| --- | --- | --- |
| None | The claims always hold | (omit `condition`) |
| Point in time | The claims hold at any one instant, not across history | "At any one point in time." |
| Subset | The claims hold for a subset of the relationship or its instances | "Only for sold baskets." |
| Population | Match existence holds for a subset of one entity | "Only orders that have shipped." |

"Point in time" is separate from "subset" because it takes a parameter: a current-version filter
gives one instant, while the condition says the claims hold at every instant, which a historical
query needs.

### 3.4 Effects on the graph service

- **No inferred links.** `get_entity_links` and `find_paths` use only stated links. Entities that
  merely share a dataset are no longer linked. They can still be reached physically through
  `get_dataset_edges` and `get_entity_definitions`, which this proposal doesn't change.
- **Responses list links, not merged claims.** `get_entity_links` returns, for each related
  entity, the links that pass the filters, each with its `entity_link_id`, `relation`, `condition`,
  claims and `dataset_ids`. Calculated table claims are no longer reported on entity links.
- **Filters test each link's own claims**, read in the direction of travel (mirrored when travelling
  from `endpoints[1]`). A link passes when its claims pass, and only passing links are listed, so
  the caller sees exactly which statement matched. `link_kinds` is no longer needed.
- **Paths name their links.** Each step of a `find_paths` result names the `entity_link_id` it
  uses, so an agent knows which relation (placed vs shipped) and which condition apply.
- **Pivots and claim calculation for entity links are removed.** `step_multiplicity` and
  `step_match_existence` are no longer needed for entity links. The calculation for relationships
  between definitions of one entity (`graph-model.md` 3.2, 3.3) stays.
- **Build validation.** `entity_link_id` values are unique across the catalog. Each `dataset_ids`
  entry names an existing dataset that holds entity definitions of both endpoints. Relations are
  distinct within a pair.

### 3.5 Pre-processing implied knowledge

Knowledge that the graph infers today becomes an input to authoring, not a graph feature. A
pre-processing step outside graph build proposes candidate links, for example from pairs of
entities that share a dataset and from their definitions' flags. A person reviews each candidate,
writes its relation, condition and claims, and adds it to the YAML. Only reviewed links are built.

## 4. Decisions and open questions

### 4.1 Decided

| Topic | Decision |
| --- | --- |
| Migration | Not a constraint. This is internal development; fixtures, schemas, contracts and code can all change. |
| Free-text values | By design. Consumers are AI agents; structured fields with free-text `relation` and `condition` balance flexibility and complexity. No predicate language is planned. |
| Link identity | `entity_link_id`, a short GUID or monotonically increasing sequence number, authored in the YAML. |
| Direction | Taken from endpoint order: claims read from `endpoints[0]` to `endpoints[1]`. |
| Condition and datasets | Independent. `dataset_ids` says where the link can be found; the condition doesn't depend on it. |

### 4.2 Open

1. **Path counts multiply.** With several links per pair, the number of paths is the product of the
   link counts at each step. The result bounds, ranking and tie groups in
   `system_design/functional.md` 2.3.6–2.3.7 need revisiting. Options: enumerate paths over entity
   pairs and list the passing links at each step, or enumerate one path per combination of links.
2. **Provenance.** Should a link record whether it was written by hand or accepted from a
   pre-processing candidate, and who reviewed it?
3. **Roles such as sold vs unsold basket.** Are roles modelled as separate logical entities, as a
   condition on one link ("only for sold baskets"), or as role descriptions on definitions
   (`graph-model.md` 1.9)?
4. **ID form.** Short GUID or sequence number? A sequence number needs one place that assigns the
   next value; a GUID can be generated by any author or pre-processing run without coordination.

## 5. Affected artifacts (not changed by this proposal)

- `project_metadata/product/graph-model.md` 3.10–3.17
- `project_metadata/product/graph-navigation.md` (entity links, path and link filters)
- `project_metadata/system_design/functional.md` 2.3.1, 2.3.6, 2.3.7, 2.3.12; `non_functional.md` 1.5
- `resources/schema/intermediary.schema.json` (catalog) and `resources/schema/akg.schema.json` (AKG
  logical links), with their validator models
- `src/data_ontology_graph/model/entity_relationship.py`, `src/data_ontology_graph/model/derivation.py`,
  `src/data_ontology_graph/query/entity_paths.py`, `src/data_ontology_graph/service/contracts.py`,
  `src/data_ontology_graph/service/read.py`
- `skills/query-graph-api/` (SKILL.md and `references/graph-api.md`)
- `tests/fixtures/*` and the tests that cover entity links and paths
