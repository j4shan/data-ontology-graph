# Figure Prompt: Claim Properties — Multiplicity & Match Existence Derivation

Target image: `resources/img/claim-derivation.png`

## Concept to illustrate
How Data Ontology Graph derives directional relationship claims (`multiplicity` and `match_existence`) from entity-definition properties (`unique`, `total`, `conforms`, `entity_universe`), while treating `unknown` as an explicit first-class typed claim and keeping multiplicity and match existence independent.

## Visual specification
- Clean, modern technical diagram in landscape 16:9 layout on a crisp off-white background (`#FAFBFD`) with subtle rounded card containers, crisp sans-serif text, monospace for property/value names, generous whitespace, high contrast.
- Header: `Claim Derivation: Multiplicity & Match Existence`
- Subtitle: `Derived directionally from entity-definition properties — never guessed, with "unknown" preserved explicitly`
- **Left Panel — Multiplicity (derived from `unique` on A and B)** in blue-slate styling:
  - Compact clean 3x3 truth-table matrix for direction `A → B`:
    - Rows: `A.unique = true`, `A.unique = false`, `A.unique = unknown`
    - Columns: `B.unique = true`, `B.unique = false`, `B.unique = unknown`
    - Cells:
      - `(true, true)` → `1:1` (green badge)
      - `(true, false)` → `1:many` (blue badge)
      - `(false, true)` → `many:1` (blue badge)
      - `(false, false)` → `many:many` (amber badge)
      - Any row/col with `unknown` → `unknown` (gray badge)
- **Right Panel — Match Existence (derived from `total`, `conforms`, `entity_universe`)** in emerald/teal styling:
  - Clean 3-outcome flow for direction `A → B`:
    - `always` (emerald badge): `A.total = true` (no nulls) AND `A keys ⊆ B keys` (e.g., `A.conforms = true` & `B.entity_universe = complete`, or explicit containment evidence)
    - `optional` (amber badge): `A.total = false` (null keys allowed) OR `A keys ⊄ B keys` (e.g., `A = complete` & `B = partial`)
    - `unknown` (gray badge): Unassessed input or unestablished containment → recorded in `unknown_fields`
- **Bottom Banner — Worked Directional Example (Independence & Asymmetry)** in clean slate card:
  - Visual arrow between two dataset definition pills:
    - Left pill: `orders [customer_id]` (`unique: false`, `total: false`, `conforms: true`, `universe: partial`)
    - Right pill: `customers [id]` (`unique: true`, `total: true`, `conforms: true`, `universe: complete`)
  - Top arrow (`orders → customers`): `multiplicity: many:1` + `match_existence: optional` (guest orders may have null `customer_id`)
  - Bottom arrow (`customers → orders`): `reverse_multiplicity: 1:many` + `reverse_match_existence: optional` (complete customers vs. partial orders)
  - Footnote callout: `Multiplicity and match existence are orthogonal claims. A many:1 edge can still be optional.`
