"""SDF rate-consistency analysis."""

from conftest import load_bench

from streamguard.sdf import analyze_sdf


def test_linear_pipeline_consistent_unit_repetition():
    r = analyze_sdf(load_bench("linear_pipeline"))
    assert r.applicable and r.consistent
    assert set(r.repetition_vector.values()) == {1}


def test_fir_consistent():
    r = analyze_sdf(load_bench("fir"))
    assert r.applicable and r.consistent


def test_unbounded_rate_inconsistent():
    r = analyze_sdf(load_bench("unbounded_rate"))
    assert r.applicable
    assert r.consistent is False
    assert r.unbounded_channels  # at least one culprit channel


def test_finite_design_not_applicable():
    # burst_feedback uses finite actors: steady-state SDF does not apply.
    r = analyze_sdf(load_bench("burst_feedback"))
    assert r.applicable is False
    assert r.consistent is None
