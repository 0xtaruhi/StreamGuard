"""Shared test fixtures / helpers."""

from __future__ import annotations

import pathlib
from typing import Dict, List

import pytest

from streamguard.frontend import load_program
from streamguard.ir import Program

BENCH_DIR = pathlib.Path(__file__).resolve().parent.parent / "benchmarks"


def bench_path(name: str) -> str:
    return str(BENCH_DIR / f"{name}.yaml")


def load_bench(name: str) -> Program:
    return load_program(bench_path(name))


# Large, P&R-scale evaluation kernels (N up to 1024): excluded from the fast unit
# tests because their state space is too large for the exhaustive checker and
# their greedy synthesis is slow. Covered separately by the slow eval test.
EVAL_BENCH = {"softmax_wide", "layernorm", "attention", "fanout3"}


def all_bench_names() -> List[str]:
    return sorted(p.stem for p in BENCH_DIR.glob("*.yaml"))


def unit_bench_names() -> List[str]:
    """Small benchmarks suitable for the fast unit/exhaustive tests."""
    return [n for n in all_bench_names() if n not in EVAL_BENCH]


@pytest.fixture
def benches() -> Dict[str, Program]:
    return {n: load_bench(n) for n in all_bench_names()}
