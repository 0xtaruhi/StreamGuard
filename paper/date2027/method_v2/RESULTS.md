# V2 results

Raw evidence and failed variants are preserved. Historical v1 wall times are not controlled speedup measurements.

| Network | FIFOs | Full sizing, unit / doubling (s) | FIFO bits, new / uniform | Eight-call cycles, new / uniform |
|---|---:|---:|---:|---:|
| cascade_k2_n64 | 9 | 0.073 / 0.049 | 2624 / 18432 | 7785 / 8679 |
| cascade_k4_n64 | 17 | 0.625 / 0.238 | 6528 / 34816 | 8934 / 9923 |
| cascade_k8_n64 | 33 | 2.657 / 0.957 | 12320 / 67584 | 11482 / 12740 |
| cascade_k16_n64 | 65 | 9.812 / 3.691 | 23904 / 133120 | 16578 / 18374 |
| bank_k2_n64 | 10 | 0.042 / 0.038 | 2912 / 20480 | 7422 / 8256 |
| bank_k4_n64 | 20 | 1.283 / 0.593 | 11904 / 40960 | 7443 / 8292 |
| bank_k8_n64 | 40 | 5.468 / 2.476 | 25728 / 81920 | 7483 / 8332 |

New = doubling depths with source-targeted phase barriers; uniform = original pipeline directives, depth 64.
The 2×2 ablation retains uniform+barrier and new-depth+original-directive controls separately in results.json.
FIFO bits are not post-route resources, and eight-call cycles are not a steady-state throughput proof.

## 2×2 ablation: total cycles for eight invocations

| Network | Original schedule + uniform | Original schedule + new depths | Barrier + uniform | Barrier + new depths |
|---|---:|---:|---:|---:|
| cascade_k2_n64 | 8679 | 8673 | 7790 | 7785 |
| cascade_k4_n64 | 9923 | 9911 | 8945 | 8934 |
| cascade_k8_n64 | 12740 | 12716 | 11505 | 11482 |
| cascade_k16_n64 | 18374 | 18326 | 16625 | 16578 |
| bank_k2_n64 | 8256 | 8252 | 7424 | 7422 |
| bank_k4_n64 | 8292 | DEADLOCK | 7444 | 7443 |
| bank_k8_n64 | 8332 | DEADLOCK | 7484 | 7483 |

The cycle improvement largely comes from changed HLS scheduling, not capacity reduction alone.
Achieved inner-loop II can change from 16 to 13 despite preserving the requested II=16 pragma.

## All hardware outcomes

- bank_k2_n64/default_doubling_v8: PASS.
- bank_k2_n64/default_uniform_v8: PASS.
- bank_k2_n64/frp_targeted_doubling_v8: PASS.
- bank_k2_n64/phase_barrier_doubling_v8: PASS.
- bank_k2_n64/phase_barrier_uniform_v8: PASS.
- bank_k4_n64/default_doubling_v8: DEADLOCK.
- bank_k4_n64/default_heuristic_v8: PASS.
- bank_k4_n64/default_uniform_v8: PASS.
- bank_k4_n64/frp_all: PASS.
- bank_k4_n64/frp_all_doubling_v8: PASS.
- bank_k4_n64/frp_targeted_doubling_v8: NUMERICAL_MISMATCH.
- bank_k4_n64/frp_targeted_v1_v8: NUMERICAL_MISMATCH.
- bank_k4_n64/phase_barrier_doubling_v8: PASS.
- bank_k4_n64/phase_barrier_uniform_v8: PASS.
- bank_k8_n64/default_doubling_v8: DEADLOCK.
- bank_k8_n64/default_heuristic_v8: PASS.
- bank_k8_n64/default_uniform_v8: PASS.
- bank_k8_n64/frp_all: PASS.
- bank_k8_n64/frp_targeted_doubling_v8: NUMERICAL_MISMATCH.
- bank_k8_n64/frp_targeted_v1_v8: NUMERICAL_MISMATCH.
- bank_k8_n64/phase_barrier_doubling_v8: PASS.
- bank_k8_n64/phase_barrier_uniform_v8: PASS.
- cascade_k16_n64/default_doubling_v8: PASS.
- cascade_k16_n64/default_uniform_v8: PASS.
- cascade_k16_n64/frp_targeted_doubling_v8: PASS.
- cascade_k16_n64/phase_barrier_doubling_v8: PASS.
- cascade_k16_n64/phase_barrier_uniform_v8: PASS.
- cascade_k2_n64/default_doubling_v8: PASS.
- cascade_k2_n64/default_uniform_v8: PASS.
- cascade_k2_n64/frp_targeted_doubling_v8: PASS.
- cascade_k2_n64/phase_barrier_doubling_v8: PASS.
- cascade_k2_n64/phase_barrier_uniform_v8: PASS.
- cascade_k4_n64/default_doubling_v8: PASS.
- cascade_k4_n64/default_uniform_v8: PASS.
- cascade_k4_n64/frp_targeted_doubling_v8: PASS.
- cascade_k4_n64/phase_barrier_doubling_v8: PASS.
- cascade_k4_n64/phase_barrier_uniform_v8: PASS.
- cascade_k8_n64/default_doubling_v8: PASS.
- cascade_k8_n64/default_uniform_v8: PASS.
- cascade_k8_n64/frp_targeted_doubling_v8: PASS.
- cascade_k8_n64/phase_barrier_doubling_v8: PASS.
- cascade_k8_n64/phase_barrier_uniform_v8: PASS.

## Post-route results

[
  {
    "case": "bank_k4_n64",
    "tag": "phase_barrier_doubling_v8",
    "implementation": {
      "lut": 3971,
      "ff": 8126,
      "bram": 4,
      "uram": 0,
      "dsp": 49,
      "srl": 357,
      "slice": 2099,
      "target_ns": 5.0,
      "achieved_ns": 4.531,
      "timing_met": true,
      "fmax_mhz": 220.70183182520415,
      "bram_unit": "18-Kib blocks (280 available on xc7z020)",
      "source": "hls_work/date2027/method_v2/hardware/bank_k4_n64/phase_barrier_doubling_v8/proj/sol1/impl/verilog/report/vivado_impl.xml"
    },
    "result_sha256": "6829ccc6529bf3e90ee1509190ca787c20437706fc31cb1b2bb36691254ad417"
  },
  {
    "case": "cascade_k4_n64",
    "tag": "frp_targeted_doubling_v8",
    "implementation": {
      "lut": 3239,
      "ff": 6369,
      "bram": 3,
      "uram": 0,
      "dsp": 40,
      "srl": 341,
      "slice": 1700,
      "target_ns": 5.0,
      "achieved_ns": 4.777,
      "timing_met": true,
      "fmax_mhz": 209.33640360058612,
      "bram_unit": "18-Kib blocks (280 available on xc7z020)",
      "source": "hls_work/date2027/method_v2/hardware/cascade_k4_n64/frp_targeted_doubling_v8/proj/sol1/impl/verilog/report/vivado_impl.xml"
    },
    "result_sha256": "0889e8da692afb03c4dfef33f5c4c2c8ae7423a1287e619810eb4dcec4d3a6b4"
  },
  {
    "case": "cascade_k4_n64",
    "tag": "phase_barrier_doubling_v8",
    "implementation": {
      "lut": 3140,
      "ff": 6604,
      "bram": 3,
      "uram": 0,
      "dsp": 40,
      "srl": 241,
      "slice": 1726,
      "target_ns": 5.0,
      "achieved_ns": 4.615,
      "timing_met": true,
      "fmax_mhz": 216.68472372697724,
      "bram_unit": "18-Kib blocks (280 available on xc7z020)",
      "source": "hls_work/date2027/method_v2/hardware/cascade_k4_n64/phase_barrier_doubling_v8/proj/sol1/impl/verilog/report/vivado_impl.xml"
    },
    "result_sha256": "03c6622aac5c614c7d08fd40d75cbfe45011abc943ab0b9dce0189ad40e361c4"
  }
]

Pending required runs: 0. PDF: 7 pages, body ends on 6.

Remaining research obligation: automatic source/schedule-to-RTL refinement, not resolved by passing co-simulation.
