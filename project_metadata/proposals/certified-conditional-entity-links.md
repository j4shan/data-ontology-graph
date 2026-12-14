# Design proposal: certified, conditional entity links

**Status:** proposal. Requirements stay in `project_metadata/product/`, and nothing here takes effect
until they are changed there.

**Set:** this overview holds the problem statement, evidence and principles (sections 1–3). Each
phase has its own document: [phase 1](certified-conditional-entity-links-phase1.md) (section 4), [phase 2](certified-conditional-entity-links-phase2.md) (section 5) and
[phase 3](certified-conditional-entity-links-phase3.md) (section 6). Section numbers are shared across the set, so a reference such as
5.2 always means one place. The [appendix](certified-conditional-entity-links-appendix.md) holds the evidence and examples
behind this design (A.1–A.8).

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
| 1 | Data model and data structures: the catalog YAML, its schema and validator models, the snapshot and its indexes, and build validation ([section 4](certified-conditional-entity-links-phase1.md)) |
| 2 | Service endpoints and their contracts: request and response contracts, path search and search ([section 5](certified-conditional-entity-links-phase2.md)) |
| 3 | AKG schema, and the `query-graph-api` skill with its CLI client ([section 6](certified-conditional-entity-links-phase3.md)) |
