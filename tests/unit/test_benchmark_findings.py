"""Tests for the sentences of "What the measurements show" in the benchmark summary (NFR-11).

Every report here is made by hand, so each sentence can be checked exactly, including the
cases the real data do not produce: a single scale, a heap that is never faster than the sort,
ties, times of zero and experiments that were not run.
"""

from basket_analytics.algorithms.benchmark import (
    ASCENDING_ORDER,
    RANDOM_ORDER,
    GraphBuildTiming,
    PairRankingTiming,
    TopKTiming,
)
from basket_analytics.analytics.benchmark_service import BenchmarkReport, ScaleResult
from basket_analytics.config import BenchmarkSettings
from basket_analytics.storage.sql_benchmark import LookupTiming, PairQueryTiming
from basket_analytics.ui.cli_benchmark_findings import (
    FINDINGS_TITLE,
    INDEX_REASON,
    bottleneck_finding,
    findings_markdown,
    graph_build_finding,
    lookups_finding,
    pairs_finding,
    top_k_finding,
)

RANDOM = "With the candidates in random order, the bounded heap was"


def graph(scale: int, baskets: int, seconds: float) -> GraphBuildTiming:
    return GraphBuildTiming(scale=scale, baskets=baskets, weight_updates=0, seconds=seconds)


def top_k(
    candidates: int,
    heap: float,
    sort: float,
    heap_bytes: int = 1,
    sort_bytes: int = 1,
    order: str = RANDOM_ORDER,
) -> TopKTiming:
    return TopKTiming(
        order=order,
        candidates=candidates,
        k=3,
        heap_seconds=heap,
        sort_seconds=sort,
        heap_peak_bytes=heap_bytes,
        sort_peak_bytes=sort_bytes,
    )


def lookup(name: str, indexed: float, unindexed: float, rows: int = 1) -> LookupTiming:
    return LookupTiming(
        lookup=name,
        parameter="p",
        rows=rows,
        indexed_seconds=indexed,
        unindexed_seconds=unindexed,
        indexed_plan="SEARCH",
        unindexed_plan="SCAN",
    )


def at_scale(
    scale: int,
    sql: float,
    graph_seconds: float,
    lookups: tuple[LookupTiming, ...] = (),
    read: float = 0.0,
) -> ScaleResult:
    return ScaleResult(
        scale=scale,
        baskets=4 * scale,
        lookups=lookups,
        sql=PairQueryTiming(basket_lines=11 * scale, pairs=8, top=(), seconds=sql),
        read_seconds=read,
        graph=PairRankingTiming(baskets=4 * scale, edges=8, top=(), seconds=graph_seconds),
        pair_plan="SCAN a",
    )


def report(
    graph_build: tuple[GraphBuildTiming, ...] = (),
    top_k_rows: tuple[TopKTiming, ...] = (),
    scales: tuple[ScaleResult, ...] = (),
) -> BenchmarkReport:
    return BenchmarkReport(BenchmarkSettings(), graph_build, top_k_rows, scales)


# --------------------------------------------------------------------------- graph construction


def test_graph_growth_compares_the_smallest_with_the_largest_scale():
    rows = [graph(4, 400, 2.0), graph(1, 100, 0.5), graph(2, 200, 1.0)]

    assert graph_build_finding(rows) == (
        "From scale 1 to scale 4 the number of baskets went from 100 to 400 (4.0 times as "
        "many) and the time to build the graph from 500.00 ms to 2,000.00 ms (4.0 times as "
        "long)."
    )


def test_graph_growth_states_a_shorter_time_as_it_is():
    assert graph_build_finding([graph(1, 100, 0.5), graph(2, 200, 0.25)]).endswith(
        "from 500.00 ms to 250.00 ms (0.5 times as long)."
    )


def test_graph_growth_from_a_time_of_zero():
    assert graph_build_finding([graph(1, 100, 0.0), graph(2, 200, 0.5)]).endswith(
        "(infinitely many times as long)."
    )
    assert graph_build_finding([graph(1, 100, 0.0), graph(2, 200, 0.0)]).endswith(
        "from 0.00 ms to 0.00 ms (1.0 times as long)."
    )


def test_graph_at_a_single_scale_has_no_growth():
    assert graph_build_finding([graph(1, 100, 0.5)]) == (
        "Building the graph from 100 baskets took 500.00 ms; only scale 1 was measured, so "
        "there is no growth to compare."
    )


def test_graph_not_timed():
    assert graph_build_finding([]) == "Graph construction was not timed."


# --------------------------------------------------------------------------- heap against sort


def test_heap_faster_from_a_middle_count_with_the_ratios_at_the_largest():
    rows = [top_k(1_000, 0.5, 2.0, 400, 100_000), top_k(10, 0.5, 0.25), top_k(100, 0.5, 1.0)]

    assert top_k_finding(rows) == (
        "With the candidates in random order, the bounded heap was faster than the full sort "
        "from n = 100 candidates upwards, but not at n = 10; at n = 1,000 the sort took 4.0 "
        "times as long as the heap. The heap's peak memory was at most 400 bytes, as it keeps "
        "only k = 3 candidates; at n = 1,000 the sort's reached 100,000 bytes, 250 times as "
        "large."
    )


def test_ratios_of_100_and_more_have_no_decimals():
    rows = [top_k(1_000_000, 0.1, 0.54, 392, 103_885_192)]

    assert top_k_finding(rows).endswith(
        "the sort took 5.4 times as long as the heap. The heap's peak memory was at most 392 "
        "bytes, as it keeps only k = 3 candidates; at n = 1,000,000 the sort's reached "
        "103,885,192 bytes, 265,013 times as large."
    )


def test_heap_faster_at_every_count():
    rows = [top_k(10, 0.25, 0.5), top_k(100, 0.25, 0.5)]

    assert top_k_finding(rows).startswith(
        f"{RANDOM} faster than the full sort at every candidate count measured "
        "(n = 10 to 100); at n = 100 the sort took 2.0 times as long"
    )


def test_heap_never_faster_including_a_tie():
    rows = [top_k(10, 1.0, 0.5), top_k(100, 0.5, 0.5)]

    assert top_k_finding(rows).startswith(
        f"{RANDOM} never faster than the full sort (n = 10 to 100); at n = 100 the "
        "sort took 1.0 times as long as the heap"
    )


def test_a_tie_does_not_count_as_faster():
    rows = [top_k(10, 0.5, 0.5), top_k(100, 0.25, 0.5)]

    assert top_k_finding(rows).startswith(
        f"{RANDOM} faster than the full sort from n = 100 candidates upwards, but not at n = 10;"
    )


def test_heap_faster_only_below_the_largest_count():
    rows = [top_k(10, 1.0, 0.5), top_k(100, 0.25, 0.5), top_k(1_000, 1.0, 0.5)]

    assert top_k_finding(rows).startswith(
        f"{RANDOM} faster than the full sort only at n = 100, not at the largest "
        "count; at n = 1,000 the sort took 0.5 times as long as the heap"
    )


def test_heap_faster_again_after_a_slower_count_counts_from_the_last_change():
    rows = [top_k(10, 0.25, 0.5), top_k(100, 1.0, 0.5), top_k(1_000, 0.25, 0.5)]

    assert top_k_finding(rows).startswith(
        f"{RANDOM} faster than the full sort from n = 1,000 candidates upwards, but not at n = 100;"
    )


def test_a_count_measured_twice_is_faster_only_if_both_times_are():
    rows = [top_k(100, 1.0, 0.5), top_k(100, 0.25, 0.5), top_k(1_000, 0.25, 0.5)]

    assert top_k_finding(rows).startswith(
        f"{RANDOM} faster than the full sort from n = 1,000 candidates upwards, but not at n = 100;"
    )


def test_heap_at_a_single_count():
    assert top_k_finding([top_k(10, 0.25, 0.5)]).startswith(
        f"{RANDOM} faster than the full sort at every candidate count measured (n = 10); at n = 10"
    )
    assert top_k_finding([top_k(10, 0.5, 0.25)]).startswith(
        f"{RANDOM} never faster than the full sort (n = 10); at n = 10"
    )


def test_heap_ratios_with_a_time_and_memory_of_zero():
    assert top_k_finding([top_k(10, 0.0, 0.5, 0, 8)]).endswith(
        "the sort took infinitely many times as long as the heap. The heap's peak memory was "
        "at most 0 bytes, as it keeps only k = 3 candidates; at n = 10 the sort's reached 8 "
        "bytes, infinitely many times as large."
    )


def test_each_order_says_where_the_heap_is_faster_and_its_memory_stays_small_in_both():
    rows = [
        top_k(100, 1.0, 0.5, 400, 4_000, order=ASCENDING_ORDER),
        top_k(1_000, 3.0, 1.0, 448, 40_000, order=ASCENDING_ORDER),
        top_k(100, 0.5, 1.0, 400, 4_000),
        top_k(1_000, 0.5, 2.0, 400, 40_000),
    ]

    assert top_k_finding(rows) == (
        f"{RANDOM} faster than the full sort at every candidate count measured (n = 100 to "
        "1,000); at n = 1,000 the sort took 4.0 times as long as the heap. With the candidates "
        "in ascending order of score, so that every candidate displaces the heap's worst "
        "entry, the bounded heap was never faster than the full sort (n = 100 to 1,000); at "
        "n = 1,000 the sort took 0.3 times as long as the heap. In both orders the heap's peak "
        "memory was at most 448 bytes, as it keeps only k = 3 candidates; at n = 1,000 the "
        "sort's reached 40,000 bytes, 89.3 times as large."
    )


def test_an_order_without_a_description_is_named_as_it_is_after_the_known_ones():
    rows = [
        top_k(10, 0.25, 0.5, order="zigzag"),
        top_k(10, 0.25, 0.5, order=ASCENDING_ORDER),
        top_k(10, 0.25, 0.5),
    ]

    finding = top_k_finding(rows)

    assert finding.startswith(RANDOM)
    assert finding.index("ascending order") < finding.index("With the candidates in zigzag order")
    assert "In every order the heap's peak memory" in finding


def test_heap_not_timed():
    assert top_k_finding([]) == "The bounded heap and the full sort were not timed."


# --------------------------------------------------------------------------- lookups


def test_lookup_speed_up_ranges_across_scales_with_the_rows_that_explain_them():
    scales = [
        at_scale(2, 1.0, 1.0, (lookup("member", 0.25, 1.0, 6), lookup("item", 0.5, 0.75, 20))),
        at_scale(1, 1.0, 1.0, (lookup("member", 0.25, 0.5, 6), lookup("item", 0.5, 0.75, 10))),
    ]

    assert lookups_finding(scales) == (
        "Across scales 1 to 2, the indexes made the member lookup 2.0 to 4.0 times as fast "
        "and the item lookup 1.5 times as fast. Rows found at scale 1 and at scale 2: member "
        f"6 and 6; item 10 and 20. {INDEX_REASON}"
    )
    assert INDEX_REASON.startswith("Without its index a lookup reads its whole table")


def test_a_lookup_missing_at_a_scale_is_named_as_not_timed():
    scales = [
        at_scale(1, 1.0, 1.0, (lookup("member", 0.25, 0.5, 6), lookup("item", 0.5, 0.75, 9))),
        at_scale(3, 1.0, 1.0, (lookup("member", 0.25, 0.5, 6),)),
    ]

    assert "Rows found at scale 1 and at scale 3: member 6 and 6; item 9 and not timed." in (
        lookups_finding(scales)
    )


def test_lookups_at_a_single_scale_and_an_index_that_slows_a_lookup_down():
    scales = [
        at_scale(
            1,
            1.0,
            1.0,
            (
                lookup("member", 0.25, 1.0),
                lookup("date range", 0.5, 0.25),
                lookup("item", 0.0, 0.5),
            ),
        )
    ]

    assert lookups_finding(scales) == (
        "At scale 1, the indexes made the member lookup 4.0 times as fast, the date range "
        "lookup 0.5 times as fast and the item lookup infinitely many times as fast. Rows "
        f"found at scale 1: member 1; date range 1; item 1. {INDEX_REASON}"
    )


def test_lookups_not_timed():
    assert lookups_finding([]) == "The lookups were not timed."
    assert lookups_finding([at_scale(1, 1.0, 1.0)]) == "The lookups were not timed."


# --------------------------------------------------------------------------- SQL against the graph


def test_sql_against_graph_from_memory_and_with_the_read_at_the_smallest_and_largest_scale():
    scales = [
        at_scale(4, 2.0, 0.5, read=0.25),
        at_scale(1, 0.75, 0.5, read=0.5),
        at_scale(2, 1.0, 0.5, read=0.5),
    ]

    assert pairs_finding(scales) == (
        "At scale 1, the SQL self-join Q08 took 750.00 ms, 1.5 times as long as building the "
        "graph from baskets already in memory and taking its heaviest pairs (500.00 ms), so "
        "the graph was faster; with reading the baskets from the database counted as well "
        "(500.00 ms more, 1,000.00 ms in all), Q08 took 0.8 times as long, so Q08 was faster. "
        "At scale 4, the SQL self-join Q08 took 2,000.00 ms, 4.0 times as long as building the "
        "graph from baskets already in memory and taking its heaviest pairs (500.00 ms), so "
        "the graph was faster; with reading the baskets from the database counted as well "
        "(250.00 ms more, 750.00 ms in all), Q08 took 2.7 times as long, so the graph was "
        "faster."
    )


def test_sql_against_graph_at_a_single_scale():
    assert pairs_finding([at_scale(1, 0.25, 0.5, read=0.25)]) == (
        "At scale 1, the SQL self-join Q08 took 250.00 ms, 0.5 times as long as building the "
        "graph from baskets already in memory and taking its heaviest pairs (500.00 ms), so "
        "Q08 was faster; with reading the baskets from the database counted as well (250.00 ms "
        "more, 750.00 ms in all), Q08 took 0.3 times as long, so Q08 was faster."
    )


def test_sql_and_graph_that_take_the_same_time_are_not_called_faster():
    finding = pairs_finding([at_scale(1, 0.5, 0.5)])

    assert "1.0 times as long as building the graph" in finding
    assert finding.count("so neither was faster") == 2


def test_sql_against_graph_not_timed():
    assert pairs_finding([]) == "The SQL self-join Q08 and the graph were not timed."


# --------------------------------------------------------------------------- slowest operation


def test_slowest_operation_at_the_largest_scale():
    sample = report(
        graph_build=(graph(1, 4, 0.75), graph(2, 8, 0.5)),
        scales=(
            at_scale(1, 0.25, 0.25, (lookup("member", 0.25, 0.25),)),
            at_scale(2, 1.0, 0.25, (lookup("member", 0.25, 0.5),)),
        ),
    )

    assert bottleneck_finding(sample) == (
        "Of the operations timed at each scale, the slowest at the largest, scale 2, was the "
        "SQL self-join Q08 (1,000.00 ms)."
    )


def test_slowest_operation_can_be_a_lookup_or_the_graph_construction():
    lookups = (lookup("item", 0.25, 2.0),)
    slow_lookup = report(graph_build=(graph(1, 4, 0.5),), scales=(at_scale(1, 1, 1, lookups),))
    slow_graph = report(graph_build=(graph(1, 4, 3.0),), scales=(at_scale(1, 1, 1, lookups),))

    assert bottleneck_finding(slow_lookup).endswith(
        "was the item lookup without its index (2,000.00 ms)."
    )
    assert bottleneck_finding(slow_graph).endswith("was building the graph (3,000.00 ms).")


def test_slowest_operation_can_be_reading_the_baskets_from_the_database():
    sample = report(scales=(at_scale(1, 0.25, 0.25, read=0.75),))

    assert bottleneck_finding(sample).endswith(
        "was reading the baskets from the database (750.00 ms)."
    )


def test_slowest_operations_that_tie_are_all_named():
    sample = report(scales=(at_scale(1, 0.5, 0.5, (lookup("member", 0.5, 0.25),)),))

    assert bottleneck_finding(sample) == (
        "Of the operations timed at each scale, the slowest at the largest, scale 1, were the "
        "member lookup with its index, the SQL self-join Q08 and building the graph from "
        "baskets already in memory and taking its heaviest pairs (500.00 ms each)."
    )


def test_slowest_operation_without_any_scale():
    assert bottleneck_finding(report()) == "No operation was timed at a data scale."
    assert bottleneck_finding(report(graph_build=(graph(3, 12, 0.5),))) == (
        "Of the operations timed at each scale, the slowest at the largest, scale 3, was "
        "building the graph (500.00 ms)."
    )


# --------------------------------------------------------------------------- the section


def test_findings_section_lists_one_sentence_per_experiment_then_the_slowest():
    sample = report(
        graph_build=(graph(1, 4, 0.5),),
        top_k_rows=(top_k(10, 0.25, 0.5),),
        scales=(at_scale(1, 1.0, 0.5, (lookup("member", 0.25, 0.5),)),),
    )

    lines = findings_markdown(sample).split("\n")

    assert lines == [
        f"## {FINDINGS_TITLE}",
        "",
        f"- {graph_build_finding(sample.graph_build)}",
        f"- {top_k_finding(sample.top_k)}",
        f"- {lookups_finding(sample.scales)}",
        f"- {pairs_finding(sample.scales)}",
        "",
        bottleneck_finding(sample),
    ]
    assert FINDINGS_TITLE == "What the measurements show"
