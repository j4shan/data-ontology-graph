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
   is the logical entity, and "the basket has been sold" is the condition.

The change is delivered in three phases:

| Phase | Covers |
| --- | --- |
| 1 | Data model and data structures: the catalog YAML, its schema and validator models, the snapshot and its indexes, and build validation (section 4) |
| 2 | Service endpoints and their contracts: request and response contracts, path search and the skill's API reference (section 5) |
| 3 | AKG schema (section 6) |

## 4. Phase 1: data model and data structures

### 4.1 The entity link

A cross-entity relationship names its pair once, by the two `identity_id`s in `endpoints` (ascending,
`graph-model.md` 3.10), and lists its links:

| Field | Required | Meaning |
| --- | --- | --- |
| `entity_link_id` | — | Snapshot-local ID assigned at build, not authored (4.3). |
| `relation` | yes | A verb phrase with an action verb, read from subject to object, such as `is placed on`. It states no quantity: cardinality is only in the claims. |
| `reverse` | no | `false` (default): `endpoints[0]` is the subject. `true`: `endpoints[1]` is the subject. Not allowed on a self pair. |
| `condition` | no | A clause in business terms, read after "when", such as `the order has shipped`. Absent means the claims hold unconditionally. |
| `multiplicity` | yes | Read from subject to object; `unknown` allowed. |
| `match_existence` | yes | Two values, `[subject, object]`; `unknown` allowed. |
| `labels` | for a self pair | Two short free-text labels in endpoint order, naming what each endpoint is in this link, such as `[reporting employee, manager]`. Optional when the endpoints differ. |
| `pivots` | no | Stated datasets that realize the link, definitions in endpoint order (4.1.2). Absent means none are named. |

A link reads as one sentence: ⟨subject⟩ ⟨relation⟩ ⟨object⟩ [when ⟨condition⟩], for example "order
is placed on calendar_day" or "order is shipped on calendar_day when the order has shipped".
Everything the author writes about the sentence (`relation`, `multiplicity`, `match_existence`)
reads in the sentence's direction, so the phrase and the claims can't point opposite ways. Fields
that describe the endpoints (`labels`, `pivots`) follow endpoint order. The build normalizes the
claims to endpoint order, mirroring them when `reverse` is `true`.

A link records no provenance (who wrote or reviewed it) in this release. The catalog shape is shown
in A.3; the two layers are drawn in A.7.

#### 4.1.1 Readings

After normalization, every link has two readings: **forward**, from `endpoints[0]` to
`endpoints[1]`, and **reverse**, with the claims mirrored. A response shows the relation in the
direction travelled, marked as reversed when travel runs from object to subject.

- When the endpoints differ, the entity a traversal starts from selects the reading.
- In a self pair both readings start from the same entity, so the entity can't select one. The
  labels name the readings instead: forward goes from `labels[0]` to `labels[1]` ("reporting
  employee reports to manager"), and reverse goes back. `reverse` would only swap the labels, so it
  is not allowed on a self pair, and each self link has one form. This makes the endpoints positions that work
  like role names in an ER model.

A link with its labels is complete in the logical layer. It can be read, filtered and traversed
without any dataset; pivots add where it is realized, but nothing in the logical layer depends on
them.

#### 4.1.2 Pivots

A pivot is a stated, reviewed realization of the link on one dataset. It names the dataset and, for
each endpoint in endpoint order, the entity definition that plays it, by that definition's
`dataset_columns`:

```yaml
pivots:
- node_id: hr.employee
  definitions: [[emp_id], [manager_id]]   # endpoints[0] is emp_id, endpoints[1] is manager_id
```

A definition is named by its natural key, `(node_id, identity_id, dataset_columns)`, with the
`identity_id` taken from the endpoint, because a definition's snapshot-local ID doesn't exist until
the build assigns it (`system_design/functional.md` 3.6.1) and no build depends on an earlier one
(1.16). A pivot fixes which column plays which endpoint. That matters for a self pair and for a
dataset with several definitions of one entity, such as an order date and a ship date (A.3). The
claims and condition belong to the link and don't depend on which pivot is used.

### 4.2 Conditions

A condition is a clause read after "when", written in business terms, not as a predicate on one
table's columns, because it belongs to the link and not to any dataset. The agent maps it onto the columns of whichever dataset
it uses (A.4).

| Kind | Meaning |
| --- | --- |
| None | The claims always hold (`condition` omitted) |
| Point in time | The claims hold at any one instant, not across history |
| Subset or state | The claims hold for instances in a given state, or another subset of either entity |

"Point in time" is separate from "subset or state" because it takes a parameter: a current-version
filter gives one instant, while the condition says the claims hold at every instant, which a
historical query needs.

### 4.3 Snapshot-local IDs

The build assigns integer IDs to logical entities and entity links. Both are unique within the
snapshot, valid only in it (`system_design/functional.md` 3.6.2), and depend on no prior snapshot
(1.16): a rebuild may renumber them.

| ID | Assigned | Exposed |
| --- | --- | --- |
| `entity_id` | Ordinals 1…n in ascending `identity_id` order, so integer order matches `identity_id` order (3.6.2) | No. Requests, responses and AKGs use the authored `identity_id`, which is the same in every build. |
| `entity_link_id` | Ordinals 1…n in YAML document order | Yes, as `L<n>`, in the form of the other snapshot-local IDs (3.6.1). Citations such as AKG logical links are read against the snapshot version recorded with them. |

Entity definitions keep their existing snapshot-local ordinals (`D<n>`, 3.6.1).

### 4.4 In-memory model and snapshot files

The model is normalized: objects refer to each other by integer ID, and response formats are
built from it by lookup.

- **Entities:** one row per `entity_id`, holding `identity_id`, name and the other registry fields.
  The snapshot persists the `identity_id` → `entity_id` map. The service resolves each request's
  `identity_id` through it once, and works on integers from then on.
- **Links:** one row per `entity_link_id`, holding the two endpoint `entity_id`s, the `reverse`
  flag, claim values as enum codes normalized to endpoint order, and `relation`, `condition` and
  `labels` as references into a shared string table.
- **Pivots:** a pair of definition ordinals per pivot, endpoints in order. The `node_id` is not
  stored, because both definitions belong to one dataset.
- **Indexes:** each unordered pair of `entity_id`s to its links; each `entity_id` to its links, for
  traversal; each `entity_link_id` to its link. The index exposes the number of links and of pairs.
- **Storage:** references are packed integer columns, not one object per value.
- **Snapshot files:** the persisted cross-entity relationship file (`system_design/functional.md`
  3.4.3) holds the entity rows with their IDs and the links in this normalized form.
- **Responses:** hydrated by lookup, turning `entity_id` into `identity_id` and name, and definition
  ordinals into `D<n>`, `node_id` and columns.

### 4.5 Build validation

All rules are checked at build time from the YAML alone. No key they use is persisted.

- A pair appears once, and its `links` list is not empty.
- Every link has a non-blank `relation`, `multiplicity` and `match_existence`.
- No two links in a pair have the same (`relation`, `reverse`, `condition`), with an absent condition
  as its own value, text compared after trimming and collapsing whitespace, case kept. Duplicates
  are rejected, not merged, and the build report names the pair, the key and each link's position
  in the document, so conflicting claims are never hidden (`product/non_functional.md` 2.5).
- A self-pair link has two labels, both non-blank and different from each other, and no
  `reverse: true`. Labels on any link, when given, are two non-blank values.
- Each pivot names an existing dataset, and for each endpoint an existing definition of that
  endpoint's entity on it with exactly those `dataset_columns`. In a self pair the two definitions
  differ. Pivots are distinct within a link.

### 4.6 Pre-processing implied knowledge

Knowledge that the graph infers today becomes an input to authoring, not a graph feature. A
pre-processing step outside graph build proposes candidate links, for example from pairs of
entities that share a dataset and from their definitions' flags. A person reviews each candidate,
writes its relation, condition and claims, and adds it to the YAML. Only reviewed links are built.

### 4.7 Phase 1 artifacts

- `project_metadata/product/graph-model.md` 3.10–3.17
- `resources/schema/intermediary.schema.json` and its validator models
- `src/data_ontology_graph/model/entity_relationship.py`, the snapshot that builds its index, and the
  persisted snapshot files (`system_design/functional.md` 3.4.3)
- Build validation
- `tests/fixtures/*`: stated links for the business relationships each fixture needs, reviewed as in
  4.6 (`lending` and `open_accessor` have none stated today), and the model and validation tests

## 5. Phase 2: service endpoints

### 5.1 Behaviour

- **Only stated links.** `get_entity_links` and `find_paths` use only stated links. Entities that
  merely share a dataset are not linked. They remain reachable physically through
  `get_dataset_edges` and `get_entity_definitions`, which are unchanged.
- **Responses list links, not merged claims.** `get_entity_links` returns, for each related
  entity, the links that pass the filters, each with its `entity_link_id`, `relation`, `condition`,
  `labels`, claims and pivots (hydrated to `node_id`, definition IDs and columns).
- **Filters test each link's own claims, per reading** (4.1.1). When the endpoints differ, the
  start entity selects the reading. A self-pair link passes when either reading passes. Each listed
  link states the reading that passed, `forward` or `reverse`, with its labels, and a self-pair link
  whose readings both pass lists both. Only passing links are listed, so the caller sees exactly
  which statement and which reading matched.
- **`find_paths` results are identified and counted by their ordered entities.** A result is one
  route through logical entities. Each step lists every link between those two entities that passes
  the filters, with the reading that passed, and the agent chooses among them from their relation,
  labels and condition. Several links at
  a step don't create extra results, so `total`, `limit`, ranking, tie groups and cursors count
  routes (A.5). A route is kept when every step has at least one passing link. With the `converging`
  order, which spans steps, a step lists only links that fit some converging ordering of the whole
  route.
- `snapshot_info` reports the number of entity links.

### 5.2 Removed

- **Inferred links:** inferred pivots (built from any two definitions on a shared dataset, as
  opposed to the stated pivots of 4.1.2), the `EntityLinks` structure that infers links from shared datasets,
  the claim calculation for entity links (`step_multiplicity`, `step_match_existence`), and
  `link_kinds` with its entry in `relaxations`. The calculation for relationships between definitions of one entity
  (`graph-model.md` 3.2, 3.3) stays.
- **Restatement exclusion:** `exclude_restatements` and its entry in `relaxations`, with no
  replacement.
  - The rule removes duplicate routes that inference creates. Every pair of entities on one table
    is linked, so a wide table makes a clique whose two-step routes all read one row (A.6.2).
    Stated links don't form cliques automatically.
  - Dropping a restating path is safe only if the shorter path is returned instead. Under stated
    links that is never guaranteed, because the shorter link exists only if it is stated (A.6.3).
  - The rule is about rows. Path search works in the logical layer, which needs no dataset (4.1.1),
    and pivots are optional, so a rule that needs them can't be part of it. Whether two joins
    collapse onto the same rows is decided when the agent chooses pivots or datasets and writes SQL,
    in the physical layer.
  - The meaning the rule gives self joins today (the manager's site rather than the employee's own)
    is carried by stated links and applied by the agent when it writes the self join (A.6.4).

### 5.3 Phase 2 artifacts

- `project_metadata/product/graph-navigation.md` (entity links, path and link filters, and the self
  link "through two of its entity definitions on one dataset")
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

- Each logical link cites the `entity_link_id` it uses and its reading, so one statement and one
  direction are chosen when a pair has several links or is a self pair.
- When the agent joins through a stated pivot, the physical layer cites that pivot's definitions
  (`D<n>`).
- The link's `condition` is carried into the AKG, so the physical layer and SQL show how the
  condition was applied to the chosen dataset.
- Claims calculated from datasets are not recorded as logical link claims.
- A join between two entities with no stated link is recorded with the existing `missing_link` gap
  (`system_design/functional.md` 2.6.1), not as a logical link.

Phase 3 artifacts:

- `resources/schema/akg.schema.json` and its validator model, and the mirrored copy
  `skills/query-graph-api/references/akg.schema.json`
- `skills/query-graph-api/references/akg-format.md` and the AKG parts of `SKILL.md`
- `project_metadata/system_design/functional.md` 2.6.x and `product/graph-api-skill.md`
- AKG fixtures (`tests/fixtures/*/akg-*`) and the AKG contract tests
