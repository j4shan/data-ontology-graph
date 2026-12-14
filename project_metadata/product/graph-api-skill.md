# Product requirements: graph API skill

In the skill context, an abstract knowledge graph (AKG) is a three-layer evidence and transformation blueprint—linking business-term logical entities and certified, conditional entity links (`logical`) to catalog-grounded datasets with mandatory row-key grain, stated pivot realizations when cited, and concrete directed edges (`physical`), and closing over them with proof-tagged dialect-neutral ANSI SQL CTEs (`transformation`) or an evidence-backed `unresolved` outcome.

## Purpose

- **Tool discovery:** Document the graph service API and how to invoke it through the installed local CLI client.
- **Analytical workflow:** Guide agents through a bounded two-phase iterative spiral workflow (`logical` and `physical` discovery in Pass 1 with short-circuit to `unresolved` on confirmed blockers; closed Layer-3 transformation synthesis in Pass 2 with bounded spiral refinement), large-response context discipline, and three-layer AKG authoring and validation.

## Non-goals

The skill does not execute SQL against source databases, read row-level source data, or supply data statistics.

## Tool and API access

| ID | Clause |
| --- | --- |
| 1.1 | Provide complete, up-to-date graph service API documentation covering all served methods, parameters, bounds, and response schemas. |
| 1.2 | The skill contains no references to project source code. Required public contracts, including the AKG JSON Schema and format guide, live inside the skill directory. |
| 1.3 | The skill imposes no rules restricting resource usage such as API call counts. |

## Distribution and Setup

| ID | Clause |
| --- | --- |
| 2.1 | The skill follows the Agent Skills open standard as a declarative, script-free user-scoped skill (`~/.agents/skills/query-graph-api`). Its setup section names the installed local CLI prerequisites (`data-ontology-graph-client` and `data-ontology-graph-akg` on `PATH`). |
| 2.2 | The installed CLI locates the local graph service via the shared per-user service home without requiring user configuration and starts the on-demand daemon automatically when needed. |
| 2.3 | A future release will target a Model Context Protocol (MCP) server. |

## Best Practices for AI Agents

| ID | Clause |
| --- | --- |
| 3.1 | Follow a bounded two-phase spiral workflow (`max_iterations = 2` default): in Pass 1, discover business entities via structured-field `search`, inspect certified entity links (`get_entity_links` at `standard` for breadth and `full` with `target_identity_ids` to hydrate stated `pivots`), and explore logical connectivity (`find_paths`, `find_independent_routes`, `find_connecting_subgraphs` with ubiquitous-hub avoidance), recording each cited link's `entity_link_id`, `reading`, `condition`, and claims (or a `missing_link` gap when no certified link connects two entities); then resolve realizing datasets with mandatory row-key `grain`, column `description`, stated pivot definitions when cited, and concrete directed edges (`get_entity_definitions`, `get_dataset`, `get_dataset_edges`, `get_relationship`), short-circuiting directly to `resolution: "unresolved"` with `unresolved_reasons` and `gaps` if a blocking catalog absence, unsatisfiable link condition, or blocking `unknown` is confirmed; in Pass 2, synthesize the Layer-3 proof-tagged ANSI SQL CTEs strictly over Layers 1 and 2—applying each cited link's `condition` alongside the dataset's `grain`, documenting how each conditional link's condition is handled in `logical.links[].usage.note` or a `physical.pivots[].usage.note` with the same `(entity_link_id, reading)` (required before `finalize`, whether enforced by a Layer-3 predicate or already satisfied by the dataset), and using `:param` bindings when column `description` lacks exact domain codes—backtracking once to Pass 1 if a missing catalog dependency is uncovered, and pruning unused Layer-2 columns on `resolved` AKGs. |
| 3.2 | Keep working context compact on large catalogs by batching independent lookups via ordered JSON-RPC batch calls (up to 50 requests), keeping `search` narrow (`kind` among `identity`, `dataset`, `entity_definition`, `column`, and bounded `limit`), defaulting to `detail: "standard"` for breadth and inspecting threshold-overflow summaries (`detail_omitted: true` with `summary`, `column_summary`, or `entity_definition_summary`; `links_omitted: true` on path search) before drilling in with selectors (`target_identity_ids` up to 50 distinct on `get_entity_links`, `get_dataset_edges`, and `get_entity_definitions`; source `identity_id` + `from_dataset_columns` on `get_dataset_edges`; `column_names`, `column_query`, and `identity_ids` on `get_dataset`), requesting `detail: "full"` with an explicit selector where required (`target_identity_ids` on `get_entity_links`; `target_identity_ids` or `identity_id` + `from_dataset_columns` on `get_dataset_edges`) and on `get_dataset` (where `node_id` is the selector) when full column/definition records are needed, using direct `get_relationship` lookups once endpoint definition IDs are known, handling cooperative cancellation (`-32008`) cleanly, programmatically slicing stashed large responses from the CLI's summary pointer, and pruning unused Layer-2 columns on `resolved` AKGs. |

Note: the graph model has no statistics fields. The metadata category is covered in future product roadmap.
