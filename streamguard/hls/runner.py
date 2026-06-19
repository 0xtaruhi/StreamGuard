"""Invoke Vitis HLS (csynth + cosim) in batch and collect artifacts.

Vitis 2025.2 has no ``vitis_hls`` binary; HLS runs via
``vitis-run --mode hls --tcl <script>`` after ``module load vivado/2025.2``.
If ``vitis-run`` is not already on PATH, the runner sources the lmod profile and
module-loads the toolchain inside a login shell. A wall-clock ``timeout`` guards
against a hung simulation (RTL deadlock is normally reported in ~1 min, but the
backstop is kept).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import List, Optional

DEFAULT_PART = "xc7z020-clg400-1"
DEFAULT_CLOCK_NS = 5.0
DEFAULT_MODULE = "vivado/2025.2"
_LMOD_PROFILES = [
    "/etc/profile.d/lmod.sh",
    "/etc/profile.d/00-tools-modulepath.sh",
]


class VitisUnavailable(RuntimeError):
    """Raised when the Vitis HLS toolchain cannot be located."""


@dataclass
class HlsRun:
    work_dir: str
    log_path: str
    log: str
    exit_code: int
    timed_out: bool
    csynth_xml: Optional[str]  # path to <top>_csynth.xml if produced
    impl_xml: Optional[str] = None  # path to vivado_impl.xml if -flow impl ran


def write_tcl(
    top: str,
    design_file: str,
    tb_file: Optional[str],
    part: str,
    clock_ns: float,
    do_cosim: bool,
    do_impl: bool = False,
) -> str:
    lines = [
        "open_project -reset proj",
        f"set_top {top}",
        f"add_files {design_file}",
    ]
    if tb_file:
        lines.append(f"add_files -tb {tb_file}")
    lines += [
        "open_solution -reset sol1",
        f"set_part {{{part}}}",
        f"create_clock -period {clock_ns} -name default",
        "csynth_design",
    ]
    if do_cosim and tb_file:
        lines.append("cosim_design")
    if do_impl:
        # Runs Vivado synthesis + place & route, back-annotating real
        # post-route resources and timing.
        lines.append("export_design -flow impl -rtl verilog")
    lines.append("exit")
    return "\n".join(lines) + "\n"


def _vitis_command(work_dir: str, module: str) -> List[str]:
    """Return an argv that runs the tcl, module-loading the toolchain if needed."""
    if shutil.which("vitis-run"):
        return ["vitis-run", "--mode", "hls", "--tcl", "run.tcl"]
    # Build a login-shell command that sources lmod and module-loads Vitis.
    src = " ; ".join(f"source {p} 2>/dev/null" for p in _LMOD_PROFILES)
    script = (
        f"{src} ; module load {module} 2>/dev/null ; "
        f"exec vitis-run --mode hls --tcl run.tcl"
    )
    return ["bash", "-lc", script]


def toolchain_available(module: str = DEFAULT_MODULE) -> bool:
    if shutil.which("vitis-run"):
        return True
    # Probe via a login shell.
    src = " ; ".join(f"source {p} 2>/dev/null" for p in _LMOD_PROFILES)
    try:
        r = subprocess.run(
            ["bash", "-lc", f"{src} ; module load {module} 2>/dev/null ; "
                            f"command -v vitis-run"],
            capture_output=True, text=True, timeout=60,
        )
        return r.returncode == 0 and bool(r.stdout.strip())
    except Exception:
        return False


def run_hls(
    work_dir: str,
    design_cpp: str,
    tb_cpp: Optional[str],
    top: str,
    part: str = DEFAULT_PART,
    clock_ns: float = DEFAULT_CLOCK_NS,
    do_cosim: bool = True,
    do_impl: bool = False,
    timeout: int = 600,
    module: str = DEFAULT_MODULE,
) -> HlsRun:
    """Write sources + Tcl into ``work_dir`` and run vitis-run with a watchdog."""
    os.makedirs(work_dir, exist_ok=True)
    design_file = "design.cpp"
    tb_file = "tb.cpp" if tb_cpp is not None else None
    with open(os.path.join(work_dir, design_file), "w") as fh:
        fh.write(design_cpp)
    if tb_cpp is not None:
        with open(os.path.join(work_dir, tb_file), "w") as fh:
            fh.write(tb_cpp)
    tcl = write_tcl(top, design_file, tb_file, part, clock_ns, do_cosim, do_impl)
    with open(os.path.join(work_dir, "run.tcl"), "w") as fh:
        fh.write(tcl)

    if not toolchain_available(module):
        raise VitisUnavailable(
            "vitis-run not found (need `module load %s`); cannot run HLS here" % module
        )

    argv = _vitis_command(work_dir, module)
    log_path = os.path.join(work_dir, "vitis.log")
    timed_out = False
    try:
        proc = subprocess.run(
            argv,
            cwd=work_dir,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        log = proc.stdout + "\n" + proc.stderr
        exit_code = proc.returncode
    except subprocess.TimeoutExpired as exc:
        log = (exc.stdout or "") + "\n" + (exc.stderr or "")
        if isinstance(log, bytes):
            log = log.decode("utf-8", "replace")
        exit_code = -1
        timed_out = True
    with open(log_path, "w") as fh:
        fh.write(log)

    csynth_xml = os.path.join(
        work_dir, "proj", "sol1", "syn", "report", f"{top}_csynth.xml"
    )
    if not os.path.exists(csynth_xml):
        csynth_xml = None

    impl_xml = os.path.join(
        work_dir, "proj", "sol1", "impl", "verilog", "report", "vivado_impl.xml"
    )
    if not os.path.exists(impl_xml):
        impl_xml = None

    return HlsRun(
        work_dir=work_dir,
        log_path=log_path,
        log=log,
        exit_code=exit_code,
        timed_out=timed_out,
        csynth_xml=csynth_xml,
        impl_xml=impl_xml,
    )
