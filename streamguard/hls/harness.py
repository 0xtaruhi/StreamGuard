"""Orchestrate emit -> run -> parse into a co-simulation validation result."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from ..cost import design_cost
from ..ir import Program
from .emit import emit_design
from .reports import (
    CosimVerdict,
    CsynthResources,
    ImplResult,
    parse_cosim_log,
    parse_csynth_xml,
    parse_impl_xml,
)
from .runner import (
    DEFAULT_CLOCK_NS,
    DEFAULT_PART,
    HlsRun,
    run_hls,
)


@dataclass
class CosimResult:
    design: str
    tag: str  # which depth config (e.g. "robust", "greedy", "shallow")
    depths: Dict[str, int]
    verdict: str  # PASS | DEADLOCK | CSIM_FAIL | SYNTH_FAIL | TIMEOUT | UNKNOWN | SKIPPED
    max_stream_depth: Optional[int] = None
    resources: Optional[CsynthResources] = None
    impl: Optional[ImplResult] = None  # post-place-and-route PPA (if --impl)
    work_dir: str = ""
    log_path: str = ""
    detail: str = ""
    csim_compatible: bool = True

    @property
    def buffer_score(self) -> Optional[float]:
        if self.resources is None:
            return None
        # csynth gives whole-design resources; for a buffer-only comparison the
        # depths-based cost model is reported alongside by the caller.
        return None


def validate(
    program: Program,
    depths: Dict[str, int],
    tag: str = "robust",
    part: str = DEFAULT_PART,
    clock_ns: float = DEFAULT_CLOCK_NS,
    timeout: int = 600,
    work_root: str = "hls_work",
    reps: int = 16,
    cosim: bool = True,
    impl: bool = False,
) -> CosimResult:
    """Emit ``program`` at ``depths``, run csynth(+cosim)(+impl), and classify."""
    emitted = emit_design(program, depths, reps=reps)
    work_dir = os.path.join(work_root, f"{program.name}_{tag}")

    do_cosim = cosim and emitted.csim_compatible
    run: HlsRun = run_hls(
        work_dir=work_dir,
        design_cpp=emitted.design_cpp,
        tb_cpp=emitted.tb_cpp,
        top=emitted.top,
        part=part,
        clock_ns=clock_ns,
        do_cosim=do_cosim,
        do_impl=impl,
        timeout=timeout,
    )

    resources = None
    if run.csynth_xml:
        try:
            resources = parse_csynth_xml(run.csynth_xml)
        except Exception:  # pragma: no cover - defensive
            resources = None

    impl_result = None
    if run.impl_xml:
        try:
            impl_result = parse_impl_xml(run.impl_xml)
        except Exception:  # pragma: no cover - defensive
            impl_result = None

    if not do_cosim:
        # csynth-only (cyclic / feedback design): report synth verdict + a note.
        verdict = "SKIPPED" if cosim else _csynth_only_verdict(run)
        detail = (
            f"co-simulation skipped: {emitted.reason}"
            if cosim
            else "csynth-only run"
        )
        v = CosimVerdict(verdict, None, detail)
    else:
        v = parse_cosim_log(run.log, timed_out=run.timed_out)

    return CosimResult(
        design=program.name,
        tag=tag,
        depths=dict(depths),
        verdict=v.verdict,
        max_stream_depth=v.max_stream_depth,
        resources=resources,
        impl=impl_result,
        work_dir=work_dir,
        log_path=run.log_path,
        detail=v.detail,
        csim_compatible=emitted.csim_compatible,
    )


def _csynth_only_verdict(run: HlsRun) -> str:
    if run.csynth_xml:
        return "SYNTH_OK"
    return "SYNTH_FAIL"


@dataclass
class SweepConfig:
    tag: str
    depths: Dict[str, int]


def sweep(
    program: Program,
    configs: List[SweepConfig],
    **kwargs,
) -> List[CosimResult]:
    """Run several depth configurations of the same design through cosim."""
    results = []
    for cfg in configs:
        results.append(validate(program, cfg.depths, tag=cfg.tag, **kwargs))
    return results
