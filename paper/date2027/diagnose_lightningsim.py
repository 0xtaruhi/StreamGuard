"""Fresh, non-destructive trace diagnostics; never reuse old trace.pkl."""
import argparse
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import pickle
import time

from lightningsim.model import Solution
from lightningsim.runner import Runner

ROOT = Path(__file__).resolve().parents[2]


async def run(case, config, tag):
    directory = ROOT / "hls_work/date2027/numerical" / case
    output = directory / f"lightningsim_{config}_{tag}.json"
    cache = directory / f"lightningsim_{config}_{tag}.pkl"
    assert not output.exists(), "preserve previous evidence"
    start = time.perf_counter()
    if cache.exists():
        trace = pickle.loads(cache.read_bytes())
    else:
        runner = Runner(Solution(directory / config / "proj/sol1"))
        trace = await runner.run()
        cache.write_bytes(pickle.dumps(trace))
    setup_seconds = time.perf_counter() - start
    analysis = json.loads((directory / "analysis.json").read_text())
    analysis["candidate2"] = {c: max(2, d) for c, d in analysis["candidate"].items()}
    rows = {}
    def module(m):
        return dict(name=m.name, start=m.start, end=m.end,
                    children=[module(c) for c in m.submodules])
    for name in ["default", "greedy", "candidate", "candidate2", "uniform"]:
        depths = analysis[name] if name != "default" else {f.get_display_name(): 2 for f in trace.fifos}
        params = replace(trace.params, fifo_depths={f.id: depths[f.get_display_name()] for f in trace.fifos})
        try:
            sim = trace.compiled.execute(params)
            rows[name] = dict(deadlock=False, module=module(sim.top_module),
                fifo_io={next(k.name for k in trace.fifos if k.id == f.id):
                         dict(reads=io.reads, writes=io.writes) for f, io in sim.fifo_io.items()})
        except ValueError as exc:
            rows[name] = dict(deadlock=True, error=str(exc))
    output.write_text(json.dumps(dict(case=case, configuration=config, setup_seconds=setup_seconds,
                                     configurations=rows), indent=2) + "\n")
    print(case, setup_seconds, {k: v.get("module", {}).get("end", "DEADLOCK") for k, v in rows.items()}, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="+")
    parser.add_argument("--configuration", default="baseline_candidate")
    parser.add_argument("--tag", required=True)
    args = parser.parse_args()
    for case in args.cases:
        asyncio.run(run(case, args.configuration, args.tag))
