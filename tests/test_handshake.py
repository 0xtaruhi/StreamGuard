import copy
import random

import pytest

from streamguard.checker import CompiledChecker
from streamguard.handshake import check_groups, synthesize_groups
from streamguard.proof import verify_completion
from test_compiled_checker import random_program


def gated(n, paired):
    source = [[["W", "a"], ["W", "b"]]] * n if paired else [[["W", "a"]], [["W", "b"]]] * n
    return dict(semantics="finite-spsc-prestate-groups-v1", actors=[
        dict(name="source", groups=source),
        dict(name="reduce", groups=[[["R", "a"]]] * n + [[["W", "m"]]]),
        dict(name="apply", groups=[[["R", "m"]]] + [[["R", "b"]]] * n)], channels=[
        dict(name="a", src="source", dst="reduce", initial=0),
        dict(name="b", src="source", dst="apply", initial=0),
        dict(name="m", src="reduce", dst="apply", initial=0)])


@pytest.mark.parametrize("n", [2, 3, 4, 8, 16, 32, 64, 128])
@pytest.mark.parametrize("paired", [False, True])
def test_gated_exact_boundary(n, paired):
    model = gated(n, paired)
    target = n if paired else n - 1
    result = synthesize_groups(model)
    assert result["depths"] == {"a": 1, "b": target, "m": 1}
    assert verify_completion(result["check"]["proof"])["valid"]
    assert check_groups(model, result["depths"], exhaustive=True)["status"] == "safe"
    if target > 1:
        trial = {"a": 1, "b": target - 1, "m": 1}
        assert check_groups(model, trial)["status"] == "deadlock"
        assert check_groups(model, trial, exhaustive=True)["status"] == "deadlock"


@pytest.mark.parametrize("seed", range(50))
def test_random_group_confluence_and_monotonicity(seed):
    model = copy.deepcopy(CompiledChecker(random_program(seed)).model)
    rng = random.Random(seed)
    for actor in model["actors"]:
        merged = []
        for group in actor["groups"]:
            if merged and rng.random() < 0.5 and not ({g[1] for g in merged[-1]} & {g[1] for g in group}):
                merged[-1].extend(group)
            else:
                merged.append(group)
        actor["groups"] = merged
    previous_safe = False
    for depth in [1, 2, 3, 4]:
        caps = {c["name"]: depth for c in model["channels"]}
        got = check_groups(model, caps)
        assert got["status"] == check_groups(model, caps, exhaustive=True)["status"]
        if previous_safe:
            assert got["status"] == "safe"
        if got["status"] == "safe":
            previous_safe = True
            assert verify_completion(got["proof"])["valid"]
