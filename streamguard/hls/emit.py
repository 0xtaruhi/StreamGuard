"""Lower a StreamGuard :class:`Program` (+ FIFO depths) to synthesizable Vitis
HLS C++ and a self-checking testbench.

The emitted design reproduces each actor's *stream access pattern* exactly — the
order and count of reads/writes and the loop structure — which is precisely what
determines capacity-induced deadlock. Data values are irrelevant to deadlock, so
writes push a running counter and reads accumulate a checksum (kept live so the
optimizer can't delete the stream traffic). This closes the loop: the same IR we
analyze is what gets co-simulated.

Conventions:
- Each channel ``c`` becomes ``hls::stream<ap_uint<W>> c`` with
  ``#pragma HLS stream variable=c depth=<literal>``.
- A *source* actor (no reads) self-generates tokens; a *sink* actor (no writes)
  accumulates a checksum and writes it to a scalar ``int*`` top port so the design
  has an observable output and the testbench can drive it.
- Periodic actors are wrapped in an outer repeat loop so co-simulation exercises
  steady state; finite actors run their body once.
- Co-simulation runs C simulation first (sequentially), so only **feed-forward**
  (acyclic) designs are ``csim_compatible``; cyclic designs are emitted for
  csynth but flagged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List

import networkx as nx

from ..ir import ACTOR_PERIODIC, Actor, Body, Compute, Loop, Program, Read, Write


@dataclass
class EmittedDesign:
    top: str
    design_cpp: str
    tb_cpp: str
    depths: Dict[str, int]
    sources: List[str] = field(default_factory=list)
    sinks: List[str] = field(default_factory=list)
    csim_compatible: bool = True
    reason: str = ""


def emit_design(
    program: Program,
    depths: Dict[str, int],
    top_name: str = "top",
    reps: int = 16,
) -> EmittedDesign:
    """Emit HLS C++ + testbench for ``program`` at the given FIFO ``depths``."""
    sources = [a.name for a in program.actor_list() if _is_source(a)]
    sinks = [a.name for a in program.actor_list() if _is_sink(a)]
    csim_ok, reason = _csim_compatible(program)

    design = _emit_design_cpp(program, depths, top_name, reps, sinks)
    tb = _emit_tb_cpp(top_name, sinks)

    return EmittedDesign(
        top=top_name,
        design_cpp=design,
        tb_cpp=tb,
        depths=dict(depths),
        sources=sources,
        sinks=sinks,
        csim_compatible=csim_ok,
        reason=reason,
    )


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def _is_source(actor: Actor) -> bool:
    return not _has_op(actor.body, Read)


def _is_sink(actor: Actor) -> bool:
    return not _has_op(actor.body, Write)


def _has_op(body: Body, op_type) -> bool:
    for op in body:
        if isinstance(op, op_type):
            return True
        if isinstance(op, Loop) and _has_op(op.body, op_type):
            return True
    return False


def _csim_compatible(program: Program) -> "tuple[bool, str]":
    g = nx.DiGraph()
    g.add_nodes_from(program.actors)
    for c in program.channel_list():
        if c.src != c.dst:
            g.add_edge(c.src, c.dst)
        else:
            return False, f"self-loop channel '{c.name}' (feedback)"
    if not nx.is_directed_acyclic_graph(g):
        cyc = next(iter(nx.simple_cycles(g)), [])
        return False, f"cyclic dataflow ({' -> '.join(cyc)}); C sim runs stages " \
                      "sequentially and would deadlock"
    return True, ""


# ---------------------------------------------------------------------------
# Design emission
# ---------------------------------------------------------------------------


def _emit_design_cpp(
    program: Program,
    depths: Dict[str, int],
    top_name: str,
    reps: int,
    sinks: List[str],
) -> str:
    widths = {c.name: max(1, c.width) for c in program.channel_list()}
    out: List[str] = []
    out.append('#include "hls_stream.h"')
    out.append('#include "ap_int.h"')
    out.append("")

    # Actor functions.
    for actor in program.actor_list():
        out.append(_emit_actor(actor, program, widths, reps, actor.name in sinks))
        out.append("")

    # Top function.
    out.append(_emit_top(program, depths, widths, top_name, sinks))
    out.append("")
    return "\n".join(out)


def _emit_actor(
    actor: Actor,
    program: Program,
    widths: Dict[str, int],
    reps: int,
    is_sink: bool,
) -> str:
    touched = _channels_touched(actor.body)
    params = [f"hls::stream<ap_uint<{widths[c]}> > &{c}" for c in touched]
    if is_sink:
        params.append("int *sg_out")
    sig = f"static void {actor.name}({', '.join(params)}) {{"

    lines = [sig]
    body_lines: List[str] = []
    state = _EmitState()
    if _has_op(actor.body, Write):
        body_lines.append("  unsigned sg_tok = 0;")
    if _has_op(actor.body, Read):
        body_lines.append("  unsigned long sg_sum = 0;")

    inner: List[str] = []
    _emit_body(actor.body, widths, inner, depth=2, state=state)

    wrap = actor.kind == ACTOR_PERIODIC and reps > 1
    if wrap:
        body_lines.append(f"  for (int sg_rep = 0; sg_rep < {reps}; sg_rep++) {{")
        body_lines.extend("  " + ln for ln in inner)
        body_lines.append("  }")
    else:
        body_lines.extend(inner)

    if is_sink:
        body_lines.append("  *sg_out = (int) sg_sum;")

    lines.extend(body_lines)
    lines.append("}")
    return "\n".join(lines)


class _EmitState:
    def __init__(self) -> None:
        self.loopvar = 0

    def next_loopvar(self) -> str:
        self.loopvar += 1
        return f"sg_i{self.loopvar}"


def _emit_body(
    body: Body, widths: Dict[str, int], out: List[str], depth: int, state: _EmitState
) -> None:
    pad = "  " * depth
    for op in body:
        if isinstance(op, Write):
            w = widths[op.channel]
            for _ in range(op.count):
                out.append(f"{pad}{op.channel}.write((ap_uint<{w}>) sg_tok++);")
        elif isinstance(op, Read):
            for _ in range(op.count):
                out.append(f"{pad}sg_sum += {op.channel}.read();")
        elif isinstance(op, Compute):
            # Compute has no stream effect; omit (does not affect deadlock).
            continue
        elif isinstance(op, Loop):
            v = state.next_loopvar()
            out.append(f"{pad}for (int {v} = 0; {v} < {op.trips}; {v}++) {{")
            _emit_body(op.body, widths, out, depth + 1, state)
            out.append(f"{pad}}}")


def _emit_top(
    program: Program,
    depths: Dict[str, int],
    widths: Dict[str, int],
    top_name: str,
    sinks: List[str],
) -> str:
    ports = [f"int *sg_out_{s}" for s in sinks]
    sig = f"void {top_name}({', '.join(ports)}) {{" if ports else f"void {top_name}() {{"
    lines = [sig, "#pragma HLS dataflow"]

    # Channel (stream) declarations.
    for c in program.channel_list():
        lines.append(f"  hls::stream<ap_uint<{widths[c.name]}> > {c.name};")
    # Depth pragmas (literal values).
    for c in program.channel_list():
        d = int(depths[c.name])
        lines.append(f"#pragma HLS stream variable={c.name} depth={d}")

    # Actor instantiations in TOPOLOGICAL order: C simulation runs the calls
    # sequentially, so a consumer must be called after its producer or it would
    # read an empty stream. (Cyclic designs have no topo order; fall back to
    # name order — they are flagged csim-incompatible anyway.)
    for name in _actor_order(program):
        actor = program.actors[name]
        args = list(_channels_touched(actor.body))
        if name in sinks:
            args.append(f"sg_out_{name}")
        lines.append(f"  {name}({', '.join(args)});")

    lines.append("}")
    return "\n".join(lines)


def _emit_tb_cpp(top_name: str, sinks: List[str]) -> str:
    lines = ['#include "hls_stream.h"', '#include "ap_int.h"', ""]
    if sinks:
        decl = ", ".join(f"int *sg_out_{s}" for s in sinks)
        lines.append(f"void {top_name}({decl});")
        lines.append("")
        lines.append("int main() {")
        for s in sinks:
            lines.append(f"  int o_{s} = 0;")
        call_args = ", ".join(f"&o_{s}" for s in sinks)
        lines.append(f"  {top_name}({call_args});")
        # Touch outputs so they are not optimized away.
        sum_expr = " + ".join(f"o_{s}" for s in sinks)
        lines.append(f"  volatile int sink = {sum_expr};")
        lines.append("  (void) sink;")
        lines.append("  return 0;")
        lines.append("}")
    else:
        lines.append(f"void {top_name}();")
        lines.append("")
        lines.append("int main() {")
        lines.append(f"  {top_name}();")
        lines.append("  return 0;")
        lines.append("}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _actor_order(program: Program) -> List[str]:
    """Topological actor order (producers before consumers) for C-sim-correct
    call sequencing; falls back to sorted names if the graph is cyclic."""
    g = nx.DiGraph()
    g.add_nodes_from(program.actors)
    for c in program.channel_list():
        if c.src != c.dst:
            g.add_edge(c.src, c.dst)
    try:
        return list(nx.topological_sort(g))
    except nx.NetworkXUnfeasible:
        return sorted(program.actors)


def _channels_touched(body: Body) -> List[str]:
    """Channels an actor reads or writes, in deterministic (sorted) order."""
    seen: List[str] = []

    def walk(b: Body) -> None:
        for op in b:
            if isinstance(op, (Read, Write)):
                if op.channel not in seen:
                    seen.append(op.channel)
            elif isinstance(op, Loop):
                walk(op.body)

    walk(body)
    return sorted(seen)
