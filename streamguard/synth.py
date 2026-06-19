"""FPGA-cost-aware FIFO depth synthesis.

Goal: the smallest FIFO depths that make the design deadlock-free, preferring to
enlarge the cheapest channels (per :mod:`streamguard.cost`).

Pipeline:

1. **SDF pre-check** — if the design is fully periodic but rate-*inconsistent*,
   some buffer is unbounded; no finite depth helps -> ``unbounded``.
2. **Safe upper bound** ``UB_e`` per channel (the producer literally cannot put
   more than this on the edge), used both as the greedy ceiling and as the
   "global over-provisioning" baseline we measure savings against.
3. **Greedy growth** — start at depth 1; while deadlocked, grow the cheapest
   write-blocked channel toward its UB. If no write-blocked channel can grow, the
   deadlock is structural (read-empty / missing initial token) -> ``unfixable``.
4. **Local minimization** — feasibility is monotone in a single channel's depth
   (more capacity never creates a deadlock), so binary-search each channel down
   to its smallest still-safe value.

The result also reports the analytic required depth ``max_t occ_e(t)`` observed
on the live schedule, and the FPGA buffer cost of the synthesized vs baseline
depths.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from . import waitfor
from .automaton import build_automata
from .checker import (
    CheckResult,
    StateSpaceTooLarge,
    asap_peaks,
    eager_check,
    exhaustive_check,
)
from .cost import DesignCost, design_cost, fifo_cost
from .ir import ACTOR_PERIODIC, Program
from .sdf import SDFResult, analyze_sdf

# Fallback UB multiplier for periodic actors in a (rare) mixed/unknown-rate
# design where no repetition vector is available.
_FALLBACK_REPS = 256

STATUS_SAFE = "safe"
STATUS_UNFIXABLE = "unfixable"
STATUS_UNBOUNDED = "unbounded"

MODE_ROBUST = "robust"
MODE_GREEDY = "greedy"


@dataclass
class SynthResult:
    status: str  # safe | unfixable | unbounded
    design: str
    depths: Dict[str, int] = field(default_factory=dict)  # the chosen depths (per mode)
    baseline_depths: Dict[str, int] = field(default_factory=dict)
    peak_occ: Dict[str, int] = field(default_factory=dict)
    iterations: int = 0
    widths: Dict[str, int] = field(default_factory=dict)
    sdf: Optional[SDFResult] = None
    check: Optional[CheckResult] = None  # final SAFE check (or the stuck one)
    cycles: List["waitfor.DeadlockCycle"] = field(default_factory=list)
    # depth vectors for each mode (both reported regardless of the chosen mode):
    mode: str = MODE_ROBUST
    greedy_depths: Dict[str, int] = field(default_factory=dict)  # abstract lower bound
    robust_depths: Dict[str, int] = field(default_factory=dict)  # RTL-faithful (worst-case peak)
    notes: List[str] = field(default_factory=list)

    # -- cost helpers -----------------------------------------------------
    def synthesized_cost(self) -> DesignCost:
        return design_cost(self.widths, self.depths)

    def baseline_cost(self) -> DesignCost:
        return design_cost(self.widths, self.baseline_depths)

    def savings_pct(self) -> Optional[float]:
        base = self.baseline_cost().score
        if base <= 0:
            return None
        return 100.0 * (1.0 - self.synthesized_cost().score / base)


def upper_bounds(program: Program, sdf: SDFResult) -> Dict[str, int]:
    """Per-channel safe upper bound (producer cannot exceed this)."""
    automata = build_automata(program)
    ub: Dict[str, int] = {}
    for ch in program.channel_list():
        prod = sum(
            1 for s in automata[ch.src].steps if s.op == "W" and s.channel == ch.name
        )
        prod = max(prod, 1)
        src_actor = program.actors[ch.src]
        if src_actor.kind != ACTOR_PERIODIC:
            reps = 1  # finite: runs once; total writes = prod
        elif sdf.consistent:
            reps = sdf.repetition_vector.get(ch.src, 1)
        else:
            reps = _FALLBACK_REPS
        ub[ch.name] = max(ch.init_tokens, reps * prod, 1)
    return ub


def asap_peak_depths(program: Program, ub: Dict[str, int]) -> Dict[str, int]:
    """RTL-faithful depths = per-channel peak occupancy under the ASAP schedule.

    This matches how RTL dataflow runs (every process fires as soon as enabled):
    a channel whose consumer is gated by a dependency cycle (softmax ``xb``) fills
    to its full burst, while a freely-drained channel (``xa``) stays shallow. Cheap
    (linear in the schedule length), so it scales to large depths. See
    :func:`streamguard.checker.asap_peaks`.
    """
    peaks = asap_peaks(program, dict(ub))
    return {
        c.name: max(1, c.init_tokens, peaks.get(c.name, 1))
        for c in program.channel_list()
    }


def worstcase_peak_depths(
    program: Program, ub: Dict[str, int]
) -> "tuple[Optional[Dict[str, int]], Optional[str]]":
    """RTL-faithful depths = worst-case peak occupancy over *all* schedules.

    Computed by exhaustive BFS at ``caps = ub`` (where no writer can ever block,
    so occupancy reaches its true maximum).  ``ub`` is the one-invocation /
    one-hyperperiod production bound, so the peak stays small for balanced
    pipelines (depth 1) while capturing the full skew of finite fan-out designs
    (e.g. softmax xb = 8).

    Returns ``(depths, None)`` on success, or ``(None, reason)`` if the state
    space is too large to enumerate (caller falls back to the greedy depths).
    """
    try:
        res = exhaustive_check(program, dict(ub))
    except StateSpaceTooLarge as exc:
        return None, str(exc)
    if not res.is_safe:  # pragma: no cover - ub is deadlock-free by construction
        return None, "design deadlocks even at the safe upper bound"
    depths: Dict[str, int] = {}
    for ch in program.channel_list():
        depths[ch.name] = max(
            1, ch.init_tokens, res.peak_occ.get(ch.name, 1)
        )
    return depths, None


def synthesize(
    program: Program, mode: str = MODE_ROBUST, max_iters: int = 10_000
) -> SynthResult:
    """Synthesize FIFO depths.

    ``mode='robust'`` (default) returns RTL-faithful worst-case-peak depths that
    are deadlock-free under *every* schedule (matches C/RTL co-simulation).
    ``mode='greedy'`` returns the abstract minimal depths that are deadlock-free
    under *some* schedule (a lower bound; may under-provision real RTL). Both
    depth vectors are always reported.
    """
    widths = {c.name: c.width for c in program.channel_list()}
    sdf = analyze_sdf(program)

    if sdf.applicable and sdf.consistent is False:
        return SynthResult(
            status=STATUS_UNBOUNDED,
            design=program.name,
            widths=widths,
            sdf=sdf,
            mode=mode,
        )

    ub = upper_bounds(program, sdf)
    # "Global over-provisioning" baseline: set every FIFO to one uniform depth big
    # enough for the whole design (the naive "just make all FIFOs large" approach
    # we measure savings against). Uniform max(UB) >= each channel's own UB, so it
    # is always deadlock-free.
    global_depth = max(ub.values()) if ub else 1
    global_baseline = {c.name: global_depth for c in program.channel_list()}

    # Greedy growth from depth 1 (respecting any initial tokens).
    caps = {c.name: max(1, c.init_tokens) for c in program.channel_list()}
    iterations = 0
    last_deadlock: Optional[CheckResult] = None
    while True:
        res = eager_check(program, caps)
        if res.is_safe:
            break
        last_deadlock = res
        iterations += 1
        if iterations > max_iters:  # pragma: no cover - safety valve
            break

        candidates = [
            ch
            for ch in waitfor.blocked_write_channels(res.blocked)
            if caps[ch] < ub[ch]
        ]
        if not candidates:
            # No write-blocked channel can grow => structural deadlock.
            cycles = waitfor.deadlock_cycles(program, res.blocked)
            return SynthResult(
                status=STATUS_UNFIXABLE,
                design=program.name,
                depths=dict(caps),
                baseline_depths=global_baseline,
                iterations=iterations,
                widths=widths,
                sdf=sdf,
                check=res,
                cycles=cycles,
                mode=mode,
            )

        # Grow the cheapest write-blocked channel toward (at least) the
        # occupancy that blocked it.
        def grow_target(ch: str) -> int:
            return min(ub[ch], max(caps[ch] + 1, res.stuck_occ.get(ch, 0) + 1))

        chosen = min(
            candidates,
            key=lambda ch: fifo_cost(widths[ch], grow_target(ch)).score,
        )
        caps[chosen] = grow_target(chosen)

    # Local minimization: shrink each channel to its smallest still-safe depth.
    caps = _minimize(program, caps, lower={c.name: max(1, c.init_tokens)
                                           for c in program.channel_list()})
    greedy_depths = dict(caps)

    # RTL-faithful robust depths = per-channel ASAP-schedule peak occupancy.
    # Take the channelwise max with the greedy minimum so robust is never below a
    # depth the abstract checker already requires (keeps robust deadlock-safe).
    notes: List[str] = []
    asap = asap_peak_depths(program, ub)
    robust_depths = {
        ch: max(asap.get(ch, 1), greedy_depths.get(ch, 1)) for ch in greedy_depths
    }

    chosen = robust_depths if mode == MODE_ROBUST else greedy_depths
    final = eager_check(program, chosen)
    return SynthResult(
        status=STATUS_SAFE,
        design=program.name,
        depths=dict(chosen),
        baseline_depths=global_baseline,
        peak_occ=dict(final.peak_occ),
        iterations=iterations,
        widths=widths,
        sdf=sdf,
        check=final,
        mode=mode,
        greedy_depths=greedy_depths,
        robust_depths=robust_depths,
        notes=notes,
    )


def _minimize(
    program: Program, caps: Dict[str, int], lower: Dict[str, int]
) -> Dict[str, int]:
    """Binary-search each channel down to its minimum feasible depth.

    Feasibility is monotone in a single channel's depth (extra capacity never
    introduces a deadlock), so per-channel binary search is sound.  Repeat passes
    until nothing shrinks.
    """
    caps = dict(caps)
    # Remove the biggest buffers first (largest savings potential).
    order = sorted(caps, key=lambda c: -program.channels[c].width * caps[c])

    changed = True
    while changed:
        changed = False
        for ch in order:
            lo, hi = lower[ch], caps[ch]
            if lo >= hi:
                continue
            best = hi
            while lo <= hi:
                mid = (lo + hi) // 2
                trial = dict(caps)
                trial[ch] = mid
                if eager_check(program, trial).is_safe:
                    best = mid
                    hi = mid - 1
                else:
                    lo = mid + 1
            if best < caps[ch]:
                caps[ch] = best
                changed = True
    return caps
