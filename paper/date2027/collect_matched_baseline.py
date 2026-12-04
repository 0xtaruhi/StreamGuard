"""Validate matched prediction/RTL evidence and render comparison tables."""
import csv
import json
from pathlib import Path
import re
import statistics

from collect_numerical import summarize
from run_matched_baseline import CASES, SEEDS, WORK, ROOT, digest

HERE = Path(__file__).resolve().parent


def synthesis_seconds(path):
    match = re.search(r"Finished Command csynth_design Elapsed time: (\d+):(\d+):(\d+)", path.read_text())
    assert match, path
    h, m, s = map(int, match.groups())
    return 3600*h+60*m+s


def main():
    timing = {r["case"]: r for r in json.loads((HERE / "matched_source_timings.json").read_text())["rows"]}
    rows, validations = [], []
    for case in CASES:
        directory = WORK / case
        searches = [json.loads((directory / f"fifoadvisor_v2_seed{seed}.json").read_text()) for seed in SEEDS]
        first = searches[0]
        assert all(s["samples"] == 1000 for s in searches)
        cli = json.loads((directory / "fifoadvisor_v2_upstream_cli_seed7.json").read_text())
        assert len(cli["evaluations"]) == len(first["evaluations"]) == 1000
        for native, api in zip(cli["evaluations"], first["evaluations"], strict=True):
            for key in ["fifo_sizes", "deadlock", "latency", "bram_usage_total"]:
                assert native[key] == api[key], (case, key)
        for name, expected in first["upstream_sha256"].items():
            upstream = ROOT / "hls_work/date2027/deps/fifo-advisor/fifo_advisor" / name
            assert digest(upstream) == expected, upstream
        reference = directory / "baseline_v2_uniform"
        seed_vectors = {tuple(sorted(s["selected"]["depths"].items())) for s in searches}
        hls = {config: summarize(directory / f"baseline_v2_{config}") for config in ["uniform", "r2", "fifoadvisor"]}
        source = re.sub(r"depth=\d+", "depth=DEPTH", (reference / "design.cpp").read_text())
        for config, report in hls.items():
            folder = directory / f"baseline_v2_{config}"
            assert re.sub(r"depth=\d+", "depth=DEPTH", (folder / "design.cpp").read_text()) == source
            assert report["tb_sha256"] == first["fingerprints"]["tb"]
            assert report["verdict"] == "PASS"
            assert report["rtl_latency"]["min"] == report["rtl_latency"]["max"]
            prediction = first["selected"] if config == "fifoadvisor" else first["config_evaluations"]["candidate2" if config == "r2" else config]
            assert prediction["depths"] == report["depths"]
            validations.append(dict(case=report["case"], predicted=prediction["latency"], rtl=report["rtl_latency"]["min"],
                                    agrees=prediction["latency"] == report["rtl_latency"]["min"]))
        assert hls["fifoadvisor"]["depths"] == first["selected"]["depths"]
        legacy = ["default", "greedy", "candidate", "uniform", "candidate2"] if case.endswith("ii1") else ["candidate2", "uniform"]
        for config in legacy:
            folder = directory / config
            if not (folder / "result.json").exists():
                continue
            report = summarize(folder)
            prediction = first["config_evaluations"][config]
            expected = "DEADLOCK" if prediction["deadlock"] else "PASS"
            agrees = report["verdict"] == expected
            if expected == "PASS":
                agrees = agrees and prediction["latency"] == report["rtl_latency"]["min"]
            validations.append(dict(case=report["case"], predicted=prediction["latency"] if expected == "PASS" else "DEADLOCK",
                                    rtl=report["rtl_latency"]["min"] if report["verdict"] == "PASS" else report["verdict"],
                                    agrees=agrees, note="legacy eight-call run: compare first-transaction latency"))
        count = 1
        for depths in first["design_space"].values():
            count *= len(depths)
        coverage = [len({tuple(sorted(point["depths"].items())) for point in s["evaluations"]}) for s in searches]
        assert all(covered == count for covered in coverage)
        row = dict(case=case, n=hls["r2"]["n"], kernel=hls["r2"]["kernel"], ii=hls["r2"]["requested_ii"],
                   r2_bits=hls["r2"]["buffer_bits"], fa_bits=hls["fifoadvisor"]["buffer_bits"],
                   uniform_bits=hls["uniform"]["buffer_bits"], r2_cycles=hls["r2"]["rtl_latency"]["min"],
                   fa_cycles=hls["fifoadvisor"]["rtl_latency"]["min"], uniform_cycles=hls["uniform"]["rtl_latency"]["min"],
                   source_seconds=timing[case]["median_total_seconds"],
                   hls_synthesis_seconds=synthesis_seconds(reference / "vitis.log"),
                   cold_trace_seconds=first["cold_trace_seconds"],
                   search_seconds=[s["search_seconds"] for s in searches],
                   median_search_seconds=statistics.median(s["search_seconds"] for s in searches),
                   design_space_points=count, unique_covered_per_seed=coverage, selected_vectors=len(seed_vectors),
                   hls_results=hls, predictions=first["config_evaluations"], seeds=SEEDS)
        rows.append(row)
    # Held-out pipeline settings: these II=4 traces were not used for the
    # launch correction or the six-case optimizer study. The original
    # eight-call traces are intentionally checked only for the first call.
    for kernel in ["softmax", "layernorm"]:
        for n in [32, 128]:
            case = f"{kernel}_n{n}_ii4"
            path = WORK / case / "lightningsim_candidate_launch_v2.json"
            diagnostic = json.loads(path.read_text())
            for config in ["default", "greedy", "candidate", "uniform"]:
                report = summarize(WORK / case / config)
                pred = diagnostic["configurations"][config]
                predicted = "DEADLOCK" if pred["deadlock"] else pred["module"]["end"]
                rtl = report["verdict"] if report["verdict"] != "PASS" else report["rtl_latency"]["min"]
                validations.append(dict(case=report["case"], predicted=predicted, rtl=rtl,
                                        agrees=predicted == rtl, note="held-out II=4 first-transaction check"))
    assert all(v["agrees"] for v in validations), [v for v in validations if not v["agrees"]]
    for row in rows:
        if row["ii"] == 16:
            impl = row["hls_results"]["fifoadvisor"]["reports"]["implementation"]
            assert impl and impl["timing_met"], row["case"]
    files = list(WORK.glob("*/fifoadvisor_v2_seed*.json")) + list(WORK.glob("*/lightningsim_uniform_launch_v2.*"))
    files += list(WORK.glob("*_ii4/lightningsim_candidate_launch_v2.*"))
    files += list(WORK.glob("*/fifoadvisor_v2_upstream_cli_seed7.*"))
    for case in CASES:
        solution = WORK / case / "baseline_v2_uniform/proj/sol1"
        files += list((solution / ".autopilot/db").glob("*.sched.adb"))
    files += [ROOT / "hls_work/date2027/compat_v2/lightningsim/trace_file.py",
              HERE / "test_lightningsim_launch.py"]
    output = dict(rows=rows, prediction_rtl_checks=validations, prediction_rtl_agreements=len(validations),
                  search_runs=len(rows)*len(SEEDS), sampled_points=len(rows)*len(SEEDS)*1000,
                  fresh_rtl_projects=len(rows)*3, fresh_routed_projects=2,
                  independent_core_launch_checks=7,
                  upstream_cli_replays=6, upstream_cli_api_equal_points=6000,
                  source_files_sha256={str(p.relative_to(ROOT)): digest(p) for p in files},
                  scripts_sha256={p.name: digest(p) for p in HERE.glob("*matched*.py")},
                  interpretation="FIFOAdvisor optimizer unchanged; local LightningSim width and registered-launch patches disclosed. No global optimality or arbitrary-RTL guarantee.")
    (HERE / "matched_baseline_results.json").write_text(json.dumps(output, indent=2)+"\n")
    columns = ["case", "r2_bits", "fa_bits", "uniform_bits", "r2_cycles", "fa_cycles", "uniform_cycles", "source_seconds",
               "hls_synthesis_seconds", "cold_trace_seconds", "median_search_seconds", "design_space_points", "selected_vectors"]
    with (HERE / "matched_baseline_results.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows({k: row[k] for k in columns} for row in rows)
    latex = [r"\begin{table}[t]", r"\centering", r"\caption{Matched single-call RTL results. R2 uses a depth floor of two; FA uses FIFOAdvisor with the disclosed LightningSim adapter.}",
             r"\label{tab:matched}", r"\small", r"\setlength{\tabcolsep}{3pt}", r"\begin{tabular}{@{}lrr rr rr@{}}", r"\toprule",
             r" & & & \multicolumn{2}{c}{FIFO bits} & \multicolumn{2}{c}{RTL cycles}\\",
             r"Kernel & $N$ & II & R2 & FA & R2 & FA\\", r"\midrule"]
    for row in rows:
        latex.append(" & ".join(map(str, ["Softmax" if row["kernel"] == "softmax" else "Layer norm.", row["n"], row["ii"],
                                              row["r2_bits"], row["fa_bits"], row["r2_cycles"], row["fa_cycles"]]))+r"\\")
    latex += [r"\bottomrule", r"\end{tabular}", r"\end{table}"]
    (HERE / "matched_baseline.tex").write_text("\n".join(latex)+"\n")
    print("Validated", len(rows), "cases;", len(validations), "prediction/RTL checks;", output["sampled_points"], "sampled points")
    for row in rows:
        print({k: row[k] for k in columns})


if __name__ == "__main__":
    main()
