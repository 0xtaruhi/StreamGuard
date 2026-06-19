"""Robust (worst-case-peak) synthesis mode."""

from conftest import load_bench, unit_bench_names

from streamguard.checker import exhaustive_check
from streamguard.synth import (
    STATUS_SAFE,
    synthesize,
    worstcase_peak_depths,
    upper_bounds,
)
from streamguard.sdf import analyze_sdf


def test_softmax_robust_depth_is_eight():
    # RTL-faithful: the duplicated path xb must hold the whole vector (peak 8),
    # one slot more than the greedy abstract minimum (7) that deadlocks in RTL.
    p = load_bench("softmax")
    r = synthesize(p)  # robust default
    assert r.status == STATUS_SAFE
    assert r.mode == "robust"
    assert r.depths["xb"] == 8
    assert r.greedy_depths["xb"] == 7


def test_robust_is_default():
    assert synthesize(load_bench("softmax")).mode == "robust"


def test_robust_ge_greedy_channelwise_everywhere():
    for name in unit_bench_names():
        p = load_bench(name)
        r = synthesize(p)  # robust
        if r.status != STATUS_SAFE:
            continue
        for ch in r.robust_depths:
            assert r.robust_depths[ch] >= r.greedy_depths[ch], f"{name}:{ch}"


def test_robust_depths_pass_exhaustive_everywhere():
    for name in unit_bench_names():
        p = load_bench(name)
        r = synthesize(p)
        if r.status != STATUS_SAFE:
            continue
        assert exhaustive_check(p, r.depths).is_safe, name


def test_balanced_pipeline_robust_stays_shallow():
    # A rate-balanced periodic pipeline must NOT explode to its upper bound under
    # robust mode (UB itself is small for balanced designs).
    r = synthesize(load_bench("linear_pipeline"))
    assert set(r.depths.values()) == {1}


def test_worstcase_peak_helper_matches():
    p = load_bench("softmax")
    ub = upper_bounds(p, analyze_sdf(p))
    depths, reason = worstcase_peak_depths(p, ub)
    assert reason is None
    assert depths["xb"] == 8 and depths["xa"] == 8 and depths["m"] == 1
