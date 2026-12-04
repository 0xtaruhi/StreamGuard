"""Re-synthesize external-tool depth recommendations and run ordinary co-sim.

Do not mistake dynamically overridden simulation FIFOs for final hardware.
Each replay gets fresh C++, HLS synthesis, and output-checked RTL simulation.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import re
from pathlib import Path
from run_numerical import WORK, prepare, run_case
from numerical_benchmarks import channels


def replay(case, method):
    kernel, ns, iis = case.split("_")
    n, ii = int(ns[1:]), int(iis[2:])
    program, analysis = prepare(kernel, n, ii)
    directory = WORK / case
    if method == "fifoadvisor":
        path = directory / "fifoadvisor_baseline_candidate_seed7.json"
        source = json.loads(path.read_text())
        assert source["status"] == "COMPLETE" and source["selected"] is not None
        depths = source["selected"]["depths"]
        config = "baseline_fifoadvisor"
    else:
        path = directory / "vendor/proj/sol1/sim/report/fifo_size.rpt"
        depths = dict((name, int(depth)) for name, depth in re.findall(
            r"FIFO\(AESL_inst_top\.([A-Za-z0-9_]+)_U\):.*?The smallest suggest depth:\s+(\d+)",
            path.read_text(), re.DOTALL))
        config = "vendor_replay"
    assert set(depths) == set(channels(kernel)), (path, depths)
    assert all(isinstance(d, int) and d >= 1 for d in depths.values())
    analysis[config] = depths
    row = run_case(kernel, n, ii, config, program, analysis, False, False, 1800)
    row["external_recommendation_source"] = str(path)
    (directory / config / "result.json").write_text(json.dumps(row, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="+")
    parser.add_argument("--method", choices=["fifoadvisor", "vendor"], required=True)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        list(pool.map(lambda case: replay(case, args.method), args.cases))
