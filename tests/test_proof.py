import copy
import json

import pytest

from streamguard.checker import CompiledChecker, eager_check
from streamguard.cli import main
from streamguard.ir import Actor, Channel, Program, Read, Write
from streamguard.proof import InvalidProof, model_digest, verify_completion
from streamguard.synth import synthesize


def example():
    return Program("line", {"a": Actor("a", [Write("e", 3)], "finite"),
                            "b": Actor("b", [Read("e", 3)], "finite")},
                   {"e": Channel("e", "a", "b")})


def proof():
    return eager_check(example(), {"e": 1}).certificate.proof


def test_independent_completion_and_bindings():
    p = proof()
    out = verify_completion(p, expected_model_sha256=p["model_sha256"], expected_depths={"e": 1})
    assert out["valid"] and out["events"] == 6 and out["final_occ"] == {"e": 0}
    assert not out["rtl_refinement_verified"]
    assert verify_completion(synthesize(example(), growth="doubling").check.certificate.proof)["valid"]


@pytest.mark.parametrize("caps", [{}, {"e": 1, "unknown": 1}])
def test_capacity_keys_are_bound_exactly(caps):
    with pytest.raises(ValueError, match="channel set"):
        eager_check(example(), caps)


@pytest.mark.parametrize("change", ["short", "long", "blocked", "negative_actor", "bool_actor",
                                    "capacity", "hash", "owner", "duplicate", "periodic", "group_duplicate"])
def test_reject_tampering(change):
    p = copy.deepcopy(proof())
    expected = p["model_sha256"]
    if change == "short":
        p["trace"].pop()
    elif change == "long":
        p["trace"].append(0)
    elif change == "blocked":
        p["trace"][0], p["trace"][1] = p["trace"][1], p["trace"][0]
    elif change == "negative_actor":
        p["trace"][0] = -1
    elif change == "bool_actor":
        p["trace"][0] = True
    elif change == "capacity":
        p["depths"]["e"] = 0
    elif change == "hash":
        p["model_sha256"] = "f" * 64
    elif change == "owner":
        p["model"]["channels"][0]["src"] = "b"
    elif change == "duplicate":
        p["model"]["actors"].append(p["model"]["actors"][0])
    elif change == "periodic":
        p["model"]["semantics"] = "periodic"
    elif change == "group_duplicate":
        p["model"]["actors"][0]["groups"][0].append(["W", "e"])
    with pytest.raises(InvalidProof):
        verify_completion(p, expected_model_sha256=expected)


def test_reject_rehashed_different_model_when_bound():
    p = proof()
    expected = p["model_sha256"]
    p["model"]["design"] = "substituted"
    p["model_sha256"] = model_digest(p["model"])
    with pytest.raises(InvalidProof, match="hash"):
        verify_completion(p, expected_model_sha256=expected)
    assert verify_completion(p)["valid"]  # It remains valid for this embedded model.


def test_no_periodic_completion_payload():
    p = example()
    for actor in p.actors.values():
        actor.kind = "periodic"
    assert eager_check(p, {"e": 1}).certificate.proof is None


def test_cli_standalone_and_report(tmp_path):
    from streamguard.report import result_to_dict
    source = example()
    result = synthesize(source)
    data = result_to_dict(source, eager_check(source, {"e": 1}), result, [])
    for payload in (proof(), data, result.check.certificate.to_dict()):
        path = tmp_path / "proof.json"
        path.write_text(json.dumps(payload))
        assert main(["verify-certificate", str(path)]) == 0


def test_self_loop_and_empty_program():
    p = Program("self", {"a": Actor("a", [Read("e"), Write("e")], "finite")},
                {"e": Channel("e", "a", "a", init_tokens=1)})
    assert verify_completion(eager_check(p, {"e": 1}).certificate.proof)["valid"]
    assert verify_completion(CompiledChecker(Program("empty")).check({}, capture_proof=True).certificate.proof)["events"] == 0
