"""End-to-end Vitis HLS C/RTL co-simulation validation.

These tests actually run Vitis HLS (~1 min each), so they are opt-in: set
``STREAMGUARD_HLS=1`` to enable. They are the empirical proof that StreamGuard's
static verdicts match real RTL.
"""

import os

import pytest
from conftest import load_bench

from streamguard.hls.harness import validate
from streamguard.hls.runner import toolchain_available
from streamguard.synth import synthesize

_ENABLED = os.environ.get("STREAMGUARD_HLS") == "1"

pytestmark = pytest.mark.skipif(
    not _ENABLED, reason="set STREAMGUARD_HLS=1 to run Vitis HLS co-sim tests"
)


@pytest.fixture(scope="module", autouse=True)
def _require_toolchain():
    if not toolchain_available():
        pytest.skip("Vitis HLS toolchain not available (module load vivado/2025.2)")


def test_softmax_robust_passes_cosim(tmp_path):
    p = load_bench("softmax")
    r = synthesize(p)  # robust
    res = validate(p, r.depths, tag="robust", work_root=str(tmp_path), timeout=600)
    assert res.verdict == "PASS", res.detail


def test_softmax_greedy_deadlocks_in_rtl(tmp_path):
    # The greedy abstract minimum (xb=7) is deadlock-free in the token model but
    # deadlocks in cycle-accurate RTL — the milestone's headline finding.
    p = load_bench("softmax")
    r = synthesize(p, mode="greedy")
    res = validate(p, r.depths, tag="greedy", work_root=str(tmp_path), timeout=600)
    assert res.verdict == "DEADLOCK", res.detail


def test_softmax_shallow_deadlocks(tmp_path):
    p = load_bench("softmax")
    shallow = {c.name: 2 for c in p.channel_list()}
    res = validate(p, shallow, tag="shallow", work_root=str(tmp_path), timeout=600)
    assert res.verdict == "DEADLOCK", res.detail


def test_linear_pipeline_passes_cosim(tmp_path):
    p = load_bench("linear_pipeline")
    r = synthesize(p)
    res = validate(p, r.depths, tag="robust", work_root=str(tmp_path), timeout=600)
    assert res.verdict == "PASS", res.detail


def test_wide_softmax_robust_saves_bram_vs_global(tmp_path):
    # Resource story: robust deepens only the dependency-cycle channel (xb), so it
    # uses far fewer BRAMs than global over-provisioning, while still passing.
    p = load_bench("softmax_wide")
    r = synthesize(p)
    rob = validate(p, r.robust_depths, tag="robust", cosim=False,
                   work_root=str(tmp_path), timeout=600)
    glob = validate(p, r.baseline_depths, tag="global", cosim=False,
                    work_root=str(tmp_path), timeout=600)
    assert rob.resources.bram18 < glob.resources.bram18


@pytest.mark.slow
def test_wide_softmax_impl_reports_fmax(tmp_path):
    # Full place & route: post-route timing is reported.
    p = load_bench("softmax_wide")
    r = synthesize(p)
    res = validate(p, r.robust_depths, tag="robust", cosim=False, impl=True,
                   work_root=str(tmp_path), timeout=1500)
    assert res.impl is not None
    assert res.impl.fmax_mhz and res.impl.fmax_mhz > 0
