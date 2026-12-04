"""No-deadlock certificate.

A certificate records *why* a design was declared deadlock-free and *how* it was
checked, so the result is reproducible and auditable rather than a bare verdict.

Certificate ``kind`` s:

* ``simulation-fixpoint`` — an eager execution completed or reached a periodic
  lasso. Finite completion can carry an independently replayable ``proof``.
  Its schedule-independent conclusion relies on finite fixed-access SPSC
  confluence. A periodic lasso records global activity, not per-actor liveness.
* ``bounded-state`` — an exhaustive breadth-first search enumerated every
  reachable global state and found no stuck state. Its current record is
  metadata, not an independently checked reachability proof.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional


@dataclass
class Certificate:
    """Evidence that a design is deadlock-free at the given FIFO depths."""

    design: str
    kind: str  # "simulation-fixpoint" | "bounded-state"
    method: str  # "eager-simulation" | "exhaustive-bfs"
    depths: Dict[str, int] = field(default_factory=dict)
    states_checked: int = 0
    steady_state_period: Optional[int] = None
    parametric: bool = False
    notes: List[str] = field(default_factory=list)
    # Present only for independently replayable finite completion evidence.
    # Legacy periodic/BFS records remain metadata, not verified proof payloads.
    proof: Optional[dict] = None

    def to_dict(self) -> dict:
        d = asdict(self)
        # Drop None for compactness.
        if d.get("steady_state_period") is None:
            d.pop("steady_state_period")
        if d.get("proof") is None:
            d.pop("proof")
        return d
