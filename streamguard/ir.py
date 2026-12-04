"""StreamGuard intermediate representation.

A :class:`Program` is a set of :class:`Actor` s connected by :class:`Channel` s
(bounded FIFOs).  Each actor has a *body*: an ordered list of stream operations
(:class:`Write`, :class:`Read`, :class:`Compute`) and :class:`Loop` blocks.  The
body describes the actor's static token access pattern, which the rest of the
tool turns into a stream-access automaton and analyzes for capacity-induced
deadlock.

The IR is deliberately small.  It models exactly the class of designs in the
StreamGuard scope: bounded-FIFO dataflow with blocking read/write and
static / parametric (but bounded) loop trip counts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Union

# ---------------------------------------------------------------------------
# Operations
# ---------------------------------------------------------------------------


@dataclass
class Write:
    """Write ``count`` tokens to ``channel`` (blocking; needs free space)."""

    channel: str
    count: int = 1

    def __post_init__(self) -> None:
        if self.count < 1:
            raise ValueError(f"Write count must be >= 1, got {self.count}")


@dataclass
class Read:
    """Read ``count`` tokens from ``channel`` (blocking; needs ``count`` tokens
    available one at a time)."""

    channel: str
    count: int = 1

    def __post_init__(self) -> None:
        if self.count < 1:
            raise ValueError(f"Read count must be >= 1, got {self.count}")


@dataclass
class Compute:
    """Pure computation, no stream interaction. ``cycles`` is advisory only
    (used for latency/throughput accounting, not for deadlock)."""

    cycles: int = 1


@dataclass
class Loop:
    """A loop block executed ``trips`` times.

    ``parametric`` records that the original trip count was a symbol (e.g. ``N``)
    and ``trips`` is a sound finite witness chosen for analysis.  This is
    surfaced in reports so the user knows the verdict is witness-bounded.
    """

    trips: int
    body: "Body"
    parametric: bool = False

    def __post_init__(self) -> None:
        if self.trips < 0:
            raise ValueError(f"Loop trips must be >= 0, got {self.trips}")


Op = Union[Write, Read, Compute, Loop]
Body = List[Op]


# ---------------------------------------------------------------------------
# Actors and channels
# ---------------------------------------------------------------------------

ACTOR_FINITE = "finite"
ACTOR_PERIODIC = "periodic"


@dataclass
class Actor:
    """A dataflow task / HLS function stage.

    ``kind`` is ``"periodic"`` for a stage that re-runs forever in steady state
    (the usual DATAFLOW case) or ``"finite"`` for a stage that runs its body
    once and terminates.
    """

    name: str
    body: Body = field(default_factory=list)
    kind: str = ACTOR_PERIODIC

    def __post_init__(self) -> None:
        if self.kind not in (ACTOR_FINITE, ACTOR_PERIODIC):
            raise ValueError(f"Actor kind must be finite|periodic, got {self.kind}")


@dataclass
class Channel:
    """A FIFO/PIPO edge from one actor to another.

    ``depth`` is the FIFO capacity (``None`` means "to be synthesized").
    ``init_tokens`` models an initial delay / token already present on a feedback
    edge.
    """

    name: str
    src: str
    dst: str
    width: int = 32
    depth: Optional[int] = None
    init_tokens: int = 0

    def __post_init__(self) -> None:
        if self.width < 1:
            raise ValueError(f"Channel {self.name} width must be >= 1")
        if self.depth is not None and self.depth < 1:
            raise ValueError(f"Channel {self.name} depth must be >= 1")
        if self.init_tokens < 0:
            raise ValueError(f"Channel {self.name} init_tokens must be >= 0")


@dataclass
class Program:
    """A complete dataflow design."""

    name: str
    actors: Dict[str, Actor] = field(default_factory=dict)
    channels: Dict[str, Channel] = field(default_factory=dict)
    # Frontend diagnostics (e.g. unsupported/unsafe patterns found while
    # extracting from HLS C++). Surfaced in reports; do not affect validation.
    notes: List[str] = field(default_factory=list)

    # -- convenience ------------------------------------------------------
    def channel_list(self) -> List[Channel]:
        return [self.channels[k] for k in sorted(self.channels)]

    def actor_list(self) -> List[Actor]:
        return [self.actors[k] for k in sorted(self.actors)]

    def writers(self, channel: str) -> List[str]:
        return [a.name for a in self.actor_list() if _touches(a.body, channel, Write)]

    def readers(self, channel: str) -> List[str]:
        return [a.name for a in self.actor_list() if _touches(a.body, channel, Read)]

    # -- validation -------------------------------------------------------
    def validate(self) -> None:
        """Raise :class:`ProgramError` if the program is structurally invalid."""
        errs: List[str] = []
        writers_by_channel = {name: set() for name in self.channels}
        readers_by_channel = {name: set() for name in self.channels}
        for key, actor in self.actors.items():
            if key != actor.name:
                errs.append(f"actor key '{key}' disagrees with name '{actor.name}'")
        for key, channel in self.channels.items():
            if key != channel.name:
                errs.append(f"channel key '{key}' disagrees with name '{channel.name}'")

        # Every op references a declared channel.
        for actor in self.actor_list():
            for op in _stream_ops(actor.body):
                ch = op.channel
                if ch not in self.channels:
                    errs.append(
                        f"actor '{actor.name}' references undeclared channel '{ch}'"
                    )
                else:
                    users = writers_by_channel if isinstance(op, Write) else readers_by_channel
                    users[ch].add(actor.name)

        # Every channel endpoint is a declared actor that actually uses it the
        # right way (src writes, dst reads).
        for ch in self.channel_list():
            if ch.src not in self.actors:
                errs.append(f"channel '{ch.name}' src '{ch.src}' is not an actor")
            if ch.dst not in self.actors:
                errs.append(f"channel '{ch.name}' dst '{ch.dst}' is not an actor")
            writers = sorted(writers_by_channel.get(ch.name, ()))
            readers = sorted(readers_by_channel.get(ch.name, ()))
            if ch.src in self.actors and ch.src not in writers:
                errs.append(
                    f"channel '{ch.name}': declared src '{ch.src}' never writes it"
                )
            if ch.dst in self.actors and ch.dst not in readers:
                errs.append(
                    f"channel '{ch.name}': declared dst '{ch.dst}' never reads it"
                )
            if len(writers) > 1:
                errs.append(
                    f"channel '{ch.name}' has multiple writers {writers}; "
                    "only single-writer FIFOs are supported"
                )
            if len(readers) > 1:
                errs.append(
                    f"channel '{ch.name}' has multiple readers {readers}; "
                    "only single-reader FIFOs are supported"
                )

        if errs:
            raise ProgramError(
                f"invalid program '{self.name}':\n  - " + "\n  - ".join(errs)
            )


class ProgramError(ValueError):
    """Raised when a :class:`Program` fails validation."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _referenced_channels(body: Body) -> List[str]:
    out: List[str] = []
    for op in body:
        if isinstance(op, (Read, Write)):
            out.append(op.channel)
        elif isinstance(op, Loop):
            out.extend(_referenced_channels(op.body))
    return out


def _stream_ops(body):
    for op in body:
        if isinstance(op, (Read, Write)):
            yield op
        elif isinstance(op, Loop):
            yield from _stream_ops(op.body)


def _touches(body: Body, channel: str, op_type: type) -> bool:
    for op in body:
        if isinstance(op, op_type) and getattr(op, "channel", None) == channel:
            return True
        if isinstance(op, Loop) and _touches(op.body, channel, op_type):
            return True
    return False
