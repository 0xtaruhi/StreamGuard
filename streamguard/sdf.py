"""Level-1 SDF (synchronous dataflow) rate analysis.

For a purely *periodic* design, each actor produces/consumes a fixed number of
tokens per firing.  The topology matrix ``Gamma`` (channels x actors) captures
net token flow; a positive integer repetition vector ``q`` with ``Gamma q = 0``
exists iff the design is **rate-consistent**. Without such a vector, bounded
execution cannot repeat every actor indefinitely. Physical finite FIFOs can
stall instead of growing; global activity alone need not imply actor progress.

This is distinct from (and runs before) the capacity-sensitive deadlock check:
Rate consistency is necessary, not sufficient, for a live periodic schedule:
initial tokens and access ordering must still be checked.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import sympy as sp

from .automaton import build_automata
from .ir import ACTOR_PERIODIC, Program


@dataclass
class ChannelRate:
    channel: str
    src: str
    dst: str
    prod: int  # tokens written to the channel per src firing
    cons: int  # tokens read from the channel per dst firing


@dataclass
class SDFResult:
    applicable: bool  # True only if every actor is periodic
    consistent: Optional[bool]  # None if not applicable
    repetition_vector: Dict[str, int] = field(default_factory=dict)
    rates: List[ChannelRate] = field(default_factory=list)
    unbounded_channels: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


def channel_rates(program: Program) -> List[ChannelRate]:
    """Per-channel production/consumption counts (atomic tokens per firing)."""
    automata = build_automata(program)
    rates: List[ChannelRate] = []
    for ch in program.channel_list():
        prod = sum(
            1 for s in automata[ch.src].steps if s.op == "W" and s.channel == ch.name
        )
        cons = sum(
            1 for s in automata[ch.dst].steps if s.op == "R" and s.channel == ch.name
        )
        rates.append(ChannelRate(ch.name, ch.src, ch.dst, prod, cons))
    return rates


def analyze_sdf(program: Program) -> SDFResult:
    """Compute the repetition vector and flag rate-inconsistent (unbounded) edges."""
    rates = channel_rates(program)

    all_periodic = all(a.kind == ACTOR_PERIODIC for a in program.actor_list())
    if not all_periodic:
        return SDFResult(
            applicable=False,
            consistent=None,
            rates=rates,
            notes=[
                "SDF rate analysis applies to fully-periodic designs; this design "
                "has finite (run-once) actors, so steady-state rates are not checked."
            ],
        )

    actors = [a.name for a in program.actor_list()]
    idx = {a: i for i, a in enumerate(actors)}

    # Topology matrix Gamma: row per channel, col per actor.
    #   +prod at src, -cons at dst.
    rows = []
    for r in rates:
        row = [0] * len(actors)
        row[idx[r.src]] += r.prod
        row[idx[r.dst]] -= r.cons
        rows.append(row)

    gamma = sp.Matrix(rows) if rows else sp.zeros(0, len(actors))
    q, consistent = _repetition_vector(gamma, len(actors))

    if consistent:
        rep = {actors[i]: int(q[i]) for i in range(len(actors))}
        return SDFResult(
            applicable=True,
            consistent=True,
            repetition_vector=rep,
            rates=rates,
            notes=["rate-consistent: positive repetition vector exists; liveness still requires checking"],
        )

    # Inconsistent: report channels whose balance cannot hold.
    unbounded = _inconsistent_channels(rates)
    return SDFResult(
        applicable=True,
        consistent=False,
        rates=rates,
        unbounded_channels=unbounded,
        notes=[
            "rate-inconsistent: no positive repetition vector exists; "
            "no bounded execution can repeat every actor indefinitely; "
            "finite FIFOs may stall rather than grow."
        ],
    )


def _repetition_vector(gamma: sp.Matrix, n: int) -> Tuple[List[int], bool]:
    """Smallest positive integer ``q`` with ``gamma q = 0``; (q, consistent)."""
    if n == 0:
        return [], True
    if gamma.rows == 0:
        # No channels: every actor independent, q = all ones.
        return [1] * n, True

    # Disconnected components have independent repetition scales. Requiring
    # the whole topology matrix to have nullity one incorrectly rejects them.
    remaining = set(range(n))
    components = []
    row_columns = [{j for j in range(n) if gamma[i, j] != 0}
                   for i in range(gamma.rows)]
    while remaining:
        component = {min(remaining)}
        frontier = list(component)
        while frontier:
            current = frontier.pop()
            for columns in row_columns:
                if current in columns:
                    new = columns - component
                    component.update(new)
                    frontier.extend(new)
        remaining.difference_update(component)
        components.append(sorted(component))
    if len(components) > 1:
        result = [1] * n
        for columns in components:
            rows = [i for i, used in enumerate(row_columns) if used.intersection(columns)]
            values, valid = _repetition_vector(gamma.extract(rows, columns), len(columns))
            if not valid:
                return [], False
            for column, value in zip(columns, values):
                result[column] = value
        return result, True

    ns = gamma.nullspace()
    # A connected SPSC rate graph has one positive basis vector if consistent.
    if len(ns) != 1:
        return [], False

    vec = ns[0]
    # Clear denominators to get an integer vector.
    denoms = [sp.nsimplify(x).as_numer_denom()[1] for x in vec]
    from math import lcm as integer_lcm
    lcm = integer_lcm(*[int(d) for d in denoms])
    ints = [int(sp.nsimplify(x) * lcm) for x in vec]

    # Normalize sign so the first nonzero entry is positive.
    for v in ints:
        if v != 0:
            if v < 0:
                ints = [-i for i in ints]
            break

    if any(v <= 0 for v in ints):
        return [], False

    g = 0
    for v in ints:
        g = sp.igcd(g, v)
    g = int(g) or 1
    ints = [v // g for v in ints]
    return ints, True


def _inconsistent_channels(rates: List[ChannelRate]) -> List[str]:
    """Best-effort list of channels most implicated in rate inconsistency.

    Without a repetition vector we cannot pin it exactly, so we report channels
    whose raw production != consumption as the likely culprits.
    """
    return [r.channel for r in rates if r.prod != r.cons]
