"""Executable finite handshake-group contracts, independent of source ordering.

The caller supplies the scheduled groups. This module does not infer a contract
from arbitrary HLS RTL. Atomic source events are the singleton-group special
case; regrouping/reordering needs its own source-to-hardware justification.
"""
from collections import deque

from .proof import model_digest, validate_model


def check_groups(model, depths, *, exhaustive=False, max_states=2_000_000):
    actors, channels = validate_model(model, depths)
    names = [c["name"] for c in channels]
    ci = {name: i for i, name in enumerate(names)}
    limits = [depths[c] for c in names]
    words = [[[(op, ci[ch]) for op, ch in group] for group in actor["groups"]] for actor in actors]
    lengths = tuple(map(len, words))
    initial = (tuple(0 for _ in actors), tuple(c["initial"] for c in channels))

    def successors(state):
        pcs, occ = state
        for ai, word in enumerate(words):
            if pcs[ai] == len(word):
                continue
            group = word[pcs[ai]]
            if all(occ[ch] < limits[ch] if op == "W" else occ[ch] > 0 for op, ch in group):
                pc2, occ2 = list(pcs), list(occ)
                for op, ch in group:
                    occ2[ch] += 1 if op == "W" else -1
                pc2[ai] += 1
                yield ai, (tuple(pc2), tuple(occ2))

    def deadlock(state, checked):
        pcs, occ = state
        blocked = []
        for ai, word in enumerate(words):
            if pcs[ai] == len(word):
                continue
            for op, ch in word[pcs[ai]]:
                if (op == "W" and occ[ch] == limits[ch]) or (op == "R" and occ[ch] == 0):
                    blocked.append(dict(actor=actors[ai]["name"], op=op, channel=names[ch]))
        return dict(status="deadlock", states_checked=checked, blocked=blocked,
                    stuck_occ=dict(zip(names, occ)), pcs=list(pcs))

    if exhaustive:
        queue, seen = deque([initial]), {initial}
        while queue:
            state = queue.popleft()
            next_states = list(successors(state))
            if not next_states and state[0] != lengths:
                return deadlock(state, len(seen))
            for _, successor in next_states:
                if successor not in seen:
                    if len(seen) >= max_states:
                        raise RuntimeError("grouped exhaustive state budget exceeded")
                    seen.add(successor)
                    queue.append(successor)
        return dict(status="safe", states_checked=len(seen), proof=None)

    state, start, trace = initial, 0, []
    while state[0] != lengths:
        options = list(successors(state))
        if not options:
            return deadlock(state, len(trace) + 1)
        ai, state = min(options, key=lambda pair: (pair[0] - start) % len(actors))
        trace.append(ai)
        start = (ai + 1) % len(actors)
    return dict(status="safe", states_checked=len(trace) + 1,
                proof=dict(format="streamguard-completion-v1", model=model,
                           model_sha256=model_digest(model), depths=dict(depths), trace=trace))


def synthesize_groups(model, *, floor=1, growth="doubling", widths=None):
    """Cost-ranked growth and coordinate minimization for an explicit contract.

    Fixed finite groups admit the same capacity monotonicity as singleton
    accesses. The result is coordinatewise minimal, not a global cost optimum.
    """
    from .cost import fifo_cost
    if type(floor) is not int or floor < 1 or growth not in ("unit", "doubling"):
        raise ValueError("invalid floor or growth strategy")
    caps = {c["name"]: max(floor, c["initial"]) for c in model["channels"]}
    validate_model(model, caps)
    widths = widths or {c: 32 for c in caps}
    ceiling = dict(caps)
    for actor in model["actors"]:
        for group in actor["groups"]:
            for op, ch in group:
                if op == "W":
                    ceiling[ch] += 1
    calls = 0

    def check(candidate):
        nonlocal calls
        calls += 1
        return check_groups(model, candidate)

    while (result := check(caps))["status"] != "safe":
        candidates = sorted({b["channel"] for b in result["blocked"]
                             if b["op"] == "W" and caps[b["channel"]] < ceiling[b["channel"]]})
        if not candidates:
            return dict(status="unfixable", depths=caps, check_calls=calls, check=result)
        target = {c: min(ceiling[c], caps[c] * 2 if growth == "doubling" else caps[c] + 1) for c in candidates}
        chosen = min(candidates, key=lambda c: (fifo_cost(widths[c], target[c]).score, c))
        caps[chosen] = target[chosen]
    lower = {c["name"]: max(floor, c["initial"]) for c in model["channels"]}
    for ch in sorted(caps, key=lambda c: (-widths[c] * caps[c], c)):
        lo, hi = lower[ch], caps[ch]
        while lo < hi:
            middle = (lo + hi) // 2
            candidate = dict(caps, **{ch: middle})
            if check(candidate)["status"] == "safe":
                hi = middle
            else:
                lo = middle + 1
        caps[ch] = lo
    return dict(status="safe", depths=caps, check=check(caps), check_calls=calls)
