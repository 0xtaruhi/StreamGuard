# Arithmetic structure-stress study

This extends the six small numerical cases; it is not a claim of new complete
application benchmarks. The production StreamGuard engine and upstream
FIFOAdvisor optimizers are unchanged. All outcomes, including deadlock and
timeouts, remain in `hls_work/date2027/structural/`.

## Workloads and fixed choices

- FP32 block centering plus leaky ReLU, 64 inputs, with block lengths cycling
  through 8, 16, 32, and 64. Cascade: 2/4/8/16 modules, 9/17/33/65 FIFOs.
  Parallel bank with ordered join: 2/4/8 branches, 10/20/40 FIFOs.
- Exactly the same arithmetic and testbench across methods; only depth pragmas
  differ. One deterministic vector, one invocation, independent double-precision
  reference. This is modest numerical coverage, not a numerical-accuracy study.
- Vitis 2025.2, xc7z020-clg400-1, 5 ns target; reduction loop requests II=16.
  A requested clock is not a routed timing result.
- Source R2: unchanged candidate generation with a minimum FIFO depth of two.
  Uniform baseline: depth 64 everywhere. Default: depth two everywhere.
- Source sizing budget: 180 seconds per process. Two timeouts (65-FIFO cascade
  and 40-FIFO bank) receive a separately logged exploratory 1,200-second run;
  original timeout records are retained. These overlapping job wall times are
  not controlled speedup measurements.
- Fault localization: individually shrink each `b_i` to two while all other
  FIFOs stay at 64. The seeded target is known, so exact full-FIFO localization
  is checkable. Also test one healthy control per network. One injected site
  per network (`b_{K//2}`) receives independent ordinary RTL co-simulation;
  source-only mutations must not be counted as RTL-validated cases.

## FIFOAdvisor comparison

Build a fresh trace from the uniform solution, never from the StreamGuard
candidate. Run the unchanged random solver with 1,000 samples and seeds
7, 19, 42, 73, 101; the default six-level heuristic; and discrete simulated
annealing with maxfun=100, eight scaling factors, and largest-depth
initialization. Preserve every returned point, feasible sample count, space
size and solver error. Random samples may repeat; never equate samples with
unique configurations. Select minimum predicted latency, breaking ties by
source FIFO bits, within each solver's returned points. Replay seed 7,
heuristic, and annealing in fresh RTL projects. Random-only failure does not
establish failure of FIFOAdvisor as a whole. No feasible sample is not a
proof that no feasible configuration exists.

The previously disclosed local LightningSim width/registered-launch adapter
is frozen in `compat_v2`. The cascade-2 search uses it. The bank search exposed
an additional filename issue: HLS emits `join_r.sched.adb` and its XML maps
`contextFuncName=join` to `contextNormFuncName=join_r`; upstream normalization
only special-cases `read` and `write`, and waits indefinitely for `join`.
Two exploratory bank-2 trace attempts were interrupted at schedule loading,
before any optimization or cache existed. `compat_v3` adds `join` to this
existing reserved-name set, with no event-scheduling change. Its patch is
`lightningsim_2025_reserved_join.patch`. Source names and generated RTL are
unchanged. Trace/RTL agreement is checked separately for every replay; any
disagreement must remain visible, not be repaired by altering measured data.

## Interpretation and evidence

Report source FIFO bits and measured RTL cycles jointly; report physical
resources only when actually routed. R2 failure is evidence of a source/RTL
abstraction gap, not a successful repair. Any additional repair after observing
RTL must be labeled post-HLS and kept separate from the pre-HLS R2 result.
The first 20-FIFO bank R2 run is such a retained deadlock. No blanket capacity,
latency, scalability, or automatic RTL-safety superiority claim follows.

After that failure, `r2_handshake` raises each bypass FIFO to at least
`min(64, block_length + 1)`, leaving all other R2 depths unchanged. This is
an exploratory schedule-margin policy, not an automatically inferred theorem.
It is tested on both failing banks (20 and 40 FIFOs). The original R2 runs
remain distinct failures. The ordinary RTL runs pass at 13,472 and 28,960 bits,
respectively, after adding 96 and 192 bits. Bank-4 RTL reports the cycle
fork_0 → apply_0 → mean_0 → fork_0, with b0 full and m0/a0 empty. The mean loop
has been flattened across block boundaries; a0 is read in stage 0, while the
previous iteration's m0 is written in stage 3. Thus pipeline overlap can put
the next read ahead of the prior block's mean write. This is more than merely
changing the interleaving of the original atomic access sequence.

Post-route validation uses the two four-module networks: cascade R2 and bank
post-HLS repair, each alongside uniform and FIFOAdvisor heuristic (six builds).
They represent the common intermediate scale of both families. Results from
these two cases must not be generalized to all seven networks or all solvers.

## Reproduction

From the project root, use `.venv/bin/python paper/date2027/run_structural.py`
with phases `prepare`, `diagnose`, `hls`, `route`, and `verify` as appropriate.
`prepare` defaults to the original 180-second budget. The two separately logged
extensions use `--cases cascade_k16_n64 bank_k8_n64 --source-budget 1200`.
The completed full-sizing times are 973.01 and 322.03 seconds; both original
180-second timeouts remain recorded. HLS defaults to four concurrent jobs and
resumes completed `result.json` files without overwriting them.

For `search` and `verify`, run the driver with `ls-env` Python, not the project
venv. Load `vivado/2025.2`, set `XILINX_HLS=/tools/Xilinx/2025.2/Vitis`,
`CC=/usr/bin/gcc`, `CXX=/usr/bin/g++`, `__SIM_MATHSTD__=1`, and point
`PYTHONPATH` to the local `hls_work/date2027/compat_v3` directory. The local
environment and adapter remain separate from vendor tools. The original
cascade-2 search used v2; v3 only adds the reserved-name mapping.

Search outputs are retained and never overwritten automatically. An interrupted
partial search needs explicit inspection rather than silently being treated as
complete; the collector checks its completion marker. Run `verify` after all
RTL jobs finish, then `.venv/bin/python paper/date2027/collect_structural.py`.
The collector checks identical arithmetic/testbenches, selected-depth replays,
raw verdicts, prediction agreement records, upstream optimizer hashes, unchanged
production engine hashes, and all report fingerprints. Failed RTL is accepted
as evidence, not converted into an experiment success.
