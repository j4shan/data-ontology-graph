# Appendix: certified, conditional entity links

Examples and supporting analysis for
[`certified-conditional-entity-links.md`](certified-conditional-entity-links.md). Each section is
referenced from the design doc by its number.

## A.1 Apple and basket: a table that doesn't follow the logical rule

The logical rule is *an apple is contained in at most one basket once the basket is sold*.

A warehouse table `apple_basket_hist(apple_id, basket_id, basket_status, valid_from, valid_to)` is an
SCD Type 2 history. The same apple appears with two baskets at different times, each row valid over
`[valid_from, valid_to)`, because it was moved between unsold baskets before one was sold.

| Reading of the table | Apple → basket |
| --- | --- |
| All rows | `many:many` |
| Rows valid at one instant | `many:1` |
| Rows whose basket was sold | `many:1` |

What happens today:

1. The agent is told the link is both `many:1` (stated) and `many:many` (calculated from the table).
2. A to-one filter passes, through the stated value.
3. `get_entity_definitions` sends the agent to `apple_basket_hist` as a realizing dataset.
4. The agent joins on `apple_id` with no date or status filter. A join on the natural key alone
   returns every version of the row
   ([InformationWeek](https://www.informationweek.com/data-management/slowly-changing-dimensions-are-not-always-as-easy-as-1-2-3)),
   so totals are over-counted.

If baskets are not clearly marked as sold or unsold, the same mistake happens without any history:
a table holding unsold baskets doesn't follow the rule either.

## A.2 Reproduction on a committed fixture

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

Illustrative only; field meanings are in the design doc, 4.1.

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

- The `calendar_day`–`order` pair is the example in `graph-model.md` 3.11. "Placed on" holds for
  every order and "shipped on" only for shipped orders, which one claim set per pair can't express.
- The apple pair carries two links with different conditions. "Sold" is a condition on the
  `basket` entity, not a separate `sold_basket` entity.
- Link 2 lists two datasets: `dataset_ids` says where the link can be found and doesn't scope the
  condition.

## A.4 Applying a condition to a dataset

A condition is written once, in business terms. The agent maps it onto the columns of whichever
dataset it uses:

| Condition | Dataset | What the agent applies |
| --- | --- | --- |
| At any one point in time. | `wh.apple_basket_hist` (SCD Type 2) | `valid_from <= t AND t < valid_to` for a chosen `t`, or as of each fact's event time |
| At any one point in time. | A current-state table | Nothing: the table holds one instant |
| Only baskets that have been sold. | `wh.apple_basket_hist` | `basket_status = 'sold'` |
| Only baskets that have been sold. | `sales.basket_sale_item` | Nothing: every row is a sale |
| Only orders that have shipped. | `sales.fact_order` | `ship_date IS NOT NULL` |

A current-version filter such as `is_current = true` gives one instant only. "At any one point in
time" says the claims hold at every instant, which a historical query needs. That is why "point in
time" is a separate kind of condition from "subset or state".

## A.5 `find_paths` with several links per step

Route A → B → C, with 3 links between A and B and 2 links between B and C.

| Presentation | Results for this route | Growth |
| --- | --- | --- |
| One result per route of entities; each step lists its passing links (chosen) | 1 | Same result counts as today |
| One result per combination of links (rejected) | 3 × 2 = 6 | Multiplies at every step: 3 links per pair over 4 steps gives 81 results for one route |

## A.6 Restatement exclusion and self joins

### A.6.1 What a restatement is

A path is drawn over logical entities, and each step is realized on a dataset that holds a
definition of both entities. A path *restates* a shorter one when two consecutive steps meet on the
**same definition on the same dataset**: no join happens there, so the path reads several columns
of one row.

| Path `customer → order → store` | Step 1 realized on | Step 2 realized on | Meaning |
| --- | --- | --- | --- |
| Real move | `fact_order.order_id` | `fact_shipment.order_id` | Join `fact_order` to `fact_shipment` on `order_id` |
| Restatement | `fact_order.order_id` | `fact_order.order_id` (same definition) | Three columns of one `fact_order` row; says the same as `customer → store` on `fact_order` |

A restatement is not a cycle. A cycle repeats a logical entity, and paths already forbid that. A
restatement repeats one definition at the meeting point, which can't be seen in the entity
sequence.

The rule drops a path only when **every** realization restates (`graph-navigation.md`;
`entity_paths.py:228` `realisable`).

### A.6.1a Why the rule exists (reconstruction)

The history records no rationale beyond the clause itself ("a path restates a shorter path on the
same records", added with `find_paths` in commit `84e5611`). The likely reason follows from how
entity links are inferred today.

- Every pair of entities defined on one dataset is linked. A table with *k* entity definitions
  makes its *k* entities a clique: every pair is directly linked.
- In a clique, every direct path A → C also has *k* − 2 two-step variants A → X → C, one through
  each other entity X on the table, and more variants at longer bounds. Each variant reads columns
  of the same row, so none of them is a real route.
- Without the rule, a wide fact table would fill the result page (default 50) and the enumeration
  cap (20,000) with such variants and push real routes across tables out of view. The `HUB` test
  topology (`hub~a`, `hub~b`, `hub~c` on one dataset) is this case: with the rule, `hub~a → hub~c`
  returns only the direct path, and without it `hub~a → hub~b → hub~c` comes back too
  (`tests/test_find_paths.py`, `test_a_path_that_meets_on_one_definition_restates_the_shorter_path`).

So the rule removes duplicates that inference creates, on the assumption that the shorter path is
always returned in their place. A.6.4 shows that assumption holds only for some requests.

### A.6.2 Self join through one table

Catalog: one table `hr.employee(emp_id, manager_id, site_id)` with two `employee` definitions
(`emp_id`, `manager_id`) and one `site` definition. Path `employee → employee → site` with
`self_links: true`.

| Self step | Next step | Restates? | Reading |
| --- | --- | --- | --- |
| `emp_id → manager_id` | `manager_id → site_id` | Yes (meets on `manager_id`) | The site on the employee's own row: the employee's site, same as `employee → site` |
| `emp_id → manager_id` | `emp_id → site_id` | No | Join `manager_id = emp_id` to the manager's row, then its `site_id`: the manager's site |

With `emp_id` unique and no claim filters, the path is returned with `exclude_restatements` on and
off. The rule keeps the self join and discards only the same-row reading.

### A.6.3 How general this is

**Proven from the code, for any catalog:**

- The rule only discards a realization in which a step starts on the same (dataset, columns)
  definition that the previous step ended on (`realisable`). A realization that performs a self
  join to another row never meets that condition, so the rule never discards it.
- **Without claim filters, the rule never drops a path because of its self step.** A self step on
  dataset D needs at least two definitions of A on D. Every pivot passes without filters.
  1. If the previous step ended on a definition `e` of A on D, choose a self pivot that starts on a
     different definition. One exists because there are at least two.
  2. The self pivot ends on some definition `d`. If B appears on another dataset that A shares, the
     next step can start there, so no meeting occurs. If B appears only on D, pivots exist from every
     definition of A on D to B, so one starts on a definition other than `d`.

  So some realization of the path never restates at the self step.

**Checked exhaustively, for one catalog shape:** every combination of `unique` and `total` on the
three definitions above, every `multiplicity` filter of up to two values, every single
`match_existence` filter, and both orders: 8,192 requests in all. The path differed between
`exclude_restatements` on and off in 12 of them. Every difference needed both a `multiplicity` and a
`match_existence` filter. With no claim filters, including the `converging` order, there were none.
This is evidence for one shape, not a proof for every catalog.

**Counterexample with claim filters:** `emp_id` unique and total; `manager_id` not unique, not total;
`site_id` unique, not total. Filters: `multiplicity: [1:many, many:1]`, `match_existence: [optional]`.

| Step | Pivot | Multiplicity | Match existence | Passes filters |
| --- | --- | --- | --- | --- |
| Self | `emp_id → manager_id` | `many:1` | `optional` | yes |
| Self | `manager_id → emp_id` | `1:many` | `always` | no |
| Next | `emp_id → site_id` | `1:1` | `optional` | no |
| Next | `manager_id → site_id` | `1:many` | `optional` | yes |

The only realization that passes the filters is the same-row reading, `emp_id → manager_id` then
`manager_id → site_id`, so the rule drops the path. The self join to the manager's row
(`emp_id → site_id`) was already removed by the multiplicity filter. With
`exclude_restatements: false` the path comes back, carried by the same-row reading, which means the
employee's own site.

So the rule never removes a self join itself. It can remove a self-join *path* when claim filters
leave only the same-row reading, and then keeping the path would misrepresent the employee's site
as the manager's.

### A.6.4 Is a shorter alternative guaranteed? (deduction)

**Setup.** A path A → B → C over three different entities restates when every realization that
passes the filters meets on one definition `b` of B on some dataset D. Take one such realization:
step 1 is `a → b` on D, step 2 is `b → c` on D.

**What follows for any catalog.** `a` and `c` are both definitions on D, so today's inferred model
always has an entity link A–C with the pivot `a → c` on D. The alternative A → C **exists**. Whether
it is **returned** depends on whether each condition the path passed also holds for that one step:

| Request condition | A → C guaranteed to be returned? | Deduction |
| --- | --- | --- |
| No claim filters | Yes | The `a → c` pivot exists, every pivot passes, A and C are source and target so they can't be avoided, and 1 link ≤ `max_links`. |
| `avoid_identity_ids` | Yes | A → C only drops B, and avoiding fewer entities can't fail. |
| `match_existence` filter | Yes | Match existence comes only from the definition reached (`step_match_existence(target)`). `a → c` and `b → c` both reach `c` on D, so they have the same value, and `b → c` already passed. |
| `order: converging` | Yes | Multiplicity comes only from the two definitions' `unique` flags. If `a` is unique, `a → c` is `many:1` or `1:1`, which fits on its own. If not, step 1 must be `1:many`, so `b` is unique; step 2 must then be `1:1`, so `c` is unique, and `a → c` is `1:many`, which fits. An unknown flag on `a` or `c` already fails the path. |
| `multiplicity` filter | No | `a → c` takes its value from `a` and `c`, not from the two steps. Counterexample: `a` unique, `b` not, `c` unique, filter `[many:1, 1:many]`. The steps are `many:1` and `1:many` and pass; `a → c` is `1:1` and fails. |
| `link_kinds: "stated"` | No | A → C is returned only if A–C is stated, and sharing D doesn't imply that. |
| Participants (legs) including B | No | A → C doesn't contain B, so it doesn't answer a request that requires B. |

**Conclusion.** Today the drop is safe, with a shorter result guaranteed, only when none of the last
three conditions applies. With a multiplicity filter, a stated-only request or B as a participant,
the rule can return nothing although a path that passes the filters exists.

**Under the new model there is no guarantee at all.** The guarantee rested on one step: "`a` and `c`
share D, so the link A–C exists." With only stated links, A–C exists only if someone states it, so
dropping a restating path can always leave the caller with no result. The cause of the rule, cliques
created by inference (A.6.1a), also disappears, because stated links don't form cliques
automatically.
