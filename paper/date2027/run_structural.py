"""Isolated, resumable structure-stress study; preserve every failed run.

Use the project venv for source/HLS phases, and ls-env + compat_v2 for search.
The source engine is not changed for this study. Source subprocesses have a
180-second budget; budget exhaustion is reported, not counted as safe.
"""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import pickle
import re
import signal
import subprocess
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "hls_work/date2027/structural"
sys.path.insert(0, str(ROOT))
from structural_benchmarks import SPECS, design, testbench


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, row):
    path.write_text(json.dumps(row, indent=2) + "\n")


def analyze(case):
    from streamguard.frontend.cpp_frontend import load_program
    from streamguard.checker import eager_check
    from streamguard.synth import synthesize
    from streamguard.waitfor import deadlock_cycles
    from streamguard.automaton import build_automata
    spec = SPECS[case]
    directory = WORK / case
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / "source.json"
    if output.exists():
        print("REUSE source", case, flush=True)
        return
    path = directory / "analysis.cpp"
    path.write_text(design(spec, {c: 2 for c in spec.channels}))
    resource = subprocess.check_output(["clang", "-print-resource-dir"], text=True).strip()
    start = time.perf_counter()
    p = load_program(str(path), top="top", clang_args=["-resource-dir", resource])
    extraction = time.perf_counter()-start
    assert not p.notes and set(p.channels) == set(spec.channels), p.notes
    defaults = eager_check(p, {c: 2 for c in p.channels})
    assert not defaults.parametric
    row = dict(case=case, spec=asdict(spec), blocks=spec.blocks, channels=len(p.channels), actors=len(p.actors),
               expanded_operations=sum(a.length for a in build_automata(p).values()),
               extraction_seconds=extraction, source_sha256=sha(path),
               default_status=defaults.status, default_cycles=[asdict(c) for c in deadlock_cycles(p, defaults.blocked)])
    # Save extraction/diagnosis before potentially expensive full sizing.
    if not (directory / "extraction.json").exists():
        save(directory / "extraction.json", row)
    start = time.perf_counter()
    result = synthesize(p)
    row.update(sizing_seconds=time.perf_counter()-start, status=result.status,
               growth_iterations=result.iterations, greedy=result.greedy_depths, candidate=result.robust_depths,
               r2={c: max(2, d) for c, d in result.robust_depths.items()}, uniform={c: spec.n for c in p.channels})
    assert result.check.is_safe and not result.check.parametric
    diagnostics = []
    for i in range(spec.modules):
        caps = dict(row["uniform"])
        target = f"b{i}"
        caps[target] = 2
        start = time.perf_counter()
        check = eager_check(p, caps)
        cycles = deadlock_cycles(p, check.blocked)
        seconds = time.perf_counter()-start
        found = sorted({c for cycle in cycles for c in cycle.write_full_channels})
        diagnostics.append(dict(injected_channel=target, depths=caps, status=check.status, seconds=seconds,
                                predicted_write_full=found, correct=not check.is_safe and found == [target],
                                cycles=[asdict(c) for c in cycles]))
    healthy = eager_check(p, row["uniform"])
    row["diagnostics"] = diagnostics
    row["healthy_control_safe"] = healthy.is_safe
    assert healthy.is_safe
    save(output, row)
    print("SOURCE", case, len(p.channels), "FIFOs", row["sizing_seconds"], "seconds", result.iterations, "growth", flush=True)


def diagnose(case):
    """Keep localization independent of the more expensive sizing phase."""
    from streamguard.frontend.cpp_frontend import load_program
    from streamguard.checker import eager_check
    from streamguard.waitfor import deadlock_cycles
    directory = WORK / case
    output = directory / "diagnostics.json"
    if output.exists():
        return
    resource = subprocess.check_output(["clang", "-print-resource-dir"], text=True).strip()
    start = time.perf_counter()
    p = load_program(str(directory / "analysis.cpp"), top="top", clang_args=["-resource-dir", resource])
    extraction = time.perf_counter()-start
    assert not p.notes and set(p.channels) == set(SPECS[case].channels)
    rows = []
    for i in range(SPECS[case].modules):
        caps = {c: SPECS[case].n for c in p.channels}
        target = f"b{i}"
        caps[target] = 2
        start = time.perf_counter()
        check = eager_check(p, caps)
        cycles = deadlock_cycles(p, check.blocked)
        found = sorted({c for cycle in cycles for c in cycle.write_full_channels})
        rows.append(dict(injected_channel=target, status=check.status, seconds=time.perf_counter()-start,
                         predicted_write_full=found, correct=not check.is_safe and found == [target],
                         cycles=[asdict(c) for c in cycles]))
    start = time.perf_counter()
    healthy = eager_check(p, {c: SPECS[case].n for c in p.channels})
    save(output, dict(case=case, extraction_seconds=extraction, diagnostics=rows,
                     healthy_control_safe=healthy.is_safe, healthy_seconds=time.perf_counter()-start,
                     source_sha256=sha(directory / "analysis.cpp")))
    print("DIAGNOSE", case, sum(r["correct"] for r in rows), "/", len(rows), flush=True)


def prepare(case, budget=180):
    directory = WORK / case
    directory.mkdir(parents=True, exist_ok=True)
    suffix = "" if budget == 180 else f"_{budget}s"
    outcome = directory / f"source_run{suffix}.json"
    if not (directory / "source.json").exists() and not outcome.exists():
        start = time.perf_counter()
        try:
            with (directory / f"source{suffix}.log").open("w") as stream:
                process = subprocess.run([sys.executable, __file__, "analyze", "--cases", case],
                                         stdout=stream, stderr=subprocess.STDOUT, timeout=budget)
            state = "COMPLETE" if process.returncode == 0 else "ERROR"
        except subprocess.TimeoutExpired:
            state = "TIMEOUT"
        save(outcome, dict(status=state, budget_seconds=budget, seconds=time.perf_counter()-start))
        print("SOURCE RUN", case, state, flush=True)


def hls(case, config, impl=False):
    from streamguard.hls.reports import parse_cosim_log
    from run_numerical import extract_reports
    spec = SPECS[case]
    parent = WORK / case
    directory = parent / config
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / "result.json"
    if output.exists():
        print("REUSE", case, config, flush=True)
        return
    source = json.loads((parent / "source.json").read_text()) if (parent / "source.json").exists() else None
    if config == "uniform":
        depths = {c: spec.n for c in spec.channels}
    elif config == "default":
        depths = {c: 2 for c in spec.channels}
    elif config == "injected":
        depths = {c: spec.n for c in spec.channels}
        depths[f"b{spec.modules//2}"] = 2
    elif config in ("r2", "greedy", "r2_handshake"):
        if source is None:
            print("SKIP", case, config, "source sizing unavailable", flush=True)
            return
        depths = source["r2" if config == "r2_handshake" else config].copy()
        if config == "r2_handshake":
            # Exploratory post-HLS margin, introduced after bank-4 R2 failed.
            # Not part of the unchanged pre-HLS method or a generic theorem.
            for i, block in enumerate(spec.blocks):
                depths[f"b{i}"] = max(depths[f"b{i}"], min(spec.n, block+1))
    else:
        search = json.loads((parent / "search.json").read_text())
        selected = search["solvers"][config.removeprefix("fa_")]["selected"]
        if selected is None:
            print("SKIP", case, config, "no selected feasible point", flush=True)
            return
        depths = selected["depths"]
    (directory / "design.cpp").write_text(design(spec, depths))
    (directory / "tb.cpp").write_text(testbench(spec))
    commands = ["open_project -reset proj", "set_top top", "add_files design.cpp", "add_files -tb tb.cpp",
                "open_solution -reset sol1", "set_part {xc7z020-clg400-1}", "create_clock -period 5.0 -name default",
                "csim_design", "csynth_design", "cosim_design"]
    if impl:
        commands.append("export_design -flow impl -rtl verilog")
    commands += ["exit", ""]
    (directory / "run.tcl").write_text("\n".join(commands))
    command = ["bash", "-lc", "source /etc/profile.d/zz-tools-lmod.sh\nmodule load vivado/2025.2\nexport LD_PRELOAD=/usr/lib/x86_64-linux-gnu/libudev.so.1\nexec vitis-run --mode hls --tcl run.tcl"]
    print("START", case, config, "bits", 32*sum(depths.values()), flush=True)
    start = time.perf_counter()
    timed_out = False
    with (directory / "vitis.log").open("w") as stream:
        process = subprocess.Popen(command, cwd=directory, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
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
    row = dict(case=case, configuration=config, spec=asdict(spec), depths=depths, buffer_bits=32*sum(depths.values()),
               verdict=parse_cosim_log(log, timed_out=timed_out).verdict, exit_code=code, seconds=time.perf_counter()-start,
               numerical_checks=re.findall(r"NUMERICAL_(?:PASS|FAIL)[^\n]*", log), reports=extract_reports(directory),
               source_sha256=sha(directory / "design.cpp"), tb_sha256=sha(directory / "tb.cpp"),
               log_sha256=sha(directory / "vitis.log"))
    save(output, row)
    print("DONE", case, config, row["verdict"], round(row["seconds"], 1), flush=True)


def search(case):
    from fifo_advisor.opt_env import LSEnv
    from fifo_advisor.solvers import RandomSearchOptimizer, HeuristicOptimizer, DiscreteSimulatedAnnealingOptimizer
    import lightningsim.trace_file
    import lightningsim.model.function
    directory = WORK / case
    output = directory / "search.json"
    if output.exists():
        print("REUSE search", case, flush=True)
        return
    uniform = directory / "uniform"
    solution = uniform / "proj/sol1"
    assert not (solution / "trace.pkl").exists(), "unexpected cache; preserve and investigate"
    start = time.perf_counter()
    env = LSEnv(solution)
    setup = time.perf_counter()-start
    assert len({f.get_display_name() for f in env.fifos}) == len(env.fifos)
    assert {f.get_display_name() for f in env.fifos} == set(SPECS[case].channels)
    def named(result):
        row = asdict(result)
        row["depths"] = {f.get_display_name(): row["fifo_sizes"][f.id] for f in env.fifos}
        row["buffer_bits"] = sum(f.width*row["fifo_sizes"][f.id] for f in env.fifos)
        return row
    row = dict(case=case, cold_trace_seconds=setup, solver_adapter=str(Path(lightningsim.trace_file.__file__).parent.parent.relative_to(ROOT)),
               resolver_sha256=sha(Path(lightningsim.trace_file.__file__)),
               function_loader_sha256=sha(Path(lightningsim.model.function.__file__)),
               source_sha256=sha(uniform / "design.cpp"), tb_sha256=sha(uniform / "tb.cpp"),
               predictions={}, solvers={})
    sources = json.loads((directory / "source.json").read_text()) if (directory / "source.json").exists() else {}
    configs = {key: sources[key] for key in ["r2", "greedy"] if key in sources}
    configs.update(uniform={c: SPECS[case].n for c in SPECS[case].channels}, default={c: 2 for c in SPECS[case].channels})
    configs["injected"] = dict(configs["uniform"])
    configs["injected"][f"b{SPECS[case].modules//2}"] = 2
    for name, depths in configs.items():
        row["predictions"][name] = named(env.eval_solution_single({f.id: depths[f.get_display_name()] for f in env.fifos}))
    row["design_space"] = {f.get_display_name(): env.trace_base.compiled.get_fifo_design_space([f.id], f.width) for f in env.fifos}
    # Record every seed, not just a favorable random run. The first seed is
    # the predeclared replay; heuristic and SA are additional upstream baselines.
    solvers = [(f"random{seed}", lambda seed=seed: RandomSearchOptimizer(env, n_samples=1000, seed=seed)) for seed in [7, 19, 42, 73, 101]]
    solvers += [("heuristic", lambda: HeuristicOptimizer(env)),
                ("sa", lambda: DiscreteSimulatedAnnealingOptimizer(env, maxfun=100, n_scaling_factors=8, init_with_largest=True))]
    for name, factory in solvers:
        start = time.perf_counter()
        try:
            results = factory().solve()
            seconds = time.perf_counter()-start
            evaluations = [named(r) for r in results]
            feasible = [r for r in evaluations if not r["deadlock"]]
            selected = min(feasible, key=lambda r: (r["latency"], r["buffer_bits"])) if feasible else None
            row["solvers"][name] = dict(status="COMPLETE", seconds=seconds, evaluations=evaluations, selected=selected,
                                        feasible_samples=len(feasible), samples=len(evaluations))
        except Exception:
            row["solvers"][name] = dict(status="ERROR", seconds=time.perf_counter()-start, selected=None, traceback=traceback.format_exc())
        save(output, row)
        print("SEARCH", case, name, row["solvers"][name]["status"], row["solvers"][name]["selected"], flush=True)
    row["completed"] = True
    save(output, row)


def route(case, config):
    from run_numerical import extract_reports
    directory = WORK / case / config
    result = json.loads((directory / "result.json").read_text())
    assert result["verdict"] == "PASS", (case, config, result["verdict"])
    output = directory / "implementation_result.json"
    if output.exists():
        return
    (directory / "export_only.tcl").write_text("open_project proj\nopen_solution sol1\nexport_design -flow impl -rtl verilog\nexit\n")
    command = ["bash", "-lc", "source /etc/profile.d/zz-tools-lmod.sh\nmodule load vivado/2025.2\nexport LD_PRELOAD=/usr/lib/x86_64-linux-gnu/libudev.so.1\nexec vitis-run --mode hls --tcl export_only.tcl"]
    start = time.perf_counter()
    print("ROUTE START", case, config, flush=True)
    with (directory / "implementation.log").open("w") as stream:
        process = subprocess.Popen(command, cwd=directory, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = process.wait(timeout=1800)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            code = -1
    report = extract_reports(directory)["implementation"]
    save(output, dict(case=case, configuration=config, exit_code=code, seconds=time.perf_counter()-start,
                     source_sha256=sha(directory / "design.cpp"), log_sha256=sha(directory / "implementation.log"),
                     implementation=report))
    print("ROUTE DONE", case, config, code, report, flush=True)


def verify(case):
    """Fresh predictions of every actual RTL depth vector, without resampling."""
    from fifo_advisor.opt_env import LSEnv
    import lightningsim.trace_file
    import lightningsim.model.function
    directory = WORK / case
    assert (directory / "uniform/proj/sol1/trace.pkl").exists()
    env = LSEnv(directory / "uniform/proj/sol1")
    rows = []
    for path in sorted(directory.glob("*/result.json")):
        report = json.loads(path.read_text())
        prediction = env.eval_solution_single({f.id: report["depths"][f.get_display_name()] for f in env.fifos})
        predicted = "DEADLOCK" if prediction.deadlock else prediction.latency
        observed = report["verdict"]
        if observed == "PASS":
            cosim = (path.parent / "proj/sol1/sim/report/top_cosim.rpt").read_text()
            observed = int(re.search(r"\|\s*Verilog\|\s*Pass\|\s*(\d+)\|", cosim)[1])
        rows.append(dict(configuration=report["configuration"], predicted=predicted, observed=observed,
                         agrees=predicted == observed, source_sha256=report["source_sha256"],
                         result_sha256=sha(path)))
    save(directory / "verification.json", dict(case=case, checks=rows,
         resolver_sha256=sha(Path(lightningsim.trace_file.__file__)),
         function_loader_sha256=sha(Path(lightningsim.model.function.__file__)),
         trace_sha256=sha(directory / "uniform/proj/sol1/trace.pkl")))
    print("VERIFY", case, sum(r["agrees"] for r in rows), "/", len(rows), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["analyze", "prepare", "diagnose", "hls", "search", "route", "verify"])
    parser.add_argument("--cases", nargs="+", default=list(SPECS))
    parser.add_argument("--configs", nargs="+", default=["uniform", "r2", "default", "injected"])
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--impl", action="store_true")
    parser.add_argument("--source-budget", type=int, default=180)
    args = parser.parse_args()
    if args.phase in ("analyze", "search", "diagnose", "verify"):
        for case in args.cases:
            {"analyze": analyze, "search": search, "diagnose": diagnose, "verify": verify}[args.phase](case)
    elif args.phase == "prepare":
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            list(pool.map(lambda case: prepare(case, args.source_budget), args.cases))
    else:
        jobs = [(case, config) for case in args.cases for config in args.configs]
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            list(pool.map(lambda job: route(*job) if args.phase == "route" else hls(*job, impl=args.impl), jobs))
