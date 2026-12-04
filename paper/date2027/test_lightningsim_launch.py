"""Dependency regression for the registered-launch adapter (run in ls-env).

This tiny schedule has an independent producer and a sequential consumer
whose input read and registered child launch share the same FSM state. The
child must wait for that read, but must not wait for its own completion.
The old and adapted calls have equal no-stall duration. No benchmark names,
sizes or target latency numbers enter the correction.
"""
from lightningsim._core import SimulationBuilder
from lightningsim.trace_file import SimulationParameters


def simulate(producer_stage, adapted):
    b = SimulationBuilder()
    b.call(0, 0, 1, 0, False)  # DATAFLOW producer
    b.add_fifo_write(0, producer_stage, 0)
    b.return_("producer", producer_stage)
    b.call(0, 0, 1, 0, True)  # DATAFLOW consumer
    b.add_fifo_read(0, 0, 0)
    b.call(0, int(adapted), 1, int(not adapted), False)
    b.return_("sequential_child", 5)
    b.return_("consumer", 1)
    b.return_("top", 1)
    result = b.finish().execute(SimulationParameters(
        fifo_depths={0: 2}, fifo_widths={0: 32}, axi_delays={},
        ap_ctrl_chain_top_port_count=None))
    child = result.top_module.submodules[1].submodules[0]
    read = next(iter(result.fifo_io.values())).reads[0]
    return child.start, child.end, read


def no_input(adapted):
    b = SimulationBuilder()
    b.call(0, int(adapted), 1, int(not adapted), False)
    b.return_("child", 5)
    b.return_("top", 1)
    result = b.finish().execute(SimulationParameters(
        fifo_depths={}, fifo_widths={}, axi_delays={},
        ap_ctrl_chain_top_port_count=None))
    child = result.top_module.submodules[0]
    return child.start, child.end, result.top_module.end


if __name__ == "__main__":
    assert no_input(False) == no_input(True)
    for delay in [0, 1, 2, 7, 32, 128]:
        old, repaired = simulate(delay, False), simulate(delay, True)
        assert repaired[0] == repaired[2] + 1, (delay, repaired)
        assert repaired[1] - repaired[0] == 5
        assert old[0] < old[2] + 1
    print("PASS: no-stall equivalence and 6 same-state blocking-read regressions")
