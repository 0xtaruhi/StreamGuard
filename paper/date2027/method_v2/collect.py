"""Audit v2 evidence without relabeling or modifying any v1 experiment."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "paper/date2027"))
from structural_benchmarks import SPECS
from streamguard.proof import verify_completion

WORK = ROOT / "hls_work/date2027/method_v2"
OUT = ROOT / "paper/date2027/method_v2"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def collect(require_complete=False):
    frozen = json.loads((WORK / "baseline/manifest.json").read_text())
    assert all(sha(WORK / "baseline" / p) == h for p, h in frozen.items())
    sizing = {}
    for case in SPECS:
        row = json.loads((WORK / "sizing_release" / f"{case}.json").read_text())
        for name, digest in row["core_sha256"].items():
            assert sha(ROOT / name) == digest, f"current code differs from measured code: {name}"
            assert sha(WORK / "sizing_release/code" / name) == digest
        for mode in ["unit", "doubling"]:
            proof = json.loads((WORK / "sizing_release" / f"{case}_{mode}_proof.json").read_text())
            assert verify_completion(proof, expected_depths=row["v2"][mode]["depths"])["valid"]
        assert row["v2"]["unit"]["same_v1_candidate"] and row["v2"]["unit"]["same_v1_greedy"]
        sizing[case] = row
    hardware, routes = [], []
    for path in sorted((WORK / "hardware").glob("*/*/result.json")):
        row = json.loads(path.read_text())
        for name, digest in row["files_sha256"].items():
            assert sha(path.parent / name) == digest
        report = row["reports"]["cosim"].get("report", "")
        match = re.search(r"\|\s*Verilog\|\s*(Pass|Fail)\|\s*(\d+)\|\s*(\d+)\|\s*(\d+)\|\s*(NA|\d+)\|\s*(NA|\d+)\|\s*(NA|\d+)\|\s*(\d+)\|", report)
        numerical_fail = any("NUMERICAL_FAIL" in line for line in row["numerical_checks"])
        outcome = "NUMERICAL_MISMATCH" if numerical_fail else row["verdict"]
        if outcome == "PASS":
            assert row["exit_code"] == 0 and match and match[1] == "Pass"
            assert len(row["numerical_checks"]) == 3 * row.get("vectors", 1)
        metrics = dict(zip(["latency_min", "latency_avg", "latency_max", "interval_min", "interval_avg", "interval_max", "total_cycles"],
                           [None if x == "NA" else int(x) for x in match.groups()[1:]])) if match else {}
        item = dict(case=row["case"], tag=path.parent.name, outcome=outcome, buffer_bits=row["buffer_bits"],
                    vectors=row.get("vectors", 1), edits=row["source_edits"], depths=row["depths"],
                    metrics=metrics, result_sha256=sha(path), result_path=str(path.relative_to(ROOT)))
        hardware.append(item)
        route = path.parent / "route_result.json"
        if route.exists():
            routed = json.loads(route.read_text())
            assert routed["original_result_sha256"] == sha(path)
            assert routed["log_sha256"] == sha(path.parent / "route_only.log")
            assert outcome == "PASS" and routed["exit_code"] == 0 and routed["reports"]["implementation"]
            routes.append(dict(case=row["case"], tag=path.parent.name,
                               implementation=routed["reports"]["implementation"], result_sha256=sha(route)))
    index = {(row["case"], row["tag"]): row for row in hardware}
    required = [(c, t) for c in SPECS for t in ["phase_barrier_doubling_v8", "default_uniform_v8",
                                                "phase_barrier_uniform_v8", "default_doubling_v8"]]
    pending = [f"{c}/{t}" for c, t in required if (c, t) not in index]
    if require_complete:
        assert not pending, pending
        assert all(index[c, "phase_barrier_doubling_v8"]["outcome"] == "PASS" for c in SPECS)
        assert all(index[c, t]["outcome"] == "PASS" for c in SPECS
                   for t in ["default_uniform_v8", "phase_barrier_uniform_v8"])
        for c in ["cascade_k4_n64", "bank_k4_n64"]:
            assert any(r["case"] == c and r["tag"] == "phase_barrier_doubling_v8" for r in routes)
            # Older uniform route is reusable only for byte-identical synthesis source.
            old_source = ROOT / "hls_work/date2027/structural" / c / "uniform/design.cpp"
            assert sha(old_source) == sha(WORK / "hardware" / c / "default_uniform_v8/design.cpp")
    page_info = subprocess.check_output(["pdfinfo", str(ROOT / "paper/date2027/main.pdf")], text=True)
    pages = int(re.search(r"Pages:\s+(\d+)", page_info)[1])
    aux = (ROOT / "paper/date2027/main.aux").read_text()
    body = int(re.search(r"newlabel\{sec:body_end\}\{\{[^}]+\}\{(\d+)\}", aux)[1])
    if require_complete:
        assert pages <= 7 and body <= 6
        references = subprocess.check_output(["pdftotext", "-f", "7", "-l", "7", str(ROOT / "paper/date2027/main.pdf"), "-"], text=True)
        assert references.strip().startswith("R EFERENCES")
        assert "C ONCLUSION" not in references and "TABLE" not in references
        log = (ROOT / "paper/date2027/main.log").read_text()
        assert "Overfull" not in log and "undefined" not in log.lower()
        tests = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=ROOT, text=True, capture_output=True)
        assert tests.returncode == 0, tests.stdout + tests.stderr
        test_result = tests.stdout.strip().splitlines()[-1]
    else:
        test_result = "not rerun in this partial audit"
    data = dict(baseline_files_verified=len(frozen), sizing=sizing, hardware=hardware, routes=routes,
                pending=pending, pages=pages, body_end=body,
                pdf_sha256=sha(ROOT / "paper/date2027/main.pdf"), complete=require_complete,
                tests=test_result)
    (OUT / "results.json").write_text(json.dumps(data, indent=2) + "\n")
    lines = ["# V2 results", "", "Raw evidence and failed variants are preserved. Historical v1 wall times are not controlled speedup measurements.", "",
             "| Network | FIFOs | Full sizing, unit / doubling (s) | FIFO bits, new / uniform | Eight-call cycles, new / uniform |",
             "|---|---:|---:|---:|---:|"]
    for case, spec in SPECS.items():
        s = sizing[case]["v2"]
        new, uniform = index.get((case, "phase_barrier_doubling_v8")), index.get((case, "default_uniform_v8"))
        bits = f"{new['buffer_bits']} / {uniform['buffer_bits']}" if new and uniform else "pending"
        cycles = f"{new['metrics'].get('total_cycles')} / {uniform['metrics'].get('total_cycles')}" if new and uniform else "pending"
        lines.append(f"| {case} | {len(spec.channels)} | {s['unit']['median_seconds']:.3f} / {s['doubling']['median_seconds']:.3f} | {bits} | {cycles} |")
    lines += ["", "New = doubling depths with source-targeted phase barriers; uniform = original pipeline directives, depth 64.",
              "The 2×2 ablation retains uniform+barrier and new-depth+original-directive controls separately in results.json.",
              "FIFO bits are not post-route resources, and eight-call cycles are not a steady-state throughput proof.",
              "", "## 2×2 ablation: total cycles for eight invocations", "",
              "| Network | Original schedule + uniform | Original schedule + new depths | Barrier + uniform | Barrier + new depths |",
              "|---|---:|---:|---:|---:|"]
    for case in SPECS:
        cells = []
        for tag in ["default_uniform_v8", "default_doubling_v8", "phase_barrier_uniform_v8", "phase_barrier_doubling_v8"]:
            row = index.get((case, tag))
            cells.append("pending" if row is None else str(row["metrics"].get("total_cycles")) if row["outcome"] == "PASS" else row["outcome"])
        lines.append("| " + " | ".join([case] + cells) + " |")
    lines += ["", "The cycle improvement largely comes from changed HLS scheduling, not capacity reduction alone.",
              "Achieved inner-loop II can change from 16 to 13 despite preserving the requested II=16 pragma.",
              "", "## All hardware outcomes", ""]
    lines += [f"- {r['case']}/{r['tag']}: {r['outcome']}." for r in hardware]
    lines += ["", "## Post-route results", "", json.dumps(routes, indent=2), "",
              f"Pending required runs: {len(pending)}. PDF: {pages} pages, body ends on {body}.",
              "", "Remaining research obligation: automatic source/schedule-to-RTL refinement, not resolved by passing co-simulation."]
    (OUT / "RESULTS.md").write_text("\n".join(lines) + "\n")
    print(json.dumps(dict(hardware_runs=len(hardware), routes=len(routes), pending=pending, pages=pages, body_end=body), indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--require-complete", action="store_true")
    collect(parser.parse_args().require_complete)
