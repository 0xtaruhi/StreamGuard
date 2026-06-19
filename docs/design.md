# StreamGuard — Research Design

> Captured from the project brief. This is the reference for the paper and the
> implementation. Target venue: an FPT-style tool paper.

## Title (working)

**StreamGuard: Synthesizing FIFO Depths with Deadlock Certificates for HLS
Dataflow Designs.**

## Problem

FPGA dataflow accelerators (`load → preprocess → compute → normalize → store`)
run stages concurrently, connected by bounded FIFOs (`hls::stream`, `STREAM`
pragma, PIPO/FIFO). Finite FIFO capacity makes functionally-correct streaming
programs deadlock after synthesis:

```
read  needs FIFO non-empty
write needs FIFO non-full
if every actor is blocked on read-empty or write-full → deadlock
```

FIFO too small → deadlock; FIFO too large → wasted BRAM/LUTRAM. Current flows
diagnose this with C/RTL co-simulation, profiling, the Dataflow Viewer, or
dynamic deadlock prevention (auto FIFO resizing during co-sim) — all *after* (or
during) simulation, and heuristic.

## Scope (deliberately bounded)

> For a bounded-FIFO network with static/parametric token access patterns,
> decide whether a **capacity-induced deadlock** exists, and synthesize small
> enough FIFO depths.

The key is **capacity-sensitive wait-for behavior**, not plain cycle detection:
a cycle need not deadlock, and an acyclic graph can still mismatch bursts.

## Motivating example (§3)

```cpp
void A(stream<int>& x, stream<int>& y){ for(i<4) x.write(i); int v=y.read(); }
void B(stream<int>& y, stream<int>& x){ for(i<4) y.write(i); int v=x.read(); }
```

If `depth(x)<4` and `depth(y)<4`: both actors burst-write, fill their FIFOs,
then each waits for space while neither has reached its read → deadlock.
StreamGuard should infer `depth(x) ≥ 4`, `depth(y) ≥ 4`, or suggest interleaving
read/write to lower the required depth.

## System (5 layers)

1. **Dataflow extractor** — YAML IR now; lightweight libclang HLS C++ → IR later;
   MLIR optional.
2. **Stream access analyzer** — per actor, the ordered sequence over `{R_e, W_e,
   compute}`; loops compressed to symbolic patterns where possible.
3. **Capacity-sensitive deadlock checker** — three levels:
   - L1 SDF / static-rate: balance equations `Γ·q = 0`, repetition vector,
     token balance (catches unbounded-buffer, not deadlock).
   - L2 burst-aware depth inference: `depth_e ≥ max_t occ_e(t)` under a legal
     schedule (schedule-aware, not a fixed global order).
   - L3 bounded model checking / SMT fallback for data-dependent regions.
4. **FIFO depth synthesizer** — minimize FPGA buffer cost subject to no reachable
   deadlock and throughput target. Greedy + certificate first; ILP/SMT later.
5. **Back-annotation / repair advisor** — depth↑, loop interleave, actor split,
   initial token on feedback edge.

## Contributions

1. **Capacity-sensitive deadlock model** for FPGA dataflow: blocking read +
   blocking write + finite capacity + actor-local access order + burst + FPGA
   buffer cost.
2. **Compile-time extraction** of stream access patterns, classified
   `Static / Parametric / Dynamic / Unsafe` (e.g. `empty()`/`full()`-driven or
   non-blocking access → Unsafe).
3. **FIFO-depth synthesis with FPGA-aware cost** (LUTRAM vs BRAM vs URAM; a small
   depth change can flip the resource mapping).
4. **Repair advisor** — explains the cycle and offers concrete source fixes.

## Honesty about decidability

General dataflow bounded-memory execution is not always statically decidable
(Lee & Parks). StreamGuard = static certificate for analyzable regions + bounded
verification for dynamic regions + diagnostic warnings for unsupported cases.

## Algorithms

- **Stream Access Automaton** per actor: states are atomic R/W/compute steps with
  guards (`W(x): occ_x<depth_x`, `R(y): occ_y>0`) and occupancy updates.
- **Wait-for graph**: `W(x)` blocked → waits for consumer of `x`; `R(x)` blocked
  → waits for producer of `x`. All-blocked SCC = deadlock (necessary; combine
  with reachable state for sufficiency).
- **Depth synthesis**: `minimize Σ cost_e(depth_e)` s.t. no reachable deadlock
  and throughput ≥ target. Greedy: start depth 1, while deadlock bump the
  smallest-marginal-cost blocking channel; then locally minimize.

## Experiment plan

Baselines: Vitis default depth; manual tuned; global large depth; Vitis dynamic
deadlock prevention; simulation-based DSE (e.g. FIFOAdvisor — *complementary*,
not "we beat it": they are simulation-driven DSE, we are a static
certificate-oriented checker).

Benchmarks (~12–20): linear pipeline (conv/stencil/FIR), fork-join
(softmax/layernorm/reduction), feedback (IIR/iterative solver), systolic
(GEMM/attention), burst memory (load-compute-store DMA), dynamic-ish
(SpMV/BFS → fallback).

Metrics: deadlock detection rate, false pos/neg, FIFO memory reduction vs global
over-provisioning, throughput (II), Fmax/LUT/FF/BRAM, analysis time, debug-time
reduction, certificate size.

Headline target:

> StreamGuard eliminates 100% of FIFO-depth-induced deadlocks on static dataflow
> benchmarks before RTL co-simulation, reducing FIFO storage 35–70% vs global
> over-provisioning, with <1% throughput loss and sub-second to few-second
> analysis.

## Anticipated reviewer attacks & responses

1. *Vitis already has Dataflow Viewer / dynamic deadlock prevention* → those need
   co-sim/profiling; StreamGuard is pre-synthesis + source-level repair;
   complementary.
2. *General deadlock is undecidable* → we don't claim arbitrary C++; certificate
   for static/parametric regions, bounded checker + conservative diagnostics for
   dynamic.
3. *Just FIFO sizing* → no: capacity-sensitive model + compile-time certificate +
   source-level repair; sizing is one output.
4. *Toy benchmarks* → add Vitis dataflow examples, MachSuite-style kernels, real
   softmax/stencil/GEMM/sparse with FPGA PPA.
