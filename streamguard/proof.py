"""Standalone, standard-library-only verifier for finite SPSC completion proofs.

No imports from the extractor, checker, or synthesizer. The proof binds a
concrete access model and capacities, NOT its translation to scheduled RTL.
Groups use pre-state guards and at most one access to each FIFO per group.
For this finite SPSC model, co-enabled actors commute. Termination plus this
diamond property gives a unique terminal state; a checked completion trace
therefore rules out a deadlocked interleaving of the SAME model.
"""
from __future__ import annotations

import hashlib
import json


class InvalidProof(ValueError):
    pass


def model_digest(model):
    return hashlib.sha256(json.dumps(model, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True).encode()).hexdigest()


def validate_model(model, depths):
    """Validate the exact restrictions needed for finite confluence."""
    if not isinstance(model, dict) or model.get("semantics") != "finite-spsc-prestate-groups-v1":
        raise InvalidProof("unsupported semantics (finite SPSC groups required)")
    actors, channels = model.get("actors"), model.get("channels")
    if not isinstance(actors, list) or not isinstance(channels, list):
        raise InvalidProof("actors and channels must be lists")
    if any(not isinstance(a, dict) or not isinstance(a.get("name"), str) for a in actors):
        raise InvalidProof("invalid actors")
    names = [a["name"] for a in actors]
    if len(set(names)) != len(names):
        raise InvalidProof("duplicate actor")
    if any(not isinstance(c, dict) or not isinstance(c.get("name"), str) for c in channels):
        raise InvalidProof("invalid channels")
    cnames = [c["name"] for c in channels]
    if len(set(cnames)) != len(cnames) or not isinstance(depths, dict) or set(depths) != set(cnames):
        raise InvalidProof("duplicate or mismatched channels")
    by_channel = {c["name"]: c for c in channels}
    for c in channels:
        initial, cap = c.get("initial"), depths[c["name"]]
        if c.get("src") not in names or c.get("dst") not in names:
            raise InvalidProof("unknown endpoint")
        if type(initial) is not int or type(cap) is not int or initial < 0 or cap < max(1, initial):
            raise InvalidProof("invalid initial occupancy or capacity")
    for a in actors:
        if a.get("kind", "finite") != "finite":
            raise InvalidProof("periodic actors require a different proof")
        if not isinstance(a.get("groups"), list):
            raise InvalidProof("missing finite event groups")
        for group in a["groups"]:
            if not isinstance(group, list):
                raise InvalidProof("invalid group")
            touched = set()
            for event in group:
                if not isinstance(event, list) or len(event) != 2:
                    raise InvalidProof("invalid event")
                op, ch = event
                if op not in ("W", "R") or not isinstance(ch, str) or ch not in by_channel:
                    raise InvalidProof("invalid FIFO access")
                if ch in touched:
                    raise InvalidProof("multiple accesses to one FIFO in a group")
                touched.add(ch)
                endpoint = "src" if op == "W" else "dst"
                if by_channel[ch][endpoint] != a["name"]:
                    raise InvalidProof("SPSC endpoint violation")
    return actors, channels


def verify_completion(proof, *, expected_model_sha256=None, expected_depths=None):
    """Replay every pre-state guard independently; raise InvalidProof on failure.

    An expected hash binds verification to a separately trusted extracted model.
    Without it, verification establishes only the embedded model's completion.
    A hash is an integrity binding, not a signature or an HLS refinement proof.
    """
    if not isinstance(proof, dict) or proof.get("format") != "streamguard-completion-v1":
        raise InvalidProof("unsupported or missing proof format")
    model, depths = proof.get("model"), proof.get("depths")
    actors, channels = validate_model(model, depths)
    digest = model_digest(model)
    if proof.get("model_sha256") != digest or (expected_model_sha256 is not None and digest != expected_model_sha256):
        raise InvalidProof("model hash mismatch")
    if expected_depths is not None and depths != expected_depths:
        raise InvalidProof("capacity binding mismatch")
    trace = proof.get("trace")
    total = sum(len(a["groups"]) for a in actors)
    if not isinstance(trace, list) or len(trace) != total:
        raise InvalidProof("trace length does not match finite completion")
    pcs = [0] * len(actors)
    occ = {c["name"]: c["initial"] for c in channels}
    peaks = dict(occ)
    for index, ai in enumerate(trace):
        if type(ai) is not int or not 0 <= ai < len(actors) or pcs[ai] >= len(actors[ai]["groups"]):
            raise InvalidProof(f"invalid actor at event {index}")
        group = actors[ai]["groups"][pcs[ai]]
        for op, ch in group:
            if (op == "W" and occ[ch] >= depths[ch]) or (op == "R" and occ[ch] == 0):
                raise InvalidProof(f"blocked {op}({ch}) at event {index}")
        for op, ch in group:
            occ[ch] += 1 if op == "W" else -1
            peaks[ch] = max(peaks[ch], occ[ch])
        pcs[ai] += 1
    if any(pc != len(a["groups"]) for pc, a in zip(pcs, actors)):
        raise InvalidProof("unfinished actor")
    return dict(valid=True, claim="completion of the bound finite SPSC access model",
                model_sha256=digest, events=total, peak_occ=peaks, final_occ=occ,
                rtl_refinement_verified=False)
