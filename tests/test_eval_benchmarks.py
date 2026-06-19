"""P&R-scale evaluation kernels (layernorm, attention, fanout3, softmax_wide).

Synthesis over depth-512/1024 channels is slow (greedy binary search), so these
are marked ``slow`` and skipped by default. They check that each kernel deadlocks
at the Vitis default depth, that robust synthesis is eager-safe, and that robust
deepens only the dependency-gated channel(s) (heterogeneity = the savings story).
Exhaustive verification is intentionally omitted (state space too large); RTL
co-simulation is the ground truth (see test_hls_cosim.py).
"""

import os

import pytest
from conftest import EVAL_BENCH, load_bench

from streamguard.checker import eager_check, resolve_caps
from streamguard.synth import STATUS_SAFE, synthesize

# Slow (depth-512/1024 greedy synthesis); opt in with SG_SLOW=1.
pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(os.environ.get("SG_SLOW") != "1",
                       reason="set SG_SLOW=1 to run slow eval-kernel synthesis"),
]

# expected dependency-gated (deep) channels per kernel
GATED = {
    "softmax_wide": {"xb"},
    "layernorm": {"xb"},
    "attention": {"sb"},      # sb is gated by the max scalar m
    "fanout3": {"c3"},
}


@pytest.mark.parametrize("name", sorted(EVAL_BENCH))
def test_eval_kernel_deadlocks_at_default_and_robust_is_safe(name):
    p = load_bench(name)
    assert eager_check(p, resolve_caps(p, 2)).status == "deadlock"
    r = synthesize(p)
    assert r.status == STATUS_SAFE
    assert eager_check(p, r.depths).is_safe
    # robust deepens the gated channel(s); they must be among the deep ones.
    deep = {c for c, d in r.robust_depths.items() if d > 1}
    assert GATED[name] <= deep, f"{name}: expected {GATED[name]} deep, got {deep}"
