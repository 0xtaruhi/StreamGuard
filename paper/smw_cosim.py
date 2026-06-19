import json
import os
import sys
sys.path.insert(0, os.getcwd())
from streamguard.frontend import load_program
from streamguard.hls.emit import emit_design
from streamguard.hls.runner import run_hls
from streamguard.hls import reports

p = load_program("benchmarks/softmax_wide.yaml")
chans = [c.name for c in p.channel_list()]
out = {}

e = emit_design(p, {c: 2 for c in chans})
r = run_hls("hls_work/smw_default", e.design_cpp, e.tb_cpp, e.top,
            do_cosim=True, do_impl=False, timeout=900)
sug = reports.parse_vitis_fifo_suggestions(r.log)
out["default"] = {"cosim": reports.parse_cosim_log(r.log, r.timed_out).verdict,
                  "suggest": sug}
print("default", out["default"], flush=True)

vc = {c: max(2, sug.get(c, 2)) for c in chans}
e = emit_design(p, vc)
r = run_hls("hls_work/smw_vitis", e.design_cpp, e.tb_cpp, e.top,
            do_cosim=True, do_impl=False, timeout=900)
out["vitis"] = {"depths": vc,
                "cosim": reports.parse_cosim_log(r.log, r.timed_out).verdict}
print("vitis", out["vitis"], flush=True)
json.dump(out, open("paper/results_smw_cosim.json", "w"), indent=2)
print("DONE", flush=True)
