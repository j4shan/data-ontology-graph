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
   contributes a rival claim; it is listed as a dataset the link applies to, under the link's
   condition.

### 3.2 The entity link

An entity link is structured, with free-form text values:

| Field | Required | Meaning |
| --- | --- | --- |
| `relation` | yes | One statement of how the entities relate, in active voice with an action verb (as `graph-model.md` 3.11 already recommends for descriptions). |
| `condition` | no | Free text: when the claims hold. Absent means they hold unconditionally. |
| `dataset_ids` | no | Datasets known to realize this link under `condition`. Absent means none are named; datasets can still be found through their entity definitions. |
| `multiplicity` | yes | Read in the link's reading direction; `unknown` allowed. |
| `match_existence` | yes | One value per endpoint; `unknown` allowed. |

Illustrative catalog shape (the 3.11 example plus the apple example):

```yaml
entity_relationships:
- endpoints: [calendar_day, order]
  links:
  - relation: An order is placed on one calendar day.
    subject: order
    multiplicity: many:1               # order → calendar_day
    match_existence: {order: always, calendar_day: optional}
    dataset_ids: [sales.fact_order]
  - relation: An order is shipped on one calendar day once it ships.
    subject: order
    condition: Only orders that have shipped have a ship date.
    multiplicity: many:1
    match_existence: {order: optional, calendar_day: optional}
    dataset_ids: [sales.fact_order]
- endpoints: [apple, sold_basket]
  links:
  - relation: An apple is sold in at most one basket.
    subject: apple
    condition: >-
      In a history table, holds for the rows valid at one point in time
      (valid_from <= t < valid_to); only rows whose basket was sold.
    multiplicity: many:1
    match_existence: {apple: optional, sold_basket: always}
    dataset_ids: [wh.apple_basket_hist]
```

`subject` and the per-endpoint form of `match_existence` address review notes 4.2 below. They are
not part of the core proposal.

### 3.3 Writing a condition

`condition` is free text, but these kinds cover the cases seen so far and can guide authors:

| Kind | Meaning | Example |
| --- | --- | --- |
| None | The claims hold on all rows | (omit `condition`) |
| Row filter | The claims hold on rows that pass a fixed predicate | "only rows with `basket_status = 'sold'`"; "only `is_current = true`" |
| As of | The claims hold within each point-in-time slice | "rows valid at one instant: `valid_from <= t < valid_to`" |
| Population | Match existence holds for a subset of one entity | "only orders that have shipped" |

"As of" is a separate kind from "row filter" because it takes a parameter: `is_current = true`
gives one slice, while an as-of condition says the claims hold for every `t`, which a historical
query needs.

### 3.4 Effects on the graph service

- **No inferred links.** `get_entity_links` and `find_paths` use only stated links. Entities that
  merely share a dataset are no longer linked. They can still be reached physically through
  `get_dataset_edges` and `get_entity_definitions`, which this proposal doesn't change.
- **Responses list links, not merged claims.** `get_entity_links` returns, for each related
  entity, the links that pass the filters, each with its ID, `relation`, `condition`, claims and
  `dataset_ids`. Calculated table claims are no longer reported on entity links.
- **Filters test each link's own claims.** A link passes when its claims pass, and only passing
  links are listed, so the caller sees exactly which statement matched. `link_kinds` is no longer
  needed.
- **Paths name their links.** Each step of a `find_paths` result names the link it uses, so an
  agent knows which relation (placed vs shipped) and which condition apply.
- **Pivots and claim calculation for entity links are removed.** `step_multiplicity` and
  `step_match_existence` are no longer needed for entity links. The calculation for relationships
  between definitions of one entity (`graph-model.md` 3.2, 3.3) stays.
- **Build validation.** Each `dataset_ids` entry must name an existing dataset that holds entity
  definitions of both endpoints. Relations must be distinct within a pair.

### 3.5 Pre-processing implied knowledge

Knowledge that the graph infers today becomes an input to authoring, not a graph feature. A
pre-processing step outside graph build proposes candidate links, for example from pairs of
entities that share a dataset and from their definitions' flags. A person reviews each candidate,
writes its relation, condition and claims, and adds it to the YAML. Only reviewed links are built.

## 4. Review notes and open questions

1. **Link identity.** Several links per pair need a stable ID that AKGs, path results and cursors
   can cite. Today there is one `relationship_id` per pair, and `graph-model.md` 3.11 rules out a
   per-description identity. Options: a hash of pair and relation text (changes when the text is
   edited), or an authored ID.
2. **Reading direction.** A statement in active voice has a subject, and claims must be read from
   it. Should each link name its `subject` (as sketched), or should claims always be read from
   `endpoints[0]` with the relation text written to match? Self pairs already need a subject.
3. **Conditions that depend on the dataset.** "As of valid time" applies to any history table, but
   "`basket_status = 'sold'`" names one table's columns. If one link lists two datasets with
   different conditions, a single `condition` is ambiguous. Options: require a separate link per
   condition, or let each `dataset_ids` entry carry its own condition.
4. **Free-text conditions can't be run.** An agent can read a condition but can't apply it to SQL
   reliably, and neither the build nor the validator can check it. Should a later version add an
   optional structured form (as-of columns, current-flag column, SQL predicate) next to the text?
   Should the planned quality validator (`product/quality-validator.md`) check conditions?
5. **Path counts multiply.** With several links per pair, the number of paths is the product of the
   link counts at each step. The result bounds, ranking and tie groups in
   `system_design/functional.md` 2.3.6–2.3.7 need revisiting.
6. **Migration.** `tests/fixtures/lending` and `tests/fixtures/open_accessor` have no stated
   relationships, so every entity link in them is inferred today and none would remain. Their
   links must be pre-processed into stated YAML first. Who runs the pre-processing, and who certifies
   its output?
7. **Provenance.** Should a link record whether it was written by hand or accepted from a
   pre-processing candidate, and who reviewed it?
8. **Roles such as sold vs unsold basket.** Are roles modelled as separate logical entities, as
   separate links with conditions, or as role descriptions on definitions (`graph-model.md` 1.9)?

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
