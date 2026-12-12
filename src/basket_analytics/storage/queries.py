"""The named query library Q01 to Q14.

Each query is fixed SQL with named placeholders (``:n``, ``:item`` ...). Five rules apply
throughout: every query with a ``LIMIT`` ends its ``ORDER BY`` with a name or
number so that ties come out in a fixed order; ``LIMIT :n`` with ``n = -1`` returns every
row; members and items are counted from the transaction tables, not from ``members`` and
``items``; ratios multiply by ``1.0`` first, because integer division truncates; and the pair
and triple queries (Q08, Q13, Q14) take each combination once with ``item_id <`` but name its
items in name order with the scalar ``min`` and ``max``, as the graph does, because identifiers
follow the names only right after an import, not after an item is added or renamed.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from basket_analytics.exceptions import InvalidInputError
from basket_analytics.models import SqlValue

UNLIMITED = -1
"""Value of ``:n`` that makes ``LIMIT :n`` return every row (SQLite's convention)."""

Q09_METRICS = ("count", "confidence", "lift")
"""The values of ``:metric`` that Q09's ``ORDER BY`` knows (any other orders by count): fixed by
the SQL, unlike the metrics registered in ``algorithms/metrics.py``."""


BEYOND_REQUIREMENTS = "beyond the requirements"
"""The :attr:`NamedQuery.requirement` of a query that no requirement asks for."""


@dataclass(frozen=True)
class NamedQuery:
    """One entry of the query library.

    Attributes:
        query_id: ``"Q01"`` to ``"Q14"``.
        title: Short English title.
        purpose: What the query answers, in one sentence, as the dashboard shows it.
        sql: The statement, with named placeholders.
        parameters: Names of the placeholders, all of which must be supplied.
        requirement: The identifiers of the requirements it serves, such as ``"FR-4.4"``,
            or :data:`BEYOND_REQUIREMENTS`; kept for the evidence file.
    """

    query_id: str
    title: str
    purpose: str
    sql: str
    parameters: tuple[str, ...] = ()
    requirement: str = field(kw_only=True)

    @property
    def traced_purpose(self) -> str:
        """The purpose followed by the requirement, as the evidence file states it."""
        return f"{self.purpose.removesuffix('.')} ({self.requirement})."

    def bind(self, params: Mapping[str, SqlValue] | None) -> dict[str, SqlValue]:
        """Return the parameters to execute with, after checking their names.

        Raises:
            InvalidInputError: If a declared parameter is missing or an unknown one is given.
        """
        given = dict(params or {})
        missing = [name for name in self.parameters if name not in given]
        unexpected = sorted(set(given) - set(self.parameters))
        if missing or unexpected:
            raise InvalidInputError(
                f"Query {self.query_id} takes the parameters {list(self.parameters)}; "
                f"missing {missing}, unexpected {unexpected}."
            )
        return given


_Q01 = """
SELECT (SELECT COALESCE(SUM(quantity), 0) FROM basket_items) AS units,
       (SELECT COUNT(*) FROM basket_items) AS basket_lines,
       (SELECT COUNT(DISTINCT member_id) FROM baskets) AS members,
       (SELECT COUNT(DISTINCT item_id) FROM basket_items) AS items,
       (SELECT COUNT(*) FROM baskets) AS baskets,
       (SELECT MIN(basket_date) FROM baskets) AS first_date,
       (SELECT MAX(basket_date) FROM baskets) AS last_date
"""

_ITEM_TOTALS = """
SELECT i.name AS item, SUM(bi.quantity) AS units, COUNT(*) AS baskets
FROM basket_items AS bi
JOIN items AS i USING (item_id)
GROUP BY bi.item_id
"""
_Q02 = _ITEM_TOTALS + "ORDER BY units DESC, item ASC\nLIMIT :n\n"
_Q03 = _ITEM_TOTALS + "ORDER BY units ASC, item ASC\nLIMIT :n\n"

_Q04 = """
SELECT member_id, COUNT(*) AS baskets, SUM(units) AS units
FROM v_basket_summary
GROUP BY member_id
ORDER BY baskets DESC, units DESC, member_id
LIMIT :n
"""

_Q05 = """
WITH monthly AS (
    SELECT strftime('%Y-%m', basket_date) AS month, COUNT(*) AS baskets
    FROM baskets
    GROUP BY month
)
SELECT month, baskets, baskets - LAG(baskets) OVER (ORDER BY month) AS change
FROM monthly
ORDER BY month
"""

_Q06 = """
SELECT basket_date AS day, COUNT(*) AS baskets
FROM baskets
GROUP BY basket_date
ORDER BY basket_date
"""

_Q07 = """
SELECT distinct_items AS basket_size, COUNT(*) AS baskets
FROM v_basket_summary
GROUP BY distinct_items
ORDER BY distinct_items
"""

_Q08 = """
SELECT min(ia.name, ib.name) AS item_a, max(ia.name, ib.name) AS item_b,
       COUNT(*) AS baskets_together
FROM basket_items AS a
JOIN basket_items AS b ON a.basket_id = b.basket_id AND a.item_id < b.item_id
JOIN items AS ia ON ia.item_id = a.item_id
JOIN items AS ib ON ib.item_id = b.item_id
GROUP BY a.item_id, b.item_id
ORDER BY baskets_together DESC, item_a, item_b
LIMIT :n
"""

_Q09 = """
WITH target AS (
    SELECT bi.item_id, COUNT(*) AS baskets
    FROM basket_items AS bi
    JOIN items AS i USING (item_id)
    WHERE i.name = :item
    GROUP BY bi.item_id
),
item_baskets AS (
    SELECT item_id, COUNT(*) AS baskets
    FROM basket_items
    GROUP BY item_id
),
pairs AS (
    SELECT other.item_id, COUNT(*) AS together
    FROM target
    JOIN basket_items AS mine ON mine.item_id = target.item_id
    JOIN basket_items AS other
         ON other.basket_id = mine.basket_id AND other.item_id <> mine.item_id
    GROUP BY other.item_id
    HAVING COUNT(*) >= :min_count
)
SELECT i.name AS item,
       p.together,
       p.together * 1.0 / target.baskets AS confidence,
       p.together * 1.0 * (SELECT COUNT(*) FROM baskets)
           / (target.baskets * ib.baskets) AS lift
FROM pairs AS p
CROSS JOIN target
JOIN item_baskets AS ib ON ib.item_id = p.item_id
JOIN items AS i ON i.item_id = p.item_id
ORDER BY CASE :metric
             WHEN 'lift' THEN lift
             WHEN 'confidence' THEN confidence
             ELSE p.together
         END DESC,
         item
LIMIT :n
"""

_Q10 = """
WITH member_item_baskets AS (
    SELECT b.member_id, bi.item_id, COUNT(*) AS baskets
    FROM basket_items AS bi
    JOIN baskets AS b USING (basket_id)
    GROUP BY b.member_id, bi.item_id
    HAVING COUNT(*) > 1
)
SELECT member_id, COUNT(*) AS repeated_items
FROM member_item_baskets
GROUP BY member_id
ORDER BY repeated_items DESC, member_id
LIMIT :n
"""

_Q11 = """
WITH monthly AS (
    SELECT strftime('%Y-%m', b.basket_date) AS month, bi.item_id, SUM(bi.quantity) AS units
    FROM basket_items AS bi
    JOIN baskets AS b USING (basket_id)
    GROUP BY month, bi.item_id
),
ranked AS (
    SELECT month, item_id, units,
           RANK() OVER (PARTITION BY month ORDER BY units DESC) AS rank
    FROM monthly
)
SELECT r.month, r.rank, i.name AS item, r.units
FROM ranked AS r
JOIN items AS i USING (item_id)
WHERE r.rank <= :n
ORDER BY r.month, r.rank, item
"""

_Q12 = """
SELECT b.member_id,
       COUNT(DISTINCT b.basket_id) AS baskets,
       SUM(bi.quantity) AS units,
       COUNT(DISTINCT bi.item_id) AS distinct_items,
       MIN(b.basket_date) AS first_date,
       MAX(b.basket_date) AS last_date
FROM baskets AS b
JOIN basket_items AS bi USING (basket_id)
GROUP BY b.member_id
ORDER BY b.member_id
"""

_Q13 = """
SELECT min(ia.name, ib.name, ic.name) AS item_a,
       max(min(ia.name, ib.name), min(max(ia.name, ib.name), ic.name)) AS item_b,
       max(ia.name, ib.name, ic.name) AS item_c,
       COUNT(*) AS baskets_together
FROM basket_items AS a
JOIN basket_items AS b ON b.basket_id = a.basket_id AND a.item_id < b.item_id
JOIN basket_items AS c ON c.basket_id = a.basket_id AND b.item_id < c.item_id
JOIN items AS ia ON ia.item_id = a.item_id
JOIN items AS ib ON ib.item_id = b.item_id
JOIN items AS ic ON ic.item_id = c.item_id
GROUP BY a.item_id, b.item_id, c.item_id
HAVING COUNT(*) >= :min_count
ORDER BY baskets_together DESC, item_a, item_b, item_c
LIMIT :n
"""

_Q14 = """
WITH member_items AS (
    SELECT DISTINCT b.member_id, bi.item_id
    FROM basket_items AS bi
    JOIN baskets AS b USING (basket_id)
)
SELECT min(ia.name, ib.name) AS item_a, max(ia.name, ib.name) AS item_b,
       COUNT(*) AS members_together
FROM member_items AS a
JOIN member_items AS b ON a.member_id = b.member_id AND a.item_id < b.item_id
JOIN items AS ia ON ia.item_id = a.item_id
JOIN items AS ib ON ib.item_id = b.item_id
GROUP BY a.item_id, b.item_id
ORDER BY members_together DESC, item_a, item_b
LIMIT :n
"""

_LIMIT = ("n",)

NAMED_QUERIES = (
    NamedQuery(
        "Q01",
        "Dataset overview",
        "Units, basket lines, members, items and baskets, all counted from the transaction "
        "tables, and the first and last basket date.",
        _Q01,
        requirement="FR-4.1",
    ),
    NamedQuery(
        "Q02",
        "Most purchased items",
        "The :n items with the most units, with the number of baskets containing each; "
        "ties by name.",
        _Q02,
        _LIMIT,
        requirement="FR-4.2",
    ),
    NamedQuery(
        "Q03",
        "Least purchased items",
        "The :n items with the fewest units; ties by name.",
        _Q03,
        _LIMIT,
        requirement="FR-4.2",
    ),
    NamedQuery(
        "Q04",
        "Most active members",
        "The :n members with the most baskets, with their units; ties by units, then by "
        "member number.",
        _Q04,
        _LIMIT,
        requirement="FR-4.3",
    ),
    NamedQuery(
        "Q05",
        "Baskets per month",
        "Baskets in each month and the change from the previous month, using LAG.",
        _Q05,
        requirement="FR-4.4",
    ),
    NamedQuery("Q06", "Baskets per day", "Baskets on each day.", _Q06, requirement="FR-4.4"),
    NamedQuery(
        "Q07",
        "Basket size distribution",
        "How many baskets hold each number of distinct items.",
        _Q07,
        requirement="FR-4.5",
    ),
    NamedQuery(
        "Q08",
        "Most common item pairs",
        "Pairs of items by the number of baskets containing both, each pair once.",
        _Q08,
        _LIMIT,
        requirement="FR-4.6",
    ),
    NamedQuery(
        "Q09",
        "Customers who bought this also bought",
        "Items sharing at least :min_count baskets with :item, with confidence and lift, "
        "ordered by :metric (count, confidence or lift), then by name.",
        _Q09,
        ("item", "min_count", "metric", "n"),
        requirement="FR-4.7",
    ),
    NamedQuery(
        "Q10",
        "Repeat purchases",
        "Members who bought the same item in more than one basket, with the number of such items.",
        _Q10,
        _LIMIT,
        requirement="FR-4.10",
    ),
    NamedQuery(
        "Q11",
        "Top items per month",
        "Items ranked :n or better by units within each month, using RANK().",
        _Q11,
        _LIMIT,
        requirement=BEYOND_REQUIREMENTS,
    ),
    NamedQuery(
        "Q12",
        "Member activity",
        "Baskets, units, distinct items and first and last basket date of every member.",
        _Q12,
        requirement="FR-4.3, FR-4.12",
    ),
    NamedQuery(
        "Q13",
        "Most common item triples",
        "Sets of three items sharing at least :min_count baskets, by a three-way self-join.",
        _Q13,
        ("min_count", "n"),
        requirement="FR-4.14",
    ),
    NamedQuery(
        "Q14",
        "Member-level item pairs",
        "Pairs of items by the number of members who bought both, in any of their baskets.",
        _Q14,
        _LIMIT,
        requirement="FR-4.15",
    ),
)


class QueryLibrary:
    """The named queries, looked up by identifier and iterated in order."""

    def __init__(self) -> None:
        """Create the library holding :data:`NAMED_QUERIES`."""
        self._queries = MappingProxyType({query.query_id: query for query in NAMED_QUERIES})

    def get(self, query_id: str) -> NamedQuery:
        """Return the query with this identifier.

        Raises:
            InvalidInputError: If there is no such query.
        """
        try:
            return self._queries[query_id]
        except KeyError as error:
            known = ", ".join(self._queries)
            message = f"There is no named query {query_id!r}; choose one of {known}."
            raise InvalidInputError(message) from error

    def __iter__(self) -> Iterator[NamedQuery]:
        """Iterate over the queries in identifier order."""
        return iter(self._queries.values())
