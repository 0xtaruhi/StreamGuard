"""Test generic flushable-pipeline repair without changing arithmetic or depths.

Exploratory, not an RTL safety proof. V1 results and failed runs remain intact.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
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
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "paper/date2027"))
from structural_benchmarks import SPECS, design, testbench
from run_numerical import extract_reports
from streamguard.hls.reports import parse_cosim_log


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def multi_testbench(spec, vectors):
    source = testbench(spec)
    if vectors == 1:
        return source
    # Same double-precision reference, eight distinct inputs, repeated top calls.
    source = source.replace("  uint32_t rng=7;", f"  for (int vector=0; vector<{vectors}; ++vector) {{\n  uint32_t rng=7+vector*12345u;")
    source = source.replace("  return 0;\n}", "  }\n  return 0;\n}")
    return source


def run(case, policy, impl=False, vectors=1, depth_mode="v1"):
    spec = SPECS[case]
    old = ROOT / "hls_work/date2027/structural" / case / "source.json"
    depths = json.loads(old.read_text())["r2"]
    if depth_mode == "doubling":
        sizing = ROOT / "hls_work/date2027/method_v2/sizing" / f"{case}.json"
        depths = {c: max(2, d) for c, d in json.loads(sizing.read_text())["v2"]["doubling"]["depths"].items()}
    elif depth_mode == "uniform":
        depths = {c: spec.n for c in spec.channels}
    elif depth_mode == "heuristic":
        search = json.loads((old.parent / "search.json").read_text())
        depths = search["solvers"]["heuristic"]["selected"]["depths"]
    tag = policy if vectors == 1 and depth_mode == "v1" else f"{policy}_{depth_mode}_v{vectors}"
    directory = ROOT / "hls_work/date2027/method_v2/hardware" / case / tag
    if directory.exists():
        raise RuntimeError(f"Refusing to overwrite {directory}")
    directory.mkdir(parents=True)
    source = design(spec, depths)
    edit_details = []
    if policy == "frp_all":
        source, edits = re.subn(r"(#pragma HLS pipeline II=\d+)(?!\S)", r"\1 style=frp", source)
        assert edits > 0
    elif policy in ("frp_targeted", "phase_barrier"):
        from streamguard.frontend.pipeline_repair import repair_source
        original_source = directory / "before.cpp"
        original_source.write_text(source)
        resource = subprocess.check_output(["clang", "-print-resource-dir"], text=True).strip()
        source, edit_details = repair_source(original_source, top="top", clang_args=["-resource-dir", resource],
                                             policy="frp" if policy == "frp_targeted" else "phase_barrier")
        edits = len(edit_details)
    else:
        edits = 0
    (directory / "design.cpp").write_text(source)
    (directory / "tb.cpp").write_text(multi_testbench(spec, vectors))
    commands = ["open_project -reset proj", "set_top top", "add_files design.cpp", "add_files -tb tb.cpp",
                "open_solution -reset sol1", "set_part {xc7z020-clg400-1}", "create_clock -period 5.0 -name default",
                "csim_design", "csynth_design", "cosim_design"]
    if impl:
        commands.append("export_design -flow impl -rtl verilog")
    (directory / "run.tcl").write_text("\n".join(commands + ["exit", ""]))
    command = ["bash", "-lc", "source /etc/profile.d/zz-tools-lmod.sh\nmodule load vivado/2025.2\n"
               "export LD_PRELOAD=/usr/lib/x86_64-linux-gnu/libudev.so.1\nexec vitis-run --mode hls --tcl run.tcl"]
    print("START", case, policy, flush=True)
    start = time.perf_counter()
    timed_out = False
    with (directory / "vitis.log").open("w") as log:
        process = subprocess.Popen(command, cwd=directory, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = process.wait(timeout=2400 if impl else 1200)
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
    row = dict(case=case, policy=policy, source_edits=edits, edit_details=edit_details,
               vectors=vectors, depth_mode=depth_mode, depths=depths,
               buffer_bits=sum(depths.values()) * 32, exit_code=code,
               verdict=parse_cosim_log(log, timed_out=timed_out).verdict,
               seconds=time.perf_counter() - start, reports=extract_reports(directory),
               numerical_checks=re.findall(r"NUMERICAL_(?:PASS|FAIL)[^\n]*", log),
               warnings=[line for line in log.splitlines() if "WARNING:" in line],
               files_sha256={name: sha(directory / name) for name in ("design.cpp", "tb.cpp", "run.tcl", "vitis.log")})
    (directory / "result.json").write_text(json.dumps(row, indent=2) + "\n")
    print("DONE", case, policy, row["verdict"], round(row["seconds"], 2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", nargs="+", choices=SPECS, default=list(SPECS))
    parser.add_argument("--policy", choices=["frp_all", "frp_targeted", "phase_barrier", "default"], default="frp_targeted")
    parser.add_argument("--vectors", type=int, default=8)
    parser.add_argument("--depth-mode", choices=["v1", "doubling", "uniform", "heuristic"], default="doubling")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--impl", action="store_true")
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        list(pool.map(lambda case: run(case, args.policy, args.impl, args.vectors, args.depth_mode), args.cases))
