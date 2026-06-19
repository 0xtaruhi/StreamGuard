"""Deadlock checker verdicts on known designs."""

from conftest import load_bench

from streamguard.checker import DEADLOCK, SAFE, eager_check, resolve_caps


def test_burst_feedback_deadlocks_below_four():
    p = load_bench("burst_feedback")
    assert eager_check(p, {"x": 2, "y": 2}).status == DEADLOCK
    assert eager_check(p, {"x": 3, "y": 3}).status == DEADLOCK
    assert eager_check(p, {"x": 4, "y": 4}).status == SAFE


def test_burst_feedback_blocked_writers_reported():
    p = load_bench("burst_feedback")
    res = eager_check(p, {"x": 2, "y": 2})
    assert res.status == DEADLOCK
    blocked = {b.actor: b.step.op for b in res.blocked}
    assert blocked == {"A": "W", "B": "W"}  # both write-blocked
    assert res.stuck_occ == {"x": 2, "y": 2}


def test_linear_pipeline_safe_at_depth_one():
    p = load_bench("linear_pipeline")
    caps = {c.name: 1 for c in p.channel_list()}
    res = eager_check(p, caps)
    assert res.status == SAFE
    assert res.steady_state_period is not None  # live periodic steady state


def test_genuine_deadlock_is_read_empty():
    p = load_bench("genuine_deadlock")
    res = eager_check(p, {"x": 4, "y": 4})
    assert res.status == DEADLOCK
    # No FIFO depth helps: everyone blocked on a read.
    assert all(b.step.op == "R" for b in res.blocked)


def test_softmax_acyclic_graph_still_deadlocks_when_shallow():
    # Acyclic dataflow graph, but intra-actor write ordering induces a wait-for
    # cycle: shallow FIFOs deadlock.
    p = load_bench("softmax")
    shallow = {c.name: 2 for c in p.channel_list()}
    assert eager_check(p, shallow).status == DEADLOCK
    deep = {c.name: 8 for c in p.channel_list()}
    assert eager_check(p, deep).status == SAFE


def test_resolve_caps_uses_default_depth():
    p = load_bench("burst_feedback")
    caps = resolve_caps(p, default_depth=2)
    assert caps == {"x": 2, "y": 2}
