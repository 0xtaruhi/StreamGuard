"""Versioned, resumable HLS experiments; old projects are read-only inputs."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "paper/date2027")]
from structural_benchmarks import SPECS, Spec, design
from method_v2.hardware import multi_testbench
from run_numerical import extract_reports
from streamguard.hls.reports import parse_cosim_log

WORK = ROOT / "hls_work/date2027/weakness_closure"


class NonPowerOfTwoSpec(Spec):
    @property
    def blocks(self):
        return [4, 12, 24, 48]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2) + "\n")


def hls(tag, source, tb, metadata, timeout=1200, extra_cflags=""):
    directory = WORK / tag
    result = directory / "result.json"
    if result.exists():
        row = json.loads(result.read_text())
        assert row["input_hash"] == hashlib.sha256((source + tb).encode()).hexdigest()
        print("REUSE", tag, row["verdict"], flush=True)
        return row
    if directory.exists():
        raise RuntimeError(f"Incomplete project retained; inspect before resuming: {directory}")
    directory.mkdir(parents=True)
    (directory / "design.cpp").write_text(source)
    (directory / "tb.cpp").write_text(tb)
    commands = ["open_project -reset proj", "set_top top",
                f'add_files design.cpp -cflags "{extra_cflags}"',
                f'add_files -tb tb.cpp -cflags "{extra_cflags}"',
                "open_solution -reset sol1", "set_part {xc7z020-clg400-1}",
                "create_clock -period 5.0 -name default", "csim_design",
                "csynth_design", "cosim_design", "exit", ""]
    (directory / "run.tcl").write_text("\n".join(commands))
    save(directory / "metadata.json", metadata)
    command = ["bash", "-lc", "source /etc/profile.d/zz-tools-lmod.sh\n"
               "module load vivado/2025.2\n"
               "export LD_PRELOAD=/usr/lib/x86_64-linux-gnu/libudev.so.1\n"
               "exec vitis-run --mode hls --tcl run.tcl"]
    print("START", tag, flush=True)
    start = time.perf_counter()
    timed_out = False
    with (directory / "vitis.log").open("w") as log:
        process = subprocess.Popen(command, cwd=directory, stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            code = -1
    log = (directory / "vitis.log").read_text(errors="replace")
    verdict = parse_cosim_log(log, timed_out=timed_out).verdict
    if "NUMERICAL_FAIL" in log:
        verdict = "NUMERICAL_MISMATCH"
    row = dict(metadata, tag=tag, exit_code=code, verdict=verdict,
               seconds=time.perf_counter()-start, reports=extract_reports(directory),
               input_hash=hashlib.sha256((source + tb).encode()).hexdigest(),
               full_fifos=sorted(set(re.findall(r"Blocked by full output FIFO '([^']+)'", log))),
               numerical_checks=re.findall(r"NUMERICAL_(?:PASS|FAIL)[^\n]*", log),
               hashes={name: sha(directory/name) for name in ["design.cpp", "tb.cpp", "run.tcl", "vitis.log"]})
    save(result, row)
    print("DONE", tag, verdict, round(row["seconds"], 1), flush=True)
    return row


def fault(job):
    case, i = job
    spec = SPECS[case]
    depths = {c: spec.n for c in spec.channels}
    target = f"b{i}"
    depths[target] = 2
    reference = ROOT / "hls_work/date2027/structural" / case / "source.json"
    diagnosis = next(d for d in json.loads(reference.read_text())["diagnostics"]
                     if d["injected_channel"] == target)
    assert diagnosis["correct"] and diagnosis["predicted_write_full"] == [target]
    return hls(f"faults/{case}/{target}", design(spec, depths), multi_testbench(spec, 1),
               dict(study="faults", case=case, spec=asdict(spec), target=target,
                    depths=depths, source_diagnosis=diagnosis, diagnosis_sha256=sha(reference)))


def fault_summary():
    rows = []
    for case, spec in SPECS.items():
        for i in range(spec.modules):
            old = i == spec.modules//2
            directory = (ROOT / "hls_work/date2027/structural" / case / "injected" if old
                         else WORK / "faults" / case / f"b{i}")
            path = directory / "result.json"
            if not path.exists():
                rows.append(dict(case=case, target=f"b{i}", status="PENDING"))
                continue
            result = json.loads(path.read_text())
            log = (directory / "vitis.log").read_text(errors="replace")
            full = sorted(set(re.findall(r"Blocked by full output FIFO '([^']+)'", log)))
            correct = result["verdict"] == "DEADLOCK" and f"top.b{i}_U" in full
            rows.append(dict(case=case, target=f"b{i}", reused=old, verdict=result["verdict"],
                             full_fifos=full, correct=correct, result=str(path.relative_to(ROOT)),
                             result_sha256=sha(path), log_sha256=sha(directory / "vitis.log")))
    report = dict(total=len(rows), complete=sum("verdict" in r for r in rows),
                  correct=sum(r.get("correct", False) for r in rows), checks=rows)
    WORK.mkdir(parents=True, exist_ok=True)
    save(WORK / "faults_summary.json", report)
    print(json.dumps({k:v for k,v in report.items() if k != "checks"}), flush=True)


def floor(job):
    from numerical_benchmarks import design as numeric_design, testbench as numeric_tb
    kernel, ii, value = job
    case = f"{kernel}_n128_ii{ii}"
    path = ROOT / "hls_work/date2027/numerical" / case / "analysis.json"
    base = json.loads(path.read_text())["candidate"]
    depths = {c: max(value, d) for c, d in base.items()}
    return hls(f"floor/{case}/f{value}", numeric_design(kernel, 128, ii, depths),
               numeric_tb(kernel, 128), dict(study="floor", kernel=kernel, n=128, ii=ii,
                    floor=value, depths=depths, buffer_bits=32*sum(depths.values()),
                    analysis_sha256=sha(path)))


def heldout(job):
    from streamguard.frontend.cpp_frontend import load_program
    from streamguard.frontend.pipeline_repair import repair_source
    from streamguard.synth import synthesize
    from streamguard.proof import verify_completion
    family, n, ii, mode = job
    spec = (NonPowerOfTwoSpec if n == 96 else Spec)(family, 4, n=n, ii=ii)
    case = f"{spec.name}_ii{ii}"
    prep = WORK / "heldout_analysis" / case
    prep.mkdir(parents=True, exist_ok=True)
    path = prep / f"{mode}.cpp"
    path.write_text(design(spec, {c:n for c in spec.channels}))
    resource = subprocess.check_output(["clang", "-print-resource-dir"], text=True).strip()
    clang_args = ["-resource-dir", resource]
    p = load_program(str(path), top="top", clang_args=clang_args)
    assert not p.notes
    result = synthesize(p, growth="doubling")
    assert result.check.is_safe
    verify_completion(result.check.certificate.proof, expected_depths=result.depths)
    depths = ({c:n for c in spec.channels} if mode == "uniform" else
              {c:max(2,d) for c,d in result.depths.items()})
    path.write_text(design(spec, depths))
    source, edits = repair_source(path, top="top", clang_args=clang_args, policy="phase_barrier")
    (prep / f"{mode}_proof.json").write_text(json.dumps(result.check.certificate.proof)+"\n")
    assert edits
    return hls(f"heldout/{case}/{mode}", source, multi_testbench(spec, 8),
               dict(study="heldout", spec=asdict(spec), blocks=spec.blocks, mode=mode, depths=depths,
                    buffer_bits=32*sum(depths.values()), edits=edits))


def feedback(job):
    n, depth = job
    # Host-only scheduling shim. Both paths execute these exact actor bodies
    # and stream transfers; the DUT contains no golden output expression.
    source = f'''#ifndef __SYNTHESIS__
#ifdef HLS_STREAM_THREAD_UNSAFE
#undef HLS_STREAM_THREAD_UNSAFE
#endif
#include <thread>
#endif
#include "hls_stream.h"
#include "ap_int.h"
static void actor_a(hls::stream<ap_uint<32> > &x,
                    hls::stream<ap_uint<32> > &y, int seed, int *out) {{
  for (int i=0; i<{n}; ++i) x.write(seed+i);
  int sum=0;
  for (int i=0; i<{n}; ++i) sum += y.read();
  *out=sum;
}}
static void actor_b(hls::stream<ap_uint<32> > &x,
                    hls::stream<ap_uint<32> > &y, int seed, int *out) {{
  for (int i=0; i<{n}; ++i) y.write(10+seed+i);
  int sum=0;
  for (int i=0; i<{n}; ++i) sum += x.read();
  *out=sum;
}}
void top(int seed, int *out_a, int *out_b) {{
#pragma HLS dataflow
  hls::stream<ap_uint<32> > x;
  hls::stream<ap_uint<32> > y;
#pragma HLS stream variable=x depth={depth}
#pragma HLS stream variable=y depth={depth}
#ifdef __SYNTHESIS__
  actor_a(x,y,seed,out_a);
  actor_b(x,y,seed,out_b);
#else
  // Register two concurrent readers with the vendor C-sim deadlock detector.
  hls::stream_globals<false>::incr_task_counter();
  hls::stream_globals<false>::incr_task_counter();
  std::thread a([&]() {{ actor_a(x,y,seed,out_a); }});
  std::thread b([&]() {{ actor_b(x,y,seed,out_b); }});
  a.join();
  b.join();
  hls::stream_globals<false>::decr_task_counter();
  hls::stream_globals<false>::decr_task_counter();
#endif
}}
'''
    tb = f'''#include <cstdio>
void top(int seed,int *a,int *b);
int main() {{
  for (int test=0; test<8; ++test) {{
    int seed=17*test, a=-1, b=-1;
    top(seed,&a,&b);
    int ea=0,eb=0;
    for (int i=0;i<{n};++i) {{ ea+=10+seed+i; eb+=seed+i; }}
    if (a!=ea || b!=eb) {{
      std::printf("NUMERICAL_FAIL test=%d got=%d,%d expected=%d,%d\\n",test,a,b,ea,eb);
      return 1;
    }}
  }}
  std::printf("NUMERICAL_PASS vectors=8 actual_actor_bodies=1\\n");
  return 0;
}}
'''
    return hls(f"feedback/n{n}_d{depth}", source, tb,
               dict(study="feedback", n=n, depth=depth, vectors=8,
                    host_scheduler="two joined threads, vendor thread-safe unbounded streams",
                    expected_rtl="PASS" if depth >= n else "DEADLOCK"), extra_cflags="-pthread")


def fa_baseline(case):
    old = ROOT / "hls_work/date2027/method_v2/hardware" / case / "phase_barrier_uniform_v8"
    source = (old / "design.cpp").read_text()
    return hls(f"fair_fa/{case}/baseline", source, multi_testbench(SPECS[case], 1),
               dict(study="fair_fa_baseline", case=case, source_sha256=sha(old / "design.cpp")))


def fa_replay(job):
    case, solver = job
    spec = SPECS[case]
    search = json.loads((WORK / "fair_fa" / case / "search.json").read_text())
    selected = search["solvers"][solver]["selected"]
    if selected is None:
        print("NO FEASIBLE", case, solver, flush=True)
        return
    old = ROOT / "hls_work/date2027/method_v2/hardware" / case / "phase_barrier_uniform_v8/design.cpp"
    source = old.read_text()
    for channel, depth in selected["depths"].items():
        source, count = re.subn(r"(#pragma HLS stream variable="+re.escape(channel)+r" depth=)\d+",
                               lambda m:m[1]+str(depth), source)
        assert count == 1
    return hls(f"fair_fa/{case}/{solver}_v8", source, multi_testbench(spec, 8),
               dict(study="fair_fa_replay", case=case, solver=solver, depths=selected["depths"],
                    buffer_bits=selected["buffer_bits"], predicted_single=selected["latency"],
                    search_sha256=sha(WORK / "fair_fa" / case / "search.json")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["faults", "fault-summary", "floor", "floor-one", "heldout", "blocks", "feedback", "fa-baseline", "fa-replay"])
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    if args.phase == "faults":
        jobs = [(case, i) for case, s in SPECS.items() for i in range(s.modules)
                if i != s.modules//2]
        assert len(jobs) == 37
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            list(pool.map(fault, jobs))
        fault_summary()
    elif args.phase == "fault-summary":
        fault_summary()
    else:
        if args.phase == "floor":
            jobs = [(k, ii, f) for k in ("softmax", "layernorm") for ii in (1,16) for f in (3,4)]
            runner = floor
        elif args.phase == "floor-one":
            jobs = [(k,16,1) for k in ("softmax", "layernorm")]
            runner = floor
        elif args.phase == "heldout":
            jobs = [(family, n, ii, mode) for family in ("cascade", "bank")
                    for n,ii in ((128,8), (256,16)) for mode in ("uniform", "sized")]
            runner = heldout
        elif args.phase == "blocks":
            jobs = [(f,96,12,m) for f in ("cascade","bank") for m in ("uniform","sized")]
            runner = heldout
        elif args.phase == "feedback":
            jobs = [(n,d) for n in (2,4,8) for d in (n-1,n)]
            runner = feedback
        elif args.phase == "fa-baseline":
            jobs = ["cascade_k4_n64", "bank_k4_n64"]
            runner = fa_baseline
        else:
            jobs = [(c,s) for c in ("cascade_k4_n64", "bank_k4_n64")
                    for s in ("random7", "heuristic", "sa")]
            runner = fa_replay
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            list(pool.map(runner, jobs))
