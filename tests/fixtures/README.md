# Test fixtures

Small CSV files whose expected cleaning results can be worked out by hand (docs/05 §2).
Line numbers below are file lines; line 1 is the header. Dates in the files use the
dataset's day-first format `%d-%m-%Y`, so `05-01-2015` is 5 January 2015 and
`12-01-2015` is 12 January 2015.

## `tiny_clean.csv` — 12 rows, already clean

| Basket key | Member | Date | Items (quantity) | File lines |
|---|---|---|---|---|
| `1_2015-01-05` | 1 | 2015-01-05 | milk (2), bread, butter | 2–5 (milk appears twice: lines 2 and 5) |
| `1_2015-01-12` | 1 | 2015-01-12 | milk, bread, eggs | 6–8 |
| `2_2015-01-05` | 2 | 2015-01-05 | milk, bread, butter, jam | 9–12 |
| `3_2015-07-21` | 3 | 2015-07-21 | eggs (single-item basket) | 13 |

Expected after cleaning:

| Figure | Value | Working |
|---|---|---|
| Raw rows | 12 | |
| Rejected rows | 0 | |
| Normalised item names | 0 | every name is already lower-case and trimmed |
| Duplicate groups / merged rows | 1 / 1 | (1, 2015-01-05, milk) occurs twice |
| Quantity distribution | 1: 10, 2: 1 | 10 + 2 × 1 = 12 units |
| Basket lines | 11 | 3 + 3 + 4 + 1 |
| Baskets / members / items | 4 / 3 / 5 | items: bread, butter, eggs, jam, milk |
| Date range | 2015-01-05 to 2015-07-21 | 3 distinct dates |

Design points required by docs/05 §2, used by later stages:

- a pair in more than two baskets: (bread, milk) is together in 3 baskets; (butter, milk) and
  (bread, butter) in 2;
- a single-item basket: `3_2015-07-21`;
- a tie: for milk, eggs and jam are both together with it in exactly 1 basket.

## `tiny_dirty.csv` — `tiny_clean.csv` (lines 2–13) plus 12 problem rows (lines 14–25)

| Line | Row | Expected outcome |
|---|---|---|
| 14 | `4,05-01-2015,` | rejected, `missing_value` (empty item) |
| 15 | `,12-01-2015,milk` | rejected, `missing_value` (empty member) |
| 16 | `5,"   ",bread` | rejected, `missing_value` (whitespace-only date) |
| 17 | `abc,12-01-2015,milk` | rejected, `invalid_member` (not a number) |
| 18 | `0,12-01-2015,milk` | rejected, `invalid_member` (not positive) |
| 19 | `6,31-02-2015,milk` | rejected, `invalid_date` (no 31 February) |
| 20 | `7,2015/01/05,milk` | rejected, `invalid_date` (wrong format) |
| 21 | `1,05-01-2015," Bread "` | becomes `bread`; merges with line 3 → bread quantity 2 in `1_2015-01-05` |
| 22 | `2,05-01-2015,MILK` | becomes `milk`; merges with line 9 |
| 23 | `2,05-01-2015,"milk "` | becomes `milk`; merges with lines 9 and 22 → milk quantity 3 in `2_2015-01-05` |
| 24 | `8,21-07-2015," Whole  Milk "` | becomes `whole milk` (new member 8, new basket) |
| 25 | `8,21-07-2015,NA` | kept as the string `NA` (not a missing value); becomes `na` |

Lines 21–23 only become duplicates after normalisation (T-CLEAN-07).

Expected after cleaning:

| Figure | Value | Working |
|---|---|---|
| Raw rows | 24 | 12 + 12 |
| Rejected: `missing_value` / `invalid_member` / `invalid_date` | 3 / 2 / 2 | total 7 |
| Rows passing steps 2–4 | 17 | 24 − 7 |
| Normalised item names | 5 | `' Bread '`, `' Whole  Milk '`, `'MILK'`, `'NA'`, `'milk '` |
| Duplicate groups / merged rows | 3 / 4 | 1_2015-01-05 milk (2 rows), 1_2015-01-05 bread (2), 2_2015-01-05 milk (3) |
| Quantity distribution | 1: 10, 2: 2, 3: 1 | 10 + 4 + 3 = 17 units |
| Basket lines | 13 | 17 − 4; per basket 3 + 3 + 4 + 1 + 2 |
| Baskets / members / items | 5 / 4 / 7 | members 1, 2, 3, 8; items add `whole milk` and `na` |
| Date range | 2015-01-05 to 2015-07-21 | |

Row counts per cleaning step (docs/03 §1):

| Step | Before | After |
|---|---|---|
| 1 `validate_columns` | 24 | 24 |
| 2 `reject_missing_values` | 24 | 21 |
| 3 `parse_member_ids` | 21 | 19 |
| 4 `parse_dates` | 19 | 17 |
| 5 `normalise_item_names` | 17 | 17 |
| 6 `merge_duplicates` | 17 | 13 |
| 7 `add_basket_keys` | 13 | 13 |

## `missing_column.csv`

Has `Member_number` and `itemDescription` but no `Date` column. Loading or cleaning it must
raise `MissingColumnsError` naming `Date`.
