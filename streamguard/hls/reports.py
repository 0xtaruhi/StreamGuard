"""Parse Vitis HLS run logs and csynth reports.

Pure text/XML parsing — no Vitis required — so these are unit-testable against
captured fixtures.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Optional
from xml.etree import ElementTree as ET

# Co-sim verdicts.
PASS = "PASS"
DEADLOCK = "DEADLOCK"
CSIM_FAIL = "CSIM_FAIL"
SYNTH_FAIL = "SYNTH_FAIL"
TIMEOUT = "TIMEOUT"
UNKNOWN = "UNKNOWN"


@dataclass
class CosimVerdict:
    verdict: str
    max_stream_depth: Optional[int] = None  # cosim "maximum depth reached ... is N"
    detail: str = ""


def parse_cosim_log(log: str, timed_out: bool = False) -> CosimVerdict:
    """Classify a vitis-run HLS log into a co-simulation verdict."""
    if timed_out:
        return CosimVerdict(TIMEOUT, detail="watchdog timeout")

    max_depth = None
    m = re.search(r"maximum depth reached by any hls::stream\(\) instance.*?is (\d+)", log)
    if m:
        max_depth = int(m.group(1))

    # Order matters: deadlock is the most specific failure.
    if "200-742" in log or "Deadlock detected in co-simulation" in log:
        return CosimVerdict(DEADLOCK, max_depth, "RTL co-simulation deadlock (200-742)")
    if "co-simulation finished: PASS" in log:
        return CosimVerdict(PASS, max_depth, "C/RTL co-simulation PASS")
    if "read while empty" in log or "212-360" in log or "212-345" in log:
        return CosimVerdict(
            CSIM_FAIL, max_depth, "C simulation failed (empty read / TB check)"
        )
    if "co-simulation finished: FAIL" in log:
        return CosimVerdict(CSIM_FAIL, max_depth, "C/RTL co-simulation FAIL")
    if "syntax check failed" in log or "C synthesis failed" in log or "207-" in log:
        return CosimVerdict(SYNTH_FAIL, max_depth, "C synthesis / syntax failure")
    return CosimVerdict(UNKNOWN, max_depth, "no recognized verdict marker in log")


def parse_vitis_fifo_suggestions(log: str) -> Dict[str, int]:
    """Vitis's own auto FIFO-sizing suggestions for user data channels.

    Vitis HLS emits ``[HLS 200-1018] Consider increasing the depth of FIFO <ch>
    ... to <N>`` (and ``200-1020`` for the start/control FIFOs it resizes
    itself). We collect the user-channel suggestions (200-1018) keyed by channel,
    which serve as a vendor auto-sizing baseline. Internal ``start_for_*`` FIFOs
    are skipped.
    """
    out: Dict[str, int] = {}
    pat = re.compile(
        r"(?:Consider increasing|Increasing) the depth of FIFO\s+(\S+).*?\bto\s+(\d+)"
    )
    for m in pat.finditer(log):
        name, depth = m.group(1), int(m.group(2))
        if name.startswith("start_for") or name.endswith("_U") or name.endswith("_U0"):
            continue
        out[name] = max(out.get(name, 0), depth)
    return out


@dataclass
class CsynthResources:
    lut: int = 0
    ff: int = 0
    bram18: int = 0
    uram: int = 0
    dsp: int = 0
    best_ii: Optional[int] = None
    clock_target_ns: Optional[float] = None
    clock_estimate_ns: Optional[float] = None
    extra: Dict[str, str] = field(default_factory=dict)


def parse_csynth_xml(path: str) -> CsynthResources:
    """Parse ``<top>_csynth.xml`` for post-synthesis resource estimates and II."""
    tree = ET.parse(path)
    root = tree.getroot()

    res = CsynthResources()
    area = root.find(".//AreaEstimates/Resources")
    if area is not None:
        res.lut = _int(area.findtext("LUT"))
        res.ff = _int(area.findtext("FF"))
        res.bram18 = _int(area.findtext("BRAM_18K"))
        res.uram = _int(area.findtext("URAM"))
        res.dsp = _int(area.findtext("DSP") or area.findtext("DSP48E"))

    timing = root.find(".//PerformanceEstimates/SummaryOfTimingAnalysis")
    if timing is not None:
        res.clock_target_ns = _float(timing.findtext("EstimatedClockPeriod"))
        # 'Target' may be under UserAssignments instead; best effort.
    ua = root.find(".//UserAssignments")
    if ua is not None:
        res.clock_target_ns = _float(ua.findtext("TargetClockPeriod")) or res.clock_target_ns
        if res.clock_estimate_ns is None:
            res.clock_estimate_ns = _float(ua.findtext("ClockPeriod"))

    lat = root.find(".//PerformanceEstimates/SummaryOfLoopLatency")
    if lat is not None:
        iis = [_int(p.findtext("PipelineII")) for p in lat.iter() if p.findtext("PipelineII")]
        iis = [v for v in iis if v]
        if iis:
            res.best_ii = min(iis)

    return res


@dataclass
class ImplResult:
    """Post-place-and-route resources and timing from ``vivado_impl.xml``."""

    lut: int = 0
    ff: int = 0
    bram: int = 0  # raw vendor BRAM count; check report units (2025.2 uses BRAM18)
    uram: int = 0
    dsp: int = 0
    srl: int = 0
    slice: int = 0
    target_ns: Optional[float] = None
    achieved_ns: Optional[float] = None
    timing_met: Optional[bool] = None

    @property
    def fmax_mhz(self) -> Optional[float]:
        if not self.achieved_ns:
            return None
        return 1000.0 / self.achieved_ns


def parse_impl_xml(path: str) -> ImplResult:
    """Parse Vitis HLS ``vivado_impl.xml`` (export_design -flow impl)."""
    root = ET.parse(path).getroot()
    r = ImplResult()

    res = root.find(".//AreaReport/Resources")
    if res is not None:
        r.lut = _int(res.findtext("LUT"))
        r.ff = _int(res.findtext("FF"))
        r.bram = _int(res.findtext("BRAM"))
        r.uram = _int(res.findtext("URAM"))
        r.dsp = _int(res.findtext("DSP"))
        r.srl = _int(res.findtext("SRL"))
        r.slice = _int(res.findtext("SLICE"))

    t = root.find(".//TimingReport")
    if t is not None:
        r.target_ns = _float(t.findtext("CP_TARGET") or t.findtext("TargetClockPeriod"))
        r.achieved_ns = _float(
            t.findtext("CP_FINAL") or t.findtext("AchievedClockPeriod")
        )
        met = (t.findtext("TIMING_MET") or "").strip().upper()
        r.timing_met = True if met == "TRUE" else (False if met else None)

    return r


def _int(s) -> int:
    try:
        return int(str(s).strip())
    except (TypeError, ValueError):
        return 0


def _float(s) -> Optional[float]:
    try:
        return float(str(s).strip())
    except (TypeError, ValueError):
        return None
