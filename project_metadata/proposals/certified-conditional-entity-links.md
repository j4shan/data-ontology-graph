# Design proposal: certified, conditional entity links

**Status:** proposal. Requirements stay in `project_metadata/product/`, and nothing here takes effect
until they are changed there.

**Companion:** the [appendix](certified-conditional-entity-links-appendix.md) holds the evidence and
examples behind this design, referenced below by section (A.1–A.8).

**Scope:** entity links between two logical entities (including a self pair) and their claims,
multiplicity and match existence, and the dataset-layer model that realizes them: dataset fields,
columns, grain and the encoding of column sets. Relationships between two definitions of the *same*
logical entity (`product/graph-model.md` 3.1–3.5) keep their calculation. Fixtures, schemas,
contracts and code are all internal and change freely; no migration path is provided.

## 1. Problem statement

Entity links are meant to carry logical-layer knowledge: how business entities relate,
independently of any table. Today they don't, for the first four reasons below. The fifth is in the
dataset layer those links are realized on, and the sixth in how the service bounds its responses.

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
5. **The dataset layer repeats itself and leaves row identity undefined.** Names, synonyms and tags
   for discovery sit on datasets, columns and logical entities alike, although discovery is the
   logical layer's job. The grain "describes one record boundary" but is never stated to be a key,
   and each grain component repeats an entity definition's natural key. Columns and definitions
   split their text across several fields, although every reader is an AI agent (A.8).
6. **Bounded responses leave items out.** Paging limits, cursors and top-20 histograms cut the list
   itself, so an agent that reads one page or an aggregated view sees a count of what it missed but
   not which entities or datasets they are.

## 2. Evidence

### 2.1 Current requirements

The sources below are quoted as of `main` at `310d106`, before this design. The product docs
now state the design (4.8).

| Source | What it says |
| --- | --- |
| `product/graph-model.md` 3.11 | A cross-entity relationship has a list of descriptions, "one for each way the logical entities relate". "There is no separate verb or per-description identity." |
| `product/graph-model.md` 3.14, 3.15 | One multiplicity and one pair of match existence values per relationship, "covering all descriptions together". |
| `product/graph-model.md` 3.16, 3.17 | An entity link has, *on each common dataset*, claims calculated from the two definitions' flags. Derived and stated claims "each keep their own value". |
| `product/graph-navigation.md` | An entity link joins two entities with definitions on a common dataset (inferred) or a stated relationship (stated). |
| `system_design/functional.md` 2.3.7 | "Each way to make an entity link is a pivot … A link is usable when … some pivot passes the claim filters." |
| `system_design/functional.md` 2.3.12 | `get_entity_links`: "A link passes a claim filter when one pivot (2.3.7) passes it." |
| `system_design/functional.md` 2.3.12 (paging) | `get_entity_links` lists one item per related entity and pages them with `limit` and a cursor; `target_identity_ids` keeps only the listed entities, and may name the requested entity for a self link made from two of its definitions on one dataset. |
| `system_design/functional.md` 2.4.4, 2.4.6 | `get_dataset` takes `detail`; `standard` returns `descriptor.description`, and `full` adds `descriptor.display_name`, `synonyms` and `tags`. |
| `system_design/functional.md` 2.2.2 | Search candidates match descriptions, column and entity metadata, synonyms and tags of every kind, and a cross-entity relationship's descriptions. |
| `system_design/functional.md` 2.3.3, 2.3.10, 2.3.11 | `get_dataset_edges` pages each source definition's edges with `limit` and a cursor, and above `fan_out_threshold` returns a histogram cut to the top 20 logical entities. |
| `system_design/functional.md` 2.3.5 | `get_entity_definitions` pages whole datasets with a cursor, and above `dataset_threshold` returns a top-20 histogram. |
| `system_design/functional.md` 2.3.6 | `find_paths` pages its ranked routes with `limit` and a cursor. |
| `system_design/functional.md` 2.4.4 | `get_dataset` defaults to `full`, which returns every column with its text. |
| `resources/schema/intermediary.schema.json` | Neither an entity definition nor a cross-entity relationship has a field for a condition. |
| `product/graph-model.md` 2.2, 2.5 | A dataset's descriptor holds a display name, synonyms and tags; each column has synonyms. Logical entities also have a name and synonyms (1.2). |
| `product/graph-model.md` 2.4 | The grain's components "together describe one record boundary". Nothing says the components identify a record. |
| `system_design/functional.md` 3.1.7 | A grain component that names an `identity_id` must resolve to a definition with the same column set, so it repeats that definition's natural key. |

The term "pivot" is defined only in the system design, but it appears in agent-facing text
(`skills/query-graph-api/references/graph-api.md:316`, "unknown on every pivot").

### 2.2 Current implementation

| Location | Behaviour |
| --- | --- |
| `src/data_ontology_graph/query/entity_paths.py:108` `EntityLinks.neighbours` | Candidate links are the union of entities sharing a dataset and stated partners. |
| `entity_paths.py:125` `options`, `:138` `pivots` | One dataset pivot per pair of definitions on a common dataset, plus one stated pivot (`node_id=None`). |
| `src/data_ontology_graph/model/derivation.py:58` `step_multiplicity`, `:68` `step_match_existence` | Dataset pivot claims come only from the definitions' flags, with no condition. |
| `entity_paths.py:191` `_Links.usable` | `link_kinds: "stated"` only checks that a stated relationship exists. The claim filter then accepts **any** pivot, dataset pivots included. |
| `entity_paths.py:228` `realisable` | Path search checks that some combination of pivots passes and doesn't record which. |
| `src/data_ontology_graph/service/read.py:476` `_link_claims` | Dataset pivots are collapsed into deduplicated `multiplicities` and `match_existences` sets, losing which dataset gave which value, next to a separate `stated` block. |
| `src/data_ontology_graph/service/search.py:237–248, 305` | `display_name`, dataset and column `synonyms`, and `tags` are read only to build search entries and labels; elsewhere they are passed through in the `full` detail level (`service/views.py:52`). |
| `src/data_ontology_graph/service/read.py:816–828` `_column_matches` | `get_dataset` `column_query` matches a column's `name`, `description`, `value_description` and `synonyms`. |
| `src/data_ontology_graph/query/entity_paths.py:287–322, 455–463` | Path enumeration runs depth first in neighbour-ID order, stops at 20,000 raw chains, and only then filters and ranks, so a page can omit a better route than the ones it ranks first. |
| `entity_paths.py:350–366` | Participant searches filter the source-to-target routes for those through a participant, and independent legs keep each participant's 10 shortest legs before they are combined and ranked. |
| `src/data_ontology_graph/model/dataset.py:255–269` | Grain components are checked against definitions; no claim is derived from the grain. |
| `src/data_ontology_graph/model/snapshot.py:67` | Column ordinals follow `(node_id, column name)`, not the order the author wrote. |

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
- The grain states what exactly one row represents, and is declared before anything else in a
  dimensional design ([Kimball Group, Declaring the Grain](https://www.kimballgroup.com/2003/03/declaring-the-grain/);
  [Kimball Group, Grain](https://www.kimballgroup.com/data-warehouse-business-intelligence-resources/kimball-techniques/dimensional-modeling-techniques/grain/)).
- A key is a set of attributes that identifies each row, so any superset of a key is also a key
  ([Superkey](https://en.wikipedia.com/wiki/Superkey); [Candidate key](https://en.wikipedia.com/wiki/Candidate_key)).
  A primary key cannot be null, because a null cannot identify a row
  ([Stockholm University, Nulls and keys](https://people.dsv.su.se/~perjons/supcom_db/db_material/SupDmRm03NullsKeys.pdf)).
  dbt separates the same two claims: a primary entity is unique and not null, a unique entity may
  be null ([dbt, Entities](https://docs.getdbt.com/docs/build/entities)).
- YAML mapping keys are unordered; sequences are ordered
  ([YAML 1.2.2, §3.2.1.1](https://yaml.org/spec/1.2.2/#3211-nodes)).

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
5. **A state can be a condition on a link or a logical entity of its own; the author chooses.** For
   example, "the basket has been sold" can be a condition on a link to `basket`, or the author can
   define a sold basket as a logical entity.
6. **Discovery is semantic and belongs to the logical layer.** Agents find entities and links by
   reading their names, synonyms, descriptions and relation text. The service doesn't attempt
   semantic matching: its search matches only fields with a bounded structure, such as IDs and
   names, and no free text (5.1). The dataset layer keeps only what is
   needed to reach the data, write SQL and check it.
7. **A fact is authored once.** The grain is the row key, and the entities in it follow from its
   columns and the definitions on them, so neither is repeated. Each column and each definition has
   one text field.
8. **The build checks the YAML; it does not complete it.** Every typed claim is authored. Claims
   that follow from others, such as flags that follow from the grain, are checked while the input is
   prepared (4.7), because the YAML is written by people and processed and validated by agents
   before it is built.
9. **A response that can't hold everything keeps breadth.** A list response never leaves out an
   item. Above its threshold it drops detail, lists every item with its size, and the agent chooses
   what to read in detail. A ranked response keeps its best results.

The change is delivered in three phases:

| Phase | Covers |
| --- | --- |
| 1 | Data model and data structures: the catalog YAML, its schema and validator models, the snapshot and its indexes, and build validation (section 4) |
| 2 | Service endpoints and their contracts: request and response contracts, path search and search (section 5) |
| 3 | AKG schema, and the `query-graph-api` skill with its CLI client (section 6) |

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
| `entity_id` | Ordinals 1…n in ascending `identity_id` order, so integer order matches `identity_id` order (3.6.2). `logical_identities` is a YAML mapping, which has no document order. | No. Requests, responses and AKGs use the authored `identity_id`, which is the same in every build. |
| `entity_link_id` | Ordinals 1…n in YAML document order | Yes, as `L<n>`, in the form of the other snapshot-local IDs (3.6.1). Citations such as AKG logical links are read against the snapshot version recorded with them. |

Columns are numbered in the order the author wrote them:

| ID | Assigned | Exposed |
| --- | --- | --- |
| Column position | `0…n-1` within a node, in the order of the node's `columns` list in the YAML | No. Used only inside the snapshot (4.4). |
| `C<n>` | Ordinals 1…n over nodes in ascending `node_id` order, then each node's columns in YAML order. A node's columns form one contiguous range, so `C<n>` is the node's base ordinal plus the position. | Yes, as today (3.6.1). |

Entity definitions follow the same rule:

| ID | Assigned | Exposed |
| --- | --- | --- |
| `D<n>` | Ordinals 1…n over nodes in ascending `node_id` order, then each node's `entity_definitions` in YAML order | Yes, as today (3.6.1). |

Nodes keep ascending `node_id` order, because the YAML directory spreads them across files and has
no single document order. Everywhere a single YAML sequence exists, IDs follow its order. Natural
keys still name objects in the YAML, such as a definition in a pivot (4.1.2), and stay unique, but
they no longer order the IDs.

### 4.4 In-memory model and snapshot files

The model is normalized: objects refer to each other by integer ID, and response formats are
built from it by lookup.

- **Entities:** one row per `entity_id`, holding `identity_id`, name and the other registry fields.
  The snapshot persists the `identity_id` → `entity_id` map. The service resolves each request's
  `identity_id` through it once, and works on integers from then on.
- **Links:** one row per `entity_link_id`, holding the two endpoint `entity_id`s, the `reverse`
  flag, claim values as enum codes normalized to endpoint order, and `relation`, `condition` and
  `labels` as references into a shared string table.
- **Columns:** each node's columns in YAML order, addressed by position (a 16-bit integer), with
  one base `C` ordinal per node.
- **Column sets:** a grain and each definition's `dataset_columns` are stored as arrays of column
  positions, sorted ascending with no duplicates. A column set is a set, so the order the author
  lists it in carries no meaning, and the sorted form makes equality an array comparison and a
  subset test, such as finding the definitions within the grain (4.5.2), a linear merge. A bitmask is not used, because it is compact only up to 64
  columns.
- **Pivots:** a pair of definition ordinals per pivot, endpoints in order. The `node_id` is not
  stored, because both definitions belong to one dataset.
- **Indexes:** each unordered pair of `entity_id`s to its links; each `entity_id` to its links, for
  traversal; each `entity_link_id` to its link. The index exposes the number of links and of pairs.
- **Storage:** references are packed integer columns, not one object per value.
- **Snapshot files:** the persisted cross-entity relationship file (`system_design/functional.md`
  3.4.3) holds the entity rows with their IDs and the links in this normalized form.
- **Responses:** hydrated by lookup, turning `entity_id` into `identity_id` and name, definition
  ordinals into `D<n>`, `node_id` and columns, and column positions into names and `C<n>`. A
  column set is listed in position order.

### 4.5 Dataset layer

#### 4.5.1 Fields

A dataset node holds what is needed to reach the data, write SQL and check it (principle 6):

| Field | Required | Meaning |
| --- | --- | --- |
| `node_id` | yes | Authored, opaque dataset ID (`system_design/functional.md` 3.6.1). |
| `qualified_name` | yes | Fully qualified deployed name, used to write and check SQL. |
| `description` | no | What a row means and how the dataset was built, such as SCD Type 2. |
| `accessor` | yes | `kind`, `endpoint`, `properties` and `labels`, unchanged (`graph-model.md` 2.3, 2.6, 2.7). `labels` is the only free key-value metadata on a dataset. |
| `grain` | yes | The row key (4.5.2), or `unknown`. |
| `columns` | yes | `name` (required) and `description`. The description states what the column holds and its encodings, codes and sentinel values, such as `9999-12-31` for the current version, which SQL literals and conditions depend on (A.4). |
| `entity_definitions` | no | `identity_id`, `dataset_columns`, `expression` (4.5.3), `entity_universe`, `unique`, `total` and `conforms`. The four claims stay required. |

Removed:

| Field | Reason |
| --- | --- |
| `descriptor` (wrapper) | A level of nesting with no meaning; `qualified_name` and `description` move onto the node. |
| `descriptor.display_name` | Read only by search; in every fixture it repeats the last segment of `qualified_name`, which search uses instead. |
| `descriptor.synonyms`, `descriptor.tags`, `columns[].synonyms` | Read only by search (2.2). Discovery belongs to the logical layer, which keeps its names and synonyms. |
| `grain.components`, with each component's `identity_id` and `description` | The grain is a set of columns (4.5.2). The entities in it follow from its columns and the definitions on them, and component text repeats definition and column text. |
| `columns[].value_description` | Merged into the column's `description`. An AI reader gains nothing from the split. |
| A definition's `description`, `entity_expression` and `entity_metadata` | Merged into one `expression` (4.5.3). |

#### 4.5.2 Grain

```yaml
grain:                                   # or: grain: unknown
  columns: [apple_id, valid_from]
  description: One row per apple per version.
```

The grain is the dataset's row key. Every record has a non-null value in each grain column, and no
two records share one combination of grain values. The dataset has exactly one grain, as today
(`graph-model.md` 2.4); an alternate key, such as a surrogate next to a natural key, is a definition
with `unique` and `total` both `true`. The grain is the catalog's own claim about the data, typed
like `unique` and `total`. It doesn't copy the source's primary-key or nullability constraints,
which the graph doesn't reproduce (2.5), and the table need not declare any. Whether the
definitions' flags agree with the grain is checked while the input is prepared (4.7).

The entities that make up a record boundary are the definitions whose `dataset_columns` lie within
the grain's columns. When one column set carries several logical entities (`graph-model.md` 1.6),
they all take part. Identity depends on the columns, not on which entity a column is tagged as.

#### 4.5.3 Entity definition

```yaml
- identity_id: apple
  dataset_columns: [apple_id]
  expression: upper(apple_id); the apple placed in a basket
  entity_universe: partial
  unique: false
  total: true
  conforms: true
```

`dataset_columns` stays a structured set, because the build and the checks read it. It is part of
the definition's natural key, names the definition in a pivot (4.1.2), is checked against the
column inventory and the grain, drives relationships between definitions of one entity
(`graph-model.md` 1.6, 3.1–3.3) and closes AKG SQL over declared columns.

`expression` is one optional free-text field for the agent. It may name the columns, a
transformation, the context needed to read it, such as its dialect when that differs from
`accessor.kind`, and the role the definition plays, such as order date rather than ship date. It is
never parsed (`graph-model.md` 1.7). Absent, the bare columns identify the entity, and a one-column
definition is described by its column's description; this replaces the effective-description rule
(`graph-model.md` 1.9).

### 4.6 Build validation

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
- A known grain lists at least one column, each a column of the node and listed once. This
  replaces the component rule of `system_design/functional.md` 3.1.7.
- A definition's `expression`, when given, is non-blank.

### 4.7 Input preparation

Knowledge that the graph infers today becomes an input to authoring, not a graph feature. A
preparation step outside graph build proposes candidate links, for example from pairs of
entities that share a dataset and from their definitions' flags. A person reviews each candidate,
writes its relation, condition and claims, and adds it to the YAML. Only reviewed links are built.

The same step checks claims that follow from other claims, and reports a disagreement for the
author to resolve:

| If the YAML says | Then |
| --- | --- |
| A definition's columns contain all the grain's columns | It is `unique: true`, since any superset of a key is a key (2.3). |
| A definition's columns are exactly the grain's columns | It is `unique: true` and `total: true`, since grain columns are non-null. |
| `entity_universe: complete` | It is `conforms: true` (`graph-model.md` 1.13). |

The build doesn't repeat these checks or fill in the values (principle 8).

### 4.8 Phase 1 artifacts

- `project_metadata/product/graph-model.md` 1.3 (states as entities), 3.9–3.21 (entity links;
  3.16 and 3.17 removed) and 4.1, and for the dataset layer 1.6–1.9 (definition text), 2.1, 2.2,
  2.4 and 2.5; `product/functional.md` 2.2.6 (build report). Done.
- `project_metadata/system_design/functional.md` 3.1.7 (grain rule), 3.6.1 (`C<n>` and `D<n>` order) and 4.2
- `resources/schema/intermediary.schema.json` and its validator models
- `src/data_ontology_graph/model/entity_relationship.py`, the snapshot that builds its index, and the
  persisted snapshot files (`system_design/functional.md` 3.4.3)
- `src/data_ontology_graph/model/dataset.py`, `builder/intermediary.py` and `model/snapshot.py`
  (dataset fields, grain, definition text and column positions), with one docstring per field shared
  by the schema models and the dataset model
- Build validation
- `tests/fixtures/*`: stated links for the business relationships each fixture needs, reviewed as in
  4.7 (`lending` and `open_accessor` have none stated today), and the model and validation tests

## 5. Phase 2: service endpoints

### 5.1 Behaviour

- **Only stated links.** `get_entity_links` and path search (5.3) use only stated links. Entities that
  merely share a dataset are not linked. They remain reachable physically through
  `get_dataset_edges` and `get_entity_definitions`, which list physical relationships as before
  under the bounds of 5.2.
- **Responses list links, not merged claims.** `get_entity_links` groups the links that pass the
  filters by related entity, in ID order. A group has the entity's `identity_id`, `name`,
  `link_count` and its links, and is never split. A self group appears only when a stated self pair
  exists.
- **`get_entity_links` detail levels.** At `standard`, each link has its `entity_link_id`,
  `relation`, reading, `condition`, `labels` and claims; `full` adds its pivots, hydrated to
  `node_id`, definition IDs and columns. The link threshold (5.2) counts each `L<n>` once, even when
  both readings of a self link pass, so the total it measures is the sum of the groups'
  `link_count`s. An entity whose links alone exceed it is read at `full`. The response reports the
  number of related entities.
- **Filters test each link's own claims, per reading** (4.1.1). When the endpoints differ, the
  start entity selects the reading. A self-pair link passes when either reading passes. Each listed
  link states the reading that passed, `forward` or `reverse`, with its labels, and a self-pair link
  whose readings both pass lists both. Only passing links are listed, so the caller sees exactly
  which statement and which reading matched.
- **Path search** is three methods, one per question (5.3). A result is identified and counted by
  its entities, and each step lists every link between its two entities that passes the filters, with
  the reading that passed. Several links at a step don't create extra results (A.5).
- `snapshot_info` reports the number of entity links.
- **Every response and its inline documentation follow the phase 1 model.** A definition is
  described as 4.5.3 defines, and docstrings, contract field descriptions and messages are updated
  to match.
- **Datasets** are returned in the shape of 4.5.1: `qualified_name` and `description` on the
  dataset, a grain of column names, one description per column, one `expression` per definition,
  and no display name, synonyms or tags.
- **`search` matches only fields with a bounded structure** (principle 6). Free text is not
  indexed: descriptions, a definition's `expression`, and a link's `relation`, `condition` and
  `labels`. Agents read those through the lookups.

  | Kind | Matches |
  | --- | --- |
  | `column` | The column name |
  | `dataset` | `node_id`, `qualified_name`, and the accessor's `kind`, `endpoint`, label keys and values, and property keys and string values |
  | `entity_definition` | `identity_id` and the `dataset_columns` names |
  | `identity` | `identity_id`, name and synonyms |

  - Word-by-word matching (`phrase`, `all_words`) applies to `qualified_name` and logical entity
    names. A dataset's label is its `qualified_name`.
  - The `entity_definition` subject row shows `expression` in place of `entity_expression`.
  - Links are found from an entity: `search` finds its `identity_id`, and `get_entity_links`
    lists its links, or with `target_identity_ids` the links of one pair or of a self pair.
- **`get_dataset`** defaults to `standard`, which returns the dataset's `description`, grain,
  columns and definitions within the column threshold (5.2); `full` returns all of them and no
  display name, synonyms or tags. `column_names`, `column_query` and `identity_ids` keep their
  meaning, and `column_query` matches a column's name. `column_count`,
  `entity_definition_count` and `filtered` are unchanged.

### 5.2 Response bounds

Every method that lists a neighbourhood follows one set of rules (principle 9):

1. It has one threshold, counted in the flattened detail items it returns, not in bytes. The
   threshold is a fixed server setting, so a request always gets the same response.
2. Its detail levels are `standard`, the default, for breadth, and `full`, for depth, where the
   table lists one.
3. When a `standard` response would exceed the threshold, it lists every value of the method's
   drill-down selector with its size, and marks that it did so. No value is left out.
4. It has no cursor. The agent reads in detail by passing selector values whose sizes fit the
   threshold.
5. `full` requires a selector and has no bound in the service; the client stashes a large response
   (`system_design/functional.md` 2.6.4). `full` without a selector is invalid params.

| Method | Threshold counts | Above it, `standard` lists | Selector | `full` |
| --- | --- | --- | --- | --- |
| `get_entity_links` | Links | Every related entity as `[identity_id, link_count]` | `target_identity_ids`, at most 50 | Adds pivots |
| `get_dataset_edges` | Directed edges | Every target logical entity as `[identity_id, entity_definition_count, dataset_count]` | `target_identity_ids`, or the source `identity_id` with `from_dataset_columns` | Adds annotations, columns and definitions |
| `get_entity_definitions` | Qualifying definitions | Every qualifying dataset as `[node_id, definition_count]` | `target_identity_ids` to narrow; `get_dataset` on chosen `node_id`s | None: `get_dataset` gives the depth |
| `get_dataset` | Columns and definitions | Every column name, and each definition as `[identity_id, dataset_columns]` | `column_names`, `column_query`, `identity_ids` | Everything on the one dataset `node_id` names |

`get_entity_definitions` lists datasets, not co-occurring entities, because a dataset that holds
only the primary entity can't be selected through `target_identity_ids`. The aggregated views of
`get_dataset_edges` and `get_entity_definitions` become these fallbacks, so neither keeps a
`view` parameter.

Path search and `search` rank their results, and their full match sets can't be listed: path
enumeration stops at 20,000 routes, and a common search term matches thousands of columns. They
keep their ranked cut and bound only the detail within it:

- **Path search** (5.3) keeps `limit` as the number of best results, with `total`,
  `total_is_lower_bound` and `relaxations`, and has no cursor. A link threshold counts the distinct
  links on the page; above it, each step is listed with its `link_count` and no links. The agent
  narrows with the filters and reads a step's links with `get_entity_links` at `full`.
- **`search`** keeps its per-kind result limit with each group's `truncated`; it has no cursor.

`get_relationship` returns one record and is unchanged.

### 5.3 Path search

Path search is three methods, one for each question an agent asks. A JSON-RPC batch asks several in
one call, with each item ordered and each error reported for that item alone.

| Method | Question | Its own arguments |
| --- | --- | --- |
| `find_paths` | A route from source to target, optionally through every via entity | `max_links` (default 2, range 1–6), `via_identity_ids` (0–3, in any order), `multiplicity`, `match_existence`, `order` (`any` or `converging`), `self_links` (default false) |
| `find_independent_routes` | A separate route from source to target through each participant | `participant_identity_ids` (2–3), and `max_links`, the claim filters, `order` and `self_links` applied to each leg |
| `find_connecting_subgraphs` | A connected set holding source, target and every participant, with at most `k_unnamed` other entities | `participant_identity_ids` (1–3), `k_unnamed` (0–2), and `multiplicity` limited as in 5.3.1 |

All three take `source_identity_id` and `target_identity_id` (required and different),
`avoid_identity_ids` (at most 50, disjoint from every named entity), `condition` (`any`, the default,
or `none`) and `limit` (default 50, range 1–200).

- `source_identity_id` equal to `target_identity_id` is invalid params, with a hint to read the
  entity's self links with `get_entity_links` and itself as target.
- An argument of another method, or a removed one (`participation`, `shape`, `link_kinds`,
  `exclude_restatements`, `cursor`), is invalid params, with a hint naming the method that takes it.
- `find_paths` rejects a `max_links` smaller than the number of via entities plus one.

#### 5.3.1 Filters

- **Claim filters** test each link per reading (5.1). `match_existence` tests the side the step
  starts from: whether an inner join keeps every instance of that entity. On a self step each
  reading is tested on its own, and the step passes when one does.
- **`condition: none`** keeps only links with no condition. It tests whether a condition is present,
  a structured fact, never its text (principle 6).
- **`order: converging`** is part of the search state. Once a route is found, a forward and a
  backward pass keep at each step only the links that fit some converging ordering of the whole
  route, and each listed link carries its phase, `to_one`, `from_one` or `either`. Any choice of
  links whose phases never go back is then valid.
- **Each step reports** `link_count`, the links that pass, and `excluded_link_count`, the links of
  that pair and reading that fail a filter or fit no converging ordering. Each `L<n>` counts once.
- **`find_independent_routes`** applies the filters and `order` to each leg in that leg's direction,
  and each leg avoids the other participants.
- **`find_connecting_subgraphs`** has no direction of travel, so it rejects `match_existence`,
  `order`, `max_links` and `self_links`. It accepts `multiplicity` only as a union of `{1:1}`,
  `{many:many}`, `{unknown}` and `{1:many, many:1}`, the sets that read the same in both directions;
  `[1:1, 1:many, many:1, many:many]` excludes unknown. Its links are listed in their forward reading.

#### 5.3.2 Ranking

Ranking uses only link claims and conditions, never pivots or datasets. A step, or a pair in a
subgraph, is scored by its **best link**: the minimum of (multiplicity class, has a condition,
`L<n>`), where the class is 0 for `1:1`, `many:1` and `1:many`, 1 for `many:many`, and 2 for
`unknown`. Under `converging` the best link is chosen among the links that fit. The score comes from
one link, so a rank never describes a combination of claims that no single link has; the response
marks each step's best link.

| Method | Key, compared in order |
| --- | --- |
| `find_paths` | Steps → unknown steps → `many:many` steps → conditional steps → the entity ID sequence |
| `find_independent_routes` | Distinct pairs → unknown, `many:many` and conditional pairs → steps of the longest leg → the legs' entity IDs in participant order |
| `find_connecting_subgraphs` | Unnamed entities → pairs → unknown, `many:many` and conditional pairs → the sorted member IDs |

- Steps come first. Every step is a join, a direct link should not rank below a longer route, and
  it is the bound the search relies on (5.3.3).
- Unknown comes before `many:many`, because an unknown multiplicity may itself be `many:many` and
  can't be checked.
- `many:many` comes before conditional. Under `order: any`, ranking is the only guard against a
  join through a bridge that double-counts, while a condition is shown on the link.
- Every criterion reads the same in both directions, so ranking needs no measure grain and applies
  to subgraphs. Fan-out that depends on direction is the `converging` filter's job.
- Results equal on every criterion but the IDs share a tie group.

#### 5.3.3 Search

- **Best first.** Each method searches in key order, with every filter inside the search. The
  priority is the key so far plus a lower bound to the target: the step distance on the filtered
  links, which never overestimates. Ties break on the ID prefix. The first `limit` results are the
  true top results.
- **Caps.** The search stops at 20,000 kept results, or when a work cap on the queue is reached.
  Either sets `total_is_lower_bound`, which bounds the count, never the ranking of the page.
- **Via entities.** `find_paths` searches the segments source → via → … → target directly, over
  each order of the via entities.
- **Independent routes.** Each participant has its own stream of legs, best first. Combinations are
  built in key order and the search stops once no unread leg can beat the last result kept. A
  distinct pair is an unordered pair: two legs crossing one pair, in either direction, share one
  join. Results with the same links on every pair are merged and shown by their best-keyed set of
  legs, with `alternative_leg_sets` counting the others. Participants are sorted by ID.
- **Connecting subgraphs.** Candidates are bridges: for one unnamed entity, an entity linked to two
  or more named entities; for two, a pair linked to each other where each is linked to a named
  entity. Candidate sets count against the cap.
- **Cancellation** (`system_design/non_functional.md` 1.3) returns an error, never a partial
  result, so a response depends only on the snapshot and the request.
- **A cache of legs** per snapshot may serve repeated queries. Its key is the whole normalized
  query, and it holds only complete results.

#### 5.3.4 Response

Every response has `snapshot`, `source_identity_id`, `target_identity_id`, `total`,
`total_is_lower_bound`, `tie_group_count`, `results`, `relaxations` and `filter_report`. A result has
`rank` and `tie_group`, and then:

- `find_paths`: `entities` in route order and `steps`, each with `from`, `to`, `link_count`,
  `excluded_link_count` and its links.
- `find_independent_routes`: `distinct_pair_count`, `alternative_leg_sets` and `legs`, one per
  participant, each with `participant_identity_id`, `entities` and `steps`.
- `find_connecting_subgraphs`: `entities` sorted by ID, `unnamed_identity_ids`, and `pairs`, each
  with its two entity IDs, `link_count`, `excluded_link_count` and its links.

**Relaxations** each have `method` (only when it changes), `change`, `total` and
`total_is_lower_bound`.

- One that stays in the method is counted up to `total` + 1, within the 20,000 cap, and listed when
  it finds more than `total`. When `total` is itself a lower bound, it is listed only when it reaches
  the cap.
- One that moves to another method counts that method's results, so it is listed whenever its total
  is above 0 and is never compared with `total`.

| Method | Within the method | To another method |
| --- | --- | --- |
| `find_paths` | Drop each claim filter; `order: any`; `condition: any`; allow each avoided entity; drop each via entity; `self_links: true`; `max_links` + 1 | With 2–3 via entities: `find_independent_routes` and `find_connecting_subgraphs` (`k_unnamed` 0) with the via entities as participants |
| `find_independent_routes` | The same, with each participant dropped when there are 3 | With 2 participants, `find_paths` through the one left; `find_connecting_subgraphs` (`k_unnamed` 0) |
| `find_connecting_subgraphs` | Drop `multiplicity`; `condition: any`; allow each avoided entity; `k_unnamed` + 1 up to 2 | `find_independent_routes` with 2–3 participants; `find_paths` with the participants as via entities |

**`filter_report`** is on every response and comes from one extra pass: an unfiltered best-first
search that tags each result as to-one, from-one, converging, always-match and unconditional. Its
totals count the method's own results, each with a lower-bound flag. `find_connecting_subgraphs`
reports only the unfiltered and unconditional totals.

### 5.4 Removed

- **Inferred links:** inferred pivots (built from any two definitions on a shared dataset, as
  opposed to the stated pivots of 4.1.2), the `EntityLinks` structure that infers links from shared datasets,
  the claim calculation for entity links (`step_multiplicity`, `step_match_existence`), and
  `link_kinds` with its entry in `relaxations`. The calculation for relationships between definitions of one entity
  (`graph-model.md` 3.2, 3.3) stays.
- **`get_entity_links` paging:** `limit`, `cursor`, `truncated` and `next_cursor`, and the
  per-entity `multiplicities`, `match_existences`, `dataset_count`, `common_dataset_count` and
  `stated` fields.
- **Search:** the `entity_relationship` kind; indexing of descriptions, `entity_expression`,
  `entity_metadata`, `value_description`, dataset and column synonyms, tags and `display_name`;
  and the placeholder exclusion (`N/A`, `TBD` and the like), which applied only to descriptions.
- **Paging and aggregation:** `essential` detail; `get_dataset_edges` `limit`, `cursor`,
  `next_cursor`, `fan_out_threshold`, `view` and the top-20 histogram cut; `get_entity_definitions`
  `dataset_threshold`, `view`, page size, `cursor`, `next_cursor` and the top-20 histogram;
  `find_paths` `cursor` and `next_cursor`.
- **Path search:** `participation`, `shape`, `participant_identity_ids` and `k_unnamed` on
  `find_paths` (each now belongs to one method, 5.3); the cut to each participant's 10 shortest legs;
  partial results on cancellation; and the pivot-based `unknown_multiplicity_total`.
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

### 5.5 Phase 2 artifacts

- `project_metadata/product/graph-navigation.md` (entity links, path and link filters, the self
  link "through two of its entity definitions on one dataset", the entity link count, and bounded
  continuation for every method)
- `project_metadata/product/object-search.md` (searchable kinds and fields, the placeholder
  exclusion, multi-word matching, and the `get_dataset` lookup and continuation for
  `get_entity_definitions`)
- `project_metadata/system_design/functional.md` 2.1.2 (method list), 2.2.1–2.2.8, 2.3.1–2.3.3, 2.3.5–2.3.7,
  2.3.10–2.3.12, 2.4.1–2.4.4, 2.4.6–2.4.9;
  `non_functional.md` 1.5
- `src/data_ontology_graph/query/entity_paths.py`, `src/data_ontology_graph/query/edge_discovery.py`,
  `src/data_ontology_graph/query/entity_definitions.py`, `src/data_ontology_graph/model/derivation.py`
  (entity-link functions only), `src/data_ontology_graph/service/contracts.py`,
  `src/data_ontology_graph/service/read.py`, `src/data_ontology_graph/service/search.py`,
  `src/data_ontology_graph/service/views.py`, `src/data_ontology_graph/rpc/server.py` and
  `rpc/protocol.py` (including the set of navigation methods that take cancellation and
  concurrency slots); in `contracts.py`,
  `EntityLinksRequest` and `DatasetDetail` (its `descriptor` field); in `read.py`,
  `get_entity_links` and `_column_matches`
- Response fixtures (`tests/fixtures/*/responses.jsonl`) and the entity link and path tests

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
