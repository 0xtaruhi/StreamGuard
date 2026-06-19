"""FPGA-aware FIFO buffer cost model.

A FIFO of ``width`` bits and ``depth`` entries maps to different primitives on
AMD UltraScale+ FPGAs depending on its size, and a small depth change can flip
the mapping (e.g. SRL/LUTRAM -> BRAM), which is exactly the FPGA-specific reason
"just make every FIFO big" wastes resources.  StreamGuard's depth synthesizer
uses this model to break ties toward the cheapest channel to enlarge.

This is an *estimate* with documented, configurable thresholds — not a
post-place-and-route number.  Magnitudes follow AMD UltraScale+ memory
primitives:

* registers/SRL for very shallow FIFOs,
* distributed RAM (LUTRAM, SRL32) for small FIFOs,
* BRAM18 (18 Kib) for medium FIFOs,
* URAM (288 Kib) for very large FIFOs.

Relative ordering and crossover behavior matter for synthesis, so the model is
intentionally simple and transparent.
"""

from __future__ import annotations

from dataclasses import dataclass

# Primitive capacities (bits).
BRAM18_BITS = 18 * 1024  # 18 Kib
URAM_BITS = 288 * 1024  # 288 Kib
SRL_DEPTH = 32  # one SRL32 is 32 deep, 1 bit wide

# Crossover thresholds (configurable; see module docstring).
REG_MAX_DEPTH = 2  # <= this depth: plain registers
LUTRAM_MAX_BITS = 1024  # <= this many bits: distributed RAM / SRL
BRAM_MAX_BITS = 16 * BRAM18_BITS  # beyond this: spill to URAM

# Relative "preciousness" weights for a single comparable score.
W_LUT = 1.0
W_FF = 0.5
W_BRAM18 = 120.0
W_URAM = 360.0

PRIM_REG = "REG"
PRIM_LUTRAM = "LUTRAM/SRL"
PRIM_BRAM = "BRAM18"
PRIM_URAM = "URAM"


@dataclass
class FifoCost:
    width: int
    depth: int
    primitive: str
    luts: int = 0
    ffs: int = 0
    bram18: int = 0
    uram: int = 0

    @property
    def score(self) -> float:
        """A single scalar for tie-breaking (lower is cheaper)."""
        return (
            W_LUT * self.luts
            + W_FF * self.ffs
            + W_BRAM18 * self.bram18
            + W_URAM * self.uram
        )


def fifo_cost(width: int, depth: int) -> FifoCost:
    """Estimate the primitive and resource cost of one FIFO."""
    if depth < 1:
        depth = 1
    bits = width * depth

    if depth <= REG_MAX_DEPTH:
        # Shallow: a few pipeline registers.
        return FifoCost(width, depth, PRIM_REG, ffs=width * depth, luts=width)

    if bits <= LUTRAM_MAX_BITS:
        # Distributed RAM / SRL: ~ceil(depth/32) LUTs per bit of width.
        import math

        luts = width * math.ceil(depth / SRL_DEPTH)
        return FifoCost(width, depth, PRIM_LUTRAM, luts=luts, ffs=2 * width)

    if bits <= BRAM_MAX_BITS:
        import math

        bram18 = max(1, math.ceil(bits / BRAM18_BITS))
        return FifoCost(width, depth, PRIM_BRAM, bram18=bram18, luts=8, ffs=2 * width)

    import math

    uram = max(1, math.ceil(bits / URAM_BITS))
    return FifoCost(width, depth, PRIM_URAM, uram=uram, luts=16, ffs=2 * width)


def marginal_cost(width: int, from_depth: int, to_depth: int) -> float:
    """Score delta of growing a FIFO from ``from_depth`` to ``to_depth``."""
    return fifo_cost(width, to_depth).score - fifo_cost(width, max(1, from_depth)).score


@dataclass
class DesignCost:
    """Aggregate buffer cost across all channels."""

    luts: int = 0
    ffs: int = 0
    bram18: int = 0
    uram: int = 0
    bits: int = 0

    @property
    def score(self) -> float:
        return (
            W_LUT * self.luts
            + W_FF * self.ffs
            + W_BRAM18 * self.bram18
            + W_URAM * self.uram
        )


def design_cost(widths: "dict[str, int]", depths: "dict[str, int]") -> DesignCost:
    """Sum the FIFO cost over all channels."""
    total = DesignCost()
    for ch, depth in depths.items():
        c = fifo_cost(widths[ch], depth)
        total.luts += c.luts
        total.ffs += c.ffs
        total.bram18 += c.bram18
        total.uram += c.uram
        total.bits += widths[ch] * depth
    return total
