"""Resumable real-operator C/RTL experiments (Vitis 2025.2).

Only generated experiment directories below hls_work/date2027/numerical are
written. Runs have separate logs/results. Existing successful JSON results are
reused unless --rerun is explicitly selected; failed cases remain visible.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from datetime import datetime, timezone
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
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from streamguard.frontend.cpp_frontend import load_program
from streamguard.checker import eager_check
from streamguard.synth import synthesize
from streamguard.hls.reports import parse_cosim_log, parse_csynth_xml, parse_impl_xml
from numerical_benchmarks import channels, design, testbench

WORK = ROOT / "hls_work/date2027/numerical"


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def prepare(kernel, n, ii):
    directory = WORK / f"{kernel}_n{n}_ii{ii}"
    directory.mkdir(parents=True, exist_ok=True)
    initial = design(kernel, n, ii, {c: 2 for c in channels(kernel)})
    source = directory / "analysis.cpp"
    source.write_text(initial)
    start = time.perf_counter()
    resource_dir = subprocess.check_output(["clang", "-print-resource-dir"], text=True).strip()
    program = load_program(str(source), top="top", clang_args=["-resource-dir", resource_dir])
    extraction = time.perf_counter() - start
    start = time.perf_counter()
    result = synthesize(program)
    sizing = time.perf_counter() - start
    assert result.check is not None and result.check.is_safe
    assert not result.check.parametric, "Literal bounds were not extracted"
    assert set(program.channels) == set(channels(kernel)), program.channels
    assert not program.notes, program.notes
    row = dict(kernel=kernel, n=n, requested_ii=ii, extraction_seconds=extraction,
               sizing_seconds=sizing, source_sha256=sha(initial),
               greedy=result.greedy_depths, candidate=result.robust_depths,
               uniform=result.baseline_depths,
               candidate2={c: max(2, d) for c, d in result.robust_depths.items()},
               channels=len(program.channels),
               notes=program.notes)
    (directory / "analysis.json").write_text(json.dumps(row, indent=2) + "\n")
    return program, row


def extract_reports(directory):
    sol = directory / "proj/sol1"
    output = {"synthesis": {}, "cosim": {}, "implementation": None}
    for path in sorted((sol / "syn/report").glob("*_csynth.xml")):
        root = ET.parse(path).getroot()
        loops = [{child.tag: child.text for child in item} for item in
                 root.findall(".//SummaryOfLoopLatency/*")]
        overall = root.find(".//SummaryOfOverallLatency")
        output["synthesis"][path.stem] = dict(
            resources=asdict(parse_csynth_xml(str(path))), loops=loops,
            estimated_clock_ns=root.findtext(".//SummaryOfTimingAnalysis/EstimatedClockPeriod"),
            overall_latency={c.tag: c.text for c in overall} if overall is not None else {})
    path = sol / "sim/report/top_cosim.rpt"
    if path.exists():
        output["cosim"]["report"] = path.read_text()
    # Keep both vendor locations available; do not confuse export estimates
    # with the post-route report used by the existing parser.
    paths = list(sol.glob("impl/**/vivado_impl.xml"))
    if paths:
        impl = parse_impl_xml(str(paths[0]))
        output["implementation"] = dict(asdict(impl), fmax_mhz=impl.fmax_mhz,
                                         bram_unit="18-Kib blocks (280 available on xc7z020)",
                                         source=str(paths[0].relative_to(ROOT)))
    return output


def run_case(kernel, n, ii, config, program, analysis, do_impl, rerun, timeout):
    directory = WORK / f"{kernel}_n{n}_ii{ii}" / config
    output_path = directory / "result.json"
    if output_path.exists() and not rerun:
        row = json.loads(output_path.read_text())
        print(f"REUSE {row['case']}: {row['verdict']}", flush=True)
        return row
    directory.mkdir(parents=True, exist_ok=True)
    depths = ({c: 2 for c in channels(kernel)} if config in ("default", "vendor") else analysis["candidate" if config == "baseline_candidate" else config])
    source, tb = design(kernel, n, ii, depths), testbench(kernel, n, single=config.startswith("baseline_"))
    (directory / "design.cpp").write_text(source)
    (directory / "tb.cpp").write_text(tb)
    tcl = "\n".join(["open_project -reset proj", "set_top top",
                     "add_files design.cpp", "add_files -tb tb.cpp",
                     "open_solution -reset sol1", "set_part {xc7z020-clg400-1}",
                     "create_clock -period 5.0 -name default", "csim_design",
                     "csynth_design", ("cosim_design -enable_dataflow_profiling -enable_fifo_sizing"
                                        if config == "vendor" else "cosim_design")] +
                    (["export_design -flow impl -rtl verilog"] if do_impl else []) + ["exit", ""])
    (directory / "run.tcl").write_text(tcl)
    case = f"{kernel}_n{n}_ii{ii}/{config}"
    print(f"START {case} depths={depths} impl={do_impl}", flush=True)
    command = ["bash", "-lc", "source /etc/profile.d/zz-tools-lmod.sh\nmodule load vivado/2025.2\nexport LD_PRELOAD=/usr/lib/x86_64-linux-gnu/libudev.so.1\nexec vitis-run --mode hls --tcl run.tcl"]
    start = time.perf_counter()
    timed_out = False
    with (directory / "vitis.log").open("w") as log:
        proc = subprocess.Popen(command, cwd=directory, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
            code = -1
    elapsed = time.perf_counter() - start
    log = (directory / "vitis.log").read_text(errors="replace")
    verdict = parse_cosim_log(log, timed_out=timed_out).verdict
    # Dynamic sizing intentionally includes failed intermediate simulations.
    # Classify its final outcome separately from those recorded deadlocks.
    if config == "vendor" and not timed_out and code == 0 and "co-simulation finished: PASS" in log:
        verdict = "PASS"
    check = eager_check(program, depths)
    row = dict(case=case, kernel=kernel, n=n, requested_ii=ii, configuration=config,
               depths=depths, buffer_bits=32 * sum(depths.values()),
               timestamp_utc=datetime.now(timezone.utc).isoformat(),
               model_status=check.status, model_states=check.states_checked,
               automatic_fifo_sizing=config == "vendor",
               depth_scope="initial before dynamic overrides" if config == "vendor" else "synthesized source pragmas",
               verdict=verdict, exit_code=code, seconds=elapsed, do_impl=do_impl,
               numerical_checks=re.findall(r"NUMERICAL_(?:PASS|FAIL)[^\n]*", log),
               source_sha256=sha(source), tb_sha256=sha(tb), log_sha256=sha(log),
               reports=extract_reports(directory))
    output_path.write_text(json.dumps(row, indent=2) + "\n")
    print(f"DONE {case}: {verdict}, {elapsed:.1f}s", flush=True)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernels", nargs="+", choices=["softmax", "layernorm"], default=["softmax", "layernorm"])
    parser.add_argument("--n", nargs="+", type=int, default=[32, 128])
    parser.add_argument("--ii", nargs="+", type=int, default=[1, 4])
    parser.add_argument("--configs", nargs="+", choices=["default", "greedy", "candidate", "candidate2", "uniform", "vendor", "baseline_candidate"], default=["default", "greedy", "candidate", "uniform"])
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--impl", action="store_true", help="Route candidate/uniform only")
    parser.add_argument("--rerun", action="store_true")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args()
    jobs = []
    for kernel in args.kernels:
        for n in args.n:
            for ii in args.ii:
                program, analysis = prepare(kernel, n, ii)
                print(f"ANALYSIS {kernel} N={n} II={ii}: {analysis}", flush=True)
                for config in args.configs:
                    jobs.append((kernel, n, ii, config, program, analysis,
                                 args.impl and config in ("candidate", "candidate2", "uniform"), args.rerun, args.timeout))
    if args.prepare_only:
        return
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(run_case, *job) for job in jobs]
        for future in as_completed(futures):
            future.result()


if __name__ == "__main__":
    main()
