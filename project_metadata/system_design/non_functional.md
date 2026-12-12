# System design: non-functional

## Capacity

| ID | Clause |
| --- | --- |
| 1.1 | The service keeps one published snapshot and its immutable search and navigation indexes resident. Evicting a disposable cache may change performance but never response semantics. Serves `product/non_functional.md#1.1`. |
| 1.2 | Search performs exact and prefix lookup over the static trie, intersects per-word lookups for a multi-word query, then filters, deduplicates, orders stably, and limits per kind, with no dedicated relevance-ranking structure. Serves `product/non_functional.md#5.1`. |
| 1.3 | Graph computation runs outside the request event loop, with bounded concurrent computations and cancellation support. Serves `product/non_functional.md#1.1`. |
| 1.5 | Path search prunes entity links with no pivot passing the claim filters, and logical entities beyond the bound's distance to the target, before expansion, so each expansion can reach the target; it materializes no entity link collection for all pairs of logical entities, and a fixed enumeration bound turns a larger count into a lower bound. Serves `product/non_functional.md#1.1`. |

## Resilience

| ID | Clause |
| --- | --- |
| 2.1 | Publication promotes a fully built and reload-validated candidate in one replacement, keeps a transient backup until success, and restores the prior artifact if promotion fails. Serves `product/non_functional.md#2.3`. |
| 2.2 | `launchd` starts the service when the job is loaded on demand, never at login, and restarts it after an unexpected failure while the job stays loaded; on `SIGTERM` the service closes and removes its socket. Serves `product/non_functional.md#3.2`. |

## Security

| ID | Clause |
| --- | --- |
| 3.1 | Socket filesystem permissions restrict the service socket to the local user, and the service opens no network listener. Serves `product/non_functional.md#4.1`. |
| 3.2 | Accessors hold a path of information only, and no credential appears in YAML. Serves `product/non_functional.md#4.2`. |

## Observability

| ID | Clause |
| --- | --- |
| 4.1 | Validation findings name the invalid location and violated rule. Serves `product/non_functional.md#2.5`. |
| 4.2 | The build report lists every unknown dataset, entity-definition, and entity-link claim and every deterministic rule violation, located by stable IDs (and endpoint pair plus link position for entity links). Requested relationships between entity definitions expose their own derived unknown claims. Reporting does not require expanding the implicit pairwise graph. Serves `product/non_functional.md#2.5`. |

## Deployment

| ID | Clause |
| --- | --- |
| 5.1 | At most one graph service runs per user as an on-demand, user-owned `launchd` job, loading the current artifact from the service home or a path given at setup. Serves `product/non_functional.md#3.2`. |
| 5.2 | The current graph artifact lives at a caller-supplied path outside this repository. Serves `product/non_functional.md#2.3`. |
| 5.3 | Production and local development use the same socket interface and process model. Serves `product/non_functional.md#5.2`. |
