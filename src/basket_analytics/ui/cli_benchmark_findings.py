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

from basket_analytics.algorithms.benchmark import GraphBuildTiming, TopKTiming
from basket_analytics.analytics.benchmark_service import BenchmarkReport, ScaleResult
from basket_analytics.storage.sql_benchmark import LookupTiming

FINDINGS_TITLE = "What the measurements show"
WHOLE_RATIO = 100
"""Ratios from this value up are written without decimals."""
MS_PER_SECOND = 1_000
GRAPH_PAIRS = "building the graph and taking its heaviest pairs"
SQL_PAIRS = "the SQL self-join Q08"
GRAPH_BUILD = "building the graph"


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
    """From which candidate count the heap beats the sort, and both ratios at the largest."""
    if not rows:
        return "The bounded heap and the full sort were not timed."
    largest = max(rows, key=lambda row: row.candidates)
    return (
        f"{_heap_lead(rows)}; at n = {largest.candidates:,} the sort took "
        f"{_times(largest.sort_seconds, largest.heap_seconds)} as long as the heap and its "
        f"peak memory was {_times(largest.sort_peak_bytes, largest.heap_peak_bytes)} as large "
        f"({largest.sort_peak_bytes:,} bytes against {largest.heap_peak_bytes:,})."
    )


def lookups_finding(scales: Sequence[ScaleResult]) -> str:
    """The range, over the scales, of how many times faster each index made its lookup."""
    timings = [timing for row in scales for timing in row.lookups]
    if not timings:
        return "The lookups were not timed."
    names = dict.fromkeys(timing.lookup for timing in timings)
    parts = [f"the {name} lookup {_speed_ups(timings, name)} times as fast" for name in names]
    return f"{_scale_span(scales)}, the indexes made {_listed(parts)}."


def pairs_finding(scales: Sequence[ScaleResult]) -> str:
    """The SQL self-join's time over the graph's, at the smallest and the largest scale."""
    if not scales:
        return "The SQL self-join Q08 and the graph were not timed."
    first = min(scales, key=lambda row: row.scale)
    last = max(scales, key=lambda row: row.scale)
    if first.scale == last.scale:
        return (
            f"At scale {first.scale}, {SQL_PAIRS} took "
            f"{_times(first.sql.seconds, first.graph.seconds)} as long as {GRAPH_PAIRS}."
        )
    return (
        f"The SQL self-join Q08 took {_times(first.sql.seconds, first.graph.seconds)} as long "
        f"as {GRAPH_PAIRS} at scale {first.scale}, and "
        f"{_times(last.sql.seconds, last.graph.seconds)} as long at scale {last.scale}."
    )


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
        for operation in ((SQL_PAIRS, row.sql.seconds), (GRAPH_PAIRS, row.graph.seconds))
    ]
    return built[:1] + lookups + pairs


def _heap_lead(rows: Sequence[TopKTiming]) -> str:
    """Where the heap is faster than the sort; a count measured twice must be faster twice."""
    counts = sorted({row.candidates for row in rows})
    faster = [
        all(row.heap_seconds < row.sort_seconds for row in rows if row.candidates == count)
        for count in counts
    ]
    lead = "The bounded heap was"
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
