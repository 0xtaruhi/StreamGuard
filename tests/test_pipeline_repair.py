import pathlib
import subprocess
import sys

import pytest

from streamguard.frontend.cpp_frontend import load_program
from streamguard.frontend.pipeline_repair import find_pipeline_risks, repair_source
from streamguard.automaton import build_automata

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "paper/date2027"))
from structural_benchmarks import SPECS, design


@pytest.mark.parametrize("case", SPECS)
@pytest.mark.parametrize("policy", ["frp", "phase_barrier"])
def test_targeted_repair_preserves_access_model_and_is_idempotent(case, policy, tmp_path):
    spec = SPECS[case]
    path = tmp_path / "input.cpp"
    path.write_text(design(spec, {c: 2 for c in spec.channels}))
    args = ["-resource-dir", subprocess.check_output(["clang", "-print-resource-dir"], text=True).strip()]
    source, edits = repair_source(path, top="top", clang_args=args, policy=policy)
    assert len(edits) == sum(spec.n // b > 1 for b in spec.blocks)
    assert {e["actor"] for e in edits} == {f"mean_{i}" for i, b in enumerate(spec.blocks) if spec.n // b > 1}
    target = tmp_path / "candidate.cpp"
    target.write_text(source)
    assert build_automata(load_program(str(path), top="top", clang_args=args)) == build_automata(load_program(str(target), top="top", clang_args=args))
    assert find_pipeline_risks(target, top="top", clang_args=args) == []
    renamed = tmp_path / "renamed.cpp"
    renamed.write_text(path.read_text().replace("mean_", "reduction_stage_").replace("fork_", "duplicate_"))
    assert len(find_pipeline_risks(renamed, top="top", clang_args=args)) == len(edits)


def test_no_risk_for_single_reduction_or_balanced_pipeline():
    root = pathlib.Path(__file__).resolve().parents[1] / "benchmarks/cpp"
    for name in ["softmax", "linear_pipeline"]:
        assert find_pipeline_risks(root / f"{name}.cpp") == []
