"""Repair advisor produces actionable suggestions for every problem class."""

from conftest import load_bench

from streamguard.repair import advise
from streamguard.synth import synthesize


def _kinds(program_name):
    p = load_bench(program_name)
    return {s.kind for s in advise(p, synthesize(p))}


def test_capacity_deadlock_suggests_set_depth():
    assert "set-depth" in _kinds("burst_feedback")


def test_burst_writer_suggests_interleave():
    assert "interleave" in _kinds("burst_feedback")


def test_read_empty_cycle_suggests_initial_token():
    assert "initial-token" in _kinds("genuine_deadlock")
    assert "initial-token" in _kinds("iir_feedback")


def test_unbounded_suggests_rebalance():
    assert "rebalance" in _kinds("unbounded_rate")


def test_every_nonsafe_bench_has_a_suggestion():
    for name in ("burst_feedback", "genuine_deadlock", "iir_feedback",
                 "unbounded_rate", "softmax"):
        p = load_bench(name)
        assert advise(p, synthesize(p)), f"{name} produced no suggestions"
