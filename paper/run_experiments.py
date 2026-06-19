#!/usr/bin/env python
"""Drive the full StreamGuard HLS evaluation: for each kernel, run C/RTL co-sim
and Vivado P&R across depth configurations (Vitis default, Vitis auto-suggested,
StreamGuard robust, global over-provisioning), and write incremental JSON.

Sequential (one Vivado at a time). Run from the repo root with the venv python
after `module load vivado/2025.2`.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.getcwd())
from streamguard.frontend import load_program
from streamguard import synth
from streamguard.hls.emit import emit_design
from streamguard.hls.runner import run_hls
from streamguard.hls import reports

KERNELS = sys.argv[1:] or ["layernorm", "attention", "fanout3"]
WORK = "hls_work"
# Per-invocation output file (set SG_OUT per kernel for safe parallel runs).
OUT = os.environ.get("SG_OUT", "paper/results.json")
TIMEOUT = 1500

results = {}
if os.path.exists(OUT):
    results = json.load(open(OUT))


def emit_run(kernel, tag, depths, do_cosim, do_impl):
    p = load_program(f"benchmarks/{kernel}.yaml")
    e = emit_design(p, depths)
    wd = os.path.join(WORK, f"{kernel}_{tag}")
    t0 = time.time()
    run = run_hls(wd, e.design_cpp, e.tb_cpp, e.top,
                  do_cosim=do_cosim, do_impl=do_impl, timeout=TIMEOUT)
    dt = time.time() - t0
    rec = {"depths": depths, "secs": round(dt, 1)}
    if do_cosim:
        v = reports.parse_cosim_log(run.log, timed_out=run.timed_out)
        rec["cosim"] = v.verdict
    rec["vitis_suggest"] = reports.parse_vitis_fifo_suggestions(run.log)
    if do_impl and run.impl_xml:
        im = reports.parse_impl_xml(run.impl_xml)
        rec["impl"] = {"lut": im.lut, "ff": im.ff, "bram": im.bram,
                       "uram": im.uram, "dsp": im.dsp,
                       "fmax_mhz": round(im.fmax_mhz, 1) if im.fmax_mhz else None,
                       "timing_met": im.timing_met}
    return rec


for k in KERNELS:
    p = load_program(f"benchmarks/{k}.yaml")
    r = synth.synthesize(p)
    chans = [c.name for c in p.channel_list()]
    default = {c: 2 for c in chans}
    robust = r.robust_depths
    glob = r.baseline_depths
    results.setdefault(k, {})

    # 1) default depth 2: cosim verdict + Vitis suggestions
    if "default" not in results[k]:
        results[k]["default"] = emit_run(k, "default", default, True, False)
        json.dump(results, open(OUT, "w"), indent=2)
        print(f"[{k}] default: {results[k]['default'].get('cosim')} "
              f"suggest={results[k]['default'].get('vitis_suggest')}", flush=True)

    # 2) Vitis auto-suggested depths (others stay at default 2)
    sugg = results[k]["default"].get("vitis_suggest", {})
    vitis_cfg = {c: max(2, sugg.get(c, 2)) for c in chans}
    if "vitis" not in results[k]:
        results[k]["vitis"] = emit_run(k, "vitis", vitis_cfg, True, False)
        json.dump(results, open(OUT, "w"), indent=2)
        print(f"[{k}] vitis-suggested {vitis_cfg}: "
              f"{results[k]['vitis'].get('cosim')}", flush=True)

    # 3) StreamGuard robust: cosim + P&R
    if "robust" not in results[k]:
        results[k]["robust"] = emit_run(k, "robust", robust, True, True)
        json.dump(results, open(OUT, "w"), indent=2)
        print(f"[{k}] robust {robust}: {results[k]['robust'].get('cosim')} "
              f"impl={results[k]['robust'].get('impl')}", flush=True)

    # 4) global over-provisioning: P&R only
    if "global" not in results[k]:
        results[k]["global"] = emit_run(k, "global", glob, False, True)
        json.dump(results, open(OUT, "w"), indent=2)
        print(f"[{k}] global {glob}: impl={results[k]['global'].get('impl')}",
              flush=True)

print("DONE", flush=True)
