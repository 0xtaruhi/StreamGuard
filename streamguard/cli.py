"""StreamGuard command-line interface.

    python -m streamguard.cli analyze DESIGN.yaml [options]

Loads a design, reports the as-written deadlock verdict, synthesizes near-minimal
FPGA-cost-aware FIFO depths with a no-deadlock certificate, and prints repair
suggestions.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import List

from . import report
from .checker import eager_check, exhaustive_check, resolve_caps
from .frontend import load_program
from .ir import ProgramError
from .repair import advise
from .synth import STATUS_SAFE, synthesize


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="streamguard",
        description="Compile-time deadlock avoidance and FIFO-depth synthesis "
        "for FPGA streaming dataflow accelerators.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    pa = sub.add_parser("analyze", help="analyze a design (YAML IR or HLS C++)")
    pa.add_argument("design", help="path to a YAML IR (.yaml) or HLS C++ (.cpp) design")
    pa.add_argument(
        "--top",
        help="(C++) name of the #pragma HLS dataflow top function",
    )
    pa.add_argument(
        "-I",
        "--include",
        action="append",
        default=[],
        metavar="DIR",
        dest="include_dirs",
        help="(C++) add an include directory, repeatable "
        "(e.g. -I /tools/Xilinx/2025.2/Vitis/include for HLS-accurate headers)",
    )
    pa.add_argument(
        "--clang-arg",
        action="append",
        default=[],
        metavar="ARG",
        help="(C++) extra raw clang argument, repeatable. Use the '=' form for "
        "values starting with '-', e.g. --clang-arg=-std=c++17",
    )
    pa.add_argument(
        "--kind",
        choices=["finite", "periodic"],
        default="finite",
        help="(C++) actor kind for extracted stages (default finite = one "
        "dataflow-region invocation)",
    )
    pa.add_argument(
        "--default-depth",
        type=int,
        default=2,
        help="FIFO depth assumed for channels without an explicit depth "
        "(default 2, matching Vitis HLS's small default)",
    )
    pa.add_argument(
        "--exhaustive",
        action="store_true",
        help="use exhaustive interleaving search (validates schedule-independence "
        "and cross-checks synthesized depths)",
    )
    pa.add_argument(
        "--mode",
        choices=["robust", "greedy"],
        default="robust",
        help="robust: atomic candidate with ASAP reference peaks; greedy: "
        "coordinatewise atomic minimum. Neither proves arbitrary RTL safety.",
    )
    pa.add_argument("--growth", choices=["unit", "doubling"], default="unit",
                    help="capacity growth strategy (both use final coordinate minimization)")
    pa.add_argument("--json", metavar="FILE", help="write structured results as JSON")
    pa.add_argument("--no-color", action="store_true", help="disable ANSI colors")
    pa.set_defaults(func=_cmd_analyze)

    _add_validate_parser(sub)
    pc = sub.add_parser("verify-certificate", help="independently replay a finite completion proof")
    pc.add_argument("certificate", help="proof JSON, or analyze --json result")
    pc.add_argument("--model-sha256", help="expected hash from a separately trusted model")
    pc.set_defaults(func=_cmd_verify_certificate)
    pg = sub.add_parser("analyze-handshakes", help="size an explicit finite handshake contract (not automatically extracted RTL)")
    pg.add_argument("model", help="finite-spsc-prestate-groups-v1 model JSON")
    pg.add_argument("--floor", type=int, default=1)
    pg.add_argument("--json", metavar="FILE")
    pg.set_defaults(func=_cmd_handshakes)
    pr = sub.add_parser("suggest-pipeline-repairs", help="locate nested reduction read-ahead risks; emit optional FRP candidate")
    pr.add_argument("design")
    pr.add_argument("--top")
    pr.add_argument("--clang-arg", action="append", default=[])
    pr.add_argument("--output", help="new C++ candidate file; input is never overwritten")
    pr.add_argument("--policy", choices=["frp", "phase_barrier"], default="phase_barrier")
    pr.set_defaults(func=_cmd_pipeline_repairs)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ProgramError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _cmd_analyze(args: argparse.Namespace) -> int:
    clang_args = list(args.clang_arg)
    for inc in args.include_dirs:
        clang_args += ["-I", inc]
    program = load_program(
        args.design,
        top=args.top,
        clang_args=clang_args,
        kind=args.kind,
    )

    if program.notes:
        print("frontend notes:", file=sys.stderr)
        for n in program.notes:
            print(f"  - {n}", file=sys.stderr)

    caps = resolve_caps(program, default_depth=args.default_depth)
    check = (
        exhaustive_check(program, caps) if args.exhaustive else eager_check(program, caps)
    )

    synth = synthesize(program, mode=args.mode, growth=args.growth)

    # Optional cross-validation of the synthesized depths with exhaustive search.
    if args.exhaustive and synth.status == STATUS_SAFE:
        cross = exhaustive_check(program, synth.depths)
        if not cross.is_safe:  # pragma: no cover - should never happen
            print(
                "warning: exhaustive check disagrees with synthesized depths!",
                file=sys.stderr,
            )

    suggestions = advise(program, synth)

    if args.json:
        data = report.result_to_dict(program, check, synth, suggestions)
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        print(f"wrote {args.json}")

    color = sys.stdout.isatty() and not args.no_color
    print(report.render_text(program, check, synth, suggestions, color=color))

    # Exit code: 0 if a deadlock-free configuration exists, 1 otherwise.
    return 0 if synth.status == STATUS_SAFE else 1


def _cmd_verify_certificate(args):
    from .proof import InvalidProof, verify_completion
    try:
        with open(args.certificate, encoding="utf-8") as stream:
            data = json.load(stream)
        proof = data
        if "format" not in proof:
            if "certificate" in proof:
                proof = proof["certificate"]
            elif "check" in proof and isinstance(proof["check"], dict):
                proof = proof["check"]
            proof = proof.get("proof")
        result = verify_completion(proof, expected_model_sha256=args.model_sha256)
        print(json.dumps(result, indent=2))
        return 0
    except (InvalidProof, json.JSONDecodeError) as exc:
        print(f"invalid certificate: {exc}", file=sys.stderr)
        return 1


def _cmd_handshakes(args):
    from .handshake import synthesize_groups
    with open(args.model, encoding="utf-8") as stream:
        model = json.load(stream)
    result = synthesize_groups(model, floor=args.floor)
    serialized = json.dumps(result, indent=2)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as stream:
            stream.write(serialized + "\n")
    print(serialized)
    return 0 if result["status"] == "safe" else 1


def _cmd_pipeline_repairs(args):
    from .frontend.pipeline_repair import repair_source
    from .frontend.cpp_frontend import CppFrontendError
    try:
        source, edits = repair_source(args.design, top=args.top, clang_args=args.clang_arg, policy=args.policy)
    except CppFrontendError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.output:
        # Exclusive create prevents replacing the original or a previous candidate.
        with open(args.output, "x", encoding="utf-8") as stream:
            stream.write(source)
    print(json.dumps(dict(edits=edits, claim="risk-pattern repair candidate; RTL validation required"), indent=2))
    return 0


# ---------------------------------------------------------------------------
# validate (Vitis HLS co-simulation)
# ---------------------------------------------------------------------------


def _add_validate_parser(sub) -> None:
    pv = sub.add_parser(
        "validate",
        help="validate synthesized depths on real RTL via Vitis HLS C/RTL "
        "co-simulation",
    )
    pv.add_argument("design", help="YAML IR (.yaml) or HLS C++ (.cpp) design")
    pv.add_argument("--top", help="(C++) dataflow top function name")
    pv.add_argument("-I", "--include", action="append", default=[],
                    metavar="DIR", dest="include_dirs",
                    help="(C++) add an include directory")
    pv.add_argument("--clang-arg", action="append", default=[], metavar="ARG")
    pv.add_argument("--kind", choices=["finite", "periodic"], default="finite")
    pv.add_argument("--mode", choices=["robust", "greedy"], default="robust",
                    help="depth mode to validate (default robust)")
    pv.add_argument("--sweep", action="store_true",
                    help="validate several depth configs (shallow/greedy/robust/"
                    "global) and tabulate cosim verdict + resources")
    pv.add_argument("--impl", action="store_true",
                    help="also run Vivado place & route (export_design -flow impl) "
                    "for true post-route resources + Fmax (slow, ~7min/config)")
    pv.add_argument("--no-cosim", action="store_true",
                    help="skip C/RTL co-simulation (e.g. impl-only PPA runs)")
    pv.add_argument("--part", default=None, help="FPGA part (default xc7z020-clg400-1)")
    pv.add_argument("--clock", type=float, default=None, help="clock period (ns)")
    pv.add_argument("--reps", type=int, default=16,
                    help="repeat count for periodic actors in the emitted TB")
    pv.add_argument("--timeout", type=int, default=600,
                    help="per-run wall-clock watchdog (s)")
    pv.add_argument("--work-dir", default="hls_work", help="output directory")
    pv.add_argument("--json", metavar="FILE", help="write results as JSON")
    pv.set_defaults(func=_cmd_validate)


def _cmd_validate(args: argparse.Namespace) -> int:
    from .hls.harness import SweepConfig, validate
    from .hls.runner import DEFAULT_CLOCK_NS, DEFAULT_PART, VitisUnavailable

    clang_args = list(args.clang_arg)
    for inc in args.include_dirs:
        clang_args += ["-I", inc]
    program = load_program(
        args.design, top=args.top, clang_args=clang_args, kind=args.kind
    )
    if program.notes:
        print("frontend notes:", file=sys.stderr)
        for n in program.notes:
            print(f"  - {n}", file=sys.stderr)

    synth = synthesize(program, mode=args.mode)
    if synth.status != STATUS_SAFE:
        print(f"design is '{synth.status}'; nothing deadlock-free to validate.",
              file=sys.stderr)
        return 2

    part = args.part or DEFAULT_PART
    clock = args.clock or DEFAULT_CLOCK_NS

    # Build the config list.
    if args.sweep:
        ub = synth.baseline_depths  # global over-provisioning (uniform max UB)
        shallow = {c: 2 for c in synth.depths}
        configs = [
            SweepConfig("shallow", shallow),
            SweepConfig("greedy", synth.greedy_depths),
            SweepConfig("robust", synth.robust_depths),
            SweepConfig("global", ub),
        ]
    else:
        configs = [SweepConfig(args.mode, synth.depths)]

    kwargs = dict(part=part, clock_ns=clock, timeout=args.timeout,
                  work_root=args.work_dir, reps=args.reps,
                  impl=args.impl, cosim=not args.no_cosim)
    results = []
    try:
        for cfg in configs:
            print(f"[validate] running {program.name} :: {cfg.tag} "
                  f"depths={cfg.depths} ...", file=sys.stderr)
            results.append(validate(program, cfg.depths, tag=cfg.tag, **kwargs))
    except VitisUnavailable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3

    _print_validate_table(program.name, synth, results)

    if args.json:
        data = {
            "design": program.name,
            "static_status": synth.status,
            "results": [
                {
                    "tag": r.tag, "depths": r.depths, "verdict": r.verdict,
                    "max_stream_depth": r.max_stream_depth,
                    "csynth": (vars(r.resources) if r.resources else None),
                    "impl": (_impl_dict(r.impl) if r.impl else None),
                    "detail": r.detail,
                }
                for r in results
            ],
        }
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, default=lambda o: getattr(o, "__dict__", str(o)))
        print(f"wrote {args.json}")

    # Exit 0 iff every cosim run that should pass did.
    bad = [r for r in results if r.verdict not in ("PASS", "SYNTH_OK")
           and not (r.tag in ("shallow", "greedy") and r.verdict == "DEADLOCK")]
    return 0 if not bad else 1


def _impl_dict(im) -> dict:
    return {
        "lut": im.lut, "ff": im.ff, "bram": im.bram, "uram": im.uram,
        "dsp": im.dsp, "srl": im.srl, "slice": im.slice,
        "target_ns": im.target_ns, "achieved_ns": im.achieved_ns,
        "fmax_mhz": im.fmax_mhz, "timing_met": im.timing_met,
    }


def _print_validate_table(design, synth, results) -> None:
    print()
    print(f"StreamGuard validate — {design}")
    print(f"  static verdict: {synth.status}; robust depths: {synth.robust_depths}")
    print()
    has_impl = any(r.impl for r in results)
    if has_impl:
        hdr = f"  {'config':10s} {'verdict':10s} {'LUT':>7s} {'FF':>7s} "\
              f"{'BRAM':>5s} {'URAM':>5s} {'DSP':>4s} {'Fmax(MHz)':>9s}  depths"
    else:
        hdr = f"  {'config':10s} {'verdict':10s} {'maxFIFO':>7s} "\
              f"{'LUT':>7s} {'FF':>7s} {'BRAM18':>7s} {'URAM':>5s}  depths"
    print(hdr)
    print("  " + "-" * (len(hdr) - 2))
    for r in results:
        if has_impl:
            im = r.impl
            lut = im.lut if im else "-"
            ff = im.ff if im else "-"
            bram = im.bram if im else "-"
            uram = im.uram if im else "-"
            dsp = im.dsp if im else "-"
            fmax = f"{im.fmax_mhz:.0f}" if (im and im.fmax_mhz) else "-"
            print(f"  {r.tag:10s} {r.verdict:10s} {str(lut):>7s} {str(ff):>7s} "
                  f"{str(bram):>5s} {str(uram):>5s} {str(dsp):>4s} {fmax:>9s}  {r.depths}")
        else:
            rs = r.resources
            lut = rs.lut if rs else "-"
            ff = rs.ff if rs else "-"
            bram = rs.bram18 if rs else "-"
            uram = rs.uram if rs else "-"
            md = r.max_stream_depth if r.max_stream_depth is not None else "-"
            print(f"  {r.tag:10s} {r.verdict:10s} {str(md):>7s} "
                  f"{str(lut):>7s} {str(ff):>7s} {str(bram):>7s} {str(uram):>5s}  {r.depths}")
    print()


if __name__ == "__main__":
    sys.exit(main())
