# StreamGuard

**Compile-time deadlock avoidance and FIFO-depth synthesis for FPGA streaming
dataflow accelerators.**

FPGA dataflow accelerators are built from concurrently executing tasks (HLS
functions / loop nests) connected by bounded FIFOs (`hls::stream`, `STREAM`
pragma, PIPO/FIFO channels). Finite FIFO capacity can turn a *functionally
correct* streaming program into one that **deadlocks after synthesis**: a FIFO
that is too small blocks a writer forever, a FIFO that is too large wastes
BRAM/LUTRAM. Today this is mostly found by trial-and-error C/RTL co-simulation.

StreamGuard moves the check to **compile time**. Given a dataflow design it:

1. extracts each actor's static stream **access pattern**,
2. decides whether the design can suffer a **capacity-induced deadlock**,
3. **synthesizes** near-minimal, FPGA-cost-aware FIFO depths,
4. emits a verifiable **no-deadlock certificate**, and
5. produces **source-level repair suggestions** when depth alone cannot help.

## Why it is tractable

A bounded-FIFO network with blocking read/write is a **bounded Kahn Process
Network**. Capacity-induced (artificial) deadlock in a KPN is *determinate*:
if a deadlock is reachable, any eager execution that fires every enabled actor
until none can progress reaches a stuck state. So the core checker is a single
**eager simulation**, not an exponential interleaving search. An optional
exhaustive interleaving search (`--exhaustive`) confirms schedule-independence on
small designs.

## Install (uv)

```bash
uv venv --python 3.12
uv pip install -r requirements.txt
```

## Usage

Analyze a YAML IR design:

```bash
.venv/bin/python -m streamguard.cli analyze benchmarks/burst_feedback.yaml
.venv/bin/python -m streamguard.cli analyze benchmarks/linear_pipeline.yaml
.venv/bin/python -m streamguard.cli analyze benchmarks/genuine_deadlock.yaml
```

Analyze HLS C++ directly (libclang frontend). A bundled `hls_stream.h` /
`ap_int.h` shim lets designs parse offline:

```bash
.venv/bin/python -m streamguard.cli analyze benchmarks/cpp/burst_feedback.cpp
.venv/bin/python -m streamguard.cli analyze benchmarks/cpp/softmax.cpp
```

For HLS-accurate parsing of a real design, point clang at the Vitis headers
(in 2025.2 they live under `$XILINX_HLS/../Vitis/include`):

```bash
.venv/bin/python -m streamguard.cli analyze my_kernel.cpp \
    --top my_dataflow_top \
    -I /tools/Xilinx/2025.2/Vitis/include
```

### Validation against real RTL (Vitis HLS co-simulation)

StreamGuard can lower a design to synthesizable HLS C++ at the synthesized FIFO
depths and confirm the verdict on cycle-accurate RTL via Vitis HLS C/RTL
co-simulation (needs `module load vivado/2025.2`):

```bash
.venv/bin/python -m streamguard.cli validate benchmarks/softmax.yaml --sweep
```

`--sweep` runs several depth configs and tabulates the co-sim verdict + resources,
e.g.:

```
config     verdict     depths
shallow    DEADLOCK    {m:2,out:2,xa:2,xb:2}   default depths fail
greedy     DEADLOCK    {m:1,out:1,xa:1,xb:7}   abstract minimum under-provisions RTL
robust     PASS        {m:1,out:8,xa:8,xb:8}   StreamGuard default: deadlock-free on RTL
global     PASS        {m:8,out:8,xa:8,xb:8}   over-provisioning (m:8 vs robust m:1)
```

Add `--impl` to also run Vivado place & route for true post-route resources and
Fmax (slow, ~7 min/config). On `softmax_wide` (length-1024 softmax, xc7z020):

```
config     verdict    LUT   FF   BRAM  Fmax(MHz)
shallow    DEADLOCK    -     -    -      -          (default depth 2)
greedy     DEADLOCK    -     -    -      -          (abstract minimum)
robust     PASS       178   243   0     257         StreamGuard default
global     PASS       285   306   1     252         (over-provisioned)
```

StreamGuard's robust depths pass co-simulation and use 38% fewer LUTs / 21% fewer
FFs / fewer BRAMs at higher Fmax than global over-provisioning.

Synthesis has two modes: `--mode robust` (default, RTL-faithful ASAP-peak depths)
and `--mode greedy` (abstract minimum / lower bound).

Run the tests:

```bash
.venv/bin/python -m pytest -q                       # fast suite (no Vitis)
STREAMGUARD_HLS=1 .venv/bin/python -m pytest -q     # + live HLS co-sim tests
```

## Input format (YAML IR)

```yaml
name: burst_feedback
actors:
  A:
    kind: periodic        # periodic (steady-state) | finite (run once)
    body:
      - write: x          # write 4 tokens to channel x
        count: 4
      - read: y           # then read 1 token from channel y
  B:
    kind: periodic
    body:
      - write: y
        count: 4
      - read: x
channels:
  x: {src: A, dst: B, width: 32}
  y: {src: B, dst: A, width: 32}
```

Loops and pure compute are also supported:

```yaml
body:
  - loop: 8               # repeat the block 8 times
    body:
      - read: a
      - compute: 2        # advisory cycle count
      - write: b
```

## Architecture

```
YAML IR / HLS C++ (libclang)  ->  ir.Program
        |
        v
  automaton  (per-actor cyclic FSM of atomic R/W/compute ops)
        |
        +--> sdf      (repetition vector, rate consistency)
        +--> checker  (eager-sim deadlock + optional exhaustive BFS) --> certificate
        +--> synth    (greedy, cost-aware FIFO depth synthesis) <-- cost
        +--> waitfor  (wait-for graph / deadlock SCC) --> repair (fix advisor)
        |
        v
  report (human-readable + JSON)
```

See `docs/design.md` for the full research design and `STATUS.md` for milestone
progress.

## Scope (Milestone 1)

Supported: `#pragma HLS dataflow`-style stage networks, bounded/affine/parametric
(witness-bounded) loops, static bursts, single-writer/single-reader blocking
FIFOs, feedback edges with initial tokens.

Reported as unsupported / conservatively flagged: data-dependent unbounded loops,
non-blocking read/write, `empty()`/`full()`-driven control, pointer aliasing,
recursion, dynamic stream selection.
