# FIFOAdvisor reproduction on the shared numerical kernels

This is an internal reproduction record. The original width-only adapter was
incomplete; its failures remain below as historical evidence. The registered-
launch correction described next resolves the known causal mismatch. This is
a disclosed local LightningSim adaptation, not a stock-tool reproduction or
a claim that the published tool fails on its supported environment.

## Matched v2 protocol and the causal fix

In generated `top_normalize.v`, the registered child `ap_start` is gated by
both `m_empty_n` and `s_empty_n`. The old trace launched the child before these
reads: on layernorm N=32 it ran at cycles 2--83 while the reads happened at 205.
Consequently the downstream FIFO drained before its gate opened, suppressing
a real deadlock. The backend deliberately makes a `SubcallStart` event
unstalled within its stage, so merely adding a one-cycle start delay misses
the blocking inputs in that launch state.

`lightningsim_2025_launch.patch` represents sequential registered launches at
`start_stage+1` with zero extra start delay, instead of at `start_stage` with
delay one. It preserves the no-stall start time but includes the previous
state's stalls; dataflow and pipelined launches are untouched. Calls whose
reported end is not after their start are unchanged. No kernel names, loop
bounds, desired FIFO depths, or target latency numbers enter this correction.
This **does change the simulator's dependency interpretation**, unlike the
earlier width-only patch. It does not change FIFOAdvisor's evaluator or search
implementation. Both upstream Python files are hash-checked against the clone.

`test_lightningsim_launch.py` checks no-stall equivalence and six independent
same-state read/launch schedules. Fresh traces on the four old single-call
candidates give 248/728 softmax cycles and 255/639 layernorm cycles, all exactly
equal to RTL; default and N-1 configurations are again predicted to deadlock.
The fix is validated on this study's schedules, not certified for arbitrary
Vitis 2025.2 designs or newer AXI interfaces.

The definitive study uses six cases: both kernels at N=32/128, requested II=1,
plus both at N=128, requested II=16. Each case starts from **uniform depth N**,
so FIFOAdvisor does not require a StreamGuard recommendation as its input.
Uniform, R2, and selected FIFOAdvisor depths each get a fresh, output-checked,
single-call RTL project. R2 is the source candidate with a fixed depth floor of
two, not the raw candidate. Only depth pragmas differ; testbenches are identical.
The two II=16 FIFOAdvisor selections also get new post-route implementation.

Upstream `RandomSearchOptimizer` runs 1,000 points for each seed 7, 19, 42, 73,
101. Its physical replay policy is fixed in advance: minimum predicted latency,
then minimum source FIFO bits. This is an explicit tie-break used for this
comparison, not a new claimed published scalar objective. All 30,000 sampled
points are retained, including repeats and deadlocks; these small problems have
only 4--81 distinct points in the upstream design space. We do not imply that
30,000 distinct configurations were verified by RTL.

Timing boundaries are separate: source extraction plus full sizing (three
serial repeats), HLS synthesis from its command log, cold trace creation, and
search (five seeds). A custom LSEnv constructor supplies a fingerprinted cache
instead of the upstream fixed `trace.pkl`; inherited evaluation methods and
the search implementation are unchanged. The prior caches are not overwritten.
An additional six runs of the actual upstream `fifo-advisor` CLI use copied
validated caches in the new uniform solutions. Their seed-7 results are checked
point-by-point against the API: FIFO depths, deadlock, latency, and BRAM estimate
must agree for all 6,000 evaluations. These are reproduction checks, not another
six seeds or 6,000 additional distinct search points.
`collect_matched_baseline.py` compares predictions with RTL, checks shared
sources/testbenches, and writes the result table with raw-report hashes.

Final outcome: all 18 new RTL projects pass numerical checks. All 56
prediction/RTL comparisons agree, including the 16 held-out II=4 checks.
The two new II=16 routed selections meet 5 ns and exactly reproduce R2's
LUT/FF/BRAM18/DSP and achieved period: softmax 2292/4011/2/14, 4.773 ns;
layernorm 2101/4214/2/10, 4.430 ns. FIFOAdvisor's modeled BRAM counts are
retained in raw search records but are not substituted for these physical
measurements. The result is matching configurations before HLS, not
superiority over FIFOAdvisor in latency or physical resources.

The eight-call problem is not guessed to be a parser error: upstream
`resolve_trace` explicitly returns after the first top-level call. Single-call
workloads respect that limitation; no claim about optimized repeated-transaction
throughput follows from this comparison. The eight-input functional experiments
are recorded separately in the main numerical matrix.

## Matched v2 commands

```bash
.venv/bin/python paper/date2027/run_matched_baseline.py prepare --workers 3
.venv/bin/python paper/date2027/measure_matched_source.py
source /etc/profile.d/zz-tools-lmod.sh
module load vivado/2025.2
export XILINX_HLS=/tools/Xilinx/2025.2/Vitis
export PYTHONPATH="$PWD/hls_work/date2027/compat_v2"
export CC=/usr/bin/gcc CXX=/usr/bin/g++ __SIM_MATHSTD__=1
hls_work/date2027/deps/bin/micromamba run -p "$PWD/hls_work/date2027/ls-env" \
  python paper/date2027/test_lightningsim_launch.py
hls_work/date2027/deps/bin/micromamba run -p "$PWD/hls_work/date2027/ls-env" \
  python paper/date2027/run_matched_baseline.py search
hls_work/date2027/deps/bin/micromamba run -p "$PWD/hls_work/date2027/ls-env" \
  python paper/date2027/run_matched_baseline.py cli
.venv/bin/python paper/date2027/run_matched_baseline.py replay --workers 3
.venv/bin/python paper/date2027/collect_matched_baseline.py
```

`compat_v2/lightningsim` is a fresh copy of the installed package with both
`lightningsim_2025_compat.patch` and `lightningsim_2025_launch.patch` applied.
The original package and `compat/` width-only copy are preserved. Source-only
timings intentionally refuse to overwrite existing measurements.

## Versions and isolated environment

- FIFOAdvisor public source: `https://github.com/sharc-lab/fifo-advisor`, commit
  `bc49e7218157c2786e8279ed5592b5374c895343`; optimizer code is unchanged.
- LightningSim conda package: 0.2.6, as pinned by FIFOAdvisor's environment.
- Reference source checkout: `https://github.com/sharc-lab/LightningSim`, commit
  `1abd9a6b679e07fceff79b6617eb993c465be6fd` (not built for these experiments).
- Vitis HLS/Vivado 2025.2, Zynq-7020, 5 ns, the same generated operator C++
  and independent numerical references used by StreamGuard's experiments.
- `fifoadvisor_environment.lock.txt` records the installed conda packages.
  The environment and source checkouts are under `hls_work/date2027/`.
  No global Python or vendor installation was modified.

The local environment required `libxml2<2.14` for the LightningSim extension's
`libxml2.so.2` dependency. The module's `XILINX_HLS` points to a nonexistent
`Vitis_HLS`; override it to `/tools/Xilinx/2025.2/Vitis` for LightningSim.
Tracing uses host `/usr/bin/gcc` and `/usr/bin/g++` with `__SIM_MATHSTD__=1`.
Without this supported makefile flag, the host binary hangs before main in
the vendor `libhlsm-CLANG39.so` math library's static initializer. The flag
changes host math implementation, so it is disclosed, not treated as stock
execution. HLS synthesis and ordinary RTL co-simulation still use vendor IP.

## Historical width-only attempt and observed disagreement

The stock trace resolver assumes the last CDFG edge of a FIFO write supplies
its payload. Vitis 2025.2 can append a control edge (type 4). The local
`lightningsim_2025_compat.patch` selects the two data INPUT edges (type 1)
before locating the payload width. It changes no optimizer or timing rules.
Only the copied package in `hls_work/date2027/compat/` is patched.

The eight-invocation numerical testbench exposes another mismatch: repeated
FIFO names and FIFO IDs not present in the compiled simulation. Therefore
`baseline_candidate` is a separate fresh HLS project with one deterministic
pseudorandom input vector. It has exactly the same operator C++ and capacities
as the eight-vector candidate, and is also checked by ordinary RTL co-sim.

`run_fifoadvisor.py` runs upstream `RandomSearchOptimizer`, seed 7, 1,000 points.
It records cold/cached trace setup separately from search, and retains all
sampled points, not only a selected summary. For physical replay the selection
rule is minimum predicted latency, then minimum source FIFO bits; this is our
explicit tie-break policy, not a claimed published scalar objective.

All four selected vectors were independently re-synthesized in fresh
`baseline_fifoadvisor` projects. Every one deadlocked in ordinary RTL despite
the trace predicting completion. Known-good candidate latency also disagrees:
softmax N=32/128 predicts 213/513 cycles versus RTL 248/728; layer normalization
predicts 206/494 versus RTL 255/639. Treat the adapter as incomplete. These
results diagnose a local compatibility problem, not a fair comparison of
the two algorithms. Vendor iterative sizing plus static-depth replay provides
the usable on-toolchain automatic baseline in this revision.

## Commands (repository root, after environment preparation)

```bash
source /etc/profile.d/zz-tools-lmod.sh
module load vivado/2025.2
export XILINX_HLS=/tools/Xilinx/2025.2/Vitis
export PYTHONPATH="$PWD/hls_work/date2027/compat"
export CC=/usr/bin/gcc CXX=/usr/bin/g++ __SIM_MATHSTD__=1
hls_work/date2027/deps/bin/micromamba run -p "$PWD/hls_work/date2027/ls-env" \
  python paper/date2027/run_fifoadvisor.py \
  softmax_n32_ii1 softmax_n128_ii1 layernorm_n32_ii1 layernorm_n128_ii1
.venv/bin/python paper/date2027/replay_external_depths.py \
  softmax_n32_ii1 softmax_n128_ii1 layernorm_n32_ii1 layernorm_n128_ii1 \
  --method fifoadvisor --workers 2
```

Raw JSON lives at `hls_work/date2027/numerical/<case>/fifoadvisor_baseline_candidate_seed7.json`.
The earlier failed multi-invocation runs remain separately recorded. Raw
CSIM, synthesis and RTL logs are in each replay directory; no failed case is
removed from the numerical evidence manifest.
