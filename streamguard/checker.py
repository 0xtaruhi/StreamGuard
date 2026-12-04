"""Capacity-sensitive deadlock checker.

State = (program counters for every actor, occupancy for every channel).  A
transition fires one *enabled* actor step:

* ``W(e)`` enabled iff ``occ[e] < cap[e]``  -> ``occ[e] += 1``
* ``R(e)`` enabled iff ``occ[e] > 0``       -> ``occ[e] -= 1``
* ``C``    always enabled

A **deadlock** is a reachable state in which no actor is enabled yet not every
actor has finished.

Two checkers are provided:

* :func:`eager_check` — a fair round-robin eager execution until termination,
  state revisit, or global stall. Finite fixed-access SPSC networks have a
  unique terminal state by confluence. For periodic networks a revisit shows
  continued global activity, not throughput or progress of every actor.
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
from .proof import model_digest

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
    # Peak occupancy observed in this run, not a global minimum or RTL bound.
    peak_occ: Dict[str, int] = field(default_factory=dict)

    @property
    def is_safe(self) -> bool:
        return self.status == SAFE


class _Context:
    """Precomputed, order-fixed view of a program for fast state stepping."""

    def __init__(self, program: Program, caps: Dict[str, int], automata=None):
        self.program = program
        automata = build_automata(program) if automata is None else automata
        self.automata: List[Automaton] = [
            automata[a.name] for a in program.actor_list()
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
        for name, cap, initial in zip(self.channels, self.caps, self.init_occ):
            if isinstance(caps[name], bool) or cap != caps[name] or cap < max(1, initial):
                raise ValueError(f"invalid capacity for {name}: {caps[name]} (initial={initial})")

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


class CompiledChecker:
    """Reusable fixed-access model with an incremental finite ready set.

    Finite actors cannot revisit a PC vector: every event increases its sum.
    Keep only the current state, and reconsider readiness only at endpoints of
    the changed FIFO. A bitset preserves the reference round-robin order exactly.
    Treat the compiled model as read-only; each check owns its run state.
    """

    def __init__(self, program: Program):
        program.validate()
        self.program = program
        self.automata = build_automata(program)
        self.ctx = _Context(program, {c.name: max(1, c.init_tokens)
                                     for c in program.channel_list()}, self.automata)
        index = {name: i for i, name in enumerate(self.ctx.actor_names)}
        self.endpoints = [(index[program.channels[c].src], index[program.channels[c].dst])
                          for c in self.ctx.channels]
        self.steps = [[(s.op, self.ctx.chan_index.get(s.channel, -1)) for s in a.steps]
                      for a in self.ctx.automata]
        self.finite = all(a.kind == "finite" for a in self.ctx.automata)
        self.model = None
        if self.finite:
            self.model = dict(semantics="finite-spsc-prestate-groups-v1",
                              design=program.name, parametric_witness=self.ctx.parametric,
                              actors=[dict(name=a.actor, groups=[[] if s.op == "C" else [[s.op, s.channel]]
                                                               for s in a.steps]) for a in self.ctx.automata],
                              channels=[dict(name=c.name, src=c.src, dst=c.dst, initial=c.init_tokens)
                                        for c in program.channel_list()])

    def check(self, caps: Dict[str, int], *, capture_proof: bool = False) -> CheckResult:
        if set(caps) != set(self.ctx.channels):
            raise ValueError("capacity keys must match the compiled channel set exactly")
        if not self.finite:
            return _reference_eager_check(self.program, caps, self.automata)
        ctx = self.ctx
        limits = []
        for c, initial in zip(ctx.channels, ctx.init_occ):
            value = caps[c]
            if isinstance(value, bool) or not isinstance(value, int) or value < max(1, initial):
                raise ValueError(f"invalid capacity for {c}: {value} (initial={initial})")
            limits.append(value)
        steps = self.steps
        lengths = [len(s) for s in steps]
        pcs = [0] * len(steps)
        occ = list(ctx.init_occ)
        peak = list(occ)

        def enabled(ai):
            pc = pcs[ai]
            if pc == lengths[ai]:
                return False
            op, ci = steps[ai][pc]
            return op == "C" or (occ[ci] < limits[ci] if op == "W" else occ[ci] > 0)

        ready = sum(1 << ai for ai in range(len(steps)) if enabled(ai))
        start = fired = 0
        trace = [] if capture_proof else None
        while ready:
            suffix = ready >> start
            ai = start + (suffix & -suffix).bit_length() - 1 if suffix else (ready & -ready).bit_length() - 1
            op, ci = steps[ai][pcs[ai]]
            pcs[ai] += 1
            fired += 1
            if trace is not None:
                trace.append(ai)
            if op == "W":
                occ[ci] += 1
                peak[ci] = max(peak[ci], occ[ci])
            elif op == "R":
                occ[ci] -= 1
            affected = (ai,) if op == "C" else self.endpoints[ci]
            for other in affected:
                bit = 1 << other
                if enabled(other):
                    ready |= bit
                else:
                    ready &= ~bit
            start = ai + 1
        if pcs == lengths:
            cert = Certificate(design=self.program.name, kind="simulation-fixpoint",
                               method="eager-simulation", depths=dict(caps),
                               states_checked=fired + 1, parametric=ctx.parametric,
                               notes=["all finite actors terminated cleanly"])
            if trace is not None:
                cert.proof = dict(format="streamguard-completion-v1", model=self.model,
                                  model_sha256=model_digest(self.model), depths=dict(caps), trace=trace)
            return CheckResult(SAFE, "eager-simulation", dict(caps),
                               states_checked=fired + 1, parametric=ctx.parametric,
                               trace_len=fired, certificate=cert,
                               peak_occ=ctx.occ_dict(peak))
        state = (tuple(pcs), tuple(occ))
        return CheckResult(DEADLOCK, "eager-simulation", dict(caps),
                           states_checked=fired + 1, parametric=ctx.parametric,
                           blocked=ctx.blocked_actors(state), stuck_occ=ctx.occ_dict(occ),
                           trace_len=fired)


def eager_check(program: Program, caps: Dict[str, int]) -> CheckResult:
    """Fair round-robin check; compiled finite execution or periodic lasso search."""
    return CompiledChecker(program).check(caps, capture_proof=True)


def _reference_eager_check(program: Program, caps: Dict[str, int], automata=None) -> CheckResult:
    """Deterministic eager execution under a fair (round-robin) policy; the
    primary deadlock check.

    At each step the next enabled actor at or after a rotating pointer is fired,
    so no continuously-enabled actor is starved (fairness). The revisit/lasso key
    includes the pointer, so revisiting a state is a genuine periodic steady state.
    """
    ctx = _Context(program, caps, automata)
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
# ASAP (maximal-parallel) reference-schedule peak occupancy
# ---------------------------------------------------------------------------


def asap_peaks(
    program: Program, caps: Dict[str, int], max_rounds: int = 2_000_000, *, _automata=None
) -> Dict[str, int]:
    """Per-channel peak occupancy under the **ASAP** (as-concurrent-as-possible)
    schedule — every enabled actor advances one step each round, simultaneously.

    Writes are counted before reads within a round. Peaks of a terminating,
    write-unblocked reference run suffice to replay that run. They are not
    bounds over arbitrary latency assignments, pipeline IIs, handshake groups,
    or RTL resource stalls. Use finite production ceilings for the reference
    and independently validate generated hardware.
    """
    ctx = _Context(program, caps, _automata)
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

    if rounds >= max_rounds and state not in seen and not ctx.all_done(state[0]):
        raise StateSpaceTooLarge(f"ASAP reference exceeded {max_rounds} rounds; peaks are incomplete")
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
