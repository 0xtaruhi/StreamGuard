"""Audit structural experiments; incomplete study or contradictory data is fatal.

An observed method failure is a valid result, not a reason to drop its row.
Prediction disagreements are recorded, never rounded away or called passes.
"""
import csv
import json
import math
from pathlib import Path
import re
import statistics

from structural_benchmarks import SPECS, design, testbench
from run_structural import ROOT, WORK, sha, save
from collect_numerical import summarize
from streamguard.hls.reports import parse_cosim_log

HERE = Path(__file__).resolve().parent
SEEDS = [7, 19, 42, 73, 101]


def canonical(text):
    return re.sub(r"depth=\d+", "depth=DEPTH", text)


def main():
    cases, hls_rows, checks, faults = [], [], [], []
    evidence = set()
    upstream = ROOT / "hls_work/date2027/deps/fifo-advisor/fifo_advisor"
    installed = ROOT / "hls_work/date2027/ls-env/lib/python3.12/site-packages/fifo_advisor"
    for name in ["opt_env.py", "solvers.py"]:
        assert sha(upstream / name) == sha(installed / name), name
        evidence.update([upstream / name, installed / name])
    old = json.loads((HERE / "numerical_results.json").read_text())
    for key in ["core_sha256", "frontend_headers_sha256"]:
        for name, expected in old[key].items():
            assert sha(ROOT / name) == expected, name
            evidence.add(ROOT / name)
    for case, spec in SPECS.items():
        directory = WORK / case
        source = json.loads((directory / "source.json").read_text()) if (directory / "source.json").exists() else None
        sizing = json.loads((directory / "source_run.json").read_text())
        extended = directory / "source_run_1200s.json"
        extended = json.loads(extended.read_text()) if extended.exists() else None
        if sizing["status"] == "TIMEOUT":
            assert extended is not None, "exploratory run still pending"
        search = json.loads((directory / "search.json").read_text())
        assert search["completed"]
        assert sha(directory / "uniform/design.cpp") == search["source_sha256"]
        assert sha(directory / "uniform/tb.cpp") == search["tb_sha256"]
        diagnostic = json.loads((directory / "diagnostics.json").read_text())
        assert sha(directory / "analysis.cpp") == diagnostic["source_sha256"]
        assert diagnostic["healthy_control_safe"]
        assert len(diagnostic["diagnostics"]) == spec.modules
        for fault in diagnostic["diagnostics"]:
            faults.append(dict(case=case, **fault))
        verification = json.loads((directory / "verification.json").read_text())
        assert sha(directory / "uniform/proj/sol1/trace.pkl") == verification["trace_sha256"]
        by_config = {r["configuration"]: r for r in verification["checks"]}
        hls = {}
        for path in sorted(directory.glob("*/result.json")):
            row = summarize(path.parent)
            config = row["configuration"]
            assert sha(path) == by_config[config]["result_sha256"]
            assert row["source_sha256"] == by_config[config]["source_sha256"]
            assert row["buffer_bits"] == 32*sum(row["depths"].values())
            code = (path.parent / "design.cpp").read_text()
            assert code == design(spec, row["depths"])
            assert canonical(code) == canonical((directory / "analysis.cpp").read_text())
            assert (path.parent / "tb.cpp").read_text() == testbench(spec)
            log = (path.parent / "vitis.log").read_text()
            assert parse_cosim_log(log, timed_out=row["verdict"] == "TIMEOUT").verdict == row["verdict"]
            assert row["numerical_checks"] and all("NUMERICAL_PASS" in s for s in row["numerical_checks"])
            if config.startswith("fa_"):
                assert row["depths"] == search["solvers"][config[3:]]["selected"]["depths"]
            elif config == "r2":
                assert source and row["depths"] == source["r2"]
            elif config == "r2_handshake":
                expected = dict(source["r2"])
                for i, block in enumerate(spec.blocks):
                    expected[f"b{i}"] = max(expected[f"b{i}"], min(spec.n, block+1))
                assert row["depths"] == expected
                row["post_hls_exploratory"] = True
            else:
                expected = {c: 2 if config == "default" else spec.n for c in spec.channels}
                if config == "injected":
                    expected[f"b{spec.modules//2}"] = 2
                assert row["depths"] == expected
            if config == "injected":
                full = sorted(set(re.findall(r"Blocked by full output FIFO 'top\.([^']+)_U'", log)))
                row["rtl_full_channels"] = full
                row["rtl_localizes_injected"] = full == [f"b{spec.modules//2}"]
            impl_path = path.parent / "implementation_result.json"
            if impl_path.exists():
                impl = json.loads(impl_path.read_text())
                assert impl["source_sha256"] == row["source_sha256"]
                assert impl["log_sha256"] == sha(path.parent / "implementation.log")
                assert impl["implementation"] == row["reports"]["implementation"]
                row["implementation_run"] = impl
                evidence.update([impl_path, path.parent / "implementation.log"])
            hls[config] = row
            hls_rows.append(row)
            checks.append(dict(case=case, **by_config[config]))
            evidence.update([path, path.parent / "design.cpp", path.parent / "tb.cpp", path.parent / "run.tcl", path.parent / "vitis.log"])
            evidence.update(ROOT / name for name in row["report_sha256"])
        required = {"uniform", "default", "injected"}
        if source:
            required.add("r2")
        required.update("fa_"+s for s in ["random7", "heuristic", "sa"] if search["solvers"][s]["selected"])
        if case in ["bank_k4_n64", "bank_k8_n64"]:
            required.add("r2_handshake")
        assert required <= set(hls), (case, required-set(hls))
        random = []
        for seed in SEEDS:
            run = search["solvers"][f"random{seed}"]
            assert run["status"] == "COMPLETE" and run["samples"] == 1000
            assert run["feasible_samples"] == sum(not r["deadlock"] for r in run["evaluations"])
            feasible = [r for r in run["evaluations"] if not r["deadlock"]]
            expected = min(feasible, key=lambda r: (r["latency"], r["buffer_bits"])) if feasible else None
            assert run["selected"] == expected
            random.append(dict(seed=seed, samples=run["samples"], feasible=run["feasible_samples"], seconds=run["seconds"],
                               unique=len({tuple(sorted(r["depths"].items())) for r in run["evaluations"]}), selected=run["selected"]))
        csynth = re.search(r"Finished Command csynth_design Elapsed time: (\d+):(\d+):(\d+)", (directory / "uniform/vitis.log").read_text())
        assert csynth
        times = list(map(int, csynth.groups()))
        cases.append(dict(case=case, channels=len(spec.channels), actors=3*spec.modules+2, source=source,
                          sizing_run=sizing, exploratory_sizing_run=extended, diagnostics=diagnostic,
                          search_space=math.prod(len(v) for v in search["design_space"].values()),
                          random=random, solvers={s: {k: v for k, v in r.items() if k != "evaluations"} for s,r in search["solvers"].items()},
                          cold_trace_seconds=search["cold_trace_seconds"], hls_synthesis_seconds=3600*times[0]+60*times[1]+times[2],
                          hls=hls))
        evidence.update(directory.glob("*.json"))
        evidence.update(directory.glob("source*.log"))
        evidence.add(directory / "analysis.cpp")
        evidence.add(directory / "uniform/proj/sol1/trace.pkl")
        evidence.update((directory / "uniform/proj/sol1/.autopilot/db").glob("*.sched.adb"))
    # v3 only extends name normalization; event semantics stay frozen.
    v2, v3 = [ROOT / f"hls_work/date2027/compat_v{i}/lightningsim" for i in [2, 3]]
    assert sha(v2 / "trace_file.py") == sha(v3 / "trace_file.py")
    assert (v2 / "model/function.py").read_text().replace('{"read", "write"}', '{"read", "write", "join"}') == (v3 / "model/function.py").read_text()
    for folder in [v2, v3]:
        evidence.update([folder / "trace_file.py", folder / "model/function.py"])
    output = dict(cases=cases, rtl_configurations=len(hls_rows), verdicts={v: sum(r["verdict"] == v for r in hls_rows) for v in sorted({r["verdict"] for r in hls_rows})},
                  post_route_runs=sum("implementation_run" in r for r in hls_rows),
                  search_runs=7*len(cases), random_samples=5000*len(cases),
                  diagnostics_correct=sum(r["correct"] for r in faults), diagnostics_total=len(faults), healthy_controls=len(cases),
                  rtl_injected_localized=sum(r.get("rtl_localizes_injected", False) for r in hls_rows),
                  prediction_checks=checks, prediction_agreements=sum(r["agrees"] for r in checks),
                  evidence_sha256={str(p.relative_to(ROOT)): sha(p) for p in sorted(evidence)},
                  scripts_sha256={p.name: sha(p) for p in HERE.glob("*structural*.py")},
                  limitations="Parameterized arithmetic stress tests, one input vector/case. Pre-HLS and post-HLS repairs kept separate. Wall times under concurrent jobs are not controlled speedups.")
    save(HERE / "structural_results.json", output)
    columns = ["case", "configuration", "verdict", "buffer_bits", "rtl_cycles", "lut", "ff", "bram", "dsp", "fmax_mhz"]
    with (HERE / "structural_results.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for row in hls_rows:
            impl = row["reports"]["implementation"] or {}
            writer.writerow({**{k: row[k] for k in columns[:4]}, "rtl_cycles": row.get("rtl_latency", {}).get("min"), **{k: impl.get(k) for k in columns[5:]}})
    report = ["# Structural stress-test results", "", output["limitations"], "",
              f"RTL: {len(hls_rows)} configurations; {output['verdicts']}. Routed: {output['post_route_runs']}. "
              f"Prediction agreement: {output['prediction_agreements']}/{len(checks)}.", "",
              f"Seeded source fault localization: {output['diagnostics_correct']}/{len(faults)}; {len(cases)} healthy controls. "
              f"RTL-checked injected sites localized: {output['rtl_injected_localized']}/{len(cases)}.", "",
              "## Capacity and latency", "", "Each cell is source FIFO bits / actual RTL cycles. DL remains a failure. — means no selected point or unavailable source result.", "",
              "| Network | FIFOs | Uniform | R2 | FA random (seed 7) | FA heuristic | FA annealing | Post-HLS repair |",
              "|---|---:|---:|---:|---:|---:|---:|---:|"]
    def cell(row):
        if row is None:
            return "—"
        return f"{row['buffer_bits']} / {row.get('rtl_latency', {}).get('min', row['verdict'])}"
    for row in cases:
        report.append("| " + " | ".join([row["case"], str(row["channels"])] + [cell(row["hls"].get(k)) for k in ["uniform", "r2", "fa_random7", "fa_heuristic", "fa_sa", "r2_handshake"]]) + " |")
    report += ["", "## Cost and search coverage", "", "Source times are one observed run (under overlapping jobs), not speedup claims. Extended runs do not erase the original 180 s timeout. Search times exclude JSON serialization.", "",
               "| Network | Source 180 s result | Completed sizing s | HLS s | Cold trace s | Random median s | Discrete space | Feasible samples / 1000 (five seeds) |",
               "|---|---|---:|---:|---:|---:|---:|---|"]
    for row in cases:
        seconds = f"{row['source']['sizing_seconds']:.3f}" if row["source"] else "—"
        report.append("| " + " | ".join([row["case"], row["sizing_run"]["status"], seconds, str(row["hls_synthesis_seconds"]), f"{row['cold_trace_seconds']:.3f}", f"{statistics.median(r['seconds'] for r in row['random']):.3f}", str(row["search_space"]), ", ".join(str(r["feasible"]) for r in row["random"])]) + " |")
    report += ["", "## Routed implementations", "", "BRAM means 18-Kib blocks. Source FIFO bits are not total circuit memory or a physical-area estimate.", "",
               "| Network / configuration | LUT | FF | BRAM18 | DSP | Fmax MHz | Met 5 ns |", "|---|---:|---:|---:|---:|---:|---|"]
    for row in hls_rows:
        impl = row["reports"]["implementation"]
        if impl:
            report.append("| " + " | ".join([row["case"]+" / "+row["configuration"]] + [str(impl.get(k)) for k in ["lut", "ff", "bram", "dsp", "fmax_mhz", "timing_met"]]) + " |")
    (HERE / "STRUCTURAL_RESULTS.md").write_text("\n".join(report)+"\n")
    latex = [r"\begin{table*}[t]", r"\centering", r"\caption{Arithmetic structure stress tests: source FIFO bits / measured single-call RTL cycles. All three FIFOAdvisor (FA) solvers are replayed; random uses seed 7. R2 is pre-HLS, DL is deadlock, and --- means no feasible random sample. Repairs in the text are post-HLS, not R2 successes.}", r"\label{tab:structural}", r"\small", r"\setlength{\tabcolsep}{5pt}", r"\begin{tabular}{@{}lr rrrr@{}}", r"\toprule", r"Network & FIFOs & R2 & FA random & FA heuristic & FA annealing\\", r"\midrule"]
    for row in cases:
        label = ("Cascade" if row["case"].startswith("cascade") else "Bank") + " " + row["case"].split("_")[1][1:]
        cells = [cell(row["hls"].get(k)).replace("DEADLOCK", "DL").replace("—", "---") for k in ["r2", "fa_random7", "fa_heuristic", "fa_sa"]]
        latex.append(" & ".join([label, str(row["channels"])] + cells)+r"\\")
    latex += [r"\bottomrule", r"\end{tabular}", r"\end{table*}"]
    (HERE / "structural_table.tex").write_text("\n".join(latex)+"\n")
    print({k: v for k, v in output.items() if k not in ["cases", "prediction_checks", "evidence_sha256", "scripts_sha256"]})


if __name__ == "__main__":
    main()
