# Design proposal: certified, conditional entity links. Phase 2: service endpoints

**Status:** implemented on the Phase 2 branch; requirements are updated in `project_metadata/product/`
and `project_metadata/system_design/`. `API_VERSION` remains `"1"` during pre-release internal
development (`system_design/functional.md` 2.1.6).

**Set:** the [overview](certified-conditional-entity-links.md) (sections 1–3: problem, evidence and principles),
[phase 1](certified-conditional-entity-links-phase1.md) (section 4), [phase 2](certified-conditional-entity-links-phase2.md) (section 5),
[phase 3](certified-conditional-entity-links-phase3.md) (section 6) and the [appendix](certified-conditional-entity-links-appendix.md) (A.1–A.8). Section
numbers are shared across the set, so a reference such as 5.2 always means one place.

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
- **`get_entity_links` detail levels and reading orientation.** At `standard`, each link item
  carries its fields oriented to the reading direction (`from -> to`): `entity_link_id`, `reading`
  (`forward` or `reverse`), `relation`, `reversed_relation` (boolean), `condition`, `from_label`,
  `to_label`, `multiplicity`, `match_existence`, `reverse_match_existence`, and `unknown_fields`.
  At `full`, each link adds `pivots` hydrated in the reading direction as `{node_id, from_definition:
  {id, dataset_columns}, to_definition: {id, dataset_columns}}` (swapping endpoint definitions when
  `reading` is `reverse`, with `dataset_columns` in ascending column-position order). The endpoint
  supports optional `multiplicity`, `match_existence` (leaving `identity_id`), `condition` (`any`
  default, or `none`), `avoid_identity_ids` (up to 50 distinct logical entities, excluding
  `identity_id`), and `target_identity_ids` (up to 50 distinct logical entities, deduplicated and
  sorted, disjoint from `avoid_identity_ids`, required for `detail: "full"`). The link threshold
  (5.2) counts each `L<n>` once, even when both readings of a self link pass, so the total it
  measures (`link_count`) is the sum of the groups' `link_count`s. An entity whose links alone
  exceed it is read at `full`. The response reports `related_entity_count`, `link_count`,
  `threshold`, and `detail_omitted`.
- **Filters test each link's own claims, per reading** (4.1.1). When the endpoints differ, the
  start entity selects the reading. A self-pair link passes when either reading passes. Each listed
  link states the reading that passed (`forward` or `reverse`) with reading-oriented `from_label`
  and `to_label`, and a self-pair link whose readings both pass lists both. Only passing links are
  listed, so the caller sees exactly which statement and which reading matched.
- **Path search** is three methods, one per question (5.3). A result is identified and counted by
  its entities, and each step lists every link between its two entities that passes the filters, with
  the reading that passed. Several links at a step don't create extra results (A.5).
- `snapshot_info` reports `api_version` (`"1"`), `entity_relationship_count` (cross-entity pairs),
  and `entity_link_count` (distinct `L<n>` entity links).
- **Physical column sets and selectors.** Every response lists column sets (`grain.columns`,
  `dataset_columns`, pivot definitions, directed-edge labels, and echoed `from_dataset_columns`) in
  ascending column-position order. Caller-supplied `from_dataset_columns` on `get_dataset_edges` and
  `get_relationship` are matched order-insensitively as a validated column set.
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
  - The `entity_definition` subject row shows `expression` in place of `entity_expression` and sorts
    by `identity_id` then `D<n>` ordinal (never by free-text `expression`).
  - Links are found from an entity: `search` finds its `identity_id`, and `get_entity_links`
    lists its links, or with `target_identity_ids` the links of one pair or of a self pair.
    Requesting the removed `entity_relationship` kind returns invalid params with a hint.
- **`get_dataset`** defaults to `standard`, which returns the dataset's `description`, `accessor`,
  `grain`, `unknown_fields`, `detail`, `threshold`, `detail_omitted`, `column_count`,
  `entity_definition_count`, `filtered`, and matched `columns` and `entity_definitions` within the
  item threshold (5.2); `full` treats `node_id` as its selector and returns all matched columns and
  definitions without a service bound and with no display name, synonyms or tags. `column_names`
  (rejecting whitespace-only entries), `column_query` (case-insensitive substring match on column
  `name` only, never `description`), and `identity_ids` keep their meaning. When `standard` exceeds
  the threshold on `len(matched_columns) + len(matched_definitions)`, detail collapses to
  `column_summary` (column names in position order) and/or `entity_definition_summary`
  (`[identity_id, dataset_columns]`): a section keeps full detail only when a filter was supplied
  for it, it individually fits the threshold, and the other section does not also meet both
  conditions; any unfiltered section collapses regardless of its own size, as do both sections when
  both filtered sections individually fit while their combined total overflows.

### 5.2 Response bounds

Every method that lists a neighbourhood follows one set of rules (principle 9):

1. It has one threshold, counted in the flattened detail items it returns, not in bytes. The
   threshold is a fixed server setting (default `200` across all five bounds: `entity_link_threshold`,
   `dataset_edge_threshold`, `entity_definition_threshold`, `dataset_item_threshold`, and
   `path_link_threshold`), echoed as `threshold` (`link_threshold` on path search) so a request always
   gets the same response and callers know what selector batch fits.
2. Its detail levels are `standard`, the default, for breadth, and `full`, for depth, where the
   table lists one.
3. When a `standard` response would exceed the threshold, it sets `detail_omitted: true`, omits the
   collapsed detail collections, and lists every value of the method's drill-down selector with its
   size in `summary` (or `column_summary` / `entity_definition_summary` on `get_dataset`). No value
   is left out.
4. It has no cursor. The agent reads in detail by passing selector values whose sizes fit the
   threshold.
5. `full` requires a selector (`node_id` itself serves as `get_dataset`'s selector) and has no bound
   in the service; the client stashes a large response (`system_design/functional.md` 2.6.4). `full`
   without a selector is invalid params.

| Method | Threshold counts (default 200) | Above it, `standard` lists | Selector | `full` |
| --- | --- | --- | --- | --- |
| `get_entity_links` | Distinct `L<n>` links | `summary`: every related entity as `[identity_id, link_count]` in ascending ID order | `target_identity_ids`, at most 50 distinct | Adds reading-oriented `pivots` |
| `get_dataset_edges` | Eligible directed edges | `summary`: every target logical entity as `[identity_id, entity_definition_count, dataset_count]` ordered by `(-definition_count, identity_id)` (including the source dataset when same-dataset edges alone overflow) | `target_identity_ids` (up to 50 distinct), or source `identity_id` with `from_dataset_columns` | Adds `accessor.properties`, `columns`, `entity_definitions`, and edge `annotation` |
| `get_entity_definitions` | Qualifying definitions | `summary`: every qualifying dataset as `[node_id, definition_count]` in ascending `node_id` order (counting qualifying definitions on that dataset) | `target_identity_ids` (up to 50 distinct) to narrow; `get_dataset` on chosen `node_id`s | None: `get_dataset` gives the depth |
| `get_dataset` | Matched columns + definitions | `column_summary` (column names) and/or `entity_definition_summary` (`[identity_id, dataset_columns]`); keeps full detail only on a single filtered section that fits `<= threshold` | `column_names`, `column_query`, `identity_ids` | Everything matched on the dataset `node_id` names |

`get_entity_definitions` lists datasets, not co-occurring entities, because a dataset that holds
only the primary entity can't be selected through `target_identity_ids`. The aggregated views of
`get_dataset_edges` and `get_entity_definitions` become these fallbacks, so neither keeps a
`view` parameter.

Path search and `search` rank their results, and their full match sets can't be listed: path
enumeration stops at 20,000 routes, and a common search term matches thousands of columns. They
keep their ranked cut and bound only the detail within it:

- **Path search** (5.3) keeps `limit` as the number of best results, with `total`,
  `total_is_lower_bound`, `link_threshold` (default 200), `distinct_link_count`, `links_omitted`,
  and `relaxations`, and has no cursor. `path_link_threshold` counts the distinct `L<n>` links across
  the returned page; above it, `links_omitted` is `true` and each step or pair is listed with its
  `link_count` and `excluded_link_count` and no `links`. The agent narrows with the filters and reads
  a step's links with `get_entity_links` at `full`.
- **`search`** keeps its per-kind result limit with each group's `truncated`; it has no cursor.

`get_relationship` returns one record and is unchanged.

### 5.3 Path search

Path search is three methods, one for each question an agent asks. A JSON-RPC batch asks several in
one call, with each item ordered and each error reported for that item alone.

| Method | Question | Its own arguments |
| --- | --- | --- |
| `find_paths` | A route from source to target, optionally through every via entity | `max_links` (default 2, range 1–6), `via_identity_ids` (0–3, in any order), `multiplicity`, `match_existence`, `order` (`any` or `converging`), `self_links` (default false) |
| `find_independent_routes` | A separate route from source to target through each participant | `participant_identity_ids` (2–3, sorted ascending), and `max_links` (default 2, range 2–6 per leg), the claim filters, `order` and `self_links` applied to each leg |
| `find_connecting_subgraphs` | A connected set holding source, target and every participant, with at most `k_unnamed` other entities | `participant_identity_ids` (1–3), `k_unnamed` (0–2), and `multiplicity` limited as in 5.3.1 |

All three take `source_identity_id` and `target_identity_id` (required and different),
`avoid_identity_ids` (at most 50 distinct logical entities after deduplication, disjoint from every
named entity), `condition` (`any`, the default, or `none`) and `limit` (default 50, range 1–200).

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
- **Each step reports** `link_count` (distinct `L<n>` with at least one passing reading), `links`
  (when `links_omitted` is `false`), and `excluded_link_count` (total `L<n>` on that pair minus
  `link_count`, so `link_count + excluded_link_count` partitions the pair's distinct links even on a
  self step where one reading passes and the other fails). Each `L<n>` counts once.
- **`find_independent_routes`** applies the filters and `order` to each leg in that leg's direction,
  and each leg avoids the other participants.
- **`find_connecting_subgraphs`** has no direction of travel, so it rejects `match_existence`,
  `order`, `max_links` and `self_links`. It accepts `multiplicity` only as a union of `{1:1}`,
  `{many:many}`, `{unknown}` and `{1:many, many:1}`, the sets that read the same in both directions;
  `[1:1, 1:many, many:1, many:many]` excludes unknown. Its links are listed in their forward reading.

#### 5.3.2 Ranking

Ranking uses only link claims and conditions, never pivots or datasets. A step, or a pair in a
subgraph, is scored by its **best link**: the minimum of `(multiplicity class, has a condition,
L<n>, reading order)` (with `forward < reverse` on self steps), where the class is 0 for `1:1`,
`many:1` and `1:many`, 1 for `many:many`, and 2 for `unknown`. Under `converging` the best link is
chosen among the links that fit. The score comes from one link, so a rank never describes a
combination of claims that no single link has; the response marks each step's best link with
`is_best`.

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
- **Caps.** Each search stops at 20,000 kept results (`SCAN_CAP`), or when the queue work cap
  (`WORK_CAP = 200,000` pops) is reached. Reaching the work cap, omitting a valid result, or hitting
  the result cap with the A\* heap still non-empty sets `total_is_lower_bound` (conservative when
  exact tie-tail states remain queued), which bounds the count, never the ranking of the page.
- **Via entities.** `find_paths` runs one unified A\* search over integer `entity_id` states
  `(entity_id, via_mask, converging_phase, self_used, visited)` with reverse-BFS step-distance
  lower bounds across the at most $2^3 = 8$ `via_mask` bitmasks, preserving simple-path semantics
  and converging phase across `via` entities, and deduplicating emitted routes by `entities`.
- **Independent routes.** Each participant has its own stream of legs, best first. Because each leg
  avoids the other $k - 1$ participants, every combination using a leg of length $L$ has at least
  $L + 2(k - 1)$ distinct pairs; the search tracks the cap's cutoff `distinct_pairs` in an
  $O(\log \text{cap})$ heap and stops strictly when `best_next_steps + 2*(k - 1) > cutoff_distinct`.
  A distinct pair is an unordered pair: two legs crossing one pair, in either direction, share one
  join. Results with the same passing link ordinals per unordered pair are merged and shown by their
  best-keyed set of legs, with `alternative_leg_sets` counting additional merged combinations beyond
  the displayed set. Participants are sorted by ID.
- **Connecting subgraphs.** Candidates are bridges for $k = 0 \dots k_{\text{unnamed}}$: for one
  unnamed entity, an entity linked to two or more named entities; for two, the union of (a) pairs of
  1-entity bridges and (b) directly linked pairs `(u, v)` where each touches at least one named
  entity and together they touch at least two distinct named entities. Every candidate is verified
  for induced-subgraph connectivity (supporting star schemas) with every unnamed node having degree
  $\ge 2$. Valid results count against the cap and work cap.
- **Cancellation** (`system_design/non_functional.md` 1.3) applies to all navigation methods
  (`get_dataset_edges`, `get_entity_definitions`, `get_entity_links`, `find_paths`,
  `find_independent_routes`, `find_connecting_subgraphs`) and returns JSON-RPC error `-32008`
  (`REQUEST_CANCELLED`), never a partial result, so a response depends only on the snapshot and the
  request.
- **Stateless execution.** No mutable query cache is held across requests; every search runs
  directly against the immutable in-memory `EntityLinkIndex`.

#### 5.3.4 Response

Every response has `snapshot`, `source_identity_id`, `target_identity_id`, `total`,
`total_is_lower_bound`, `tie_group_count`, `link_threshold`, `distinct_link_count`,
`links_omitted`, `entity_names` (ID-to-name map for referenced entities including source, target,
and via/participants), `results`, `relaxations` and `filter_report`. A result has `rank` and
`tie_group`, and then:

- `find_paths`: `entities` in route order and `steps`, each with `from_identity_id`,
  `to_identity_id`, `link_count`, `excluded_link_count` and (unless `links_omitted`) `links`.
- `find_independent_routes`: `distinct_pair_count`, `alternative_leg_sets` and `legs`, one per
  participant, each with `participant_identity_id`, `entities` and `steps`.
- `find_connecting_subgraphs`: `entities` sorted by ID, `unnamed_identity_ids`, and `pairs`, each
  with `endpoints` (`[a, b]` ascending), `link_count`, `excluded_link_count` and (unless
  `links_omitted`) `links` in forward reading.

Each link in `links` (`StepLink`) carries `entity_link_id`, `reading`, `relation`,
`reversed_relation`, `condition`, `from_label`, `to_label`, `multiplicity`, `match_existence`,
`reverse_match_existence`, `unknown_fields`, `is_best`, and (under `order: "converging"`) `phase`
(`to_one`, `from_one`, or `either`).

**Relaxations** each have `method` (full JSON-RPC method name, present only when changing methods),
`change`, `total` and `total_is_lower_bound`, sharing an aggregate sweep work cap
(`RELAXATION_SWEEP_WORK_CAP = 800,000` pops) so repeated widenings cannot multiply worst-case work:

- One that stays in the method is counted up to `min(20,000, max(1,000, total + 1))` (skipped when
  `total` already reached `20,000`) and listed when it finds more than `total`.
- One that moves to another method is capped at `1,000` (`RELAXATION_CAP`) and listed whenever its
  total is above 0. When relaxing to `graph.find_connecting_subgraphs`, `change` also records any
  dropped directional or asymmetric filters (`match_existence: null`, `order: "any"`, non-symmetric
  `multiplicity: null`).

| Method | Within the method | To another method |
| --- | --- | --- |
| `find_paths` | Drop each claim filter; `order: any`; `condition: any`; allow each avoided entity; drop each via entity; `self_links: true`; `max_links` + 1 | With 2–3 via entities: `find_independent_routes` and `find_connecting_subgraphs` (`k_unnamed` 0) with the via entities as participants |
| `find_independent_routes` | The same, with each participant dropped when there are 3 | With 2 participants, `find_paths` through the one left; `find_connecting_subgraphs` (`k_unnamed` 0) |
| `find_connecting_subgraphs` | Drop `multiplicity`; `condition: any`; allow each avoided entity; `k_unnamed` + 1 up to 2 | `find_independent_routes` with 2–3 participants; `find_paths` with the participants as via entities |

**`filter_report`** is on every response and comes from one extra pass: an unfiltered search on the
method's own problem shape that tags each result as to-one, from-one, converging, always-match and
unconditional, with a lower-bound flag per total. `find_paths` also reports `by_links` (unfiltered
route counts keyed by step count as strings), `fewer_links_total`, and `through_entities` (up to 10
most frequent intermediate entities excluding source and target). `find_independent_routes` enumerates
each participant's unfiltered legs directly and reports per-participant unfiltered leg counts in
`leg_counts` (bounded alongside `unfiltered_is_lower_bound`). `find_connecting_subgraphs` reports
only `unfiltered_*` and `unconditional_*`.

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
- `project_metadata/system_design/functional.md` 2.1.2 (method list), 2.1.4–2.1.6, 2.2.1–2.2.8,
  2.3.1–2.3.3, 2.3.5–2.3.8, 2.3.10–2.3.12, 2.4.1–2.4.4, 2.4.6–2.4.9, 2.6.4 (client stash summary
  keys); `non_functional.md` 1.5
- `src/data_ontology_graph/query/entity_paths.py`, `src/data_ontology_graph/query/edge_discovery.py`,
  `src/data_ontology_graph/query/entity_definitions.py`, `src/data_ontology_graph/model/derivation.py`
  (entity-link functions removed, ordinal-driven helpers), `src/data_ontology_graph/model/dataset.py`,
  `src/data_ontology_graph/service/contracts.py`, `src/data_ontology_graph/service/read.py`,
  `src/data_ontology_graph/service/search.py`, `src/data_ontology_graph/service/tables.py`,
  `src/data_ontology_graph/service/views.py`, `src/data_ontology_graph/rpc/server.py`,
  `src/data_ontology_graph/rpc/protocol.py` (navigation concurrency, `-32008` cancellation error),
  and `src/data_ontology_graph/rpc/client.py` (stash summary keys updated for Phase 2 responses)
- Response fixtures (`tests/fixtures/*/responses.jsonl`) and the non-AKG service, query, RPC, and
  client tests (`akg/*`, `tests/test_akg_*.py`, and `skills/query-graph-api/*` stay in Phase 3)
