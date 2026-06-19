"""Stream access automata.

Each actor's body is flattened into a list of **atomic** single-token steps
(:class:`Step`): a multi-token ``write x count=4`` becomes four ``W(x)`` steps, a
loop is unrolled to its (witness) trip count, and ``compute`` becomes a ``C``
step.  The automaton's program counter ``pc`` indexes this list.

For a ``periodic`` actor the pc wraps to 0 after the last step (steady-state
re-execution); for a ``finite`` actor reaching the end means *done*.

Unrolling is bounded: it is exactly the actor's static access pattern for one
period.  Parametric (symbol ``N``) loops are unrolled to the witness ``trips``
recorded in the IR and the actor is marked ``parametric`` so reports can say the
verdict is witness-bounded.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List

from .ir import Actor, Body, Compute, Loop, Program, Read, Write

W = "W"  # write one token
R = "R"  # read one token
C = "C"  # compute (no stream interaction)


@dataclass(frozen=True)
class Step:
    """One atomic step of an actor's periodic access pattern."""

    op: str  # W | R | C
    channel: str = ""  # channel for W/R, "" for C

    def __str__(self) -> str:
        return f"{self.op}({self.channel})" if self.channel else "C"


@dataclass
class Automaton:
    """Flattened periodic access pattern for a single actor."""

    actor: str
    kind: str
    steps: List[Step]
    parametric: bool = False

    @property
    def length(self) -> int:
        return len(self.steps)

    def step_at(self, pc: int) -> Step:
        return self.steps[pc]


def build_automaton(actor: Actor) -> Automaton:
    """Flatten one actor into its atomic-step automaton."""
    steps: List[Step] = []
    parametric = _flatten(actor.body, steps)
    return Automaton(
        actor=actor.name, kind=actor.kind, steps=steps, parametric=parametric
    )


def build_automata(program: Program) -> "dict[str, Automaton]":
    """Build automata for every actor, keyed by actor name."""
    return {a.name: build_automaton(a) for a in program.actor_list()}


def _flatten(body: Body, out: List[Step]) -> bool:
    """Append atomic steps for ``body`` to ``out``; return True if parametric."""
    parametric = False
    for op in body:
        if isinstance(op, Write):
            out.extend(Step(W, op.channel) for _ in range(op.count))
        elif isinstance(op, Read):
            out.extend(Step(R, op.channel) for _ in range(op.count))
        elif isinstance(op, Compute):
            out.append(Step(C))
        elif isinstance(op, Loop):
            parametric = parametric or op.parametric
            for _ in range(op.trips):
                parametric = _flatten(op.body, out) or parametric
        else:  # pragma: no cover - defensive
            raise TypeError(f"unknown op type {type(op).__name__}")
    return parametric
