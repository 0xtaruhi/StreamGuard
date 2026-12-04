"""HLS C++ frontend: extract a StreamGuard :class:`Program` from Vitis-style HLS.

Scope (Milestone 2). The frontend handles the common ``#pragma HLS dataflow``
shape:

    void top(hls::stream<T>& in, hls::stream<T>& out) {
    #pragma HLS dataflow
        hls::stream<T> s1, s2;
        stageA(in, s1);
        stageB(s1, s2);
        stageC(s2, out);
    }

* The function carrying ``#pragma HLS dataflow`` is the *top*. Each call inside it
  is an actor instance; each ``hls::stream`` local/parameter is a channel.
* For each actor, the called function's body is walked **in program order** to
  recover its stream access pattern: ``.write()`` -> Write, ``.read()`` -> Read,
  affine ``for`` loops -> Loop (constant bound) or a witness-bounded parametric
  Loop, and stream ops on the top's external I/O streams -> always-enabled
  no-ops (the environment never blocks).
* Channel direction is inferred from how each stage uses its formal parameter
  (writes -> the stage is the src; reads -> the stage is the dst).
* ``empty()`` / ``full()`` / ``read_nb()`` / ``write_nb()`` / unbounded
  (``while``) loops are recorded as *unsafe / unsupported* notes on the Program;
  the analysis still runs on the blocking ops but the report flags reduced
  confidence.

Parsing uses libclang (``pip install libclang`` bundles the native library). A
minimal ``hls_stream.h`` shim is bundled so designs parse offline; for
HLS-accurate parsing pass ``clang_args=['-I', '<XILINX_HLS>/include']``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from ..ir import (
    ACTOR_FINITE,
    ACTOR_PERIODIC,
    Actor,
    Body,
    Channel,
    Loop,
    Program,
    Read,
    Write,
)

_SHIM_INCLUDE = os.path.join(os.path.dirname(__file__), "include")

# Default scalar widths (bits) by spelling of the stream element type.
_SCALAR_WIDTHS = {
    "bool": 1,
    "char": 8,
    "signed char": 8,
    "unsigned char": 8,
    "short": 16,
    "unsigned short": 16,
    "int": 32,
    "unsigned int": 32,
    "unsigned": 32,
    "float": 32,
    "long": 64,
    "unsigned long": 64,
    "long long": 64,
    "double": 64,
}

_STREAM_READ = {"read", "read_nb"}
_STREAM_WRITE = {"write", "write_nb"}
_STREAM_UNSAFE = {"empty", "full", "read_nb", "write_nb", "front", "back"}

# Witness trip count used for parametric (non-constant) loop bounds.
DEFAULT_WITNESS = 8


class CppFrontendError(RuntimeError):
    """Raised when the HLS C++ frontend cannot extract a usable program."""


def _import_clang():
    try:
        import clang.cindex as cindex  # type: ignore
    except Exception as exc:  # pragma: no cover - import guard
        raise CppFrontendError(
            "libclang is required for the HLS C++ frontend. Install it with "
            "`uv pip install libclang` (or `pip install libclang`)."
        ) from exc
    return cindex


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def load_program(
    path: str,
    top: Optional[str] = None,
    clang_args: Optional[List[str]] = None,
    kind: str = ACTOR_FINITE,
    witness: int = DEFAULT_WITNESS,
    std: str = "c++14",
) -> Program:
    """Extract a :class:`Program` from an HLS C++ source file.

    ``kind`` is the actor kind assigned to extracted stages (``finite`` models a
    single dataflow-region invocation, matching a single-shot deadlock analysis;
    ``periodic`` models steady-state re-execution).
    """
    cindex = _import_clang()
    args = ["-std=" + std, "-I", _SHIM_INCLUDE, "-ferror-limit=0"]
    if clang_args:
        args += list(clang_args)

    index = cindex.Index.create()
    tu = index.parse(
        path,
        args=args,
        options=cindex.TranslationUnit.PARSE_DETAILED_PROCESSING_RECORD,
    )
    errors = [str(d) for d in tu.diagnostics if d.severity >= cindex.Diagnostic.Error]
    if errors:
        raise CppFrontendError("C++ parsing failed; no analysis result is valid:\n" + "\n".join(errors))
    ext = _Extractor(cindex, tu, path, kind=kind, witness=witness)
    return ext.build(top)


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


@dataclass
class _StreamParam:
    name: str  # formal parameter name
    width: int


@dataclass
class _FuncDef:
    name: str
    cursor: object
    params: List[_StreamParam] = field(default_factory=list)
    param_index: Dict[str, int] = field(default_factory=dict)  # name -> position


class _Extractor:
    def __init__(self, cindex, tu, path: str, kind: str, witness: int):
        self.cx = cindex
        self.tu = tu
        self.path = os.path.abspath(path)
        self.kind = kind
        self.witness = witness
        self.notes: List[str] = []
        self.funcs: Dict[str, _FuncDef] = {}
        self._index_functions()
        self._pragma_lines = self._scan_dataflow_pragmas(path)

    # -- setup ------------------------------------------------------------
    def _in_main_file(self, cursor) -> bool:
        f = cursor.location.file
        return bool(f) and os.path.abspath(f.name) == self.path

    def _index_functions(self) -> None:
        CK = self.cx.CursorKind
        for c in self.tu.cursor.walk_preorder():
            if c.kind == CK.FUNCTION_DECL and c.is_definition() and self._in_main_file(c):
                fd = _FuncDef(name=c.spelling, cursor=c)
                for position, p in enumerate(c.get_arguments()):
                    w = _stream_param_width(self.cx, p)
                    if w is not None:
                        # Actual call arguments include scalar/array parameters,
                        # not just streams. Keep their original positions.
                        fd.param_index[p.spelling] = position
                        fd.params.append(_StreamParam(p.spelling, w))
                # last definition wins (handles redecl)
                self.funcs[c.spelling] = fd

    def _scan_dataflow_pragmas(self, path: str) -> List[int]:
        lines: List[int] = []
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for i, line in enumerate(fh, start=1):
                s = line.strip().lower()
                if s.startswith("#pragma") and "hls" in s and "dataflow" in s:
                    lines.append(i)
        return lines

    # -- top discovery ----------------------------------------------------
    def _find_top(self, top: Optional[str]) -> _FuncDef:
        if top is not None:
            if top not in self.funcs:
                raise CppFrontendError(f"top function '{top}' not found")
            return self.funcs[top]

        # Functions whose body line range contains a dataflow pragma.
        candidates = []
        for fd in self.funcs.values():
            extent = fd.cursor.extent
            lo, hi = extent.start.line, extent.end.line
            if any(lo <= pl <= hi for pl in self._pragma_lines):
                candidates.append(fd)
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            raise CppFrontendError(
                "multiple #pragma HLS dataflow functions found "
                f"({', '.join(c.name for c in candidates)}); pass top=..."
            )
        # Fallback: a function that calls >=2 other defined functions and
        # declares hls::stream locals.
        for fd in self.funcs.values():
            if self._looks_like_top(fd):
                self.notes.append(
                    f"no '#pragma HLS dataflow' found; inferred top '{fd.name}' "
                    "from structure"
                )
                return fd
        raise CppFrontendError(
            "could not locate a dataflow top function; pass top=... or add "
            "#pragma HLS dataflow"
        )

    def _looks_like_top(self, fd: _FuncDef) -> bool:
        CK = self.cx.CursorKind
        callees, has_stream_local = 0, False
        for n in fd.cursor.walk_preorder():
            if n.kind == CK.CALL_EXPR and n.spelling in self.funcs:
                callees += 1
            if n.kind == CK.VAR_DECL and _stream_param_width(self.cx, n) is not None:
                has_stream_local = True
        return callees >= 2 and has_stream_local

    # -- build ------------------------------------------------------------
    def build(self, top: Optional[str]) -> Program:
        CK = self.cx.CursorKind
        topfd = self._find_top(top)

        # External I/O streams = top's own stream parameters (environment ends).
        external = {p.name for p in topfd.params}
        ext_widths = {p.name: p.width for p in topfd.params}

        # Internal channel variables declared in the top body.
        channel_width: Dict[str, int] = dict(ext_widths)
        for n in topfd.cursor.walk_preorder():
            if n.kind == CK.VAR_DECL:
                w = _stream_param_width(self.cx, n)
                if w is not None and not _is_parameter(self.cx, n):
                    channel_width[n.spelling] = w

        # Walk the top body in order; each call to a known function is an actor.
        actors: Dict[str, Actor] = {}
        # channel -> {"writers": [...], "readers": [...]}
        endpoints: Dict[str, Dict[str, List[str]]] = {}
        used_names: Dict[str, int] = {}

        for call in self._ordered_calls(topfd.cursor):
            fname = call.spelling
            if fname not in self.funcs:
                continue
            callee = self.funcs[fname]
            arg_cursors = [a for a in call.get_arguments()]
            # Map each formal stream param -> actual channel variable name.
            formal_to_chan: Dict[str, str] = {}
            for fp in callee.params:
                pos = callee.param_index[fp.name]
                if pos >= len(arg_cursors):
                    continue
                actual = _decl_ref_name(self.cx, arg_cursors[pos])
                if actual is None:
                    self.notes.append(
                        f"call to '{fname}': non-variable stream argument at "
                        f"position {pos}; skipped"
                    )
                    continue
                formal_to_chan[fp.name] = actual

            actor_name = _unique(used_names, fname)
            body = self._extract_body(
                callee.cursor, formal_to_chan, external
            )
            actors[actor_name] = Actor(name=actor_name, body=body, kind=self.kind)

            # Record endpoints from how the body uses each channel.
            self._record_endpoints(body, actor_name, endpoints)

        channels = self._build_channels(endpoints, channel_width, external)

        prog = Program(name=topfd.name, actors=actors, channels=channels)
        prog.notes = list(self.notes)
        prog.validate()
        return prog

    def _ordered_calls(self, top_cursor):
        """Yield CALL_EXPR cursors in source order within the top body."""
        CK = self.cx.CursorKind
        calls = []
        for n in top_cursor.walk_preorder():
            if n.kind == CK.CALL_EXPR and n.spelling in self.funcs:
                calls.append(n)
        calls.sort(key=lambda c: (c.location.line, c.location.column))
        return calls

    # -- body extraction --------------------------------------------------
    def _extract_body(self, func_cursor, formal_to_chan, external) -> Body:
        CK = self.cx.CursorKind
        # Find the function's COMPOUND_STMT.
        compound = None
        for c in func_cursor.get_children():
            if c.kind == CK.COMPOUND_STMT:
                compound = c
                break
        if compound is None:
            return []
        return self._walk_stmts(compound, formal_to_chan, external)

    def _walk_stmts(self, node, formal_to_chan, external) -> Body:
        CK = self.cx.CursorKind
        body: Body = []
        for child in node.get_children():
            self._walk_one(child, formal_to_chan, external, body)
        return body

    def _walk_one(self, node, formal_to_chan, external, body: Body) -> None:
        CK = self.cx.CursorKind
        k = node.kind

        if k == CK.FOR_STMT:
            trips, parametric = self._loop_trips(node)
            loop_body = self._loop_body(node, formal_to_chan, external)
            if loop_body:
                body.append(Loop(trips=max(trips, 0), body=loop_body,
                                 parametric=parametric))
            return
        if k in (CK.WHILE_STMT, CK.DO_STMT):
            self.notes.append(
                "data-dependent while/do loop encountered; modeled with a "
                f"witness trip count of {self.witness} (parametric)"
            )
            loop_body = self._loop_body(node, formal_to_chan, external)
            if loop_body:
                body.append(Loop(trips=self.witness, body=loop_body,
                                 parametric=True))
            return

        # A stream member call?
        info = self._member_call(node)
        if info is not None:
            objname, method = info
            if method in _STREAM_UNSAFE and method not in ("read_nb", "write_nb"):
                # empty()/full()/front()/back(): control/inspection -> unsafe.
                self.notes.append(
                    f"unsafe stream control '{method}()' on '{objname}' "
                    "(empty/full/front/back); not modeled"
                )
                return
            if method in ("read_nb", "write_nb"):
                self.notes.append(
                    f"non-blocking '{method}()' on '{objname}' modeled as a "
                    "blocking op; verdict is approximate"
                )
            if objname in formal_to_chan:
                target = formal_to_chan[objname]
                if target in external:
                    # External I/O stream: environment never blocks -> no-op.
                    return
                if method in _STREAM_WRITE:
                    body.append(Write(channel=target))
                elif method in _STREAM_READ:
                    body.append(Read(channel=target))
                return
            # A local stream inside a stage (out of scope) — note it.
            self.notes.append(
                f"stream op '{method}()' on non-channel '{objname}' "
                "(stage-local stream) ignored"
            )
            return

        # Recurse into nested blocks / control flow we don't special-case.
        for child in node.get_children():
            self._walk_one(child, formal_to_chan, external, body)

    def _loop_body(self, for_node, formal_to_chan, external) -> Body:
        CK = self.cx.CursorKind
        children = list(for_node.get_children())
        # The loop body is the last child (COMPOUND_STMT or single stmt).
        if not children:
            return []
        bnode = children[-1]
        if bnode.kind == CK.COMPOUND_STMT:
            return self._walk_stmts(bnode, formal_to_chan, external)
        out: Body = []
        self._walk_one(bnode, formal_to_chan, external, out)
        return out

    def _loop_trips(self, for_node) -> Tuple[int, bool]:
        """Best-effort constant trip count for ``for (i=A; i<B; i++)``."""
        CK = self.cx.CursorKind
        children = list(for_node.get_children())
        # Expect [init, cond, inc, body] but any may be missing.
        cond = None
        for c in children[:-1]:
            if c.kind == CK.BINARY_OPERATOR:
                cond = c
                break
        if cond is None:
            return self.witness, True
        toks = [t.spelling for t in cond.get_tokens()]
        # Look for the comparison operator and an integer literal bound.
        bound = None
        op = None
        for i, t in enumerate(toks):
            if t in ("<", "<=", ">", ">=", "!="):
                op = t
                rhs = toks[i + 1 :]
                bound = _first_int(rhs)
                break
        start = _init_start(toks)
        if bound is None:
            return self.witness, True
        if op == "<":
            trips = bound - start
        elif op == "<=":
            trips = bound - start + 1
        elif op == "!=":
            trips = bound - start
        else:
            return self.witness, True
        return max(trips, 0), False

    def _member_call(self, node) -> Optional[Tuple[str, str]]:
        """If ``node`` is ``obj.method(...)`` on a stream, return (obj, method)."""
        CK = self.cx.CursorKind
        if node.kind != CK.CALL_EXPR:
            return None
        method = node.spelling
        if method not in _STREAM_READ | _STREAM_WRITE | _STREAM_UNSAFE:
            return None
        for c in node.get_children():
            if c.kind == CK.MEMBER_REF_EXPR:
                obj = _decl_ref_name(self.cx, c)
                if obj is not None:
                    return obj, method
        return None

    # -- endpoints & channels --------------------------------------------
    def _record_endpoints(self, body: Body, actor: str, endpoints) -> None:
        for op in _iter_ops(body):
            if isinstance(op, Write):
                endpoints.setdefault(op.channel, _ep()).setdefault(
                    "writers", []
                )
                if actor not in endpoints[op.channel]["writers"]:
                    endpoints[op.channel]["writers"].append(actor)
            elif isinstance(op, Read):
                endpoints.setdefault(op.channel, _ep())
                if actor not in endpoints[op.channel]["readers"]:
                    endpoints[op.channel]["readers"].append(actor)

    def _build_channels(self, endpoints, width, external) -> Dict[str, Channel]:
        channels: Dict[str, Channel] = {}
        for chan, ep in endpoints.items():
            writers, readers = ep["writers"], ep["readers"]
            if not writers or not readers:
                # Only one internal endpoint -> connects to environment; such a
                # channel cannot cause a capacity deadlock, so drop it. (Its ops
                # were already emitted as no-ops for external streams; for an
                # internal channel with a missing end we note it.)
                if chan not in external:
                    self.notes.append(
                        f"channel '{chan}' has "
                        f"{'no writer' if not writers else 'no reader'} among "
                        "extracted actors; dropped from the deadlock model"
                    )
                continue
            channels[chan] = Channel(
                name=chan,
                src=writers[0],
                dst=readers[0],
                width=width.get(chan, 32),
            )
        return channels


# ---------------------------------------------------------------------------
# Small AST helpers
# ---------------------------------------------------------------------------


def _ep() -> Dict[str, List[str]]:
    return {"writers": [], "readers": []}


def _unique(used: Dict[str, int], name: str) -> str:
    if name not in used:
        used[name] = 1
        return name
    used[name] += 1
    return f"{name}#{used[name]}"


def _iter_ops(body: Body):
    for op in body:
        if isinstance(op, Loop):
            yield from _iter_ops(op.body)
        else:
            yield op


def _is_parameter(cindex, cursor) -> bool:
    return cursor.kind == cindex.CursorKind.PARM_DECL


def _decl_ref_name(cindex, cursor) -> Optional[str]:
    """Name of the variable a cursor (decl-ref / member base / arg) refers to."""
    CK = cindex.CursorKind
    if cursor.kind == CK.DECL_REF_EXPR:
        return cursor.spelling
    if cursor.kind == CK.MEMBER_REF_EXPR:
        for c in cursor.get_children():
            n = _decl_ref_name(cindex, c)
            if n:
                return n
        return None
    # Unwrap implicit casts / parens.
    for c in cursor.get_children():
        n = _decl_ref_name(cindex, c)
        if n:
            return n
    return None


def _stream_param_width(cindex, cursor) -> Optional[int]:
    """If ``cursor``'s type is ``hls::stream<T>`` (maybe ref), return T's width."""
    t = cursor.type
    spelling = t.spelling
    # Strip reference / cv-qualifiers for the check.
    base = spelling.replace("&", "").strip()
    if "hls::stream<" not in base:
        return None
    inner = base[base.index("hls::stream<") + len("hls::stream<"):]
    # Match the matching '>' (handle one level of nesting like ap_int<32>).
    depth = 1
    arg = []
    for ch in inner:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
            if depth == 0:
                break
        arg.append(ch)
    elem = "".join(arg).strip()
    # Drop a trailing ", DEPTH" template arg if present at top level.
    elem = elem.split(",")[0].strip()
    return _type_width(elem)


def _type_width(elem: str) -> int:
    elem = elem.strip()
    if elem in _SCALAR_WIDTHS:
        return _SCALAR_WIDTHS[elem]
    # ap_int<N> / ap_uint<N> / ap_fixed<N,...> / ac_int<N,...>
    for tag in ("ap_uint<", "ap_int<", "ap_fixed<", "ap_ufixed<", "ac_int<"):
        if tag in elem:
            inner = elem[elem.index(tag) + len(tag):]
            n = _first_int(_tokenize_ints(inner))
            if n:
                return n
    return 32  # sensible default


def _first_int(tokens: List[str]) -> Optional[int]:
    for t in tokens:
        ts = t.strip()
        if ts.lstrip("-").isdigit():
            return int(ts)
    return None


def _tokenize_ints(s: str) -> List[str]:
    out, cur = [], ""
    for ch in s:
        if ch.isdigit() or (ch == "-" and not cur):
            cur += ch
        else:
            if cur:
                out.append(cur)
                cur = ""
    if cur:
        out.append(cur)
    return out


def _init_start(cond_tokens: List[str]) -> int:
    """Assume loops start at 0 unless we can see otherwise (best-effort)."""
    return 0
