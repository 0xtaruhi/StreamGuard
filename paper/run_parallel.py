#!/usr/bin/env python
"""Run missing HLS experiments in parallel and merge JSON results.

Usage (from repo root, after ``module load vivado/2025.2``)::

    python paper/run_parallel.py              # all pending jobs
    python paper/run_parallel.py --workers 24
    python paper/run_parallel.py --only global_cosim softmax

Each job writes ``paper/results_jobs/<kernel>__<tag>.json``; successful runs
are merged into ``paper/results.json`` and a suite summary into
``paper/results_suite_cosim.json``.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from streamguard.frontend import load_program  # noqa: E402
from streamguard import synth  # noqa: E402
from streamguard.hls.emit import emit_design  # noqa: E402
from streamguard.hls.runner import run_hls  # noqa: E402
from streamguard.hls import reports  # noqa: E402

WORK = ROOT / "hls_work"
JOBS_DIR = ROOT / "paper" / "results_jobs"
OUT = ROOT / "paper" / "results.json"
SUITE_OUT = ROOT / "paper" / "results_suite_cosim.json"
TIMEOUT = int(os.environ.get("SG_TIMEOUT", "1500"))

# Acyclic benchmarks that support C/RTL co-simulation.
COSIM_BENCH = [
    "fir",
    "fork_join",
    "linear_pipeline",
    "stencil",
    "softmax",
    "softmax_wide",
    "layernorm",
    "attention",
    "fanout3",
]

GATED = ["softmax", "softmax_wide", "layernorm", "attention", "fanout3"]


@dataclass(frozen=True)
class Job:
    kernel: str
    tag: str
    do_cosim: bool = True
    do_impl: bool = False
    force: bool = False

    @property
    def key(self) -> str:
        return f"{self.kernel}__{self.tag}"

    @property
    def out_path(self) -> Path:
        return JOBS_DIR / f"{self.key}.json"


def _depths_for(kernel: str, tag: str) -> Tuple[Dict[str, int], bool]:
    """Return (depths, csim_compatible)."""
    p = load_program(str(ROOT / "benchmarks" / f"{kernel}.yaml"))
    chans = [c.name for c in p.channel_list()]
    r = synth.synthesize(p)
    default = {c: 2 for c in chans}

    if tag == "default":
        return default, emit_design(p, default).csim_compatible
    if tag == "vitis":
        # Need prior default suggestions; fall back to depth 2 everywhere.
        main = OUT
        sugg: Dict[str, int] = {}
        if main.exists():
            data = json.loads(main.read_text())
            sugg = data.get(kernel, {}).get("default", {}).get("vitis_suggest", {})
        vitis_cfg = {c: max(2, sugg.get(c, 2)) for c in chans}
        return vitis_cfg, emit_design(p, vitis_cfg).csim_compatible
    if tag == "robust":
        return dict(r.robust_depths), emit_design(p, r.robust_depths).csim_compatible
    if tag == "global":
        return dict(r.baseline_depths), emit_design(p, r.baseline_depths).csim_compatible
    if tag == "greedy":
        g = synth.synthesize(p, mode=synth.MODE_GREEDY)
        return dict(g.depths), emit_design(p, g.depths).csim_compatible
    raise ValueError(f"unknown tag {tag!r}")


def _emit_run(kernel: str, tag: str, depths: Dict[str, int],
              do_cosim: bool, do_impl: bool, *, clean: bool = False) -> dict:
    p = load_program(str(ROOT / "benchmarks" / f"{kernel}.yaml"))
    e = emit_design(p, depths)
    wd = str(WORK / f"{kernel}_{tag}")
    if clean and os.path.isdir(wd):
        import shutil
        shutil.rmtree(wd)
    t0 = time.time()
    run = run_hls(
        wd, e.design_cpp, e.tb_cpp, e.top,
        do_cosim=do_cosim and e.csim_compatible,
        do_impl=do_impl,
        timeout=TIMEOUT,
    )
    dt = time.time() - t0
    rec: dict = {"kernel": kernel, "tag": tag, "depths": depths,
                 "secs": round(dt, 1), "csim_compatible": e.csim_compatible}
    if do_cosim and e.csim_compatible:
        rec["cosim"] = reports.parse_cosim_log(run.log, run.timed_out).verdict
    elif do_cosim and not e.csim_compatible:
        rec["cosim"] = "SKIPPED"
        rec["skip_reason"] = e.reason
    rec["vitis_suggest"] = reports.parse_vitis_fifo_suggestions(run.log)
    if do_impl and run.impl_xml:
        im = reports.parse_impl_xml(run.impl_xml)
        rec["impl"] = {
            "lut": im.lut, "ff": im.ff, "bram": im.bram,
            "uram": im.uram, "dsp": im.dsp,
            "fmax_mhz": round(im.fmax_mhz, 1) if im.fmax_mhz else None,
            "timing_met": im.timing_met,
        }
    return rec


def run_job(job: Job) -> dict:
    os.chdir(ROOT)
    if job.out_path.exists() and not job.force:
        return json.loads(job.out_path.read_text())

    depths, csim_ok = _depths_for(job.kernel, job.tag)
    if job.do_cosim and not csim_ok:
        rec = {
            "kernel": job.kernel, "tag": job.tag, "depths": depths,
            "cosim": "SKIPPED", "csim_compatible": False,
            "skip_reason": emit_design(
                load_program(str(ROOT / "benchmarks" / f"{job.kernel}.yaml")),
                depths,
            ).reason,
        }
        job.out_path.parent.mkdir(parents=True, exist_ok=True)
        job.out_path.write_text(json.dumps(rec, indent=2) + "\n")
        return rec

    rec = _emit_run(job.kernel, job.tag, depths, job.do_cosim, job.do_impl,
                    clean=job.force)
    job.out_path.parent.mkdir(parents=True, exist_ok=True)
    job.out_path.write_text(json.dumps(rec, indent=2) + "\n")
    return rec


def pending_jobs(existing: dict, force: bool) -> List[Job]:
    jobs: List[Job] = []

    def need(kernel: str, tag: str, *, cosim: bool = True, impl: bool = False) -> bool:
        if force:
            return True
        if (JOBS_DIR / f"{kernel}__{tag}.json").exists():
            return False
        cur = existing.get(kernel, {}).get(tag, {})
        if cosim and "cosim" not in cur:
            return True
        if impl and "impl" not in cur:
            return True
        return False

    # 1) Global co-sim for gated kernels (paper Table IV).
    for k in GATED:
        if need(k, "global", cosim=True):
            jobs.append(Job(k, "global", do_cosim=True, do_impl=False))

    # 2) Complete softmax (N=8) sweep.
    for tag in ("vitis", "robust", "global", "greedy"):
        if need("softmax", tag, cosim=True):
            jobs.append(Job("softmax", tag, do_cosim=True, do_impl=False))

    # 3) Complete softmax_wide in standard format.
    for tag, impl in (("default", False), ("robust", True), ("global", True)):
        if need("softmax_wide", tag, cosim=True, impl=impl):
            jobs.append(Job("softmax_wide", tag, do_cosim=True, do_impl=impl))
    if need("softmax_wide", "vitis", cosim=True):
        jobs.append(Job("softmax_wide", "vitis", do_cosim=True, do_impl=False))

    # 4) Suite-wide robust co-sim for remaining acyclic safe kernels.
    for k in COSIM_BENCH:
        if k in GATED or k == "softmax":
            continue
        if need(k, "robust", cosim=True):
            jobs.append(Job(k, "robust", do_cosim=True, do_impl=False))

    return jobs


def merge_results(job_results: List[dict]) -> None:
    data: dict = {}
    if OUT.exists():
        data = json.loads(OUT.read_text())

    for rec in job_results:
        k = rec["kernel"]
        tag = rec["tag"]
        entry = {key: rec[key] for key in rec
                 if key not in ("kernel", "tag", "csim_compatible", "skip_reason")}
        data.setdefault(k, {})
        data[k][tag] = {**data[k].get(tag, {}), **entry}

    OUT.write_text(json.dumps(data, indent=2) + "\n")

    # Suite summary: static vs RTL at robust depths (+ default for gated).
    suite = {}
    for k in COSIM_BENCH:
        p = load_program(str(ROOT / "benchmarks" / f"{k}.yaml"))
        sr = synth.synthesize(p)
        row = {
            "static_status": sr.status,
            "csim_compatible": emit_design(p, sr.robust_depths).csim_compatible,
            "robust_depths": sr.robust_depths,
        }
        rk = data.get(k, {}).get("robust", {})
        if "cosim" in rk:
            row["robust_cosim"] = rk["cosim"]
        dk = data.get(k, {}).get("default", {})
        if "cosim" in dk:
            row["default_cosim"] = dk["cosim"]
        gk = data.get(k, {}).get("global", {})
        if "cosim" in gk:
            row["global_cosim"] = gk["cosim"]
        suite[k] = row
    SUITE_OUT.write_text(json.dumps(suite, indent=2) + "\n")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=int(os.environ.get("SG_WORKERS", "20")))
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--only", nargs="*", metavar="FILTER",
                    help="subset: global_cosim | softmax | softmax_wide | suite_robust")
    args = ap.parse_args()

    existing = json.loads(OUT.read_text()) if OUT.exists() else {}
    jobs = pending_jobs(existing, args.force)

    if args.only:
        allowed = set(args.only)
        filt: List[Job] = []
        for j in jobs:
            if "global_cosim" in allowed and j.tag == "global" and j.kernel in GATED:
                filt.append(j)
            elif "softmax" in allowed and j.kernel == "softmax":
                filt.append(j)
            elif "softmax_wide" in allowed and j.kernel == "softmax_wide":
                filt.append(j)
            elif "suite_robust" in allowed and j.tag == "robust" and j.kernel in COSIM_BENCH:
                filt.append(j)
        jobs = filt

    # Drop duplicates (e.g. global cosim requested from two job generators).
    seen: set[str] = set()
    deduped: List[Job] = []
    for j in jobs:
        if j.key in seen:
            continue
        seen.add(j.key)
        deduped.append(j)
    jobs = deduped

    if not jobs:
        print("No pending jobs.", flush=True)
        merge_results([])
        return

    print(f"Launching {len(jobs)} jobs with {args.workers} workers:", flush=True)
    for j in jobs:
        print(f"  {j.key}", flush=True)

    results: List[dict] = []
    # Process pool needs picklable top-level function.
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(run_job, j): j for j in jobs}
        for fut in as_completed(futs):
            j = futs[fut]
            try:
                rec = fut.result()
                results.append(rec)
                cosim = rec.get("cosim", "-")
                print(f"[DONE] {j.key}: cosim={cosim} ({rec.get('secs', '?')}s)", flush=True)
            except Exception as exc:
                print(f"[FAIL] {j.key}: {exc}", flush=True)

    merge_results(results)
    print(f"Merged -> {OUT} and {SUITE_OUT}", flush=True)


if __name__ == "__main__":
    main()
