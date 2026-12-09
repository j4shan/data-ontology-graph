# Design proposal: conditional realization of logical claims

**Status:** draft for review. This is a proposal, not a requirement. Requirements stay in
`project_metadata/product/`, and nothing here takes effect until they are changed there.

**Scope:** claims (multiplicity and match existence) on entity links between two different logical
entities, and how the datasets that realize those links relate to them. Relationships between
two definitions of the *same* logical entity (`product/graph-model.md` 3.1–3.5) are out of scope.

## 1. Problem statement

Entity links are meant to carry logical-layer knowledge: how business entities relate,
independently of any table. Today the graph service builds entity-link claims by lifting facts
about individual datasets up to the logical layer and taking the union of them with the stated
claims. That has three effects:

1. **It mixes the two layers.** A dataset's `unique`, `total` and `conforms` flags describe how
   that table's rows were built. Turning them into a claim about the business relationship treats
   a property of the table as a business rule.
2. **Disagreements are hidden, not resolved.** When the stated claim and the tables, or several
   tables, disagree, every value is returned as a deduplicated set. A claim filter passes the link
   if any one source passes, and nothing records which source that was.
3. **Whether a table follows the rule depends on a condition, and that condition is never
   recorded.** A dataset often follows the logical rule only under some condition: as of a point
   in time, for the current version, or for a subset of rows. The catalog flags can't express a
   condition, so the calculated claim is wrong, and an agent that joins through the table without
   applying the condition gets wrong results.

Example. The logical rule is *each apple is contained in at most one sold basket*
(apple → sold_basket `many:1`). A warehouse table `apple_basket_hist` is an SCD Type 2 history.
The same apple appears with two baskets at different times, each row valid over
`[valid_from, valid_to)`. Taken as a whole, the table is `many:many`. As of any one instant, it
follows `many:1`. If the table also holds unsold baskets, it follows the rule only for rows where
the basket was sold. Today an agent is told the link is both `many:1` (stated) and `many:many`
(table), passes a to-one filter through the stated value, is sent to `apple_basket_hist` as the
realizing dataset, and joins on `apple_id` with no date or status filter. A join on the natural key
alone returns every version of the row and over-counts.

## 2. Evidence

### 2.1 Current requirements

| Source | What it says |
| --- | --- |
| `product/graph-model.md` 3.16 | An entity link has, *on each common dataset*, a multiplicity calculated from the two definitions' `unique`, and "reports each derived value". |
| `product/graph-model.md` 3.17 | Match existence is calculated from the reached definition's `total` and `conforms`. Derived and stated claims "each keep their own value". |
| `product/graph-model.md` 3.12 | Stated and derived claims neither establish nor negate each other. |
| `product/graph-navigation.md` (path and link filters) | Claim filters apply to each entity link in the direction of travel. |
| `system_design/functional.md` 2.3.7 | "Each way to make an entity link is a pivot … A link is usable when … some pivot passes the claim filters." |
| `system_design/functional.md` 2.3.12 | `get_entity_links`: "A link passes a claim filter when one pivot (2.3.7) passes it." |
| `resources/schema/intermediary.schema.json` (catalog schema) | An entity definition has no field for a condition, predicate or as-of rule. |

The term "pivot" is defined only in the system design, but it appears in agent-facing text
(`skills/query-graph-api/references/graph-api.md:312`, "unknown on every pivot").

### 2.2 Current implementation

| Location | Behaviour |
| --- | --- |
| `src/data_ontology_graph/query/entity_paths.py:108` `EntityLinks.neighbours` | The candidate links are the union of entities that share a dataset and stated partners. |
| `entity_paths.py:125` `options` / `:138` `pivots` | One dataset pivot per pair of definitions on a common dataset, plus one stated pivot (`node_id=None`). |
| `src/data_ontology_graph/model/derivation.py:58` `step_multiplicity`, `:68` `step_match_existence` | Dataset pivot claims come only from the definitions' `unique`, `total` and `conforms`, with no condition. |
| `entity_paths.py:191` `_Links.usable` | `link_kinds: "stated"` only checks that a stated relationship exists. The claim filter then accepts **any** pivot, dataset pivots included. |
| `entity_paths.py:228` `realisable` | Path search checks that some combination of pivots passes, and doesn't record which. |
| `src/data_ontology_graph/service/read.py:414` `_link_claims` | The response collapses dataset pivots into deduplicated `multiplicities` and `match_existences` sets, losing which dataset gave which value, next to a separate `stated` block. |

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

## 3. Proposed change: logical claims pulled down as conditional statements

### 3.1 Principle

The logical claim is authoritative, and information flows **down** from it. A dataset doesn't
contribute a rival claim. Instead, the logical claim is restated for each dataset that realizes it,
as a **conditional statement**:

> On dataset *D*, through definitions *a* (of A) and *b* (of B), each A is associated with at most
> 1 B **when** ⟨condition⟩.

The statement keeps the logical claim's value and adds only the condition under which *D*'s rows
follow it. Match existence works the same way: "every A has a B on *D* when ⟨condition⟩".

### 3.2 Kinds of condition

| Kind | Meaning | Example (apple → sold_basket `many:1`) | What the agent must do |
| --- | --- | --- | --- |
| None | *D* follows the claim on all rows | A current-state table where `apple_id` is unique | Join directly |
| Row filter | *D* follows the claim on the rows that pass a fixed predicate | `basket_status = 'sold'`; `is_current = true` | Apply the predicate before joining |
| As of | *D* follows the claim within each point-in-time slice | `valid_from <= :t AND :t < valid_to` | Choose `t` (or join as-of each fact's event time) before joining |
| Does not follow | No stated condition makes *D* follow the claim | A log table with duplicate rows for the same version | Deduplicate or aggregate first, or don't use *D* for this link |
| Unknown | Not assessed | Default | Treat the claim as unconfirmed on *D* |

"As of" is a separate kind from "row filter" because it takes a parameter. `is_current = true`
gives one slice, while an as-of condition says the claim holds for every `t`, which is what a
historical query needs.

### 3.3 Effects on the graph service

- **Entity-link claims are logical only.** An entity link's multiplicity and match existence come
  from the stated cross-entity relationship, or are `unknown` when nothing is stated. Dataset
  co-occurrence never sets a logical claim.
- **Claim filters test the logical claim.** `find_paths` and `get_entity_links` filters test the
  one logical claim per direction, not any dataset value. That removes the any-source behaviour
  in 2.3.
- **Realizations are reported with their condition.** The datasets that realize a link are
  reported as realizations, each with its definitions (columns), its condition kind and condition,
  and whether it follows the claim. Calculated table values remain available as facts about the
  physical join, not as link claims.
- **Contradictions are surfaced.** If a table's unconditional flags contradict the logical claim
  (for example `unique: false` where `many:1` requires uniqueness) and no condition is recorded,
  the realization is reported as `unknown` or as a conflict, never merged.
- **The term "pivot" is retired.** "Realization" replaces dataset pivots, a term the product
  documents already use ("datasets that realize it", `graph-model.md` 3.13). The stated relationship
  is simply the source of the link's claim.

### 3.4 Authoring sketch (illustrative only)

One possible catalog shape, to make the proposal concrete. Where it lives is an open question (4.1).

```yaml
entity_relationships:
- endpoints: [apple, sold_basket]
  multiplicity: many:1                 # logical claim, apple → sold_basket
  match_existence: [always, optional]
  descriptions:
  - An apple is sold in at most one basket.
  realizations:
  - node_id: wh.apple_basket_hist
    condition:
      kind: as_of
      valid_from: valid_from
      valid_to: valid_to               # half-open [valid_from, valid_to)
  - node_id: wh.basket_contents
    condition:
      kind: row_filter
      predicate: "basket_status = 'sold'"
```

## 4. Open questions

1. **Where are conditions authored?** On the cross-entity relationship (as sketched, logical first),
   or on the dataset node next to its entity definitions (closer to the dataset owner)?
2. **Predicate language.** Free ANSI SQL over the dataset's columns (in line with the AKG's
   ANSI SQL transforms), or a structured form (as-of columns, current-flag column, equality on
   enumerated values) that the graph can validate?
3. **Unstated links.** If two entities appear together on a dataset but no relationship is stated,
   should the graph still list an entity link (claims `unknown`), list it only as a suggestion, or
   not list it at all?
4. **Verifying conditions.** The graph can't check a condition without data. Should the planned
   quality validator (`product/quality-validator.md`) check them, for example by running the
   condition and a uniqueness test against the source?
5. **Match existence under a condition.** The as-of form is natural for multiplicity. Does
   "every A has a B as of `t`" need a separate population condition (A's instances that exist at
   `t`)?
6. **Roles such as sold vs unsold basket.** Are roles modelled as separate logical entities, as
   role descriptions on definitions (`graph-model.md` 1.9), or as row-filter conditions? The answer
   decides whether `sold_basket` in the example is an entity or a condition.

## 5. Related changes (to elaborate in later sections)

- Logical claims come only from stated relationships, or are `unknown`.
- Roles are kept apart by modelling, not lost by inference through a shared table.
- Contradictions between a table and the logical claim are surfaced as conflicts, not merged.

## 6. Affected artifacts (not changed by this proposal)

- `project_metadata/product/graph-model.md` 3.12, 3.13, 3.16, 3.17
- `project_metadata/product/graph-navigation.md` (entity links, path and link filters)
- `project_metadata/system_design/functional.md` 2.3.1, 2.3.6, 2.3.7, 2.3.12; `non_functional.md` 1.5
- `resources/schema/intermediary.schema.json` (catalog) and `resources/schema/akg.schema.json` (AKG
  links and realizations), with their validator models
- `src/data_ontology_graph/query/entity_paths.py`, `src/data_ontology_graph/model/derivation.py`,
  `src/data_ontology_graph/service/contracts.py`, `src/data_ontology_graph/service/read.py`
- `skills/query-graph-api/` (SKILL.md and `references/graph-api.md`)
- `tests/fixtures/*` and the tests that cover entity links and paths
