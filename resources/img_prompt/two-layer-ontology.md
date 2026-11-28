# Figure Prompt: Two-Layer Ontology (Logical + Physical Dataset Isolation & Interconnect)

Target image: `resources/img/two-layer-ontology.png`

## Concept to illustrate
The separation and interconnection between the Logical Layer (business entities and cross-entity semantics) and the Physical Dataset Layer (heterogeneous storage datasets and column realizations) in Data Ontology Graph.

## Visual specification
- Clean, modern technical architecture diagram in landscape 16:9 layout on a crisp white/off-white background (`#FAFBFD`) with a subtle rounded frame so it renders cleanly in both light and dark GitHub themes.
- Typography: clean sans-serif headings, monospace for IDs (`identity_id`, `D1`, `D8`, `X1`, `D1-D8`). High contrast, crisp legible text, generous padding, zero overlapping text.
- **Top Band — Logical Layer (Business Semantics)** in cool indigo/teal tint (`#EEF4FF` container, `#2563EB` border):
  - Title: `LOGICAL LAYER — Business Entities & Cross-Entity Semantics`
  - Subtitle: `Storage-independent vocabulary; no SQL tables or column names`
  - Three rounded entity nodes:
    - `customer` (`identity_id`)
    - `order` (`identity_id`)
    - `calendar_day` (`identity_id`)
  - Solid labeled business link between `customer` and `order`: `Stated Relationship (X1)` with badge `1:many | optional / always` ("A customer places zero or more orders")
  - Dashed link between `order` and `calendar_day`: `Inferred Entity Link` (co-occurs on common dataset) + optional stated note ("placed on / shipped on")
- **Middle Isolation & Interconnect Boundary** (horizontal dashed divider with clear label):
  - Label: `LAYER ISOLATION & INTERCONNECT — Entity Definitions (D<n>) bind physical columns to logical entities`
  - Vertical connector arrows crossing the boundary from Physical Entity Definitions up to their registered `identity_id`s:
    - `D1` on `pg:erp.customers` → `customer`
    - `D2` on `pg:erp.orders` → `customer`
    - `D3` on `pg:erp.orders` → `order`
    - `D4` on `pg:erp.orders` → `calendar_day` (role: "order date")
    - `D5` on `kafka:events.shipments` → `order`
    - `D6` on `kafka:events.shipments` → `calendar_day` (role: "ship date")
- **Bottom Band — Physical Dataset Layer (Addressable Data Resources)** in warm slate/amber tint (`#FFF8EE` container, `#D97706` border):
  - Title: `PHYSICAL DATASET LAYER — Heterogeneous Addressable Datasets`
  - Subtitle: `Credential-free accessors, explicit grain, physical columns, and entity definitions`
  - Three dataset cards side by side:
    1. `pg:erp.customers` (`accessor: postgresql`, `grain: [id]`) containing definition badge `D1: [id] → customer`
    2. `pg:erp.orders` (`accessor: postgresql`, `grain: [order_id]`) containing definitions `D2: [cust_id] → customer`, `D3: [order_id] → order`, `D4: [order_dt] → calendar_day`
    3. `kafka:events.shipments` (`accessor: kafka`, `grain: [shipment_id]`) containing definitions `D5: [ord_ref] → order`, `D6: [ship_dt] → calendar_day`
  - Curved horizontal derived edges between definitions of the SAME logical entity:
    - Between `D1` and `D2`: `Derived Edge D1-D2 (via customer)`
    - Between `D3` and `D5`: `Derived Edge D3-D5 (via order)`
  - Small callout box at bottom right:
    `Key Isolation Rule: Derived physical edges (D<i>-D<j>) are computed on demand from shared identity_id membership. Stated logical claims (X<n>) and derived physical claims stay independent.`
