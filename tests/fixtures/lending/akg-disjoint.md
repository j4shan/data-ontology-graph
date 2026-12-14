# List each loan with its repayment account, and separately list customers with their home region.

**Objective:** Two disjoint facts: loans by repayment account, and customers by home region.

**Status:** draft · **Resolution:** resolved · **Logical components:** 2 · **Physical components:** 2

## Logical layer

| Entity | ID | Role | Note |
| --- | --- | --- | --- |
| Loan identity | `loan_identity` | subject | — |
| Account identity | `account_identity` | dimension | — |
| Customer identity | `customer_identity` | subject | — |
| Region identity | `region_identity` | dimension | — |

### Entity links

- **Loan identity → Account identity** (`L3`, `reverse`): *repays* (reversed)
  - Claims: many:1, always / optional
  - Realized by: loan (`sqlite:lending.loan`)
- **Customer identity → Region identity** (`L6`, `forward`): *resides in*
  - Claims: many:1, always / optional
  - Realized by: customer (`sqlite:lending.customer`)

## Physical layer

| Alias | Node ID | Dataset | Source | Grain | Role |
| --- | --- | --- | --- | --- | --- |
| loan | `sqlite:lending.loan` | `lending.main.loan` | sqlite `/srv/fixtures/lending.sqlite` | loan_id | anchor |
| account | `sqlite:lending.account` | `lending.main.account` | sqlite `/srv/fixtures/lending.sqlite` | account_id | — |
| customer | `sqlite:lending.customer` | `lending.main.customer` | sqlite `/srv/fixtures/lending.sqlite` | customer_id | anchor |
| region | `sqlite:lending.region` | `lending.main.region` | sqlite `/srv/fixtures/lending.sqlite` | region_id | — |

### Columns

| Column | Description | Notes |
| --- | --- | --- |
| loan.loan_id | the id of the loan | — |
| loan.account_id | the account that repays the loan | — |
| account.account_id | the id of the account | — |
| customer.customer_id | the id of the customer | — |
| customer.region_id | home region of the customer | — |
| region.region_id | the id of the region | — |
| region.region_name | the region name | — |

## Directed edges

### loan.account_id → account.account_id

- Every loan row matches exactly one account row.
- Each account row matches any number of loan rows; a row may have no match.

### customer.region_id → region.region_id

- Every customer row matches exactly one region row.
- Each region row matches any number of customer rows; a row may have no match.

## Transformation layer

```sql
WITH loans_by_account AS (
  SELECT l.loan_id, a.account_id
  FROM loan AS l
  INNER JOIN account AS a ON l.account_id = a.account_id
),
customers_by_region AS (
  SELECT c.customer_id, r.region_id, r.region_name
  FROM customer AS c
  INNER JOIN region AS r ON c.region_id = r.region_id
)
SELECT customer_id, region_id, region_name FROM customers_by_region
```

### Join proofs

- `loans_by_account`: `l` ⋈ `a` via **direct_edge** (D1-D9)
- `customers_by_region`: `c` ⋈ `r` via **direct_edge** (D7-D10)

### Outputs

- **loans_by_account** (`loans_by_account`, grain: `loan_id`)
- **customers_by_region** (`customers_by_region`, grain: `customer_id`)
