"""Capacity-sensitive deadlock checker.

State = (program counters for every actor, occupancy for every channel).  A
transition fires one *enabled* actor step:

* ``W(e)`` enabled iff ``occ[e] < cap[e]``  -> ``occ[e] += 1``
* ``R(e)`` enabled iff ``occ[e] > 0``       -> ``occ[e] -= 1``
* ``C``    always enabled

A **deadlock** is a reachable state in which no actor is enabled yet not every
actor has finished.

Two checkers are provided:

* :func:`eager_check` — the primary one. A single deterministic eager execution
  (fire the lowest-index enabled actor) until it either terminates, revisits a
  global state (a live periodic steady-state cycle), or gets stuck.  Sound and
  complete for the modeled class because capacity-induced deadlock in a bounded
  KPN is schedule-independent.
* :func:`exhaustive_check` — a breadth-first search over *all* interleavings.
  Used to confirm schedule-independence on small designs and as a stronger
  ``bounded-state`` certificate.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .automaton import Automaton, Step, build_automata
from .certificate import Certificate
from .ir import Program

SAFE = "safe"
DEADLOCK = "deadlock"

State = Tuple[Tuple[int, ...], Tuple[int, ...]]  # (pcs, occupancies)


@dataclass
class BlockedActor:
    """An actor stuck at a blocking step in a deadlock state."""

    actor: str
    step: Step  # the W/R step it is blocked on
    channel: str


@dataclass
class CheckResult:
    status: str  # SAFE | DEADLOCK
    method: str  # "eager-simulation" | "exhaustive-bfs"
    caps: Dict[str, int]
    states_checked: int = 0
    steady_state_period: Optional[int] = None
    parametric: bool = False
    # populated on DEADLOCK:
    blocked: List[BlockedActor] = field(default_factory=list)
    stuck_occ: Dict[str, int] = field(default_factory=dict)
    trace_len: int = 0
    # populated on SAFE:
    certificate: Optional[Certificate] = None
    # peak occupancy observed per channel during the eager run (the analytic
    # required depth max_t occ_e(t) when SAFE)
    peak_occ: Dict[str, int] = field(default_factory=dict)

    @property
    def is_safe(self) -> bool:
        return self.status == SAFE


class _Context:
    """Precomputed, order-fixed view of a program for fast state stepping."""

    def __init__(self, program: Program, caps: Dict[str, int]):
        self.program = program
        self.automata: List[Automaton] = [
            build_automata(program)[a.name] for a in program.actor_list()
        ]
        self.actor_names = [a.actor for a in self.automata]
        self.channels = [c.name for c in program.channel_list()]
        self.chan_index = {c: i for i, c in enumerate(self.channels)}
        self.caps = [int(caps[c]) for c in self.channels]
        self.parametric = any(a.parametric for a in self.automata)
        # initial occupancy = init_tokens per channel
        self.init_occ = tuple(
            program.channels[c].init_tokens for c in self.channels
        )
        self.init_pc = tuple(0 for _ in self.automata)

    # -- per-actor helpers ------------------------------------------------
    def is_done(self, ai: int, pc: int) -> bool:
        au = self.automata[ai]
        if au.length == 0:
            return True
        return au.kind == "finite" and pc >= au.length

    def current_step(self, ai: int, pc: int) -> Optional[Step]:
        au = self.automata[ai]
        if au.length == 0:
            return None
        if au.kind == "finite" and pc >= au.length:
            return None
        return au.step_at(pc % au.length)

    def enabled(self, ai: int, pc: int, occ: Tuple[int, ...]) -> bool:
        step = self.current_step(ai, pc)
        if step is None:
            return False
        if step.op == "C":
            return True
        ci = self.chan_index[step.channel]
        if step.op == "W":
            return occ[ci] < self.caps[ci]
        # R
        return occ[ci] > 0

    def fire(self, ai: int, pcs: Tuple[int, ...], occ: Tuple[int, ...]) -> State:
        au = self.automata[ai]
        step = au.step_at(pcs[ai] % au.length)
        new_occ = list(occ)
        if step.op == "W":
            new_occ[self.chan_index[step.channel]] += 1
        elif step.op == "R":
            new_occ[self.chan_index[step.channel]] -= 1
        new_pcs = list(pcs)
        if au.kind == "finite":
            new_pcs[ai] = pcs[ai] + 1
        else:  # periodic: wrap so the state space stays finite
            new_pcs[ai] = (pcs[ai] + 1) % au.length
        return (tuple(new_pcs), tuple(new_occ))

    def all_done(self, pcs: Tuple[int, ...]) -> bool:
        return all(self.is_done(ai, pcs[ai]) for ai in range(len(self.automata)))

    def blocked_actors(self, state: State) -> List[BlockedActor]:
        pcs, occ = state
        out: List[BlockedActor] = []
        for ai in range(len(self.automata)):
            if self.is_done(ai, pcs[ai]):
                continue
            step = self.current_step(ai, pcs[ai])
            if step is None or step.op == "C":
                continue
            out.append(
                BlockedActor(actor=self.actor_names[ai], step=step, channel=step.channel)
            )
        return out

    def occ_dict(self, occ: Tuple[int, ...]) -> Dict[str, int]:
        return {self.channels[i]: occ[i] for i in range(len(self.channels))}


# ---------------------------------------------------------------------------
# Primary: eager simulation
# ---------------------------------------------------------------------------


def eager_check(program: Program, caps: Dict[str, int]) -> CheckResult:
    """Deterministic eager execution under a fair (round-robin) policy; the
    primary deadlock check.

    At each step the next enabled actor at or after a rotating pointer is fired,
    so no continuously-enabled actor is starved (fairness). The revisit/lasso key
    includes the pointer, so revisiting a state is a genuine periodic steady state.
    """
    ctx = _Context(program, caps)
    n = len(ctx.automata)

    state: State = (ctx.init_pc, ctx.init_occ)
    start = 0  # round-robin pointer (fairness)
    seen: Dict = {}
    fired = 0
    peak = list(ctx.init_occ)

    while True:
        peak = [max(p, o) for p, o in zip(peak, state[1])]
        if (state, start) in seen:
            # Revisited a (state, scheduler) pair under the deterministic fair
            # policy => the system runs forever productively (steady state).
            period = fired - seen[(state, start)]
            cert = Certificate(
                design=program.name,
                kind="simulation-fixpoint",
                method="eager-simulation",
                depths=dict(caps),
                states_checked=len(seen),
                steady_state_period=period,
                parametric=ctx.parametric,
                notes=["reached a live periodic steady state (state revisit)"],
            )
            return CheckResult(
                SAFE,
                "eager-simulation",
                dict(caps),
                states_checked=len(seen),
                steady_state_period=period,
                parametric=ctx.parametric,
                trace_len=fired,
                certificate=cert,
                peak_occ=ctx.occ_dict(tuple(peak)),
            )
        seen[(state, start)] = fired

        # fair round-robin: first enabled actor at or after `start`, cyclically
        pcs, occ = state
        chosen = -1
        for k in range(n):
            ai = (start + k) % n
            if ctx.enabled(ai, pcs[ai], occ):
                chosen = ai
                break

        if chosen < 0:
            # No actor can move.
            if ctx.all_done(pcs):
                cert = Certificate(
                    design=program.name,
                    kind="simulation-fixpoint",
                    method="eager-simulation",
                    depths=dict(caps),
                    states_checked=len(seen),
                    parametric=ctx.parametric,
                    notes=["all actors terminated cleanly"],
                )
                return CheckResult(
                    SAFE,
                    "eager-simulation",
                    dict(caps),
                    states_checked=len(seen),
                    parametric=ctx.parametric,
                    trace_len=fired,
                    certificate=cert,
                    peak_occ=ctx.occ_dict(tuple(peak)),
                )
            # Stuck and not all done => deadlock.
            return CheckResult(
                DEADLOCK,
                "eager-simulation",
                dict(caps),
                states_checked=len(seen),
                parametric=ctx.parametric,
                blocked=ctx.blocked_actors(state),
                stuck_occ=ctx.occ_dict(occ),
                trace_len=fired,
            )

        state = ctx.fire(chosen, pcs, occ)
        start = (chosen + 1) % n  # advance round-robin pointer (fairness)
        fired += 1


# ---------------------------------------------------------------------------
# Validation backstop: exhaustive interleaving search
# ---------------------------------------------------------------------------


def exhaustive_check(
    program: Program, caps: Dict[str, int], max_states: int = 2_000_000
) -> CheckResult:
    """BFS over *all* interleavings; reports any reachable stuck state.

    Raises :class:`StateSpaceTooLarge` if the reachable set exceeds
    ``max_states`` (the design is too big for exhaustive validation; use
    :func:`eager_check`).
    """
    ctx = _Context(program, caps)
    n = len(ctx.automata)

    start: State = (ctx.init_pc, ctx.init_occ)
    visited = {start}
    queue: deque[State] = deque([start])
    peak = list(ctx.init_occ)  # worst-case occupancy over all reachable states

    while queue:
        if len(visited) > max_states:
            raise StateSpaceTooLarge(
                f"reachable state set exceeded {max_states}; "
                "use eager_check for this design"
            )
        state = queue.popleft()
        pcs, occ = state
        peak = [max(p, o) for p, o in zip(peak, occ)]
        any_enabled = False
        for ai in range(n):
            if ctx.enabled(ai, pcs[ai], occ):
                any_enabled = True
                nxt = ctx.fire(ai, pcs, occ)
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append(nxt)
        if not any_enabled and not ctx.all_done(pcs):
            return CheckResult(
                DEADLOCK,
                "exhaustive-bfs",
                dict(caps),
                states_checked=len(visited),
                parametric=ctx.parametric,
                blocked=ctx.blocked_actors(state),
                stuck_occ=ctx.occ_dict(occ),
                peak_occ=ctx.occ_dict(tuple(peak)),
            )

    cert = Certificate(
        design=program.name,
        kind="bounded-state",
        method="exhaustive-bfs",
        depths=dict(caps),
        states_checked=len(visited),
        parametric=ctx.parametric,
        notes=["exhaustive BFS: no reachable deadlock state"],
    )
    return CheckResult(
        SAFE,
        "exhaustive-bfs",
        dict(caps),
        states_checked=len(visited),
        parametric=ctx.parametric,
        certificate=cert,
        peak_occ=ctx.occ_dict(tuple(peak)),
    )


class StateSpaceTooLarge(RuntimeError):
    """Raised when exhaustive search exceeds its state budget."""


# ---------------------------------------------------------------------------
# ASAP (maximal-parallel) peak occupancy — the RTL-faithful schedule
# ---------------------------------------------------------------------------


def asap_peaks(
    program: Program, caps: Dict[str, int], max_rounds: int = 2_000_000
) -> Dict[str, int]:
    """Per-channel peak occupancy under the **ASAP** (as-concurrent-as-possible)
    schedule — every enabled actor advances one step each round, simultaneously.

    This models how RTL dataflow actually runs (each process fires whenever it
    can), so the resulting per-channel peak is the RTL-faithful FIFO depth: a
    channel whose consumer is gated by a long dependency (e.g. softmax's ``xb``)
    fills to its full burst, while a channel whose consumer is always ready
    (e.g. ``xa``) stays shallow.

    Within a round, writes are counted before reads (the conservative
    cycle-accurate assumption: a producer's write lands before the consumer's
    read frees the slot), which is what makes the gated channel need its
    ``+1`` over the schedule-flexible greedy minimum.

    Run with generous ``caps`` (the safe upper bound) so no write blocks and the
    natural concurrent peak is reached.
    """
    ctx = _Context(program, caps)
    n = len(ctx.automata)
    nch = len(ctx.channels)

    state: State = (ctx.init_pc, ctx.init_occ)
    seen = set()
    peak = list(ctx.init_occ)
    rounds = 0

    while state not in seen and rounds < max_rounds:
        seen.add(state)
        rounds += 1
        pcs, occ = state
        enabled = [ai for ai in range(n) if ctx.enabled(ai, pcs[ai], occ)]
        if not enabled:
            break

        new_occ = list(occ)
        new_pcs = list(pcs)
        # Phase 1: writes (peak measured here, before reads free space).
        for ai in enabled:
            step = ctx.current_step(ai, pcs[ai])
            if step.op == "W":
                new_occ[ctx.chan_index[step.channel]] += 1
        peak = [max(p, o) for p, o in zip(peak, new_occ)]
        # Phase 2: reads.
        for ai in enabled:
            step = ctx.current_step(ai, pcs[ai])
            if step.op == "R":
                new_occ[ctx.chan_index[step.channel]] -= 1
        # Advance every enabled actor by one step.
        for ai in enabled:
            au = ctx.automata[ai]
            if au.kind == "finite":
                new_pcs[ai] = pcs[ai] + 1
            else:
                new_pcs[ai] = (pcs[ai] + 1) % au.length
        state = (tuple(new_pcs), tuple(new_occ))

    return {ctx.channels[i]: peak[i] for i in range(nch)}


# ---------------------------------------------------------------------------
# Cap resolution helper
# ---------------------------------------------------------------------------


def resolve_caps(program: Program, default_depth: int = 2) -> Dict[str, int]:
    """Caps for a plain check: declared ``depth`` if set, else ``default_depth``.

    Vitis HLS uses a small default FIFO depth (commonly 2); ``default_depth=2``
    mirrors that so a bare ``analyze`` reflects the as-written design.
    """
    caps: Dict[str, int] = {}
    for c in program.channel_list():
        caps[c.name] = c.depth if c.depth is not None else default_depth
    return caps
