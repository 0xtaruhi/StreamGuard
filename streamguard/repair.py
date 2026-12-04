"""Repair advisor.

Turns a deadlock diagnosis into concrete, source-level suggestions.  Suggestions
are ranked: a cheap depth bump first when the deadlock is capacity-induced, then
structural rewrites that reduce the required depth or break a genuine cycle.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List

from .automaton import build_automata
from .ir import Program
from .synth import (
    STATUS_SAFE,
    STATUS_UNBOUNDED,
    STATUS_UNFIXABLE,
    STATUS_INCONCLUSIVE,
    SynthResult,
)
from .waitfor import DeadlockCycle


@dataclass
class Suggestion:
    kind: str  # set-depth | interleave | split-actor | initial-token | rebalance
    message: str
    targets: List[str]  # channels / actors involved


def advise(program: Program, synth: SynthResult) -> List[Suggestion]:
    """Produce repair suggestions for a synthesis result."""
    if synth.status == STATUS_SAFE:
        return _advise_safe(program, synth)
    if synth.status == STATUS_UNBOUNDED:
        return _advise_unbounded(program, synth)
    if synth.status == STATUS_INCONCLUSIVE:
        return [Suggestion("increase-search-budget", "Periodic sizing exhausted its search "
                           "ceiling. This is not a proof that no finite capacity works.", [])]
    return _advise_unfixable(program, synth)


# ---------------------------------------------------------------------------


def _advise_safe(program: Program, synth: SynthResult) -> List[Suggestion]:
    out: List[Suggestion] = []
    # 1. The depth assignment itself.
    nontrivial = {c: d for c, d in synth.depths.items() if d > 1}
    if nontrivial:
        pretty = ", ".join(f"depth({c}) ≥ {d}" for c, d in sorted(nontrivial.items()))
        out.append(
            Suggestion(
                "set-depth",
                f"Candidate FIFO depths: {pretty}. These pass the access-model check; "
                f"scheduled RTL requires separate validation.",
                sorted(nontrivial),
            )
        )

    # 2. Burst channels whose required depth comes from "all writes before a
    #    read" — interleaving lowers the depth.
    for ch, burst in _burst_writers(program).items():
        if synth.depths.get(ch, 1) > 1:
            actor = program.channels[ch].src
            out.append(
                Suggestion(
                    "interleave",
                    f"Actor '{actor}' bursts {burst} writes to '{ch}' before reading. "
                    f"Interleaving its writes with its reads (one per loop iteration) "
                    f"would cut the required depth of '{ch}'.",
                    [ch, actor],
                )
            )
    return out


def _advise_unbounded(program: Program, synth: SynthResult) -> List[Suggestion]:
    sdf = synth.sdf
    chans = sdf.unbounded_channels if sdf else []
    return [
        Suggestion(
            "rebalance",
            "Rate-inconsistent design: production != consumption on "
            f"{', '.join(chans) or 'some channel'}, so its buffer grows without "
            "bound. No finite FIFO depth can fix this — rebalance the producer/"
            "consumer token rates (e.g. match loop trip counts or add a "
            "downsampling/duplication stage).",
            chans,
        )
    ]


def _advise_unfixable(program: Program, synth: SynthResult) -> List[Suggestion]:
    out: List[Suggestion] = []
    for cyc in synth.cycles:
        out.extend(_advise_cycle(program, cyc))
    if not out:
        out.append(
            Suggestion(
                "split-actor",
                "Structural deadlock that FIFO sizing cannot fix. Consider "
                "splitting a producer/consumer actor so writes and reads are not "
                "serialized, or adding an initial token on a feedback edge.",
                [],
            )
        )
    return out


def _advise_cycle(program: Program, cyc: DeadlockCycle) -> List[Suggestion]:
    out: List[Suggestion] = []
    actors = ", ".join(cyc.actors)
    if cyc.read_empty_channels and not cyc.write_full_channels:
        # Pure read-empty cycle: needs an initial token.
        ch = cyc.read_empty_channels[0]
        out.append(
            Suggestion(
                "initial-token",
                f"Read-empty cycle among actors [{actors}]: every actor waits to "
                f"read, no one can produce first. Insert an initial token on a "
                f"feedback edge (e.g. give '{ch}' init_tokens: 1) to break the "
                f"cyclic data dependency.",
                cyc.read_empty_channels,
            )
        )
        out.append(
            Suggestion(
                "split-actor",
                f"Alternatively, restructure actors [{actors}] so the loop-carried "
                f"dependency has a delay (pipeline the feedback).",
                cyc.actors,
            )
        )
    else:
        chans = ", ".join(cyc.write_full_channels) or "the cycle's FIFOs"
        out.append(
            Suggestion(
                "split-actor",
                f"Deadlock cycle among actors [{actors}] on {chans}. If raising "
                f"depths did not help within bounds, split a producer that writes a "
                f"full burst before reading into separate write/read actors so they "
                f"can run concurrently.",
                cyc.write_full_channels or cyc.actors,
            )
        )
    return out


def _burst_writers(program: Program) -> "dict[str, int]":
    """Channels written as a run of >=2 consecutive writes before any read.

    These are the "W_x^k ... R_y" patterns whose required depth can be reduced by
    interleaving reads and writes.
    """
    out: "dict[str, int]" = {}
    automata = build_automata(program)
    for au in automata.values():
        run_channel = None
        run_len = 0
        saw_read_after = False
        for s in au.steps:
            if s.op == "W":
                if s.channel == run_channel:
                    run_len += 1
                else:
                    if run_channel and run_len >= 2:
                        out.setdefault(run_channel, run_len)
                    run_channel, run_len = s.channel, 1
            elif s.op == "R":
                if run_channel and run_len >= 2:
                    out.setdefault(run_channel, run_len)
                run_channel, run_len = None, 0
                saw_read_after = True  # noqa: F841 (documents intent)
            # compute: ignore, keeps run going
        if run_channel and run_len >= 2:
            out.setdefault(run_channel, run_len)
    return out
