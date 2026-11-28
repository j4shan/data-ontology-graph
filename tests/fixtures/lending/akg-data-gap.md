# What is the total loan amount per region where the loan was disbursed?

**Objective:** Sum loan amounts grouped by disbursement region.

**Status:** draft · **Logical components:** 2 · **Physical components:** 2

## Logical layer

| Entity | ID | Role | Note |
| --- | --- | --- | --- |
| Loan identity | `loan_identity` | subject | — |
| Region identity | `region_identity` | dimension | — |

## Physical layer

| Alias | Dataset | Source | Grain | Role |
| --- | --- | --- | --- | --- |
| loan | `lending.main.loan` | sqlite `/srv/fixtures/lending.sqlite` | loan_id | anchor |
| region | `lending.main.region` | sqlite `/srv/fixtures/lending.sqlite` | region_id | dimension |

### Columns

| Column | Description | Usage |
| --- | --- | --- |
| loan.amount | approved loan amount | measure |
| region.region_name | the region name | group, output |

## Data gaps

- **disbursement-region:** [missing_link] No relationship records the region where a loan was disbursed. The path loan -> account -> region carries the account's opening-branch region, a different role, so loan and region stay disconnected. Involves: entities `loan_identity`, `region_identity`; links `loan_identity->region_identity`; datasets loan, region; catalog refs `sqlite:lending.account`.
