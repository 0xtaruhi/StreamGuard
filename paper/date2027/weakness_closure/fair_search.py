"""Unchanged upstream solvers, on identical phase-repaired single-call sources."""
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import time
import traceback

from fifo_advisor.opt_env import LSEnv
from fifo_advisor.solvers import RandomSearchOptimizer, HeuristicOptimizer, DiscreteSimulatedAnnealingOptimizer
import fifo_advisor.solvers
import fifo_advisor.opt_env
import lightningsim.trace_file
import lightningsim.model.function

ROOT = Path(__file__).resolve().parents[3]
WORK = ROOT / "hls_work/date2027/weakness_closure/fair_fa"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(case):
    directory = WORK / case
    output = directory / "search.json"
    if output.exists():
        raise RuntimeError(f"Preserve existing search: {output}")
    base = directory / "baseline"
    assert json.loads((base / "result.json").read_text())["verdict"] == "PASS"
    solution = base / "proj/sol1"
    assert not (solution / "trace.pkl").exists()
    start = time.perf_counter()
    env = LSEnv(solution)
    setup = time.perf_counter()-start
    assert len({f.get_display_name() for f in env.fifos}) == len(env.fifos)
    def named(result):
        row = asdict(result)
        row["depths"] = {f.get_display_name(): row["fifo_sizes"][f.id] for f in env.fifos}
        row["buffer_bits"] = sum(f.width*row["fifo_sizes"][f.id] for f in env.fifos)
        return row
    row = dict(case=case, cold_trace_seconds=setup, selection="latency first, FIFO bits second",
               source_sha256=sha(base/"design.cpp"), tb_sha256=sha(base/"tb.cpp"),
               implementation_sha256={m.__name__:sha(Path(m.__file__)) for m in
                 (fifo_advisor.solvers, fifo_advisor.opt_env, lightningsim.trace_file, lightningsim.model.function)},
               predictions={}, solvers={})
    sized = ROOT / "hls_work/date2027/method_v2/hardware" / case / "phase_barrier_doubling_v8/result.json"
    depths = json.loads(sized.read_text())["depths"]
    row["predictions"]["streamguard"] = named(env.eval_solution_single({f.id:depths[f.get_display_name()] for f in env.fifos}))
    solvers = [(f"random{seed}", lambda seed=seed:RandomSearchOptimizer(env,n_samples=1000,seed=seed))
               for seed in (7,19,42,73,101)]
    solvers += [("heuristic",lambda:HeuristicOptimizer(env)),
                ("sa",lambda:DiscreteSimulatedAnnealingOptimizer(env,maxfun=100,n_scaling_factors=8,init_with_largest=True))]
    for name,factory in solvers:
        start=time.perf_counter()
        try:
            evaluations=[named(r) for r in factory().solve()]
            safe=[r for r in evaluations if not r["deadlock"]]
            selected=min(safe,key=lambda r:(r["latency"],r["buffer_bits"])) if safe else None
            row["solvers"][name]=dict(status="COMPLETE",seconds=time.perf_counter()-start,
                                      selected=selected,evaluations=evaluations)
        except Exception:
            row["solvers"][name]=dict(status="ERROR",traceback=traceback.format_exc(),selected=None)
        output.write_text(json.dumps(row,indent=2)+"\n")
        print(case,name,row["solvers"][name]["status"],row["solvers"][name]["selected"],flush=True)
    row["complete"]=True
    output.write_text(json.dumps(row,indent=2)+"\n")


if __name__ == "__main__":
    for case in ("cascade_k4_n64","bank_k4_n64"):
        run(case)
