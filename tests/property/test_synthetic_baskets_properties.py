"""Property-based tests for the weighted synthetic baskets of the benchmark (T-BENCH-01).

For any item weights, size distribution, scale and seed, weighted drawing must keep every
basket size, never repeat an item inside a basket, use only the given items, and give the same
baskets again for the same seed.
"""

import random

from hypothesis import given
from hypothesis import strategies as st

from basket_analytics.algorithms.benchmark import synthetic_baskets

NAMES = "abcdefgh"


@st.composite
def generator_inputs(
    draw: st.DrawFn,
) -> tuple[dict[int, int], list[str], list[float], int, int]:
    """Items with positive weights, a size distribution they can fill, a scale and a seed."""
    items = draw(st.lists(st.sampled_from(NAMES), min_size=1, unique=True))
    weights = draw(
        st.lists(
            st.floats(min_value=0.01, max_value=1_000.0),
            min_size=len(items),
            max_size=len(items),
        )
    )
    sizes = draw(
        st.dictionaries(
            st.integers(min_value=1, max_value=len(items)),
            st.integers(min_value=0, max_value=6),
            max_size=4,
        )
    )
    scale = draw(st.integers(min_value=1, max_value=3))
    seed = draw(st.integers(min_value=0, max_value=2**32))
    return sizes, items, weights, scale, seed


@given(generator_inputs())
def test_weighted_baskets_keep_sizes_and_hold_distinct_known_items(
    inputs: tuple[dict[int, int], list[str], list[float], int, int],
):
    sizes, items, weights, scale, seed = inputs

    baskets = synthetic_baskets(sizes, items, scale, random.Random(seed), weights=weights)  # noqa: S311

    expected_sizes = sorted(size for size, count in sizes.items() for _ in range(count * scale))
    assert sorted(len(basket) for basket in baskets) == expected_sizes
    assert all(len(set(basket)) == len(basket) for basket in baskets)
    assert {item for basket in baskets for item in basket} <= set(items)


@given(generator_inputs())
def test_the_same_seed_gives_the_same_weighted_baskets(
    inputs: tuple[dict[int, int], list[str], list[float], int, int],
):
    sizes, items, weights, scale, seed = inputs

    first = synthetic_baskets(sizes, items, scale, random.Random(seed), weights=weights)  # noqa: S311
    second = synthetic_baskets(sizes, items, scale, random.Random(seed), weights=weights)  # noqa: S311

    assert first == second
