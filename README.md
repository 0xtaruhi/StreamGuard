# StreamGuard

**Compile-time deadlock avoidance and FIFO-depth synthesis for HLS dataflow accelerators.**

> **DATE 2027 Regular Paper**: *StreamGuard: Compile-Time Deadlock Avoidance and FIFO Sizing for HLS Dataflow Accelerators*  
> Zhengyi Zhang, Sijing Yang, Yuanda Yang, Zixuan Xiao, and Lingli Wang*  
> State Key Laboratory of Integrated Chips and Systems, Fudan University, Shanghai, China

FPGA dataflow accelerators are built from concurrently executing tasks (HLS
functions / loop nests) connected by bounded FIFOs (`hls::stream`, `STREAM`
pragma, PIPO/FIFO channels). Finite FIFO capacity can turn a *functionally
correct* streaming program into one that **deadlocks after synthesis**: a FIFO
that is too small blocks a writer forever, a FIFO that is too large wastes
BRAM/LUTRAM. Today this is mostly found by trial-and-error C/RTL co-simulation.

StreamGuard moves the check to **compile time**. Given a dataflow design it:

1. extracts each actor's static stream **access pattern**,
2. checks the extracted access model for **capacity-induced deadlock**,
3. **synthesizes** near-minimal, FPGA-cost-aware FIFO depths,
4. emits a verifiable **no-deadlock certificate**, and
5. produces **source-level repair suggestions** when depth alone cannot help.

## Why it is tractable

For finite, fixed-access single-producer/single-consumer networks, co-enabled
actor operations commute and every execution terminates. Their unique terminal
state lets one eager execution decide model completion without enumerating all
interleavings. Explicit, fixed pre-state handshake groups have the same property.
This is a theorem about the specified access model, not arbitrary HLS pipelines.
Periodic lassos witness global activity only. Optional exhaustive checking
(`--exhaustive`) cross-validates small designs.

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

Reusable finite checking and optional doubling growth accelerate full sizing.
Finite results include independently replayable completion evidence:

```bash
.venv/bin/python -m streamguard.cli analyze benchmarks/cpp/softmax.cpp \
    --growth doubling --json /tmp/streamguard-result.json
.venv/bin/python -m streamguard.cli verify-certificate /tmp/streamguard-result.json
```

The verifier checks the embedded model; use `--model-sha256` to bind a separately
trusted model. It does not certify extraction or RTL refinement. Explicit group
contracts can be sized with `analyze-handshakes MODEL.json`. Source-local nested
pipeline risks can be inspected with `suggest-pipeline-repairs DESIGN.cpp`;
`--output NEW.cpp --policy phase_barrier` emits a candidate without overwriting
the input. Candidate edits still require numerical and hardware validation.

For HLS-accurate parsing of a real design, point clang at the Vitis headers
(in 2025.2 they live under `$XILINX_HLS/../Vitis/include`):

```bash
.venv/bin/python -m streamguard.cli analyze my_kernel.cpp \
    --top my_dataflow_top \
    -I "$XILINX_HLS/../Vitis/include"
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

Synthesis has two modes: `--mode robust` (default, ASAP-reference candidates)
and `--mode greedy` (coordinatewise atomic-model minimum). For finite fixed
SPSC access sequences, the model verdict is schedule-independent. Neither mode
alone proves arbitrary HLS RTL safe: grouped handshakes and pipeline stalls
must be validated separately. See `paper/date2027/` for the revised scope and
real FP32 operator experiments. The older resource examples above use
communication-pattern circuits, not full numerical operators.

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

## DATE 2027 Evaluation & Reproduction

Evaluation scripts, benchmarks, and summary results for the DATE 2027 paper live under `paper/date2027/`:

- **Fast software test suite** (324 tests, no Vitis required):
  ```bash
  .venv/bin/python -m pytest -q
  ```
- **Model & handshake verification** (`paper/date2027/verify_models.py`): exhaustive checks across 304 small atomic and grouped-handshake configurations.
- **FP32 numerical kernels** (`paper/date2027/numerical_benchmarks.py`, `run_numerical.py`, `collect_numerical.py`): Softmax and LayerNorm at $N \in \{32, 128\}$, II $\in \{1, 4, 16\}$, plus Vitis iterative FIFO sizing and post-route Vivado implementation (`numerical_results.csv`).
- **Matched FIFOAdvisor baseline** (`paper/date2027/run_matched_baseline.py`, `collect_matched_baseline.py`, `measure_matched_source.py`, `FIFOADVISOR_REPRODUCTION.md`): matched runs with documented LightningSim 0.2.6 compatibility patches (`lightningsim_2025_*.patch`) and pinned lockfile (`fifoadvisor_environment.lock.txt`).
- **9–65 FIFO arithmetic cascades & banks** (`paper/date2027/structural_benchmarks.py`, `run_structural.py`, `collect_structural.py`, `STRUCTURAL_PROTOCOL.md`, `STRUCTURAL_RESULTS.md`): depth-only comparison against FIFOAdvisor random/heuristic/annealing solvers and 44-fault localization.
- **Doubling sizing, completion certificates & source-repair ablation** (`paper/date2027/method_v2/` and `paper/date2027/weakness_closure/`): pre-HLS unit vs. doubling sizing timings, independently verified completion traces (`weakness_closure/certificates/`), eight-call RTL checks, held-out parameter tests, and post-route BRAM/FF/Fmax reports.

## Scope & Limitations

Supported: `#pragma HLS dataflow`-style stage networks, bounded/affine/parametric
(witness-bounded) loops, static bursts, single-writer/single-reader blocking
FIFOs, feedback edges with initial tokens, user-supplied handshake-group contracts,
and AST-level phase-boundary repair (`loop_flatten off`) for nested reduction loops.

Conservatively flagged / out of scope: data-dependent unbounded loops,
non-blocking read/write, `empty()`/`full()`-driven control, shared-memory waits,
ping-pong buffer (PIPO) ownership protocols, pointer aliasing, and automatic RTL
contract recovery.

## Citation

```bibtex
@inproceedings{zhang2027streamguard,
  title     = {StreamGuard: Compile-Time Deadlock Avoidance and FIFO Sizing for HLS Dataflow Accelerators},
  author    = {Zhang, Zhengyi and Yang, Sijing and Yang, Yuanda and Xiao, Zixuan and Wang, Lingli},
  booktitle = {Design, Automation and Test in Europe Conference (DATE)},
  year      = {2027}
}
```
