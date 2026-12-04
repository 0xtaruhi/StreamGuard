"""Depth-floor rationale under explicit pre-state, no-bypass FIFO semantics."""
import pytest


def execute(depth, tokens):
    q = writes = reads = cycles = concurrent = 0
    while reads < tokens:
        wr = writes < tokens and q < depth
        rd = q > 0
        concurrent += wr and rd
        writes += wr
        reads += rd
        q += int(wr) - int(rd)
        cycles += 1
        assert 0 <= q <= depth
    return cycles, concurrent


@pytest.mark.parametrize("tokens", [2, 3, 8, 32, 128])
def test_two_slots_support_one_token_per_cycle_after_fill(tokens):
    assert execute(1, tokens) == (2*tokens, 0)
    assert execute(2, tokens) == (tokens+1, tokens-1)
    assert execute(3, tokens) == execute(2, tokens)
    assert execute(4, tokens) == execute(2, tokens)


def test_simultaneous_guards_require_an_interior_occupancy():
    for depth in range(1, 8):
        enabled = [q for q in range(depth+1) if q > 0 and q < depth]
        assert bool(enabled) == (depth >= 2)
