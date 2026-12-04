"""FPGA-cost-aware FIFO depth synthesis.

Goal: the smallest FIFO depths that make the design deadlock-free, preferring to
enlarge the cheapest channels (per :mod:`streamguard.cost`).

Pipeline:

1. **SDF pre-check** — if the design is fully periodic but rate-*inconsistent*,
   some buffer is unbounded; no finite depth helps -> ``unbounded``.
2. Finite production plus initial-token ceilings. Periodic repetition counts
   provide search budgets only, not a general safe-capacity theorem.
3. **Greedy growth** — start at depth 1; while deadlocked, grow the cheapest
   write-blocked channel toward its UB. If no write-blocked channel can grow, the
   finite deadlock is structural -> ``unfixable``. Exhausting a periodic
   capacity budget instead returns ``inconclusive`` unless a read-only cycle
   independently proves structural deadlock.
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
    CompiledChecker,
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
STATUS_INCONCLUSIVE = "inconclusive"

MODE_ROBUST = "robust"
MODE_GREEDY = "greedy"


@dataclass
class SynthResult:
    status: str  # safe | unfixable | unbounded | inconclusive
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
    greedy_depths: Dict[str, int] = field(default_factory=dict)  # coordinatewise atomic minimum
    robust_depths: Dict[str, int] = field(default_factory=dict)  # ASAP candidate, requires RTL validation
    notes: List[str] = field(default_factory=list)
    growth: str = "unit"
    check_calls: int = 0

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


def upper_bounds(program: Program, sdf: SDFResult, *, automata=None) -> Dict[str, int]:
    """Finite no-write-blocking ceilings; periodic search budgets, not a proof."""
    automata = build_automata(program) if automata is None else automata
    ub: Dict[str, int] = {}
    for ch in program.channel_list():
        prod = sum(
            1 for s in automata[ch.src].steps if s.op == "W" and s.channel == ch.name
        )
        src_actor = program.actors[ch.src]
        if src_actor.kind != ACTOR_PERIODIC:
            reps = 1  # finite: runs once; total writes = prod
        elif sdf.consistent:
            reps = sdf.repetition_vector.get(ch.src, 1)
        else:
            reps = _FALLBACK_REPS
        ub[ch.name] = max(ch.init_tokens + reps * prod, 1)
    return ub


def asap_peak_depths(program: Program, ub: Dict[str, int], *, automata=None) -> Dict[str, int]:
    """Candidate depths from one ASAP reference run, not an arbitrary RTL bound.

    See :func:`streamguard.checker.asap_peaks` for the replay assumptions.
    """
    peaks = asap_peaks(program, dict(ub), _automata=automata)
    return {
        c.name: max(1, c.init_tokens, peaks.get(c.name, 1))
        for c in program.channel_list()
    }


def worstcase_peak_depths(
    program: Program, ub: Dict[str, int]
) -> "tuple[Optional[Dict[str, int]], Optional[str]]":
    """Worst-case occupancy over all reachable atomic-model schedules.

    Computed by exhaustive BFS at ``caps = ub`` (where no writer can ever block,
    so occupancy reaches its true maximum for finite producers). Arbitrary
    schedules can fill even a balanced pipeline FIFO to its production bound.
    For periodic producers, the supplied ceiling is only a search budget.

    Returns ``(depths, None)`` on success, or ``(None, reason)`` if the state
    space is too large to enumerate (caller falls back to the greedy depths).
    """
    try:
        res = exhaustive_check(program, dict(ub))
    except StateSpaceTooLarge as exc:
        return None, str(exc)
    if not res.is_safe:
        return None, "design deadlocks even at the safe upper bound"
    depths: Dict[str, int] = {}
    for ch in program.channel_list():
        depths[ch.name] = max(
            1, ch.init_tokens, res.peak_occ.get(ch.name, 1)
        )
    return depths, None


def synthesize(
    program: Program, mode: str = MODE_ROBUST, max_iters: int = 10_000, *, growth: str = "unit"
) -> SynthResult:
    """Synthesize FIFO depths.

    ``mode='robust'`` (default) combines greedy depths with ASAP reference peaks.
    ``mode='greedy'`` returns coordinatewise minimal atomic-model depths.
    Both receive an atomic-model check. For finite fixed-access SPSC networks,
    confluence makes completion schedule-independent within that model.
    Neither mode alone proves safety of arbitrary generated RTL; grouped
    handshakes can require more storage. Both vectors are always reported.
    """
    if mode not in (MODE_ROBUST, MODE_GREEDY):
        raise ValueError(f"unknown synthesis mode: {mode}")
    if growth not in ("unit", "doubling"):
        raise ValueError(f"unknown growth strategy: {growth}")
    compiled = CompiledChecker(program)
    check_calls = 0

    def check(depths):
        nonlocal check_calls
        check_calls += 1
        return compiled.check(depths)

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

    ub = upper_bounds(program, sdf, automata=compiled.automata)
    # "Global over-provisioning" baseline: set every FIFO to one uniform depth big
    # enough for the whole design (the naive "just make all FIFOs large" approach
    # we measure savings against). Uniform max(UB) >= each channel's own UB, so it
    # prevents finite write blocking, but cannot repair structural read deadlocks.
    global_depth = max(ub.values()) if ub else 1
    global_baseline = {c.name: global_depth for c in program.channel_list()}

    # Greedy growth from depth 1 (respecting any initial tokens).
    caps = {c.name: max(1, c.init_tokens) for c in program.channel_list()}
    iterations = 0
    last_deadlock: Optional[CheckResult] = None
    while True:
        res = check(caps)
        if res.is_safe:
            break
        last_deadlock = res
        iterations += 1
        if iterations > max_iters:
            raise StateSpaceTooLarge(
                f"FIFO growth exceeded {max_iters} iterations; no safe sizing result"
            )

        candidates = [
            ch
            for ch in waitfor.blocked_write_channels(res.blocked)
            if caps[ch] < ub[ch]
        ]
        if not candidates:
            # A periodic full FIFO at its search ceiling needs a larger search.
            exhausted = any(program.actors[program.channels[ch].src].kind == ACTOR_PERIODIC
                            for ch in waitfor.blocked_write_channels(res.blocked))
            cycles = waitfor.deadlock_cycles(program, res.blocked)
            if any(c.read_empty_channels and not c.write_full_channels for c in cycles):
                exhausted = False  # A read-only wait cycle is independent of capacity.
            return SynthResult(
                status=STATUS_INCONCLUSIVE if exhausted else STATUS_UNFIXABLE,
                design=program.name,
                depths=dict(caps),
                baseline_depths=global_baseline,
                iterations=iterations,
                widths=widths,
                sdf=sdf,
                check=res,
                cycles=cycles,
                mode=mode,
                growth=growth,
                check_calls=check_calls,
                notes=["periodic search ceiling exhausted; no impossibility proof"] if exhausted else [],
            )

        # Grow the cheapest write-blocked channel toward (at least) the
        # occupancy that blocked it.
        def grow_target(ch: str) -> int:
            target = 2 * caps[ch] if growth == "doubling" else caps[ch] + 1
            return min(ub[ch], max(target, res.stuck_occ.get(ch, 0) + 1))

        chosen = min(
            candidates,
            key=lambda ch: fifo_cost(widths[ch], grow_target(ch)).score,
        )
        caps[chosen] = grow_target(chosen)

    # Local minimization: shrink each channel to its smallest still-safe depth.
    caps = _minimize(program, caps, lower={c.name: max(1, c.init_tokens)
                                           for c in program.channel_list()}, check=check)
    greedy_depths = dict(caps)

    # Additional candidate from per-channel ASAP reference-schedule peaks.
    # Take the channelwise max with the greedy minimum so robust is never below a
    # depth the abstract checker already requires (keeps robust deadlock-safe).
    notes: List[str] = []
    asap = asap_peak_depths(program, ub, automata=compiled.automata)
    robust_depths = {
        ch: max(asap.get(ch, 1), greedy_depths.get(ch, 1)) for ch in greedy_depths
    }

    chosen = robust_depths if mode == MODE_ROBUST else greedy_depths
    check_calls += 1
    final = compiled.check(chosen, capture_proof=True)
    if not final.is_safe:
        raise RuntimeError("final FIFO candidate failed the atomic-model check")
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
        growth=growth,
        check_calls=check_calls,
    )


def _minimize(
    program: Program, caps: Dict[str, int], lower: Dict[str, int], *, check=None
) -> Dict[str, int]:
    """Binary-search each channel down to its minimum feasible depth.

    Feasibility is monotone in a single channel's depth (extra capacity never
    introduces a deadlock), so per-channel binary search is sound.  Repeat passes
    until nothing shrinks.
    """
    caps = dict(caps)
    if check is None:
        check = CompiledChecker(program).check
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
                if check(trial).is_safe:
                    best = mid
                    hi = mid - 1
                else:
                    lo = mid + 1
            if best < caps[ch]:
                caps[ch] = best
                changed = True
    return caps
