"""Audit new experiments against raw logs, source hashes and frozen baselines."""
from collections import Counter
from dataclasses import asdict
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(HERE), str(ROOT), str(ROOT / "paper/date2027")]
from run import WORK, fault_summary
from streamguard.frontend.cpp_frontend import load_program
from streamguard.checker import eager_check
from streamguard.hls.reports import parse_cosim_log
from streamguard.proof import verify_completion


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cycles(row):
    for line in row["reports"]["cosim"].get("report", "").splitlines():
        if re.search(r"\|\s*Verilog\s*\|\s*Pass\s*\|", line):
            return int(line.split("|")[-2].strip())
    return None


def recorded(path):
    row = json.loads(path.read_text())
    if "hashes" in row:
        for name,digest in row["hashes"].items():
            assert sha(path.parent/name) == digest, (path,name)
        text = (path.parent/"design.cpp").read_text()+(path.parent/"tb.cpp").read_text()
        assert hashlib.sha256(text.encode()).hexdigest() == row["input_hash"]
    log = (path.parent/"vitis.log").read_text(errors="replace")
    actual = parse_cosim_log(log, timed_out=row["verdict"] == "TIMEOUT").verdict
    if "NUMERICAL_FAIL" in log:
        actual = "NUMERICAL_MISMATCH"
    assert actual == row["verdict"], path
    return row


def main(require_complete):
    fault_summary()
    paths = sorted(WORK.rglob("result.json"))
    raw = [(p,recorded(p)) for p in paths]
    expected = dict(faults=37, feedback=6, floor=10, heldout=12,
                    fair_fa_baseline=2, fair_fa_replay=6)
    counts = Counter(row["study"] for _,row in raw)
    complete = dict(counts) == expected
    assert all(counts[k] <= n for k,n in expected.items()), counts
    if require_complete:
        assert complete, (counts,expected)
    faults = json.loads((WORK/"faults_summary.json").read_text())
    if complete:
        assert faults["complete"] == faults["correct"] == 44

    feedback = []
    resource = subprocess.check_output(["clang","-print-resource-dir"],text=True).strip()
    for path,row in raw:
        if row["study"] != "feedback":
            continue
        p = load_program(str(path.parent/"design.cpp"),top="top",
                         clang_args=["-resource-dir",resource,"-D__SYNTHESIS__"])
        assert not p.notes and set(p.channels) == {"x","y"}
        check = eager_check(p,{c:row["depth"] for c in p.channels})
        matched = check.is_safe == (row["verdict"] == "PASS")
        assert row["verdict"] == row["expected_rtl"] and matched
        feedback.append(dict(n=row["n"],depth=row["depth"],model=check.status,
                             rtl=row["verdict"],cycles=cycles(row),source_sha256=sha(path.parent/"design.cpp")))

    floors = []
    for kernel in ("softmax","layernorm"):
        for ii in (1,16):
            case = f"{kernel}_n128_ii{ii}"
            for floor in (1,2,3,4):
                reused = floor==2 or (floor==1 and ii==1)
                path = (ROOT/"hls_work/date2027/numerical"/case/("candidate" if floor==1 else "candidate2")/"result.json"
                        if reused else WORK/"floor"/case/f"f{floor}"/"result.json")
                if not path.exists():
                    continue
                row=recorded(path)
                floors.append(dict(kernel=kernel,ii=ii,floor=floor,bits=row["buffer_bits"],
                                   cycles=cycles(row),verdict=row["verdict"],reused=reused,
                                   result=str(path.relative_to(ROOT)),sha256=sha(path)))

    heldout = []
    for path,row in raw:
        if row["study"] == "heldout":
            assert row["edits"]
            proof_details = None
            if require_complete:
                source = path.parent/"design.cpp"
                before = WORK/"heldout_analysis"/path.parent.parent.name/f'{row["mode"]}.cpp'
                assert source.read_text().replace("#pragma HLS loop_flatten off\n", "") == before.read_text()
                args = ["-resource-dir",resource]
                programs = [load_program(str(p),top="top",clang_args=args) for p in (before,source)]
                assert all(not p.notes for p in programs)
                checks = [eager_check(p,row["depths"]) for p in programs]
                assert all(c.is_safe and not c.parametric for c in checks)
                proofs = [c.certificate.proof for c in checks]
                assert proofs[0]["model_sha256"] == proofs[1]["model_sha256"]
                verified = verify_completion(proofs[1], expected_depths=row["depths"])
                proof_dir=HERE/"certificates"/path.parent.parent.name
                proof_dir.mkdir(parents=True,exist_ok=True)
                proof_file=proof_dir/f'{row["mode"]}.json'
                proof_file.write_text(json.dumps(proofs[1])+"\n")
                proof_details=dict(verification=verified,sha256=sha(proof_file),
                                   model_preserved=True,depths_bound=True)
            heldout.append(dict(row["spec"],blocks=row.get("blocks",[8,16,32,64]),
                                mode=row["mode"],bits=row["buffer_bits"],cycles=cycles(row),
                                verdict=row["verdict"],edits=len(row["edits"]),proof=proof_details))

    fair = []
    for case in ("cascade_k4_n64","bank_k4_n64"):
        search_path=WORK/"fair_fa"/case/"search.json"
        if not search_path.exists():
            continue
        search=json.loads(search_path.read_text())
        assert search["complete"] and all(s["status"]=="COMPLETE" for s in search["solvers"].values())
        for module in ("solvers", "opt_env"):
            assert search["implementation_sha256"][f"fifo_advisor.{module}"] == sha(
                ROOT/"hls_work/date2027/deps/fifo-advisor/fifo_advisor"/f"{module}.py")
        old=ROOT/"hls_work/date2027/method_v2/hardware"/case/"phase_barrier_doubling_v8/result.json"
        sg=recorded(old)
        def normalized(path):
            return re.sub(r"(HLS stream variable=\w+ depth=)\d+",r"\1DEPTH",path.read_text())
        canonical=normalized(old.parent/"design.cpp")
        fair.append(dict(case=case,method="StreamGuard",bits=sg["buffer_bits"],cycles=cycles(sg),verdict=sg["verdict"]))
        for solver in ("random7","heuristic","sa"):
            path=WORK/"fair_fa"/case/f"{solver}_v8/result.json"
            if not path.exists():
                continue
            row=recorded(path)
            assert row["depths"] == search["solvers"][solver]["selected"]["depths"]
            assert normalized(path.parent/"design.cpp") == canonical
            assert (path.parent/"tb.cpp").read_bytes() == (old.parent/"tb.cpp").read_bytes()
            fair.append(dict(case=case,method=solver,bits=row["buffer_bits"],cycles=cycles(row),verdict=row["verdict"]))

    # No production-method change is disguised as a rerun of old timing data.
    frozen=ROOT/"hls_work/date2027/method_v2/sizing_release/cascade_k2_n64.json"
    core=json.loads(frozen.read_text())["core_sha256"]
    for name,digest in core.items():
        assert sha(ROOT/name) == digest, name
    if require_complete:
        assert len(floors)==16 and len(heldout)==12 and len(fair)==8
        assert all(r["verdict"]=="PASS" for r in floors+heldout+fair)
        for kernel in ("softmax", "layernorm"):
            for ii in (1,16):
                variants=[r for r in floors if r["kernel"]==kernel and r["ii"]==ii]
                assert len({r["cycles"] for r in variants if r["floor"]>=2}) == 1
                assert [r["bits"] for r in variants] == sorted({r["bits"] for r in variants})
        for sized in (r for r in heldout if r["mode"]=="sized"):
            uniform=next(r for r in heldout if r["mode"]=="uniform" and r["family"]==sized["family"] and r["n"]==sized["n"])
            assert abs(sized["cycles"]/uniform["cycles"]-1) <= 0.0011
    audit=dict(complete=complete,expected_new_hardware=expected,new_hardware_counts=dict(counts),
               verdicts=dict(Counter(row["verdict"] for _,row in raw)),production_core_unchanged=True,
               faults=faults,feedback=feedback,floors=floors,heldout=heldout,fair_fifoadvisor=fair,
               raw_results={str(p.relative_to(ROOT)):sha(p) for p,_ in raw},
               scripts_sha256={p.name:sha(p) for p in HERE.glob("*.py")})
    (HERE/"RESULTS.json").write_text(json.dumps(audit,indent=2)+"\n")
    print(json.dumps({k:audit[k] for k in ("complete","new_hardware_counts","verdicts")},indent=2))


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--require-complete",action="store_true")
    main(parser.parse_args().require_complete)
