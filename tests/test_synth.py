"""FIFO depth synthesis results."""

from conftest import load_bench

from streamguard.checker import eager_check
from streamguard.synth import (
    STATUS_SAFE,
    STATUS_UNBOUNDED,
    STATUS_UNFIXABLE,
    synthesize,
)


def test_burst_feedback_synthesizes_feasible_depths():
    p = load_bench("burst_feedback")
    r = synthesize(p)
    assert r.status == STATUS_SAFE
    # x must hold the full burst; the result must actually be deadlock-free.
    assert r.depths["x"] >= 4
    assert eager_check(p, r.depths).is_safe


def test_synth_depths_are_locally_minimal():
    # Reducing any single channel by one must reintroduce a deadlock.
    # (This is the greedy abstract minimum; robust is intentionally not minimal.)
    p = load_bench("burst_feedback")
    r = synthesize(p, mode="greedy")
    for ch, d in r.depths.items():
        if d <= 1:
            continue
        trial = dict(r.depths)
        trial[ch] = d - 1
        assert not eager_check(p, trial).is_safe, f"{ch} not minimal"


def test_softmax_needs_deep_copy_channel():
    p = load_bench("softmax")
    r = synthesize(p, mode="greedy")
    assert r.status == STATUS_SAFE
    # The duplicated input path must buffer until the max-reduction finishes.
    assert r.depths["xb"] >= 7
    assert r.depths["xa"] == 1
    assert eager_check(p, r.depths).is_safe


def test_genuine_deadlock_unfixable():
    p = load_bench("genuine_deadlock")
    r = synthesize(p)
    assert r.status == STATUS_UNFIXABLE
    assert r.cycles and r.cycles[0].read_empty_channels


def test_iir_feedback_unfixable_without_token_but_fixed_with():
    assert synthesize(load_bench("iir_feedback")).status == STATUS_UNFIXABLE
    assert synthesize(load_bench("iir_feedback_fixed")).status == STATUS_SAFE


def test_unbounded_rate_detected():
    p = load_bench("unbounded_rate")
    r = synthesize(p)
    assert r.status == STATUS_UNBOUNDED


def test_savings_vs_global_baseline_nonnegative():
    # Synthesized cost should never exceed the global over-provisioning baseline.
    for name in ("softmax", "stencil", "gemm_systolic", "burst_feedback"):
        r = synthesize(load_bench(name))
        if r.status == STATUS_SAFE:
            assert r.savings_pct() is None or r.savings_pct() >= -1e-9


def test_growth_limit_never_returns_safe():
    import pytest
    from streamguard.checker import StateSpaceTooLarge
    with pytest.raises(StateSpaceTooLarge, match="growth exceeded"):
        synthesize(load_bench("softmax"), mode="greedy", max_iters=0)
