"""Run opt-in legacy HLS tests plus slow model cases, retaining individual logs."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "hls_work/date2027/optional_tests"
NAMES = [
    "test_softmax_robust_passes_cosim",
    "test_softmax_greedy_deadlocks_in_rtl",
    "test_softmax_shallow_deadlocks",
    "test_linear_pipeline_passes_cosim",
    "test_wide_softmax_robust_saves_bram_vs_global",
    "test_wide_softmax_impl_reports_fmax",
]


def run(selector):
    name = selector.split("::")[-1].replace(".py", "").replace("/", "_")
    output = WORK / (name + ".json")
    if output.exists():
        return json.loads(output.read_text())
    temporary = tempfile.mkdtemp(prefix=name + "_", dir=WORK)
    log = WORK / (name + ".log")
    start = time.perf_counter()
    with log.open("w") as stream:
        args = [str(ROOT / ".venv/bin/python"), "-m", "pytest", "-q", selector, "--basetemp", temporary]
        command = "source /etc/profile.d/zz-tools-lmod.sh\nmodule load vivado/2025.2\nexport LD_PRELOAD=/usr/lib/x86_64-linux-gnu/libudev.so.1\nexec " + shlex.join(args)
        result = subprocess.run(["bash", "-lc", command], cwd=ROOT, stdout=stream,
                                stderr=subprocess.STDOUT, timeout=2200)
    expected = 4 if selector == "tests/test_eval_benchmarks.py" else 1
    passed = re.search(r"\b(\d+) passed\b", log.read_text())
    count = int(passed[1]) if passed else 0
    row = dict(selector=selector, exit_code=result.returncode, seconds=time.perf_counter()-start,
               log=str(log.relative_to(ROOT)), work=temporary, passed=count, expected=expected)
    output.write_text(json.dumps(row, indent=2) + "\n")
    print(row, flush=True)
    return row


if __name__ == "__main__":
    WORK.mkdir(parents=True, exist_ok=True)
    os.environ.update(STREAMGUARD_HLS="1", SG_SLOW="1")
    selectors = ["tests/test_hls_cosim.py::" + name for name in NAMES]
    selectors.append("tests/test_eval_benchmarks.py")
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(run, selectors))
    (Path(__file__).parent / "optional_test_results.json").write_text(json.dumps(rows, indent=2) + "\n")
    assert all(row["exit_code"] == 0 for row in rows), rows
    for row in rows:
        expected = 4 if row["selector"] == "tests/test_eval_benchmarks.py" else 1
        assert re.search(rf"\b{expected} passed\b", (ROOT / row["log"]).read_text()), row
