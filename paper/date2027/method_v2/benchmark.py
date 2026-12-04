"""Fresh v2 timings; v1 evidence is read-only and remains separately versioned."""
import argparse
import hashlib
import json
import statistics
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "paper/date2027"))
from structural_benchmarks import SPECS
from streamguard.frontend.cpp_frontend import load_program
from streamguard.synth import synthesize
from streamguard.proof import verify_completion


def run(repeats, run_name):
    resource = subprocess.check_output(["clang", "-print-resource-dir"], text=True).strip()
    if not run_name.isidentifier():
        raise ValueError("run name must be an identifier")
    output = ROOT / "hls_work/date2027/method_v2" / run_name
    output.mkdir(parents=True, exist_ok=False)
    shutil.copytree(ROOT / "streamguard", output / "code/streamguard", ignore=shutil.ignore_patterns("__pycache__"))
    hashes = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in sorted((ROOT / "streamguard").rglob("*.py"))}
    for case in SPECS:
        target = output / f"{case}.json"
        if target.exists():
            raise RuntimeError(f"Refusing to overwrite {target}; use a new run directory")
        original = ROOT / "hls_work/date2027/structural" / case
        source = original / "analysis.cpp"
        p = load_program(str(source), top="top", clang_args=["-resource-dir", resource])
        assert not p.notes
        old = json.loads((original / "source.json").read_text())
        rows = {}
        for strategy in ("unit", "doubling"):
            times = []
            for _ in range(repeats):
                start = time.perf_counter()
                result = synthesize(p, growth=strategy)
                times.append(time.perf_counter() - start)
                assert result.check.is_safe
            start = time.perf_counter()
            verified = verify_completion(result.check.certificate.proof, expected_depths=result.depths)
            verification_seconds = time.perf_counter() - start
            rows[strategy] = dict(seconds=times, median_seconds=statistics.median(times),
                                  depths=result.depths, greedy=result.greedy_depths,
                                  growth_iterations=result.iterations, check_calls=result.check_calls,
                                  same_v1_candidate=result.depths == old["candidate"],
                                  same_v1_greedy=result.greedy_depths == old["greedy"],
                                  verification=verified, verification_seconds=verification_seconds)
            (output / f"{case}_{strategy}_proof.json").write_text(json.dumps(result.check.certificate.proof) + "\n")
            print(case, strategy, round(statistics.median(times), 4), "seconds", result.check_calls, "checks", flush=True)
        target.write_text(json.dumps(dict(case=case, core_sha256=hashes,
                                         source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                                         v1_seconds=old["sizing_seconds"], v2=rows), indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--run-name", default="sizing_certified")
    args = parser.parse_args()
    run(args.repeats, args.run_name)
