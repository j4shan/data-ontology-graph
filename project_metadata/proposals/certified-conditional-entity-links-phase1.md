# Design proposal: certified, conditional entity links. Phase 1: data model and data structures

**Status:** proposal. Requirements stay in `project_metadata/product/`, and nothing here takes effect
until they are changed there.

**Set:** the [overview](certified-conditional-entity-links.md) (sections 1–3: problem, evidence and principles),
[phase 1](certified-conditional-entity-links-phase1.md) (section 4), [phase 2](certified-conditional-entity-links-phase2.md) (section 5),
[phase 3](certified-conditional-entity-links-phase3.md) (section 6) and the [appendix](certified-conditional-entity-links-appendix.md) (A.1–A.8). Section
numbers are shared across the set, so a reference such as 5.2 always means one place.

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
