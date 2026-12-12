# Appendix: certified, conditional entity links

Evidence and examples for the design set: the [overview](certified-conditional-entity-links.md) and
its phase documents ([phase 1](certified-conditional-entity-links-phase1.md), [phase 2](certified-conditional-entity-links-phase2.md),
[phase 3](certified-conditional-entity-links-phase3.md)).
Each section supports the claims that reference it.

## A.1 A table that doesn't follow the logical rule

Supports: problem 3 (overview, section 1).

The logical rule is *an apple is contained in at most one basket once the basket is sold*.

A warehouse table `apple_basket_hist(apple_id, basket_id, basket_status, valid_from, valid_to)` is an
SCD Type 2 history. The same apple appears with two baskets at different times, each row valid over
`[valid_from, valid_to)`, because it was moved between unsold baskets before one was sold.

| Reading of the table | Apple → basket |
| --- | --- |
| All rows | `many:many` |
| Rows valid at one instant | `many:1` |
| Rows whose basket was sold | `many:1` |

Under the current design:

1. The agent is told the link is both `many:1` (stated) and `many:many` (calculated from the table).
2. A to-one filter passes, through the stated value.
3. `get_entity_definitions` sends the agent to `apple_basket_hist` as a realizing dataset.
4. The agent joins on `apple_id` with no date or status filter. A join on the natural key alone
   returns every version of the row
   ([InformationWeek](https://www.informationweek.com/data-management/slowly-changing-dimensions-are-not-always-as-easy-as-1-2-3)),
   so totals are over-counted.

A table that mixes sold and unsold baskets breaks the rule in the same way, without any history.

## A.2 Union of stated and dataset claims on a committed fixture

Supports: problem 2.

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

## A.3 Catalog shape

Supports: problem 4; design 4.1 and 4.6. Field meanings are in 4.1. Endpoints are `identity_id`s (shortened
here). `entity_link_id` is not authored; the build assigns 1–5 to these links in document order (4.3).

```yaml
entity_relationships:
- endpoints: [calendar_day, order]
  links:
  - relation: is placed on              # order is placed on calendar_day
    reverse: true
    multiplicity: many:1                # order → calendar_day
    match_existence: [always, optional] # order, calendar_day
    pivots:
    - node_id: sales.fact_order
      definitions: [[order_date], [order_id]]   # endpoint order: calendar_day, order
  - relation: is shipped on
    reverse: true
    condition: the order has shipped
    multiplicity: many:1
    match_existence: [always, optional] # every shipped order has a ship day
    pivots:
    - node_id: sales.fact_order
      definitions: [[ship_date], [order_id]]
    - node_id: logistics.shipment
      definitions: [[ship_date], [order_id]]
- endpoints: [apple, basket]
  links:
  - relation: is sold in                # apple is sold in basket
    condition: the basket has been sold
    multiplicity: many:1                # apple → basket
    match_existence: [optional, always]
    pivots:
    - node_id: wh.apple_basket_hist
      definitions: [[apple_id], [basket_id]]
    - node_id: sales.basket_sale_item
      definitions: [[apple_id], [basket_id]]
  - relation: is held in
    condition: observed at a single point in time
    multiplicity: many:1
    match_existence: [optional, optional]
    pivots:
    - node_id: wh.apple_basket_hist
      definitions: [[apple_id], [basket_id]]
- endpoints: [employee, employee]
  links:
  - relation: reports to                # reporting employee reports to manager
    labels: [reporting employee, manager]
    multiplicity: many:1
    match_existence: [optional, optional]
    pivots:
    - node_id: hr.employee
      definitions: [[emp_id], [manager_id]]
```

- The `calendar_day`–`order` pair is the example in `graph-model.md` 3.21, which details only the "is
  shipped on" link. The committed fixture states the pair with one claim set covering both
  descriptions: `many:many`, `[optional, always]`
  (`tests/fixtures/stated_relationships/catalog.yaml:24`). Each description alone is `1:many` (one
  day, many orders; each order on one day), but together an order relates to up to two days, so the
  combined multiplicity becomes `many:many` and the `1:many` claim of each is lost. Two links state
  each with its own claims.
- The apple pair carries two links with different conditions. In this example, "sold" is expressed as
  a condition on the link. An author could instead define a sold basket as a logical entity.
- The two `calendar_day`–`order` links share `sales.fact_order`, which holds two `calendar_day`
  definitions. Their pivots say which column realizes which link: `order_date` for "placed on",
  `ship_date` for "shipped on".
- The second link has two pivots; the condition belongs to the link, not to either pivot.
- The `calendar_day`–`order` links use `reverse: true`, so each sentence starts from `order` and
  the claims read order → calendar_day, while `pivots` stay in endpoint order. The build stores
  them normalized as `1:many` and `[optional, always]` in endpoint order.
- The self pair needs labels: forward reads reporting employee → manager (`many:1`), reverse reads
  manager → reporting employees (`1:many`). Its pivot fixes `emp_id` as the reporting employee and
  `manager_id` as the manager.

## A.4 Applying a condition to a dataset

Supports: design 4.2.

| Condition | Dataset | What the agent applies |
| --- | --- | --- |
| observed at a single point in time | `wh.apple_basket_hist` (SCD Type 2) | `valid_from <= t AND t < valid_to` for a chosen `t`, or as of each fact's event time |
| observed at a single point in time | A current-state table | Nothing: the table holds one instant |
| the basket has been sold | `wh.apple_basket_hist` | `basket_status = 'sold'` |
| the basket has been sold | `sales.basket_sale_item` | Nothing: every row is a sale |
| the order has shipped | `sales.fact_order` | `ship_date IS NOT NULL` |

One condition maps to different predicates, or none, on different datasets, so it is written once
on the link in business terms. The mapping covers the condition only: choosing one version per
instance on a history table, and other grain handling, stays with the agent in the physical layer.

## A.5 `find_paths` result counts with several links per step

Supports: design 5.1.

Route A → B → C, with 3 links between A and B and 2 links between B and C.

| Result identity | Results for this route | Growth |
| --- | --- | --- |
| Ordered entities; each step lists its passing links | 1 | Same as the number of routes |
| Combination of links | 3 × 2 = 6 | Multiplies at every step: 3 links per pair over 4 steps gives 81 results for one route |

Identifying results by ordered entities keeps `total`, `limit`, ranking and paging on routes.

## A.6 Restatement exclusion

Supports: design 5.4.

### A.6.1 What a restatement is

In this section, "pivot" means today's inferred pivot (overview 2.2), not a stated pivot (4.1.2).

A path is drawn over logical entities, and today each step is realized on a dataset that holds a
definition of both entities. A path *restates* a shorter one when two consecutive steps meet on the
**same definition on the same dataset**: no join happens there, so the path reads several columns
of one row.

| Path `customer → order → store` | Step 1 realized on | Step 2 realized on | Meaning |
| --- | --- | --- | --- |
| Real move | `fact_order.order_id` | `fact_shipment.order_id` | Join `fact_order` to `fact_shipment` on `order_id` |
| Restatement | `fact_order.order_id` | `fact_order.order_id` (same definition) | Three columns of one `fact_order` row; says the same as `customer → store` on `fact_order` |

A restatement is not a cycle. A cycle repeats a logical entity, which paths already forbid. A
restatement repeats one definition at the meeting point, which can't be seen in the entity
sequence. The rule drops a path only when **every** realization restates (`graph-navigation.md`;
`entity_paths.py:228` `realisable`).

### A.6.2 The rule removes duplicates created by inference

The project history records no rationale beyond the clause itself ("a path restates a shorter path on
the same records", added with `find_paths` in commit `84e5611`). The purpose follows from how links
are inferred:

- Every pair of entities defined on one dataset is linked. A table with *k* entity definitions
  makes its *k* entities a clique: every pair is directly linked.
- In a clique, every direct path A → C also has *k* − 2 two-step variants A → X → C, one through
  each other entity X on the table, and more at longer bounds. Each variant reads columns of the
  same row.
- Without the rule, a wide fact table fills the result page (default 50) and the enumeration cap
  (20,000) with such variants. The `HUB` test topology (`hub~a`, `hub~b`, `hub~c` on one dataset)
  is this case: with the rule, `hub~a → hub~c` returns only the direct path; without it,
  `hub~a → hub~b → hub~c` is returned too (`tests/test_find_paths.py`,
  `test_a_path_that_meets_on_one_definition_restates_the_shorter_path`).

Stated links don't form cliques automatically, so the duplicates the rule removes don't arise.

### A.6.3 A shorter alternative is not guaranteed

**Setup.** A path A → B → C over three different entities restates when every realization that
passes the filters meets on some definition of B on some dataset, which may differ between
realizations. Take one such realization, meeting on definition `b` of B on dataset D:
step 1 is `a → b` on D, step 2 is `b → c` on D.

**Today (inferred links).** `a` and `c` are both definitions on D, so an entity link A–C with the
pivot `a → c` on D always exists. Whether A → C is returned depends on whether each condition the
path passed also holds for that one step:

| Request condition | A → C guaranteed to be returned? | Deduction |
| --- | --- | --- |
| No claim filters | Yes | The `a → c` pivot exists, every pivot passes, A and C are source and target so they can't be avoided, and 1 link ≤ `max_links`. |
| `avoid_identity_ids` | Yes | A → C only drops B, and avoiding fewer entities can't fail. |
| `match_existence` filter | Yes | Match existence comes only from the definition reached (`step_match_existence(target)`). `a → c` and `b → c` both reach `c` on D, so they have the same value, and `b → c` already passed. |
| `order: converging` | Yes | Multiplicity comes only from the two definitions' `unique` flags. If `a` is unique, `a → c` is `many:1` or `1:1`, which fits on its own. If not, step 1 must be `1:many`, so `b` is unique; step 2 must then be `1:1`, so `c` is unique, and `a → c` is `1:many`, which fits. An unknown flag on `a` or `c` already fails the path. |
| `multiplicity` filter | No | `a → c` takes its value from `a` and `c`, not from the two steps. Counterexample: `a` unique, `b` not, `c` unique, filter `[many:1, 1:many]`. The steps are `many:1` and `1:many` and pass; `a → c` is `1:1` and fails. |
| `link_kinds: "stated"` | No | A → C is returned only if A–C is stated, and sharing D doesn't imply that. |
| Participants (legs) including B | No | A → C doesn't contain B, so it doesn't answer a request that requires B. |

**Stated links only.** The guarantee rested on one step: "`a` and `c` share D, so the link A–C
exists." With only stated links, A–C exists only if someone states it, so dropping a restating path
can leave the caller with no result.

### A.6.4 Self joins

Catalog: one table `hr.employee(emp_id, manager_id, site_id)` with two `employee` definitions
(`emp_id`, `manager_id`) and one `site` definition. Path `employee → employee → site` with
`self_links: true`.

| Self step | Next step | Restates? | Reading |
| --- | --- | --- | --- |
| `emp_id → manager_id` | `manager_id → site_id` | Yes (meets on `manager_id`) | The site on the employee's own row: the employee's site |
| `emp_id → manager_id` | `emp_id → site_id` | No | Join `manager_id = emp_id` to the manager's row, then its `site_id`: the manager's site |

Today the rule discards the same-row reading and keeps the self join, so the path means the
manager's site.

**For any catalog (from the code):**

- The rule only discards a realization in which a step starts on the same (dataset, columns)
  definition that the previous step ended on. A realization that performs a self join to another
  row never does, so the rule never discards it.
- Without claim filters, the rule never drops a path because of its self step. A self step on
  dataset D needs at least two definitions of A on D, and every pivot passes.
  1. If the previous step ended on a definition `e` of A on D, a self pivot starting on another
     definition exists.
  2. The self pivot ends on some definition `d`. If B appears on another dataset that A shares, the
     next step can start there. If B appears only on D, pivots exist from every definition of A on
     D to B, so one starts on a definition other than `d`.
  3. A self step through a stated self relationship has a stated pivot, which never restates.

**With claim filters (exhaustive check over the catalog above):** bounded to boolean `unique` and
`total` (with `conforms: true`), `max_links` 2 and the single request employee → site. Within those
bounds: every combination of `unique` and `total` on the three definitions, every `multiplicity` filter of up to two values, every single
`match_existence` filter, and both orders, 8,192 requests in all. The result differed between
`exclude_restatements` on and off in 12 requests, each with both a `multiplicity` and a
`match_existence` filter; none differed without claim filters. In those 12, the filters remove the
self join and leave only the same-row reading, which the rule then drops. Example: `emp_id` unique
and total; `manager_id` not unique, not total; `site_id` unique, not total; filters
`multiplicity: [1:many, many:1]`, `match_existence: [optional]`.

| Step | Pivot | Multiplicity | Match existence | Passes filters |
| --- | --- | --- | --- | --- |
| Self | `emp_id → manager_id` | `many:1` | `optional` | yes |
| Self | `manager_id → emp_id` | `1:many` | `always` | no |
| Next | `emp_id → site_id` | `1:1` | `optional` | no |
| Next | `manager_id → site_id` | `1:many` | `optional` | yes |

So today the rule's role for self joins is to stop the same-row reading from standing in for the
manager's site. Under stated links, the self link ("An employee reports to one manager.") and the
employee–site link state the meaning, and the agent writes the self join to the manager's row.

## A.7 The model in two layers

Supports: design 4.1–4.4.

![Entity link model: logical layer above, dataset layer below](certified-conditional-entity-links-model.svg)

- **Logical layer:** entities and certified entity links. Each link reads as one sentence, with its
  claims read from subject to object. L1 and L2 are two links on one pair, and L3 is a self link
  whose labels name its two readings. Nothing here needs a dataset.
- **Stated pivots:** optional, per link. Each one names one dataset and one definition per
  endpoint, in endpoint order, and is stored as a pair of definition ordinals.
- **Dataset layer:** datasets and their entity definitions. `sales.fact_order` holds two
  `calendar_day` definitions; the pivots say that L1 uses `order_date` (D5) and L2 uses `ship_date`
  (D6).
- **IDs:** `entity_id`, `L<n>` and `D<n>` are assigned at build and valid only in their snapshot.

## A.8 A dataset node before and after

Supports: problem 5; design 4.3–4.5 and 4.7.

**Before.** The SCD Type 2 table of A.1, with every current field set. The comments mark what 4.5.1
removes or merges.

```yaml
- node_id: wh.apple_basket_hist
  descriptor:                                       # removed: wrapper
    qualified_name: warehouse.inventory.apple_basket_hist
    display_name: Apple basket history              # removed: search only
    description: SCD Type 2 history of which basket holds each apple; one row per version.
    synonyms: [apple placement history]             # removed: search only
    tags: [scd2, inventory]                         # removed: search only, repeats description
  accessor:
    kind: snowflake
    endpoint: acme-prod.snowflakecomputing.com
    properties: {database: WAREHOUSE, schema: INVENTORY, object: APPLE_BASKET_HIST}
    labels: {owner: inventory-team}
  grain:
    components:                                     # removed: the grain becomes a column set
    - identity_id: apple                            # repeats definition (apple, [apple_id])
      dataset_columns: [apple_id]
      description: The apple whose placement is recorded.   # repeats the definition's text
    - dataset_columns: [valid_from]
      description: Start of the version.            # repeats the column's text
    description: One row per apple per version.
  columns:                                          # synonyms removed; value_description merged
  - {name: apple_id, description: Apple identifier., synonyms: [fruit id], value_description: Pattern A-000000.}
  - {name: basket_id, description: Basket holding the apple during the version., synonyms: [container id], value_description: Pattern B-0000.}
  - {name: basket_status, description: Status of the basket during the version., synonyms: [sale status], value_description: "One of 'open', 'sold'."}
  - {name: valid_from, description: "Start of the version, inclusive.", synonyms: [effective from], value_description: UTC timestamp.}
  - {name: valid_to, description: "End of the version, exclusive.", synonyms: [effective to], value_description: "UTC timestamp; 9999-12-31 for the current version."}
  entity_definitions:                               # description, entity_expression, entity_metadata merged
  - identity_id: apple
    dataset_columns: [apple_id]
    description: The apple placed in a basket.
    entity_expression: ['upper(apple_id)']
    entity_metadata: {expression_context: Snowflake SQL}   # repeats accessor.kind
    entity_universe: partial
    unique: false
    total: true
    conforms: true
  - identity_id: basket
    dataset_columns: [basket_id]
    description: The basket holding the apple during the version.   # repeats the column's text
    entity_expression: ['basket_id']                # the bare column
    entity_metadata: {expression_context: Snowflake SQL}
    entity_universe: partial
    unique: false
    total: true
    conforms: unknown
```

**After.** The same content in the shape of 4.5.1. Column synonyms such as "fruit id" are expressed
as synonyms of the logical entity `apple`.

```yaml
- node_id: wh.apple_basket_hist
  qualified_name: warehouse.inventory.apple_basket_hist
  description: SCD Type 2 history of which basket holds each apple; one row per version.
  accessor:
    kind: snowflake
    endpoint: acme-prod.snowflakecomputing.com
    properties: {database: WAREHOUSE, schema: INVENTORY, object: APPLE_BASKET_HIST}
    labels: {owner: inventory-team}
  grain:
    columns: [apple_id, valid_from]
    description: One row per apple per version.
  columns:
  - {name: apple_id, description: "Apple identifier, pattern A-000000."}
  - {name: basket_id, description: "Basket holding the apple during the version, pattern B-0000."}
  - {name: basket_status, description: "Status of the basket during the version: 'open' or 'sold'."}
  - {name: valid_from, description: "Start of the version, inclusive; UTC timestamp."}
  - {name: valid_to, description: "End of the version, exclusive; UTC timestamp, 9999-12-31 for the current version."}
  entity_definitions:
  - identity_id: apple
    dataset_columns: [apple_id]
    expression: upper(apple_id); the apple placed in a basket
    entity_universe: partial
    unique: false
    total: true
    conforms: true
  - identity_id: basket                             # no expression: the bare column, described by it
    dataset_columns: [basket_id]
    entity_universe: partial
    unique: false
    total: true
    conforms: unknown
```

**What the build derives** (4.3–4.5):

| Item | Value |
| --- | --- |
| Column positions | `apple_id` 0, `basket_id` 1, `basket_status` 2, `valid_from` 3, `valid_to` 4 (YAML order) |
| Grain | `[0, 3]` |
| Definitions | apple first, basket second in the node's `D<n>` range (YAML order); column sets apple `[0]`, basket `[1]` |
| Entities in the grain | apple, since `[0]` ⊂ `[0, 3]` |

**A check during input preparation** (4.7). If a second dataset held only current versions, with
grain `[apple_id]`, the apple definition's columns would equal the grain, so it must be
`unique: true` and `total: true`. Copying `unique: false` from the history table is reported to the
author before the YAML is built. The build itself accepts whatever valid value is authored.
