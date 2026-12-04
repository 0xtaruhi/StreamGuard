# Bounded weakness-closure study (2026-09-17)

The original contribution and all previous measurements are retained. New raw
projects live in `hls_work/date2027/weakness_closure/`. Results, including failures,
are recorded before manuscript conclusions are revised.

1. Complete RTL validation of all 44 single-bypass faults: reuse the seven
   previously tested central indices, run the remaining 37, and compare the
   source-predicted FIFO with the RTL deadlock report. Same arithmetic, inputs,
   part, clock and default directives as the original localization experiment.
2. Explain and test the shallow-channel floor independently of feasibility.
   Depth two permits concurrent producer/consumer guards in a pre-state FIFO;
   it is a throughput policy, not an arbitrary-RTL safety theorem. Sweep floors
   1, 2, 3 and 4 with the same numerical source and output tests.
3. Validate the existing AST-selected phase repair on held-out input lengths
   and reduction IIs, retaining uniform and sized controls on identical repaired
   sources. No circuit-specific stage names or post-RTL depth adjustments.
   The initial matrix is (N, II)=(128, 8), (256, 16) on both four-module
   families. Added before its runs completed: (96, 12), with block lengths
   4/12/24/48, to test non-power-of-two parameters (twelve RTL configurations
   total). All use eight repeated calls.
4. Run FIFOAdvisor on repaired-source baselines too, starting with cascade-4
   and bank-4. Report ties and trade-offs; separate synthesis/trace/search costs.
5. Replace the cyclic DUT's closed-form C branch with execution of its actual
   communicating actor bodies. Keep an independent golden calculation in the
   testbench. Preserve the original six projects as historical evidence.

The experiments do not establish a general RTL refinement verifier, nor are
structural stress networks relabeled as public application benchmarks. Claims
about throughput, resources and clock margin use their own measured metrics.

The `before/` snapshot freezes the current manuscript. Earlier prose-only
audits remain historical unchanged-measurement checks, not audits of new data.

Final bounded matrix: 37 missing faults, 6 concurrent-C feedback cases,
10 new floor cases (reuse 6 prior cases for the full 16-point sweep),
12 held-out configurations, and 8 repaired-source FIFOAdvisor projects
(2 single-call trace baselines and 6 eight-call RTL replays): 73 new HLS runs.
Floor-one II=16 cases were added to complete the matrix before writing its
conclusion. This is a documented research iteration, not a preregistered study.
