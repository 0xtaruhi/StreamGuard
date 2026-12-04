"""Differential tests against the tuple-state reference and exhaustive BFS."""
import random
from dataclasses import asdict

import pytest

from streamguard.checker import CompiledChecker, StateSpaceTooLarge, _reference_eager_check, asap_peaks, exhaustive_check
from streamguard.ir import Actor, Channel, Compute, Program, Read, Write
from streamguard.sdf import analyze_sdf
from streamguard.synth import synthesize, upper_bounds


def random_program(seed):
    rng = random.Random(seed)
    n = rng.randrange(2, 6)
    actors = {f"a{i}": Actor(f"a{i}", kind="finite") for i in range(n)}
    channels = {}
    for ci in range(rng.randrange(1, 7)):
        src, dst = rng.choices(list(actors), k=2)  # Includes self loops.
        ch = f"e{ci}"
        channels[ch] = Channel(ch, src, dst, init_tokens=rng.randrange(2))
        actors[src].body.extend(Write(ch) for _ in range(rng.randrange(1, 4)))
        actors[dst].body.extend(Read(ch) for _ in range(rng.randrange(1, 4)))
    for actor in actors.values():
        actor.body.extend(Compute() for _ in range(rng.randrange(3)))
        rng.shuffle(actor.body)
    return Program(f"random_{seed}", actors, channels)


def comparable(result):
    value = asdict(result)
    value.pop("certificate")  # Different descriptions, same observable execution.
    return value


@pytest.mark.parametrize("seed", range(100))
def test_finite_matches_reference(seed):
    p = random_program(seed)
    engine = CompiledChecker(p)
    rng = random.Random(seed + 1000)
    for _ in range(8):
        caps = {c: rng.randrange(1, 5) for c in p.channels}
        got = engine.check(caps)
        assert comparable(got) == comparable(_reference_eager_check(p, caps))
        if seed < 20:
            assert got.status == exhaustive_check(p, caps).status


def test_empty_and_compute_only():
    for p in (Program("empty"), Program("compute", {"a": Actor("a", [Compute()] * 10, "finite")})):
        assert comparable(CompiledChecker(p).check({})) == comparable(_reference_eager_check(p, {}))


def test_asap_budget_fails_closed():
    p = Program("compute", {"a": Actor("a", [Compute()] * 10, "finite")})
    with pytest.raises(StateSpaceTooLarge, match="incomplete"):
        asap_peaks(p, {}, max_rounds=9)
    assert asap_peaks(p, {}, max_rounds=10) == {}


@pytest.mark.parametrize("cap", [0, -1, 1, True, 2.5])
def test_rejects_invalid_initial_capacity(cap):
    p = Program("init", {"a": Actor("a", [Write("e")], "finite"),
                         "b": Actor("b", [Read("e", 3)], "finite")},
                {"e": Channel("e", "a", "b", init_tokens=2)})
    with pytest.raises(ValueError):
        CompiledChecker(p).check({"e": cap})


def test_finite_ceiling_includes_initial_tokens():
    p = Program("init", {"a": Actor("a", [Write("e", 3)], "finite"),
                         "b": Actor("b", [Read("e", 5)], "finite")},
                {"e": Channel("e", "a", "b", init_tokens=2)})
    assert upper_bounds(p, analyze_sdf(p)) == {"e": 5}
    for growth in ("unit", "doubling"):
        assert synthesize(p, growth=growth).check.is_safe


@pytest.mark.parametrize("seed", range(20))
def test_doubling_feasible_and_coordinatewise_minimal(seed):
    p = random_program(seed)
    r = synthesize(p, mode="greedy", growth="doubling")
    if r.status != "safe":
        assert r.status == synthesize(p, growth="unit").status
        return
    for ch, depth in r.depths.items():
        if depth > max(1, p.channels[ch].init_tokens):
            trial = dict(r.depths, **{ch: depth - 1})
            assert not CompiledChecker(p).check(trial).is_safe
