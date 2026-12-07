# How many loans are there per region of the account's opening branch, including accounts with no loan?

**Objective:** Count loans by the opening region of their repayment account, keeping accounts without loans.

**Status:** draft · **Resolution:** resolved · **Logical components:** 1 · **Physical components:** 1

## Logical layer

| Entity | ID | Role | Note |
| --- | --- | --- | --- |
| Loan identity | `loan_identity` | subject | Primary entity counted per region. |
| Account identity | `account_identity` | bridge | Repayment account connecting loans to opening-branch region; accounts without loans are preserved. |
| Region identity | `region_identity` | dimension | Grouping dimension for opening branch region. |

### Entity links

- **Loan identity → Account identity** (`loan_identity` → `account_identity`)
  - Derived: multiplicity [many:1], match existence [always] across 1 common dataset(s)
  - Realized by: loan
- **Account identity → Region identity** (`account_identity` → `region_identity`)
  - Derived: multiplicity [many:1], match existence [unknown] across 1 common dataset(s)
  - Realized by: account

## Physical layer

| Alias | Dataset | Source | Grain | Role |
| --- | --- | --- | --- | --- |
| loan | `lending.main.loan` | sqlite `/srv/fixtures/lending.sqlite` | loan_id | anchor |
| account | `lending.main.account` | sqlite `/srv/fixtures/lending.sqlite` | account_id | bridge |
| region | `lending.main.region` | sqlite `/srv/fixtures/lending.sqlite` | region_id | dimension |

### Columns

| Column | Description | Notes / Values |
| --- | --- | --- |
| loan.loan_id | the id of the loan | — |
| loan.account_id | the account that repays the loan | — |
| account.account_id | the id of the account | — |
| account.region_id | region of the opening branch | — |
| region.region_id | the id of the region | — |
| region.region_name | the region name | — |

## Directed edges

### loan.account_id → account.account_id

- Every loan row matches exactly one account row.
- Each account row matches any number of loan rows; some match none.
- Note: Repayment account link between loans and accounts.

### account.region_id → region.region_id

- Each account row matches at most one region row; whether every account row matches is unknown.
- Each region row matches any number of account rows; some match none.

## Transformation layer

```sql
WITH account_loans AS (
  SELECT a.account_id, a.region_id, COUNT(l.loan_id) AS loan_count
  FROM account AS a
  LEFT JOIN loan AS l ON a.account_id = l.account_id
  GROUP BY a.account_id, a.region_id
)
SELECT r.region_id, r.region_name, SUM(al.loan_count) AS total_loans
FROM account_loans AS al
LEFT JOIN region AS r ON al.region_id = r.region_id
GROUP BY r.region_id, r.region_name
```

### Join proofs

- `account_loans`: `a` ⋈ `l` via **direct_edge** (D1-D8)
- `final`: `al` ⋈ `r` via **direct_edge** (D2-D10)

### Outputs

- **loans_per_region** (`final`, grain: `region_id`)

## Data gaps

- **region-match:** [metadata_unknown] Whether every account matches a region is unknown, so accounts may drop out of the grouping. Involves: datasets account, region; columns account.region_id.
