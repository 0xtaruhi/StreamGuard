"""HLS C++ frontend (libclang) extraction tests.

Skipped automatically if libclang is not importable.
"""

import pathlib

import pytest

pytest.importorskip("clang.cindex")

from conftest import load_bench  # noqa: E402

from streamguard.checker import eager_check  # noqa: E402
from streamguard.frontend.cpp_frontend import load_program as load_cpp  # noqa: E402
from streamguard.ir import Read, Write  # noqa: E402
from streamguard.synth import STATUS_SAFE, synthesize  # noqa: E402

CPP_DIR = pathlib.Path(__file__).resolve().parent.parent / "benchmarks" / "cpp"


def cpp(name: str):
    return load_cpp(str(CPP_DIR / f"{name}.cpp"))


def _depth_multiset(depths):
    return sorted(depths.values())


def test_all_cpp_designs_parse_and_validate():
    for name in ("burst_feedback", "linear_pipeline", "softmax", "unsafe_nb"):
        p = cpp(name)
        p.validate()
        assert p.actors and p.channels


def test_burst_feedback_cpp_matches_yaml_verdict():
    pc = cpp("burst_feedback")
    py = load_bench("burst_feedback")
    rc = synthesize(pc, mode="greedy")
    ry = synthesize(py, mode="greedy")
    assert rc.status == ry.status == STATUS_SAFE
    # Same depth profile up to channel renaming (x/y <-> s1/s2).
    assert _depth_multiset(rc.depths) == _depth_multiset(ry.depths) == [3, 4]


def test_burst_feedback_cpp_deadlocks_when_shallow():
    p = cpp("burst_feedback")
    caps = {c.name: 2 for c in p.channel_list()}
    assert eager_check(p, caps).status == "deadlock"


def test_softmax_cpp_needs_deep_copy_channel():
    p = cpp("softmax")
    r = synthesize(p, mode="greedy")
    assert r.status == STATUS_SAFE
    assert r.depths["xb"] >= 7
    assert r.depths["xa"] == 1


def test_linear_pipeline_cpp_is_acyclic_depth_one():
    # Acyclic => deadlock-free at depth 1 (the greedy abstract minimum). The
    # robust mode conservatively over-provisions a finite pipeline to its
    # upper bound, which is fine (still deadlock-free, just looser).
    p = cpp("linear_pipeline")
    r = synthesize(p, mode="greedy")
    assert r.status == STATUS_SAFE
    assert set(r.depths.values()) == {1}


def test_width_detected_from_ap_uint():
    p = cpp("linear_pipeline")
    # All channels are hls::stream<ap_uint<16> >.
    assert all(c.width == 16 for c in p.channel_list())


def test_external_io_streams_dropped():
    # 'in'/'out' top params are environment ends and must not appear as channels.
    p = cpp("linear_pipeline")
    assert "in" not in p.channels and "out" not in p.channels


def test_loop_trip_count_extracted():
    p = cpp("linear_pipeline")
    load = p.actors["load"]
    # body is a single loop of 8 writes.
    from streamguard.ir import Loop

    assert len(load.body) == 1 and isinstance(load.body[0], Loop)
    assert load.body[0].trips == 8


def test_unsafe_patterns_flagged_as_notes():
    p = cpp("unsafe_nb")
    joined = " ".join(p.notes).lower()
    assert "empty()" in joined
    assert "non-blocking" in joined or "read_nb" in joined


def test_program_order_preserved_in_softmax():
    # expnorm must read m BEFORE the xb loop (ordering is what makes xb deep).
    p = cpp("softmax")
    body = p.actors["expnorm"].body
    assert isinstance(body[0], Read) and body[0].channel == "m"


def test_array_and_scalar_arguments_do_not_shift_stream_binding(tmp_path):
    source = tmp_path / "mixed.cpp"
    source.write_text('''#include "hls_stream.h"
void producer(const float input[8], int bias, hls::stream<float> &s) {
  for (int i = 0; i < 8; ++i) s.write(input[i] + bias);
}
void consumer(hls::stream<float> &s, float output[8]) {
  for (int i = 0; i < 8; ++i) output[i] = s.read();
}
void top(const float input[8], float output[8]) {
#pragma HLS dataflow
  hls::stream<float> data;
  producer(input, 3, data);
  consumer(data, output);
}
''')
    program = load_cpp(str(source), top="top")
    assert set(program.channels) == {"data"}
    assert program.channels["data"].src == "producer"
    assert program.channels["data"].dst == "consumer"
    assert eager_check(program, {"data": 1}).is_safe


def test_missing_header_fails_closed(tmp_path):
    from streamguard.frontend.cpp_frontend import CppFrontendError
    source = tmp_path / "bad.cpp"
    source.write_text('#include "missing_streamguard_test_header.h"\nvoid top() {}\n')
    with pytest.raises(CppFrontendError, match="parsing failed"):
        load_cpp(str(source), top="top")
