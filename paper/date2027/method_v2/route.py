"""Route already co-simulated v2 candidates, preserving their original logs."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import json
import subprocess
import time

from hardware import ROOT, extract_reports, sha


def run(case, tag):
    directory = ROOT / "hls_work/date2027/method_v2/hardware" / case / tag
    original = json.loads((directory / "result.json").read_text())
    assert original["verdict"] == "PASS"
    assert sha(directory / "design.cpp") == original["files_sha256"]["design.cpp"]
    tcl = directory / "route_only.tcl"
    with tcl.open("x") as stream:
        stream.write("open_project proj\nopen_solution sol1\nexport_design -flow impl -rtl verilog\nexit\n")
    command = ["bash", "-lc", "source /etc/profile.d/zz-tools-lmod.sh\nmodule load vivado/2025.2\n"
               "export LD_PRELOAD=/usr/lib/x86_64-linux-gnu/libudev.so.1\nexec vitis-run --mode hls --tcl route_only.tcl"]
    print("ROUTE START", case, tag, flush=True)
    start = time.perf_counter()
    with (directory / "route_only.log").open("x") as log:
        process = subprocess.run(command, cwd=directory, stdout=log, stderr=subprocess.STDOUT, timeout=2400)
    row = dict(case=case, tag=tag, exit_code=process.returncode, seconds=time.perf_counter() - start,
               original_result_sha256=sha(directory / "result.json"),
               log_sha256=sha(directory / "route_only.log"), reports=extract_reports(directory))
    with (directory / "route_result.json").open("x") as stream:
        json.dump(row, stream, indent=2)
    print("ROUTE DONE", case, row["exit_code"], row["reports"]["implementation"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", nargs="+", default=["cascade_k4_n64", "bank_k4_n64"])
    parser.add_argument("--tag", default="frp_targeted_doubling_v8")
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda case: run(case, args.tag), args.cases))
