"""Wait-for graph construction and deadlock-cycle diagnosis.

Given the blocked actors at a deadlock state, an actor blocked on ``W(e)`` is
waiting for the *consumer* of ``e`` (dst) to make room, and an actor blocked on
``R(e)`` is waiting for the *producer* of ``e`` (src) to supply a token.  A
strongly connected component of all-blocked actors in this graph is a deadlock
cycle.

The diagnosis distinguishes the two repair-relevant flavors:

* **write-full** cycles — at least one actor is blocked on a write; enlarging a
  FIFO on the cycle can break it (capacity-induced / artificial).
* **read-empty** cycles — every actor is blocked on a read; no FIFO size helps,
  the cycle needs an initial token or a structural change (genuine).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List

import networkx as nx

from .checker import BlockedActor
from .ir import Program


@dataclass
class DeadlockCycle:
    actors: List[str]
    write_full_channels: List[str] = field(default_factory=list)  # bumpable FIFOs
    read_empty_channels: List[str] = field(default_factory=list)  # need init token

    @property
    def is_write_full(self) -> bool:
        return bool(self.write_full_channels)


def build_waitfor_graph(program: Program, blocked: List[BlockedActor]) -> nx.DiGraph:
    """Edge a -> b means actor a is (transitively) waiting on actor b."""
    g = nx.DiGraph()
    blocked_names = {b.actor for b in blocked}
    g.add_nodes_from(blocked_names)
    for b in blocked:
        ch = program.channels[b.channel]
        if b.step.op == "W":
            target = ch.dst  # waiting for the consumer to free space
        else:  # R
            target = ch.src  # waiting for the producer to supply a token
        if target in blocked_names:
            g.add_edge(b.actor, target, channel=b.channel, op=b.step.op)
    return g


def deadlock_cycles(
    program: Program, blocked: List[BlockedActor]
) -> List[DeadlockCycle]:
    """Find all-blocked SCC cycles and classify their channels."""
    g = build_waitfor_graph(program, blocked)
    by_actor = {}
    for b in blocked:
        by_actor.setdefault(b.actor, []).append(b)

    cycles: List[DeadlockCycle] = []
    for scc in nx.strongly_connected_components(g):
        # A real cycle: >1 node, or a self-loop.
        if len(scc) < 2 and not any(g.has_edge(n, n) for n in scc):
            continue
        write_full, read_empty = [], []
        for actor in scc:
            for b in by_actor.get(actor, []):
                # Only count the edge if its target is in this SCC.
                ch = program.channels[b.channel]
                target = ch.dst if b.step.op == "W" else ch.src
                if target not in scc:
                    continue
                if b.step.op == "W":
                    write_full.append(b.channel)
                else:
                    read_empty.append(b.channel)
        cycles.append(
            DeadlockCycle(
                actors=sorted(scc),
                write_full_channels=sorted(set(write_full)),
                read_empty_channels=sorted(set(read_empty)),
            )
        )
    return cycles


def blocked_write_channels(blocked: List[BlockedActor]) -> List[str]:
    """Channels on which some actor is currently write-blocked (bump candidates)."""
    return sorted({b.channel for b in blocked if b.step.op == "W"})
