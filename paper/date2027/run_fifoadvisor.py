"""Run upstream grouped random search on exactly the numerical HLS solutions.

Launch in ls-env with PYTHONPATH pointing to the documented local LightningSim
compatibility copy, XILINX_HLS=.../Vitis and __SIM_MATHSTD__=1.
Grouping ensures all eight testbench invocations use one physical depth vector.
No upstream optimizer or timing algorithm is changed.
"""
import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import time
import traceback

from fifo_advisor.opt_env import LSEnv
from fifo_advisor.solvers import GroupRandomSearchOptimizer, RandomSearchOptimizer

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "hls_work/date2027/numerical"


def run(case, seed, samples, configuration):
    directory = WORK / case
    output = directory / f"fifoadvisor_{configuration}_seed{seed}.json"
    solution = directory / configuration / "proj/sol1"
    solver = RandomSearchOptimizer if configuration == "baseline_candidate" else GroupRandomSearchOptimizer
    row = dict(case=case, seed=seed, samples=samples,
               solver="upstream " + solver.__name__, status="ERROR", configuration=configuration,
               host_math_mode="__SIM_MATHSTD__=1", trace_was_cached=(solution / "trace.pkl").exists())
    start = time.perf_counter()
    try:
        env = LSEnv(solution)
        row["setup_seconds"] = time.perf_counter() - start
        top = env.simulation_base.top_module
        row["base_simulated_module"] = dict(name=top.name, start=top.start, end=top.end,
                                             submodules=[dict(name=m.name, start=m.start, end=m.end) for m in top.submodules])
        row["fifos"] = [dict(id=f.id, name=f.name, group=f.get_display_name(), width=f.width)
                        for f in env.fifos]
        analysis = json.loads((directory / "analysis.json").read_text())
        def named(result):
            result = asdict(result)
            groups = {}
            for fifo in env.fifos:
                name, depth = fifo.get_display_name(), result["fifo_sizes"][fifo.id]
                if name in groups:
                    assert groups[name] == depth
                groups[name] = depth
            result["depths"] = groups
            result["source_buffer_bits"] = sum(f.width * groups[f.get_display_name()]
                                               for f in {f.get_display_name(): f for f in env.fifos}.values())
            return result
        row["config_evaluations"] = {}
        for key in ["greedy", "candidate", "uniform", "default"]:
            depths = analysis[key] if key != "default" else {f.get_display_name(): 2 for f in env.fifos}
            point = {f.id: depths[f.get_display_name()] for f in env.fifos}
            row["config_evaluations"][key] = named(env.eval_solution_single(point))
        start = time.perf_counter()
        results = solver(env, n_samples=samples, seed=seed).solve()
        row["search_seconds"] = time.perf_counter() - start
        row["evaluations"] = [named(r) for r in results]
        safe = [r for r in row["evaluations"] if not r["deadlock"]]
        row["successful_samples"] = len(safe)
        # Explicit selection policy, not a claim about a published scalar objective.
        # Retain all points so latency/storage tradeoffs can be independently inspected.
        row["selection_policy"] = "minimum predicted latency, then minimum source buffer bits"
        row["selected"] = min(safe, key=lambda r: (r["latency"], r["source_buffer_bits"])) if safe else None
        row["status"] = "COMPLETE"
    except Exception:
        row["traceback"] = traceback.format_exc()
    for name in ["design.cpp", "tb.cpp"]:
        path = directory / configuration / name
        row[name + "_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    output.write_text(json.dumps(row, indent=2) + "\n")
    print(case, row["status"], "setup", row.get("setup_seconds"), "search", row.get("search_seconds"),
          "selected", row.get("selected"), flush=True)
    if row["status"] != "COMPLETE":
        print(row["traceback"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="+")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--samples", type=int, default=1000)
    parser.add_argument("--configuration", default="baseline_candidate")
    args = parser.parse_args()
    for case in args.cases:
        run(case, args.seed, args.samples, args.configuration)
