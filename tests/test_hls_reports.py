"""Vitis report/log parsers (no Vitis required — tested against captured fixtures)."""

import pathlib

from streamguard.hls.reports import (
    DEADLOCK,
    PASS,
    CSIM_FAIL,
    TIMEOUT,
    parse_cosim_log,
    parse_csynth_xml,
    parse_impl_xml,
    parse_vitis_fifo_suggestions,
)

FIX = pathlib.Path(__file__).resolve().parent / "fixtures"


def test_parse_impl_xml():
    r = parse_impl_xml(str(FIX / "vivado_impl.xml"))
    assert r.lut == 141 and r.ff == 179
    assert r.bram == 0 and r.uram == 0
    assert r.target_ns == 5.0 and r.achieved_ns == 3.999
    assert r.timing_met is True
    assert round(r.fmax_mhz) == 250  # 1000 / 3.999


def test_parse_csynth_xml():
    r = parse_csynth_xml(str(FIX / "top_csynth.xml"))
    # csynth estimates are present and non-negative.
    assert r.lut >= 0 and r.ff >= 0 and r.bram18 >= 0


def test_cosim_log_pass():
    log = "INFO: [COSIM 212-1000] *** C/RTL co-simulation finished: PASS ***"
    assert parse_cosim_log(log).verdict == PASS


def test_cosim_log_deadlock():
    log = "ERROR: [HLS 200-742] Deadlock detected in co-simulation"
    assert parse_cosim_log(log).verdict == DEADLOCK


def test_cosim_log_csim_fail():
    log = "ERROR [HLS SIM]: an hls::stream is read while empty"
    assert parse_cosim_log(log).verdict == CSIM_FAIL


def test_cosim_log_timeout():
    assert parse_cosim_log("", timed_out=True).verdict == TIMEOUT


def test_vitis_fifo_suggestions():
    log = (
        "WARNING: [HLS 200-1018] Consider increasing the depth of FIFO xb "
        "(from load_U0 to norm_U0) to 3 to improve performance and/or avoid deadlocks.\n"
        "WARNING: [HLS 200-1020] Increasing the depth of FIFO start_for_norm_U0 "
        "(from load_U0 to norm_U0) to 3 to improve performance.\n"
    )
    s = parse_vitis_fifo_suggestions(log)
    assert s == {"xb": 3}  # user channel only; start_for_* skipped


def test_cosim_log_max_depth():
    log = ("The maximum depth reached by any hls::stream() instance in the "
           "design is 8\n*** C/RTL co-simulation finished: PASS ***")
    v = parse_cosim_log(log)
    assert v.verdict == PASS and v.max_stream_depth == 8
