"""Matched, single-invocation FIFOAdvisor/StreamGuard experiments.

HLS stages use the project venv; search uses ls-env and compat_v2.
All upstream FIFOAdvisor evaluation/search methods are unchanged. A subclass
only supplies a versioned trace cache instead of its fixed 'trace.pkl' name.
"""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import pickle
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "hls_work/date2027/numerical"
CASES = [f"{k}_n{n}_ii1" for k in ["softmax", "layernorm"] for n in [32, 128]] + [
    f"{k}_n128_ii16" for k in ["softmax", "layernorm"]]
SEEDS = [7, 19, 42, 73, 101]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def hls(case, phase):
    from run_numerical import prepare, run_case
    kernel, ns, iis = case.split("_")
    n, ii = int(ns[1:]), int(iis[2:])
    program, analysis = prepare(kernel, n, ii)
    directory = WORK / case
    # Preserve a separate source-phase measurement for the matched study.
    measured = directory / "matched_source_analysis.json"
    if not measured.exists():
        measured.write_text(json.dumps(analysis, indent=2) + "\n")
    if phase == "prepare":
        configs = [("baseline_v2_uniform", analysis["uniform"]),
                   ("baseline_v2_r2", analysis["candidate2"])]
    else:
        result = json.loads((directory / "fifoadvisor_v2_seed7.json").read_text())
        configs = [("baseline_v2_fifoadvisor", result["selected"]["depths"])]
    for config, depths in configs:
        analysis[config] = depths
        row = run_case(kernel, n, ii, config, program, analysis,
                       phase == "replay" and ii == 16, False, 2400)
        assert row["verdict"] == "PASS", row["case"]


def search(case):
    from fifo_advisor.opt_env import LSEnv
    from fifo_advisor.solvers import RandomSearchOptimizer
    from lightningsim.model import Solution
    from lightningsim.runner import Runner
    import lightningsim.trace_file
    import fifo_advisor.solvers
    import fifo_advisor.opt_env

    directory = WORK / case
    uniform = directory / "baseline_v2_uniform"
    solution = uniform / "proj/sol1"
    cache = directory / "lightningsim_uniform_launch_v2.pkl"
    meta = directory / "lightningsim_uniform_launch_v2.json"
    fingerprints = dict(source=digest(uniform / "design.cpp"), tb=digest(uniform / "tb.cpp"),
                        schedule=digest(solution / ".autopilot/db/a.o.3.bc"),
                        resolver=digest(Path(lightningsim.trace_file.__file__)))
    if cache.exists():
        assert json.loads(meta.read_text())["fingerprints"] == fingerprints
        trace = pickle.loads(cache.read_bytes())
    else:
        start = time.perf_counter()
        trace = asyncio.run(Runner(Solution(solution)).run())
        setup_seconds = time.perf_counter() - start
        cache.write_bytes(pickle.dumps(trace))
        meta.write_text(json.dumps(dict(fingerprints=fingerprints, cold_trace_seconds=setup_seconds,
                                       trace_sha256=digest(cache)), indent=2) + "\n")

    class CachedTraceEnv(LSEnv):
        def __init__(self):
            self.vitis_hls_solution_dir = solution
            self.min_fifo_size = 2
            self.env_vars_extra = {}
            self.trace_base = trace
            self.simulation_base = trace.compiled.execute(trace.params)
            self.fifos = trace.fifos
            self.num_fifos = len(self.fifos)
            self.fifo_sizes_base = dict(trace.params.fifo_depths)

    env = CachedTraceEnv()
    assert len({f.get_display_name() for f in env.fifos}) == env.num_fifos
    assert all(f.width == 32 for f in env.fifos)
    analysis = json.loads((directory / "matched_source_analysis.json").read_text())
    def named(result):
        row = asdict(result)
        row["depths"] = {f.get_display_name(): row["fifo_sizes"][f.id] for f in env.fifos}
        row["buffer_bits"] = sum(f.width * row["fifo_sizes"][f.id] for f in env.fifos)
        return row
    configs = dict(default={f.get_display_name(): 2 for f in env.fifos},
                   **{k: analysis[k] for k in ["greedy", "candidate", "candidate2", "uniform"]})
    evaluations = {k: named(env.eval_solution_single({f.id: depths[f.get_display_name()] for f in env.fifos}))
                   for k, depths in configs.items()}
    for seed in SEEDS:
        output = directory / f"fifoadvisor_v2_seed{seed}.json"
        if output.exists():
            assert json.loads(output.read_text())["fingerprints"] == fingerprints
            continue
        start = time.perf_counter()
        results = RandomSearchOptimizer(env, n_samples=1000, seed=seed).solve()
        seconds = time.perf_counter() - start
        rows = [named(result) for result in results]
        safe = [r for r in rows if not r["deadlock"]]
        selected = min(safe, key=lambda r: (r["latency"], r["buffer_bits"]))
        result = dict(case=case, seed=seed, samples=1000, search_seconds=seconds,
                      cold_trace_seconds=json.loads(meta.read_text())["cold_trace_seconds"],
                      solver="upstream RandomSearchOptimizer", fingerprints=fingerprints,
                      upstream_sha256={"solvers.py": digest(Path(fifo_advisor.solvers.__file__)),
                                       "opt_env.py": digest(Path(fifo_advisor.opt_env.__file__))},
                      design_space={f.get_display_name(): trace.compiled.get_fifo_design_space([f.id], f.width)
                                    for f in env.fifos},
                      selection_policy="minimum predicted latency, then minimum source buffer bits",
                      config_evaluations=evaluations, selected=selected,
                      successful_samples=len(safe), evaluations=rows)
        output.write_text(json.dumps(result, indent=2) + "\n")
        print(case, "seed", seed, "seconds", seconds, "selected", selected, flush=True)


def cli(case):
    """Confirm the public CLI gives the same seed-7 evaluations as the API."""
    directory = WORK / case
    cache = directory / "lightningsim_uniform_launch_v2.pkl"
    solution = directory / "baseline_v2_uniform/proj/sol1"
    standard_cache = solution / "trace.pkl"
    if standard_cache.exists():
        assert digest(standard_cache) == digest(cache), "Never replace an unrelated cache"
    else:
        shutil.copyfile(cache, standard_cache)
    output = directory / "fifoadvisor_v2_upstream_cli_seed7.json"
    log = directory / "fifoadvisor_v2_upstream_cli_seed7.log"
    if not output.exists():
        with log.open("w") as stream:
            subprocess.run([str(Path(sys.executable).with_name("fifo-advisor")), str(solution),
                            "--solver", "random", "--n-samples", "1000", "--seed", "7",
                            "--output", str(output)], stdout=stream, stderr=subprocess.STDOUT,
                           check=True, timeout=60)
    print(case, "upstream CLI", output, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["prepare", "search", "replay", "cli"])
    parser.add_argument("--cases", nargs="+", default=CASES)
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    if args.phase == "search":
        for case in args.cases:
            search(case)
    elif args.phase == "cli":
        for case in args.cases:
            cli(case)
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            list(pool.map(lambda case: hls(case, args.phase), args.cases))
