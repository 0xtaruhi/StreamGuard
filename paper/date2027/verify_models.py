"""Finite reference models for the DATE revision; no Vitis invocation.

A group issues all its accesses together. The reference is deliberately separate
from StreamGuard's production (singleton-operation) checker. Grouping is supplied
explicitly; this script does not extract a schedule from arbitrary HLS RTL.
"""

from collections import deque
from itertools import product
import json


def gated(n, packed=False):
    pair = (("W", 0), ("W", 1))
    load = [pair] * n if packed else [(op,) for _ in range(n) for op in pair]
    reduce = [(("R", 0),)] * n + [(("W", 2),)]
    consume = [(("R", 2),)] + [(("R", 1),)] * n
    return (load, reduce, consume)


def successors(actors, caps, state):
    pcs, occ = state
    for i, actor in enumerate(actors):
        if pcs[i] == len(actor):
            continue
        group = actor[pcs[i]]
        if all(occ[e] < caps[e] if op == "W" else occ[e] > 0
               for op, e in group):
            next_pcs, next_occ = list(pcs), list(occ)
            next_pcs[i] += 1
            for op, e in group:
                next_occ[e] += 1 if op == "W" else -1
            yield (tuple(next_pcs), tuple(next_occ))


def enumerate_terminals(actors, caps):
    initial = ((0,) * len(actors), (0,) * len(caps))
    seen, work, terminal = {initial}, deque([initial]), set()
    while work:
        state = work.popleft()
        nxt = list(successors(actors, caps, state))
        if not nxt:
            terminal.add(state)
        for target in nxt:
            if target not in seen:
                seen.add(target)
                work.append(target)
    assert len(terminal) == 1, "Finite confluence check failed"
    end = next(iter(terminal))
    return all(pc == len(a) for pc, a in zip(end[0], actors)), len(seen)


def timed_peak(tokens, read_period):
    # Unbounded FIFO, one write every cycle; read eligibility at cycle start.
    occ = peak = written = read = 0
    for t in range((tokens + 1) * read_period + 1):
        w = written < tokens
        r = t % read_period == 0 and occ > 0 and read < tokens
        peak = max(peak, occ + int(w))
        occ += int(w) - int(r)
        written += int(w)
        read += int(r)
    assert read == written == tokens
    return peak


def main():
    rows = []
    configurations = 0
    for n in (2, 3, 4, 8, 16):
        for packed in (False, True):
            minimum = n if packed else n - 1
            for xa, m, xb in product((1, 2), (1, 2), range(1, n + 2)):
                safe, states = enumerate_terminals(gated(n, packed), (xa, xb, m))
                assert safe == (xb >= minimum), (n, packed, xa, m, xb)
                configurations += 1
                if xa == m == 1 and xb in (n - 1, n):
                    rows.append(dict(n=n, packed=packed, xb=xb,
                                     safe=safe, exhaustive_states=states))
    fast, slow = timed_peak(8, 1), timed_peak(8, 4)
    assert slow > fast
    print(json.dumps(dict(configurations=configurations, gated=rows,
                          latency_counterexample={"tokens": 8,
                          "read_period_1_peak": fast,
                          "read_period_4_peak": slow}), indent=2))


if __name__ == "__main__":
    main()
