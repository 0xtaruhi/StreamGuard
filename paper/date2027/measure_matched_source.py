"""Serial source-only timings; independently repeat extraction and full sizing."""
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from streamguard.frontend.cpp_frontend import load_program
from streamguard.synth import synthesize
from run_matched_baseline import CASES, WORK, digest


def main():
    output = Path(__file__).with_name("matched_source_timings.json")
    assert not output.exists(), "Preserve existing measurements"
    resource = subprocess.check_output(["clang", "-print-resource-dir"], text=True).strip()
    rows = []
    for case in CASES:
        source = WORK / case / "analysis.cpp"
        runs = []
        for repeat in range(3):
            start = time.perf_counter()
            program = load_program(str(source), top="top", clang_args=["-resource-dir", resource])
            extraction = time.perf_counter() - start
            start = time.perf_counter()
            result = synthesize(program)
            sizing = time.perf_counter() - start
            assert result.check.is_safe and not result.check.parametric and not program.notes
            runs.append(dict(repeat=repeat, extraction_seconds=extraction, sizing_seconds=sizing,
                             total_seconds=extraction+sizing))
        row = dict(case=case, source_sha256=digest(source), runs=runs,
                   median_total_seconds=statistics.median(r["total_seconds"] for r in runs),
                   candidate=result.robust_depths, candidate2={c: max(2, d) for c, d in result.robust_depths.items()})
        rows.append(row)
        print(case, row["median_total_seconds"], flush=True)
    output.write_text(json.dumps(dict(repeats=3, execution="serial source runs on shared host", rows=rows), indent=2)+"\n")


if __name__ == "__main__":
    main()
