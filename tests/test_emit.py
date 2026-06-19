"""HLS C++ emitter tests (no Vitis required)."""

from conftest import load_bench

from streamguard.hls.emit import emit_design
from streamguard.synth import synthesize


def test_softmax_emit_structure():
    p = load_bench("softmax")
    r = synthesize(p)
    e = emit_design(p, r.depths)
    assert e.csim_compatible
    assert e.sources == ["load"] and e.sinks == ["sink"]
    cpp = e.design_cpp
    # depth pragmas carry the literal synthesized values
    assert "#pragma HLS stream variable=xb depth=8" in cpp
    assert "#pragma HLS stream variable=m depth=1" in cpp
    assert "#pragma HLS dataflow" in cpp
    # sink writes its checksum to a scalar output port
    assert "int *sg_out" in cpp


def test_emit_topological_call_order():
    # C sim runs calls sequentially: producer 'load'/'maxr' must precede the
    # consumer 'expnorm' so it never reads an empty stream.
    p = load_bench("softmax")
    r = synthesize(p)
    cpp = emit_design(p, r.depths).design_cpp
    body = cpp[cpp.index("#pragma HLS dataflow"):]
    pos = {a: body.index(f"  {a}(") for a in ("load", "maxr", "expnorm", "sink")}
    assert pos["load"] < pos["maxr"] < pos["expnorm"] < pos["sink"]


def test_feedback_design_flagged_csim_incompatible():
    p = load_bench("burst_feedback")
    r = synthesize(p)
    e = emit_design(p, r.depths)
    assert not e.csim_compatible
    assert "cyclic" in e.reason or "self-loop" in e.reason


def test_depth_pragmas_match_synth_depths():
    for name in ("softmax", "linear_pipeline", "fork_join"):
        p = load_bench(name)
        r = synthesize(p)
        cpp = emit_design(p, r.depths).design_cpp
        for ch, d in r.depths.items():
            assert f"#pragma HLS stream variable={ch} depth={d}" in cpp


def test_widths_emitted_per_channel():
    p = load_bench("stencil")  # width 8 channels
    r = synthesize(p)
    cpp = emit_design(p, r.depths).design_cpp
    assert "ap_uint<8>" in cpp


def test_testbench_calls_top_with_sink_ports():
    p = load_bench("softmax")
    r = synthesize(p)
    e = emit_design(p, r.depths)
    assert "int main()" in e.tb_cpp
    assert "&o_sink" in e.tb_cpp
