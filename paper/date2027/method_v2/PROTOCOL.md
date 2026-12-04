# V2 evidence protocol

Use `.venv/bin/python` from the repository. Vitis runs load `vivado/2025.2` through
`/etc/profile.d/zz-tools-lmod.sh`; part xc7z020-clg400-1, target 5 ns.

1. `snapshot_baseline.py` freezes v1 once, refusing overwrite.
2. `benchmark.py --run-name UNIQUE_NAME` compiles each original structural
   source, measures three full runs of unit and doubling growth, verifies the
   completion proof independently, and records all capacities and code hashes.
   V1 historical wall times are not controlled paired speedup measurements.
3. `hardware.py --policy POLICY --depth-mode DEPTHS --vectors 8` generates new
   projects only. Policies are default, all-FRP, source-targeted FRP, and
   source-targeted phase barriers. Depths are v1 R2, doubling R2, uniform, or
   the earlier FIFOAdvisor heuristic's selected vector. Output paths identify
   policy, depth origin and vector count. Existing directories are not reset.
4. Eight-vector testbenches retain the independently accumulated double
   reference, check every output with the old tolerance, and call top eight
   times. Each vector has a distinct RNG seed. Vitis can overlap transactions;
   multi-call latencies/intervals are not compared directly with old single-call
   numbers. C simulation, trace generation and RTL post-check each execute the
   testbench, so a successful log has 24 `NUMERICAL_PASS vectors=1` records.
5. `route.py` exports implementation only for a PASS candidate, into its own
   generated project, retaining earlier cosimulation logs and JSON. Route
   reports are not replaced by synthesis estimates.

The existing generic log parser labels RTL numerical mismatch `CSIM_FAIL`.
For these experiments also inspect the RTL report and NUMERICAL_FAIL records:
it is a failed C/RTL numerical check, not necessarily a C-simulation failure.
Deadlock, output mismatch, compiler error and timeout must remain distinct in
the written interpretation. A failed candidate is not eligible for PPA claims.

FRP and loop-flatten directives are existing vendor capabilities:
https://docs.amd.com/r/en-US/ug1448-hls-guidance/Pipeline-Styles
https://docs.amd.com/r/en-US/ug1399-vitis-hls/Loop_flatten
The research implementation contribution is the model-qualified diagnosis,
candidate generation and independently checked evidence, not the directives.
