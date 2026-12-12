"""What the benchmark measured, in words: the findings section of ``benchmark_summary.md``.

One sentence per experiment and a last one naming the slowest operation at the largest scale
(NFR-11), all computed from the report. They describe whatever was measured, so they stay
true for any settings and any machine: a single scale, a heap that is never faster than the
sort, ties, times of zero and experiments without results are stated as they are.

Ratios are written "x times as long" (or as many, as large, as fast), with one decimal so a
ratio below 1 reads correctly too, and without decimals from 100 up, where a tenth means
nothing. A ratio over a time or size of zero is "infinitely many", or 1.0 if both are zero.
"""

import math
from collections.abc import Iterable, Sequence

from basket_analytics.algorithms.benchmark import (
    ASCENDING_ORDER,
    CANDIDATE_ORDERS,
    RANDOM_ORDER,
    GraphBuildTiming,
    TopKTiming,
)
from basket_analytics.analytics.benchmark_service import BenchmarkReport, ScaleResult
from basket_analytics.storage.sql_benchmark import LookupTiming

FINDINGS_TITLE = "What the measurements show"
WHOLE_RATIO = 100
"""Ratios from this value up are written without decimals."""
MS_PER_SECOND = 1_000
GRAPH_PAIRS = "building the graph from baskets already in memory and taking its heaviest pairs"
SQL_PAIRS = "the SQL self-join Q08"
READ_BASKETS = "reading the baskets from the database"
GRAPH_BUILD = "building the graph"
INDEX_REASON = (
    "Without its index a lookup reads its whole table, which grows with the scale; with it, "
    "only about the rows it finds, so an index gains most where the rows found grow least."
)
"""Why the speed-ups differ between the lookups; the rows found before it give the figures."""
ORDER_PHRASES = {
    RANDOM_ORDER: "With the candidates in random order",
    ASCENDING_ORDER: (
        "With the candidates in ascending order of score, so that every candidate displaces "
        "the heap's worst entry"
    ),
}
"""How the top-k finding introduces each order of the candidates."""


def findings_markdown(report: BenchmarkReport) -> str:
    """The findings section: a bullet per experiment, then the slowest operation."""
    bullets = [
        graph_build_finding(report.graph_build),
        top_k_finding(report.top_k),
        lookups_finding(report.scales),
        pairs_finding(report.scales),
    ]
    listed = "\n".join(f"- {sentence}" for sentence in bullets)
    return f"## {FINDINGS_TITLE}\n\n{listed}\n\n{bottleneck_finding(report)}"


def graph_build_finding(rows: Sequence[GraphBuildTiming]) -> str:
    """How the graph's build time grew against the number of baskets, smallest to largest."""
    if not rows:
        return "Graph construction was not timed."
    first = min(rows, key=lambda row: row.scale)
    last = max(rows, key=lambda row: row.scale)
    if first.scale == last.scale:
        return (
            f"Building the graph from {first.baskets:,} baskets took {_ms(first.seconds)}; "
            f"only scale {first.scale} was measured, so there is no growth to compare."
        )
    return (
        f"From scale {first.scale} to scale {last.scale} the number of baskets went from "
        f"{first.baskets:,} to {last.baskets:,} ({_times(last.baskets, first.baskets)} as many) "
        f"and the time to build the graph from {_ms(first.seconds)} to {_ms(last.seconds)} "
        f"({_times(last.seconds, first.seconds)} as long)."
    )


def top_k_finding(rows: Sequence[TopKTiming]) -> str:
    """For each order, where the heap beats the sort; then the peak memory of both.

    The known orders come first, in the order of :data:`CANDIDATE_ORDERS`, then any other.
    """
    if not rows:
        return "The bounded heap and the full sort were not timed."
    seen = [row.order for row in rows]
    orders = [order for order in CANDIDATE_ORDERS if order in seen]
    orders += [order for order in dict.fromkeys(seen) if order not in CANDIDATE_ORDERS]
    sentences = [
        _order_finding(order, [row for row in rows if row.order == order]) for order in orders
    ]
    return " ".join([*sentences, _heap_memory(rows, len(orders))])


def _order_finding(order: str, rows: Sequence[TopKTiming]) -> str:
    """Where the heap beats the sort with the candidates in one order, and the time ratio."""
    largest = max(rows, key=lambda row: row.candidates)
    phrase = ORDER_PHRASES.get(order, f"With the candidates in {order} order")
    return (
        f"{phrase}, {_heap_lead(rows)}; at n = {largest.candidates:,} the sort took "
        f"{_times(largest.sort_seconds, largest.heap_seconds)} as long as the heap."
    )


def _heap_memory(rows: Sequence[TopKTiming], orders: int) -> str:
    """The heap's largest peak memory against the sort's at the largest count."""
    heap_bytes = max(row.heap_peak_bytes for row in rows)
    count = max(row.candidates for row in rows)
    sort_bytes = max(row.sort_peak_bytes for row in rows if row.candidates == count)
    where = "The heap's" if orders == 1 else f"In {_all_orders(orders)} the heap's"
    return (
        f"{where} peak memory was at most {heap_bytes:,} bytes, as it keeps only "
        f"k = {rows[0].k} candidates; at n = {count:,} the sort's reached {sort_bytes:,} bytes, "
        f"{_times(sort_bytes, heap_bytes)} as large."
    )


def _all_orders(orders: int) -> str:
    return "both orders" if orders == 2 else "every order"  # noqa: PLR2004 - "both" means two


def lookups_finding(scales: Sequence[ScaleResult]) -> str:
    """The range, over the scales, of how many times faster each index made its lookup."""
    timings = [timing for row in scales for timing in row.lookups]
    if not timings:
        return "The lookups were not timed."
    names = dict.fromkeys(timing.lookup for timing in timings)
    parts = [f"the {name} lookup {_speed_ups(timings, name)} times as fast" for name in names]
    return (
        f"{_scale_span(scales)}, the indexes made {_listed(parts)}. "
        f"{_rows_found(_ends(scales), names)} {INDEX_REASON}"
    )


def pairs_finding(scales: Sequence[ScaleResult]) -> str:
    """Q08 against the graph from baskets in memory and with their read, at both ends.

    Q08 starts from the tables, while the graph's own time starts from baskets already in
    memory; so Q08 is compared with the graph alone and with the graph plus the time to read
    the baskets from the database, at the smallest and the largest scale.
    """
    if not scales:
        return "The SQL self-join Q08 and the graph were not timed."
    return " ".join(_pairs_at(row) for row in _ends(scales))


def bottleneck_finding(report: BenchmarkReport) -> str:
    """The slowest of the operations timed at the largest scale, all of them if they tie.

    The heap-versus-sort experiment is left out: it runs on candidate counts, not on the data.
    """
    scale_values = [row.scale for row in report.graph_build] + [row.scale for row in report.scales]
    if not scale_values:
        return "No operation was timed at a data scale."
    scale = max(scale_values)
    operations = _operations_at(report, scale)
    slowest = max(seconds for _, seconds in operations)
    names = [name for name, seconds in operations if seconds == slowest]
    verb, each = ("was", "") if len(names) == 1 else ("were", " each")
    return (
        f"Of the operations timed at each scale, the slowest at the largest, scale {scale}, "
        f"{verb} {_listed(names)} ({_ms(slowest)}{each})."
    )


def _operations_at(report: BenchmarkReport, scale: int) -> list[tuple[str, float]]:
    """Every operation timed at ``scale``, in the order of the tables, with its time."""
    built = [(GRAPH_BUILD, row.seconds) for row in report.graph_build if row.scale == scale]
    at_scale = [row for row in report.scales if row.scale == scale][:1]
    lookups = [
        (f"the {timing.lookup} lookup {variant} its index", seconds)
        for row in at_scale
        for timing in row.lookups
        for variant, seconds in (
            ("with", timing.indexed_seconds),
            ("without", timing.unindexed_seconds),
        )
    ]
    pairs = [
        operation
        for row in at_scale
        for operation in (
            (SQL_PAIRS, row.sql.seconds),
            (READ_BASKETS, row.read_seconds),
            (GRAPH_PAIRS, row.graph.seconds),
        )
    ]
    return built[:1] + lookups + pairs


def _ends(scales: Sequence[ScaleResult]) -> list[ScaleResult]:
    """The smallest and the largest scale, or the one scale if there is only one."""
    first = min(scales, key=lambda row: row.scale)
    last = max(scales, key=lambda row: row.scale)
    return [first] if first.scale == last.scale else [first, last]


def _rows_found(ends: Sequence[ScaleResult], names: Iterable[str]) -> str:
    """How many rows each lookup found at the smallest and the largest scale."""
    at = " and at ".join(f"scale {row.scale}" for row in ends)
    counts = [f"{name} " + " and ".join(_rows_of(row, name) for row in ends) for name in names]
    return f"Rows found at {at}: {'; '.join(counts)}."


def _rows_of(row: ScaleResult, name: str) -> str:
    found = [f"{timing.rows:,}" for timing in row.lookups if timing.lookup == name]
    return found[0] if found else "not timed"


def _pairs_at(row: ScaleResult) -> str:
    """Q08 at one scale against the graph from memory, then with the read counted too."""
    sql, in_memory = row.sql.seconds, row.graph.seconds
    with_read = row.read_seconds + in_memory
    return (
        f"At scale {row.scale}, {SQL_PAIRS} took {_ms(sql)}, {_times(sql, in_memory)} as long "
        f"as {GRAPH_PAIRS} ({_ms(in_memory)}), so {_faster(sql, in_memory)}; with "
        f"{READ_BASKETS} counted as well ({_ms(row.read_seconds)} more, {_ms(with_read)} in "
        f"all), Q08 took {_times(sql, with_read)} as long, so {_faster(sql, with_read)}."
    )


def _faster(sql_seconds: float, graph_seconds: float) -> str:
    if sql_seconds < graph_seconds:
        return "Q08 was faster"
    if graph_seconds < sql_seconds:
        return "the graph was faster"
    return "neither was faster"


def _heap_lead(rows: Sequence[TopKTiming]) -> str:
    """Where the heap is faster than the sort; a count measured twice must be faster twice."""
    counts = sorted({row.candidates for row in rows})
    faster = [
        all(row.heap_seconds < row.sort_seconds for row in rows if row.candidates == count)
        for count in counts
    ]
    lead = "the bounded heap was"
    if all(faster):
        return f"{lead} faster than the full sort at every candidate count measured ({_n(counts)})"
    if not faster[-1]:
        wins = [f"{count:,}" for count, won in zip(counts, faster, strict=True) if won]
        if not wins:
            return f"{lead} never faster than the full sort ({_n(counts)})"
        return (
            f"{lead} faster than the full sort only at n = {_listed(wins)}, "
            "not at the largest count"
        )
    start = len(faster) - faster[::-1].index(False)
    return (
        f"{lead} faster than the full sort from n = {counts[start]:,} candidates upwards, "
        f"but not at n = {counts[start - 1]:,}"
    )


def _speed_ups(timings: Sequence[LookupTiming], name: str) -> str:
    """The range of the lookup ``name``'s time without its index over its time with it."""
    return _span(
        _ratio(timing.unindexed_seconds, timing.indexed_seconds)
        for timing in timings
        if timing.lookup == name
    )


def _ratio(numerator: float, denominator: float) -> float:
    """``numerator / denominator``; infinite over zero, 1 if both are zero."""
    if denominator > 0:
        return numerator / denominator
    return math.inf if numerator > 0 else 1.0


def _times(numerator: float, denominator: float) -> str:
    """``numerator / denominator`` as "x times", to be followed by "as long" or the like."""
    return f"{_multiple(_ratio(numerator, denominator))} times"


def _multiple(ratio: float) -> str:
    if not math.isfinite(ratio):
        return "infinitely many"
    return f"{ratio:,.0f}" if ratio >= WHOLE_RATIO else f"{ratio:,.1f}"


def _span(ratios: Iterable[float]) -> str:
    """The smallest to the largest ratio, or one value if they look the same."""
    values = list(ratios)
    low, high = _multiple(min(values)), _multiple(max(values))
    return low if low == high else f"{low} to {high}"


def _scale_span(scales: Sequence[ScaleResult]) -> str:
    low = min(row.scale for row in scales)
    high = max(row.scale for row in scales)
    return f"At scale {low}" if low == high else f"Across scales {low} to {high}"


def _n(counts: Sequence[int]) -> str:
    """``n = 10`` or ``n = 10 to 1,000`` for sorted candidate counts."""
    if counts[0] == counts[-1]:
        return f"n = {counts[0]:,}"
    return f"n = {counts[0]:,} to {counts[-1]:,}"


def _listed(parts: Sequence[str]) -> str:
    """``a``, ``a and b`` or ``a, b and c``."""
    if len(parts) == 1:
        return parts[0]
    return f"{', '.join(parts[:-1])} and {parts[-1]}"


def _ms(seconds: float) -> str:
    return f"{seconds * MS_PER_SECOND:,.2f} ms"
