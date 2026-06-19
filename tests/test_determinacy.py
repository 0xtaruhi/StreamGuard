"""Schedule-independence validation: the fast eager checker must agree with an
exhaustive interleaving search on every benchmark.  This is the empirical backing
for using eager simulation as the primary (sound + complete) checker."""

import pytest
from conftest import load_bench, unit_bench_names

from streamguard.checker import (
    StateSpaceTooLarge,
    eager_check,
    exhaustive_check,
    resolve_caps,
)
from streamguard.synth import STATUS_SAFE, synthesize


@pytest.mark.parametrize("name", unit_bench_names())
def test_eager_matches_exhaustive_as_written(name):
    p = load_bench(name)
    caps = resolve_caps(p, default_depth=2)
    assert eager_check(p, caps).status == exhaustive_check(p, caps).status


@pytest.mark.parametrize("name", unit_bench_names())
def test_synthesized_depths_pass_exhaustive(name):
    p = load_bench(name)
    r = synthesize(p)
    if r.status != STATUS_SAFE:
        pytest.skip(f"{name} has no synthesizable safe configuration")
    # The synthesized depths must be deadlock-free under *every* interleaving.
    try:
        assert exhaustive_check(p, r.depths).is_safe
    except StateSpaceTooLarge:
        pytest.skip(f"{name}: state space too large for exhaustive check")
