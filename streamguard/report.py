"""Render analysis results as human-readable text or a JSON-friendly dict."""

from __future__ import annotations

from typing import Dict, List

from .checker import CheckResult
from .ir import Program
from .repair import Suggestion
from .sdf import SDFResult
from .synth import (
    STATUS_SAFE,
    STATUS_UNBOUNDED,
    STATUS_UNFIXABLE,
    STATUS_INCONCLUSIVE,
    SynthResult,
)

# ---------------------------------------------------------------------------
# Structured (JSON) output
# ---------------------------------------------------------------------------


def result_to_dict(
    program: Program,
    check: CheckResult,
    synth: SynthResult,
    suggestions: List[Suggestion],
) -> dict:
    out: dict = {
        "design": program.name,
        "as_written": {
            "depths": check.caps,
            "status": check.status,
            "method": check.method,
            "states_checked": check.states_checked,
        },
    }
    if check.status == "deadlock":
        out["as_written"]["blocked"] = [
            {"actor": b.actor, "blocked_on": str(b.step)} for b in check.blocked
        ]
        out["as_written"]["occupancy"] = check.stuck_occ

    out["synthesis"] = {
        "status": synth.status,
        "mode": synth.mode,
        "depths": synth.depths,
        "robust_depths": synth.robust_depths,
        "greedy_depths": synth.greedy_depths,
        "baseline_depths": synth.baseline_depths,
        "observed_peak": synth.peak_occ,
        "iterations": synth.iterations,
        "growth": synth.growth,
        "check_calls": synth.check_calls,
    }
    if synth.notes:
        out["synthesis"]["notes"] = synth.notes
    if synth.status == STATUS_SAFE:
        sc = synth.synthesized_cost()
        bc = synth.baseline_cost()
        out["synthesis"]["cost"] = {
            "synthesized": _cost_dict(sc),
            "baseline": _cost_dict(bc),
            "savings_pct": round(synth.savings_pct(), 1)
            if synth.savings_pct() is not None
            else None,
        }
        if synth.check and synth.check.certificate:
            out["certificate"] = synth.check.certificate.to_dict()

    if synth.sdf is not None:
        out["sdf"] = _sdf_dict(synth.sdf)

    if synth.cycles:
        out["deadlock_cycles"] = [
            {
                "actors": c.actors,
                "write_full_channels": c.write_full_channels,
                "read_empty_channels": c.read_empty_channels,
            }
            for c in synth.cycles
        ]

    out["suggestions"] = [
        {"kind": s.kind, "targets": s.targets, "message": s.message}
        for s in suggestions
    ]
    return out


def _cost_dict(c) -> dict:
    return {
        "luts": c.luts,
        "ffs": c.ffs,
        "bram18": c.bram18,
        "uram": c.uram,
        "bits": c.bits,
        "score": round(c.score, 1),
    }


def _sdf_dict(sdf: SDFResult) -> dict:
    d: dict = {"applicable": sdf.applicable, "consistent": sdf.consistent}
    if sdf.repetition_vector:
        d["repetition_vector"] = sdf.repetition_vector
    if sdf.unbounded_channels:
        d["unbounded_channels"] = sdf.unbounded_channels
    return d


# ---------------------------------------------------------------------------
# Human-readable output
# ---------------------------------------------------------------------------

_BOLD = "\033[1m"
_RED = "\033[31m"
_GREEN = "\033[32m"
_YELLOW = "\033[33m"
_CYAN = "\033[36m"
_DIM = "\033[2m"
_RESET = "\033[0m"


def render_text(
    program: Program,
    check: CheckResult,
    synth: SynthResult,
    suggestions: List[Suggestion],
    color: bool = True,
) -> str:
    c = _Palette(color)
    lines: List[str] = []
    lines.append(c.bold(f"StreamGuard — {program.name}"))
    lines.append(
        c.dim(
            f"{len(program.actors)} actors, {len(program.channels)} channels"
        )
    )
    lines.append("")

    # As-written verdict
    lines.append(c.bold("As-written (declared / default depths)"))
    lines.append(f"  depths: {_fmt_depths(check.caps)}")
    if check.status == "deadlock":
        lines.append(
            "  verdict: " + c.red("DEADLOCK")
            + c.dim(f"  (checked {check.states_checked} states, {check.method})")
        )
        for b in check.blocked:
            verb = "write to (FIFO full)" if b.step.op == "W" else "read from (FIFO empty)"
            lines.append(
                f"    - actor {c.cyan(b.actor)} blocked trying to {verb} "
                f"'{b.channel}'"
            )
        lines.append(f"    occupancy at deadlock: {_fmt_depths(check.stuck_occ)}")
    else:
        lines.append("  verdict: " + c.green("SAFE") + c.dim(
            f"  (checked {check.states_checked} states, {check.method})"))
    lines.append("")

    # SDF
    if synth.sdf is not None and synth.sdf.applicable:
        lines.append(c.bold("Rate analysis (SDF)"))
        if synth.sdf.consistent:
            lines.append(
                "  " + c.green("rate-consistent")
                + f"  repetition vector: {synth.sdf.repetition_vector}"
            )
        else:
            lines.append(
                "  " + c.red("rate-INCONSISTENT")
                + f"  unbounded channels: {synth.sdf.unbounded_channels}"
            )
        lines.append("")

    # Synthesis
    lines.append(c.bold("FIFO depth synthesis"))
    if synth.status == STATUS_UNBOUNDED:
        lines.append("  " + c.red("UNBOUNDED") + " — no finite FIFO depth makes this "
                     "design deadlock-free (rate-inconsistent).")
    elif synth.status == STATUS_UNFIXABLE:
        lines.append("  " + c.red("UNFIXABLE by sizing") + " — structural (read-empty) "
                     "deadlock; FIFO depth cannot help.")
        for cyc in synth.cycles:
            lines.append(
                f"    cycle: [{', '.join(cyc.actors)}]  "
                f"read-empty: {cyc.read_empty_channels or '-'}  "
                f"write-full: {cyc.write_full_channels or '-'}"
            )
    elif synth.status == STATUS_INCONCLUSIVE:
        lines.append("  " + c.yellow("INCONCLUSIVE") + " — periodic search ceiling exhausted.")
    else:
        lines.append("  " + c.green("SAFE") + f" — synthesized depths ({synth.mode}):")
        lines.append(f"    synthesized : {_fmt_depths(synth.depths)} "
                     + c.dim(f"({synth.mode}, access-model candidate)"))
        if synth.greedy_depths and synth.greedy_depths != synth.depths:
            lines.append(f"    atomic local: {_fmt_depths(synth.greedy_depths)} "
                         + c.dim("(coordinatewise minimum; not a global lower bound)"))
        lines.append(f"    baseline    : {_fmt_depths(synth.baseline_depths)} "
                     + c.dim("(global over-provisioning)"))
        sc, bc = synth.synthesized_cost(), synth.baseline_cost()
        save = synth.savings_pct()
        lines.append(
            f"    buffer cost : {_fmt_cost(sc)}  vs baseline {_fmt_cost(bc)}"
        )
        if save is not None:
            tag = c.green(f"{save:.1f}% smaller") if save > 0 else c.dim(
                f"{save:.1f}%")
            lines.append(f"    savings     : {tag}")
        if synth.check and synth.check.certificate:
            cert = synth.check.certificate
            lines.append(
                c.dim(
                    f"    certificate : {cert.kind} via {cert.method}, "
                    f"{cert.states_checked} states"
                    + (f", steady-state period {cert.steady_state_period}"
                       if cert.steady_state_period else "")
                )
            )
        if synth.check and synth.check.parametric:
            lines.append(c.yellow(
                "    note        : design has parametric (witness-bounded) loops; "
                "verdict holds for the analyzed witness trip counts."))
    lines.append("")

    # Suggestions
    if suggestions:
        lines.append(c.bold("Repair suggestions"))
        for i, s in enumerate(suggestions, 1):
            lines.append(f"  {i}. [{c.cyan(s.kind)}] {s.message}")
    return "\n".join(lines)


def _fmt_depths(d: Dict[str, int]) -> str:
    if not d:
        return "{}"
    return "{" + ", ".join(f"{k}={v}" for k, v in sorted(d.items())) + "}"


def _fmt_cost(c) -> str:
    parts = []
    if c.luts:
        parts.append(f"{c.luts} LUT")
    if c.ffs:
        parts.append(f"{c.ffs} FF")
    if c.bram18:
        parts.append(f"{c.bram18} BRAM18")
    if c.uram:
        parts.append(f"{c.uram} URAM")
    return ", ".join(parts) if parts else "0"


class _Palette:
    def __init__(self, color: bool):
        self.on = color

    def _w(self, code: str, s: str) -> str:
        return f"{code}{s}{_RESET}" if self.on else s

    def bold(self, s): return self._w(_BOLD, s)
    def red(self, s): return self._w(_RED, s)
    def green(self, s): return self._w(_GREEN, s)
    def yellow(self, s): return self._w(_YELLOW, s)
    def cyan(self, s): return self._w(_CYAN, s)
    def dim(self, s): return self._w(_DIM, s)
