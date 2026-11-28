# List each loan with its repayment account, and separately list customers with their home region.

**Objective:** Two disjoint facts: loans by repayment account, and customers by home region.

**Status:** draft · **Logical components:** 2 · **Physical components:** 2

## Logical layer

| Entity | ID | Role | Note |
| --- | --- | --- | --- |
| Loan identity | `loan_identity` | subject | — |
| Account identity | `account_identity` | dimension | — |
| Customer identity | `customer_identity` | subject | — |
| Region identity | `region_identity` | dimension | — |

### Entity links

- **Loan identity → Account identity** (`loan_identity` → `account_identity`)
  - Derived: multiplicity [many:1], match existence [always] across 1 common dataset(s)
  - Realized by: loan
- **Customer identity → Region identity** (`customer_identity` → `region_identity`)
  - Derived: multiplicity [many:1], match existence [always] across 1 common dataset(s)
  - Realized by: customer

## Physical layer

| Alias | Dataset | Source | Grain | Role |
| --- | --- | --- | --- | --- |
| loan | `lending.main.loan` | sqlite `/srv/fixtures/lending.sqlite` | loan_id | anchor |
| account | `lending.main.account` | sqlite `/srv/fixtures/lending.sqlite` | account_id | — |
| customer | `lending.main.customer` | sqlite `/srv/fixtures/lending.sqlite` | customer_id | anchor |
| region | `lending.main.region` | sqlite `/srv/fixtures/lending.sqlite` | region_id | — |

### Columns

| Column | Description | Usage |
| --- | --- | --- |
| loan.loan_id | the id of the loan | output |
| loan.account_id | the account that repays the loan | join |
| account.account_id | the id of the account | join, output |
| customer.customer_id | the id of the customer | output |
| customer.region_id | home region of the customer | join |
| region.region_id | the id of the region | join |
| region.region_name | the region name | output |

## Directed edges

### loan.account_id → account.account_id

- Every loan row matches exactly one account row.
- Each account row matches any number of loan rows; some match none.

### customer.region_id → region.region_id

- Every customer row matches exactly one region row.
- Each region row matches any number of customer rows; some match none.
