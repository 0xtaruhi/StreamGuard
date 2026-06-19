"""YAML IR frontend: parse a design description into a :class:`Program`.

Grammar (see ``docs`` / README for examples)::

    name: <design name>
    actors:
      <actor-name>:
        kind: periodic | finite          # optional, default periodic
        body:
          - write: <channel>             # {write|read}: channel  [+ count: N]
            count: <int>                 # optional, default 1
          - read: <channel>
          - compute: <cycles>            # pure compute, no stream op
          - loop: <trips>                # repeat `body` `trips` times
            body: [ ... ]
            parametric: true|false       # optional: trips was a symbol N
    channels:
      <channel-name>:
        src: <actor>
        dst: <actor>
        width: <bits>                    # optional, default 32
        depth: <int>                     # optional (None => synthesize)
        init_tokens: <int>               # optional, default 0
"""

from __future__ import annotations

from typing import Any, Dict, List

import yaml

from ..ir import (
    ACTOR_PERIODIC,
    Actor,
    Body,
    Channel,
    Compute,
    Loop,
    Program,
    ProgramError,
    Read,
    Write,
)


def load_program(path: str) -> Program:
    """Load and validate a :class:`Program` from a YAML file path."""
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read()
    return parse_program(text, default_name=_stem(path))


def parse_program(text: str, default_name: str = "design") -> Program:
    """Parse and validate a :class:`Program` from YAML text."""
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise ProgramError("top-level YAML must be a mapping")

    name = str(data.get("name", default_name))

    actors: Dict[str, Actor] = {}
    raw_actors = data.get("actors") or {}
    if not isinstance(raw_actors, dict):
        raise ProgramError("'actors' must be a mapping of name -> actor")
    for aname, adef in raw_actors.items():
        actors[str(aname)] = _parse_actor(str(aname), adef or {})

    channels: Dict[str, Channel] = {}
    raw_channels = data.get("channels") or {}
    if not isinstance(raw_channels, dict):
        raise ProgramError("'channels' must be a mapping of name -> channel")
    for cname, cdef in raw_channels.items():
        channels[str(cname)] = _parse_channel(str(cname), cdef or {})

    prog = Program(name=name, actors=actors, channels=channels)
    prog.validate()
    return prog


# ---------------------------------------------------------------------------


def _parse_actor(name: str, adef: Dict[str, Any]) -> Actor:
    kind = str(adef.get("kind", ACTOR_PERIODIC))
    body = _parse_body(adef.get("body") or [], where=f"actor '{name}'")
    return Actor(name=name, body=body, kind=kind)


def _parse_channel(name: str, cdef: Dict[str, Any]) -> Channel:
    if "src" not in cdef or "dst" not in cdef:
        raise ProgramError(f"channel '{name}' needs both 'src' and 'dst'")
    depth = cdef.get("depth")
    return Channel(
        name=name,
        src=str(cdef["src"]),
        dst=str(cdef["dst"]),
        width=int(cdef.get("width", 32)),
        depth=None if depth is None else int(depth),
        init_tokens=int(cdef.get("init_tokens", 0)),
    )


def _parse_body(items: List[Any], where: str) -> Body:
    if not isinstance(items, list):
        raise ProgramError(f"{where}: 'body' must be a list")
    body: Body = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise ProgramError(f"{where}: body item #{i} must be a mapping, got {item!r}")
        body.append(_parse_op(item, where=f"{where} body item #{i}"))
    return body


def _parse_op(item: Dict[str, Any], where: str):
    # Exactly one of the recognized op keys must be present.
    op_keys = [k for k in ("write", "read", "compute", "loop") if k in item]
    if len(op_keys) != 1:
        raise ProgramError(
            f"{where}: each op must have exactly one of write/read/compute/loop, "
            f"found {op_keys or 'none'}"
        )
    key = op_keys[0]

    if key == "write":
        return Write(channel=str(item["write"]), count=int(item.get("count", 1)))
    if key == "read":
        return Read(channel=str(item["read"]), count=int(item.get("count", 1)))
    if key == "compute":
        return Compute(cycles=int(item["compute"]))
    # loop
    return Loop(
        trips=int(item["loop"]),
        body=_parse_body(item.get("body") or [], where=f"{where} loop"),
        parametric=bool(item.get("parametric", False)),
    )


def _stem(path: str) -> str:
    base = path.rsplit("/", 1)[-1]
    return base.rsplit(".", 1)[0] if "." in base else base
