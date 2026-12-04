"""Audit numerical experiments and produce an evidence manifest and CSV.

Only completed results are counted. Implementation status is independent of
RTL simulation status. No timeout/error is counted as a proven deadlock.
"""
import csv
from dataclasses import asdict
import hashlib
import importlib.metadata
import json
import platform
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from run_numerical import ROOT, WORK, extract_reports


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def summarize(directory):
    row = json.loads((directory / "result.json").read_text())
    assert digest(directory / "design.cpp") == row["source_sha256"], directory
    assert digest(directory / "tb.cpp") == row["tb_sha256"], directory
    assert digest(directory / "vitis.log") == row["log_sha256"], directory
    row["reports"] = extract_reports(directory)
    if row.get("automatic_fifo_sizing", False):
        log = (directory / "vitis.log").read_text(errors="replace")
        if "Already tried 10 times to solve deadlock. But failed." in log:
            row["verdict"] = "SIZING_LIMIT"
            row["sizing_limit"] = 10
    report = row["reports"]["cosim"].get("report", "")
    line = next((line for line in report.splitlines() if "|   Verilog|" in line), "")
    fields = [field.strip() for field in line.split("|") if field.strip()]
    if fields and fields[1] == "Pass":
        row["rtl_latency"] = dict(zip(["min", "avg", "max", "interval_min", "interval_avg", "interval_max", "total"],
                                      [int(v) if v != "NA" else None for v in fields[2:]]))
        if row.get("automatic_fifo_sizing", False) and row["exit_code"] == 0:
            row["verdict"] = "PASS"
    if row["verdict"] == "PASS":
        assert fields and fields[1] == "Pass", directory
        assert len(row["numerical_checks"]) >= 2, directory
        assert all("NUMERICAL_PASS" in check for check in row["numerical_checks"]), directory
    row["actual_loop_iis"] = sorted({int(loop["PipelineII"])
        for synth in row["reports"]["synthesis"].values() for loop in synth["loops"]
        if loop.get("PipelineII", "").isdigit()})
    row["max_abs_error"] = max((float(value) for check in row["numerical_checks"]
        for value in re.findall(r"max_abs_error=([0-9.eE+-]+)", check)), default=None)
    route_log = directory / "route_retry.log"
    row["implementation_log"] = str(route_log.relative_to(ROOT)) if route_log.exists() else None
    row["implementation_log_sha256"] = digest(route_log) if route_log.exists() else None
    row["result_source"] = str((directory / "result.json").relative_to(ROOT))
    sol = directory / "proj/sol1"
    report_paths = list((sol / "syn/report").glob("*_csynth.xml"))
    report_paths += list((sol / "sim/report").glob("*.rpt"))
    report_paths += list(sol.glob("impl/**/vivado_impl.xml"))
    row["report_sha256"] = {str(path.relative_to(ROOT)): digest(path) for path in sorted(report_paths)}
    return row


def main():
    rows = [summarize(path.parent) for path in sorted(WORK.glob("*/*/result.json"))]
    folder = Path(__file__).resolve().parent
    metadata = {"toolchain": "Vitis HLS/Vivado 2025.2", "part": "xc7z020-clg400-1",
                "clock_ns": 5.0, "rows": rows,
                "scripts_sha256": {path.name: digest(path) for path in folder.glob("*.py")},
                "core_sha256": {str(path.relative_to(ROOT)): digest(path) for path in (ROOT / "streamguard").rglob("*.py")},
                "frontend_headers_sha256": {str(path.relative_to(ROOT)): digest(path) for path in (ROOT / "streamguard/frontend/include").glob("*.h")},
                "source_analysis": {path.parent.name: json.loads(path.read_text()) for path in WORK.glob("*/analysis.json")},
                "python": platform.python_version(), "platform": platform.platform(),
                "python_packages": {name: importlib.metadata.version(name) for name in ["libclang", "sympy"]},
                "warning": "Dynamic-sizing rows record INITIAL depth pragmas; use vendor_replay for final hardware."}
    (folder / "numerical_results.json").write_text(json.dumps(metadata, indent=2) + "\n")
    with (folder / "numerical_results.csv").open("w", newline="") as stream:
        fields = ["case", "verdict", "depths", "buffer_bits", "actual_loop_iis", "max_abs_error", "latency_min", "interval_avg", "total_cycles", "lut", "ff", "bram", "dsp", "fmax_mhz", "seconds"]
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            data = {key: row[key] for key in fields if key in row}
            if row.get("automatic_fifo_sizing", False):
                data["depths"] = "INITIAL ONLY: " + str(row["depths"])
                data["buffer_bits"] = ""
            latency = row.get("rtl_latency", {})
            data.update(latency_min=latency.get("min"), interval_avg=latency.get("interval_avg"), total_cycles=latency.get("total"))
            impl = row["reports"]["implementation"] or {}
            data.update({key: impl.get(key) for key in ["lut", "ff", "bram", "dsp", "fmax_mhz"]})
            writer.writerow(data)
    print("completed", len(rows), "PASS", sum(r["verdict"] == "PASS" for r in rows),
          "DEADLOCK", sum(r["verdict"] == "DEADLOCK" for r in rows),
          "post-route", sum(r["reports"]["implementation"] is not None for r in rows))


if __name__ == "__main__":
    main()
