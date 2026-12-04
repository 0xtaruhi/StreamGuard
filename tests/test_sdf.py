"""SDF rate-consistency analysis."""

from conftest import load_bench

from streamguard.sdf import analyze_sdf
from streamguard.sdf import _repetition_vector
import sympy as sp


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


def test_disconnected_components_and_isolated_actor():
    matrix = sp.Matrix([[2, -3, 0, 0, 0], [0, 0, 5, -2, 0]])
    vector, valid = _repetition_vector(matrix, 5)
    assert valid and vector == [3, 2, 2, 5, 1]
    assert matrix * sp.Matrix(vector) == sp.zeros(2, 1)


def test_disconnected_inconsistent_component_is_not_hidden():
    matrix = sp.Matrix([[1, -1, 0], [2, -1, 0]])
    assert _repetition_vector(matrix, 3) == ([], False)


def test_zero_rate_edges_and_single_actor():
    assert _repetition_vector(sp.zeros(2, 3), 3) == ([1, 1, 1], True)
    assert _repetition_vector(sp.zeros(1, 1), 1) == ([1], True)
    assert _repetition_vector(sp.Matrix([[1]]), 1) == ([], False)
