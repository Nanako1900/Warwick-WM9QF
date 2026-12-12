# Test fixtures

Small CSV files whose expected cleaning results can be worked out by hand.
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

Design points used by later stages:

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

Lines 21–23 only become duplicates after normalisation
(`test_clean_07_rows_duplicated_only_after_normalisation_are_merged`).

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

Row counts per cleaning step:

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

## Analytics on `tiny_clean.csv`

Expected values for the query, repository and analytics tests. Identifiers are assigned on
import in sorted order: items by name, baskets by date then member.

| Basket id | Key | Distinct items (quantity) | Size |
|---|---|---|---|
| 1 | `1_2015-01-05` | bread, butter, milk (2) | 3 |
| 2 | `2_2015-01-05` | bread, butter, jam, milk | 4 |
| 3 | `1_2015-01-12` | bread, eggs, milk | 3 |
| 4 | `3_2015-07-21` | eggs | 1 |

Item ids: bread 1, butter 2, eggs 3, jam 4, milk 5. N (baskets) = 4.

### Overview and rankings (Q01–Q04, Q12)

| Figure | Value | Working |
|---|---|---|
| Units / lines / members / items / baskets | 12 / 11 / 3 / 5 / 4 | quantities 2 + 10 × 1 |
| Date range | 2015-01-05 to 2015-07-21 | |
| Units (baskets) per item | milk 4 (3), bread 3 (3), butter 2 (2), eggs 2 (2), jam 1 (1) | milk 2 + 1 + 1 |
| Q02 order | milk, bread, butter, eggs, jam | butter and eggs tie on 2 units: by name |
| Q03 order | jam, butter, eggs, bread, milk | same tie, still by name |
| Q04 (member, baskets, units) | (1, 2, 7), (2, 1, 4), (3, 1, 1) | member 1: 4 + 3 units |
| Q12 (member, baskets, units, distinct items, first, last) | (1, 2, 7, 4, 2015-01-05, 2015-01-12), (2, 1, 4, 4, 2015-01-05, 2015-01-05), (3, 1, 1, 1, 2015-07-21, 2015-07-21) | member 1 bought bread, butter, eggs, milk |

The Q04 tie-break test adds `(9, 2015-01-05, jam)`: members 3 and 9 then both have 1 basket
and 1 unit, so 3 comes before 9.

### Trends and sizes (Q05–Q07, Q11)

| Figure | Value |
|---|---|
| Q05 baskets per month (change) | 2015-01: 3 (none); 2015-07: 1 (−2) |
| Q06 baskets per day | 2015-01-05: 2; 2015-01-12: 1; 2015-07-21: 1 |
| Q07 baskets per size | 1: 1; 3: 2; 4: 1 |
| Q11 top 3 per month by units | 2015-01: milk 4, bread 3, butter 2; 2015-07: eggs 1 |

### Pairs, triples and recommendations (Q08, Q09, Q13, Q14)

Q08, pairs per basket: basket 1 gives 3 pairs, basket 2 gives 6, basket 3 gives 3,
basket 4 none (12 in total):

| Pair | Baskets |
|---|---|
| (bread, milk) | 3 (baskets 1, 2, 3) |
| (bread, butter), (butter, milk) | 2 (baskets 1, 2) |
| (bread, eggs), (eggs, milk) | 1 (basket 3) |
| (bread, jam), (butter, jam), (jam, milk) | 1 (basket 2) |

Q09 for milk (in 3 baskets): confidence = together ÷ 3; lift = together × 4 ÷ (3 × baskets of
the other item).

| Item | Together | Confidence | Lift |
|---|---|---|---|
| bread | 3 | 1 | 3 × 4 ÷ (3 × 3) = 4/3 |
| butter | 2 | 2/3 | 2 × 4 ÷ (3 × 2) = 4/3 |
| eggs | 1 | 1/3 | 1 × 4 ÷ (3 × 2) = 2/3 |
| jam | 1 | 1/3 | 1 × 4 ÷ (3 × 1) = 4/3 |

By count: bread, butter, then eggs and jam tied on 1 (by name). By lift: bread, butter and jam
tie exactly on 4/3 (by name), then eggs. With a minimum of 2 baskets together: bread, butter.
For a fixed item, ordering by confidence is the same as ordering by count.

Q13, triples: basket 1 gives (bread, butter, milk); basket 3 gives (bread, eggs, milk);
basket 2 gives 4: (bread, butter, jam), (bread, butter, milk), (bread, jam, milk),
(butter, jam, milk). So (bread, butter, milk) has 2 and the other four 1.

Q14, member-level: member 1 bought {bread, butter, eggs, milk}, member 2 {bread, butter, jam,
milk}, member 3 {eggs}. (bread, butter), (bread, milk), (butter, milk) are shared by 2 members;
the six other pairs among those items by 1. Nine pairs in total.

### Repeat purchases and AI-ready tables (Q10, FR-4.12)

| Figure | Value | Working |
|---|---|---|
| Q10 | member 1 with 2 repeated items | bread and milk are in both of member 1's baskets; members 2 and 3 have one basket each |
| Member features | 3 rows | = Q12 |
| Basket transactions | 4 rows, by date then member | `1_2015-01-05` bread;butter;milk / `2_2015-01-05` bread;butter;jam;milk / `1_2015-01-12` bread;eggs;milk / `3_2015-07-21` eggs |

### Filters (`find_lines`)

Lines are ordered by date, member, item: basket 1 (3 lines), basket 2 (4), basket 3 (3),
basket 4 (1).

| Filter | Lines |
|---|---|
| member 1 | 6 (baskets 1 and 3) |
| item contains `milk` (any case) | 3 |
| day 2015-01-05 | 7 (baskets 1 and 2) |
| 2015-01-06 to 2015-12-31 | 4 (baskets 3 and 4) |
| member 1, item contains `b`, up to 2015-01-05 | 2 (bread and butter in basket 1) |
| year 2015 / 2014 / 2015-01 / 2015-07 | 11 / 0 / 10 / 1 |
| size ≥ 4 / ≤ 1 / exactly 3 | 4 / 1 / 6 |
| item `jam` and size ≥ 4 | 1: only the jam line, although its basket has 4 items |
| item in ≥ 3 / ≥ 2 / ≥ 4 baskets | 6 (bread, milk) / 10 (all but jam) / 0 |

## `earlier_schema.sql` — the database schema before the quantity limit

`storage/schema.sql` as it was before basket lines were limited to whole quantities from 1 to
1,000 and before `baskets` had data-version triggers. It builds a database such as an earlier
version of the program left behind, to check that creating the schema upgrades it in place
(`tests/unit/test_database.py`).
