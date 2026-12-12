# Product requirements: graph navigation

## 1. Graph navigation

An agent can inspect relationships between entity definitions, explore a dataset's physical
neighbourhood, list certified entity links at a logical entity, and search for logical routes or
connecting subgraphs between logical entities. Entity links, dataset fields, and directed edges are
defined in `product/graph-model.md`.

### Capabilities

- Look up a canonical relationship between two entity definitions of the same logical entity
  (`get_relationship`), accepting either canonical `D<i>-D<j>` or reversed `D<j>-D<i>` IDs while
  returning canonical evidence, optionally viewing it from one endpoint. When both endpoints lie on
  the same dataset, the caller identifies the source definition by its `dataset_columns` (matched as
  an unordered column set).
- Inspect one dataset's outgoing physical relationships through `get_dataset_edges`. A source filter
  may select a logical entity realized on that dataset (`identity_id`) or one of its definitions
  (`from_dataset_columns`, matched as an unordered set). A target filter (`target_identity_ids`)
  retains connected datasets containing every selected logical entity (AND semantics).
- Follow one unified response-bounding rule across every neighbourhood-listing method
  (`get_dataset_edges`, `get_entity_links`, `get_entity_definitions`, `get_dataset`):
  - Each method enforces one fixed server-configured item threshold (never overridden per request)
    and supports `standard` (default, bounded for breadth) and `full` (unbounded in the service,
    requiring a selector, where supported). There are no cursors, `essential` detail, `view`
    modes, or top-20 histogram cuts.
  - When a `standard` response exceeds the threshold, it drops detail (`detail_omitted: true`),
    echoes the threshold, and lists every value of the method's drill-down selector with its size so
    no entity, dataset, or column is ever omitted. The caller then drills down by selecting subsets
    that fit the threshold or by requesting `full` with a selector.
- List the stated entity links at a logical entity (`get_entity_links`). Only stated, reviewed
  entity links are returned; entities that merely share a dataset are not linked. Links passing the
  filters (`multiplicity`, `match_existence`, `condition`, `avoid_identity_ids`,
  `target_identity_ids`) are grouped by related logical entity in ascending ID order, with each
  passing link carrying its `entity_link_id` (`L<n>`), `reading` (`forward` or `reverse`),
  `relation`, `reversed_relation`, `condition`, reading-oriented `from_label` and `to_label`, and
  claims (`multiplicity`, `match_existence`, `reverse_match_existence`, `unknown_fields`). On a self
  pair, each reading is tested independently and both are listed when both pass while counting the
  link once against `link_count` and the threshold. `full` detail requires `target_identity_ids` and
  adds stated `pivots` hydrated in the reading's direction (`node_id`, `from_definition`,
  `to_definition`).
- Provide three dedicated path-search methods over stated entity links, one per analytical question:
  - `find_paths`: simple routes from `source_identity_id` to `target_identity_id` (required and
    distinct), optionally visiting 0–3 `via_identity_ids` in any order, bounded by `max_links`
    (1–6, default 2), filtered by `multiplicity`, `match_existence` (departing side), `order`
    (`any` or `converging`), `condition` (`any` or `none`), `self_links`, and `avoid_identity_ids`.
  - `find_independent_routes`: separate routes from source to target through each of 2–3
    `participant_identity_ids` (each leg avoiding the other participants), under the same per-leg
    filters, merging combinations with identical link sets on every unordered pair and reporting
    `alternative_leg_sets`.
  - `find_connecting_subgraphs`: undirected connected subgraphs containing source, target, 1–3
    `participant_identity_ids`, and up to `k_unnamed` (0–2) bridge entities, filtered by
    direction-symmetric `multiplicity` sets, `condition`, and `avoid_identity_ids`.
- Rank path-search results deterministically using link claims and conditions only (never pivots or
  datasets), scoring each step or pair by its single best passing link and reporting equal scores as
  tie groups. Each step lists all passing links (with `is_best` and, under `converging`, each link's
  `phase`) along with `link_count` and `excluded_link_count` (each `L<n>` counted once). When the
  distinct links on a returned page exceed the server's path-link threshold, step `links` are
  omitted (`links_omitted: true`) while preserving `link_count` and `excluded_link_count`.
- Return a `filter_report` (from one unfiltered best-first pass on the method's own problem shape)
  and within-method plus cross-method `relaxations` on every path-search response. Counts stopped by
  the result cap (20,000) or queue work cap are reported as lower bounds; cancellation returns an
  error and never a partial result.
- Offer `standard` and `full` detail levels on `get_dataset_edges`, with optional named `fields`
  additions. Dataset records always identify their `node_id` and `qualified_name`; directed edges
  identify their canonical `edge_id`, source and target definitions, and logical entity.

### Concepts

Physical relationships (`get_dataset_edges`, `get_relationship`) connect entity definitions of the
same logical entity across datasets or within one dataset. Fan-out is the number of distinct
connected datasets other than the source dataset; same-dataset relationships remain visible in
detailed results and count toward the directed-edge threshold.

Logical entity links (`get_entity_links`, `find_paths`, `find_independent_routes`,
`find_connecting_subgraphs`) operate purely in the logical layer over certified, stated links.
Entities that share a dataset without a stated link are discoverable physically through
`get_entity_definitions` and `get_dataset_edges`. A route repeats no logical entity except that
`self_links: true` allows an entity to take one stated self link before moving on.

Dataset records use a consistent Phase 1 structure across lookup and navigation operations
(`qualified_name`, `description`, `accessor`, column-set `grain`, `columns`, `entity_definitions`,
`unknown_fields`).
