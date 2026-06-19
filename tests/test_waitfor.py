"""Wait-for graph / deadlock-cycle diagnosis."""

from conftest import load_bench

from streamguard.checker import eager_check
from streamguard.waitfor import (
    blocked_write_channels,
    build_waitfor_graph,
    deadlock_cycles,
)


def test_genuine_deadlock_cycle_read_empty():
    p = load_bench("genuine_deadlock")
    res = eager_check(p, {"x": 4, "y": 4})
    cycles = deadlock_cycles(p, res.blocked)
    assert len(cycles) == 1
    cyc = cycles[0]
    assert set(cyc.actors) == {"A", "B"}
    assert set(cyc.read_empty_channels) == {"x", "y"}
    assert not cyc.write_full_channels


def test_iir_self_loop_cycle():
    p = load_bench("iir_feedback")
    res = eager_check(p, {"x": 2, "acc": 2, "out": 2})
    cycles = deadlock_cycles(p, res.blocked)
    # The self-loop on 'acc' is a single-actor read-empty cycle.
    assert any("acc" in c.read_empty_channels for c in cycles)


def test_burst_feedback_waitfor_has_write_blocked_channels():
    p = load_bench("burst_feedback")
    res = eager_check(p, {"x": 2, "y": 2})
    assert set(blocked_write_channels(res.blocked)) == {"x", "y"}
    g = build_waitfor_graph(p, res.blocked)
    assert g.has_edge("A", "B") and g.has_edge("B", "A")
