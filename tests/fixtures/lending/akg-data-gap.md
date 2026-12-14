# What is the total loan amount per region where the loan was disbursed?

**Objective:** Sum loan amounts grouped by disbursement region.

**Status:** draft · **Resolution:** unresolved · **Logical components:** 2 · **Physical components:** 2

## Logical layer

| Entity | ID | Role | Note |
| --- | --- | --- | --- |
| Loan identity | `loan_identity` | subject | — |
| Region identity | `region_identity` | dimension | — |

## Physical layer

| Alias | Node ID | Dataset | Source | Grain | Role |
| --- | --- | --- | --- | --- | --- |
| loan | `sqlite:lending.loan` | `lending.main.loan` | sqlite `/srv/fixtures/lending.sqlite` | loan_id | anchor |
| region | `sqlite:lending.region` | `lending.main.region` | sqlite `/srv/fixtures/lending.sqlite` | region_id | dimension |

### Columns

| Column | Description | Notes |
| --- | --- | --- |
| loan.amount | approved loan amount | — |
| region.region_name | the region name | — |

## Unresolved reasons

- No catalog relationship records the region where a loan was disbursed (see gap `disbursement-region`); the path loan -> account -> region reflects the account's opening-branch region rather than loan disbursement.

## Data gaps

- **disbursement-region:** [missing_link] No relationship records the region where a loan was disbursed. The path loan -> account -> region carries the account's opening-branch region, a different role, so loan and region stay disconnected. Involves: entities `loan_identity`, `region_identity`; links `loan_identity->region_identity`; datasets loan, region; catalog refs `sqlite:lending.account`.
