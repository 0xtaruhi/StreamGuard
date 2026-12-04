"""Replay plus finite confluence, not an arbitrary-HLS occupancy theorem."""

from streamguard.checker import CompiledChecker, exhaustive_check
from streamguard.ir import Actor, Channel, Program, Read, Write
from streamguard.sdf import analyze_sdf
from streamguard.synth import asap_peak_depths, upper_bounds
from test_compiled_checker import random_program


def test_completed_reference_depths_admit_no_deadlocked_interleaving():
    checked = 0
    for seed in range(100):
        program = random_program(seed)
        ceiling = upper_bounds(program, analyze_sdf(program))
        # The replay argument explicitly requires a completing reference.
        if not CompiledChecker(program).check(ceiling).is_safe:
            continue
        depths = asap_peak_depths(program, ceiling)
        assert exhaustive_check(program, depths).is_safe, seed
        checked += 1
    assert checked >= 10, checked


def test_safe_asap_depth_is_not_an_unbounded_schedule_peak_envelope():
    program = Program("pipeline", {
        "source": Actor("source", [Write("e", 4)], "finite"),
        "sink": Actor("sink", [Read("e", 4)], "finite"),
    }, {"e": Channel("e", "source", "sink")})
    depths = asap_peak_depths(program, {"e": 4})
    assert depths == {"e": 2}
    assert exhaustive_check(program, depths).is_safe
    # A legal producer-first schedule at the larger capacity has a bigger
    # peak; this does not refute deadlock freedom at the smaller capacity.
    unblocked = exhaustive_check(program, {"e": 4})
    assert unblocked.is_safe and unblocked.peak_occ["e"] == 4


def test_reference_depths_respect_nonzero_initial_occupancy():
    program = Program("seeded", {
        "source": Actor("source", [Write("e", 2)], "finite"),
        "sink": Actor("sink", [Read("e", 4)], "finite"),
    }, {"e": Channel("e", "source", "sink", init_tokens=2)})
    depths = asap_peak_depths(program, {"e": 4})
    assert depths["e"] >= 2
    assert exhaustive_check(program, depths).is_safe
