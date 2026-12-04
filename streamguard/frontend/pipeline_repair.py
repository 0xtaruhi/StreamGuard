"""Source-local suggestions for read-ahead stalls in nested reduction loops.

This detects a risk pattern, not a complete deadlock analysis or RTL proof:
a pipelined read-only inner loop followed by an output, repeated by an outer
loop. A stalling flattened pipeline can hold that output when the next input
is absent. Requesting FRP is a vendor-supported repair candidate; scheduling
acceptance, numerical correctness, resources and timing must be checked.
"""
from dataclasses import asdict, dataclass
from pathlib import Path
import re

from .cpp_frontend import CppFrontendError, _Extractor, _SHIM_INCLUDE, _import_clang


@dataclass(frozen=True)
class PipelineRisk:
    actor: str
    pragma_line: int
    outer_trips: int
    burst_reads: int
    read_streams: tuple[str, ...]
    output_streams: tuple[str, ...]
    original: str
    replacement: str


def find_pipeline_risks(path, *, top=None, clang_args=None):
    cx = _import_clang()
    path = str(Path(path).resolve())
    tu = cx.Index.create().parse(path, args=["-std=c++14", "-I", _SHIM_INCLUDE] + list(clang_args or []))
    errors = [str(d) for d in tu.diagnostics if d.severity >= cx.Diagnostic.Error]
    if errors:
        raise CppFrontendError("C++ parsing failed:\n" + "\n".join(errors))
    ext = _Extractor(cx, tu, path, kind="finite", witness=8)
    program = ext.build(top)
    if program.notes:
        raise CppFrontendError("Cannot propose source edits for approximate extraction: " + "; ".join(program.notes))
    lines = Path(path).read_text().splitlines()
    called = {c.spelling for c in ext._ordered_calls(ext._find_top(top).cursor)}
    found = {}
    CK = cx.CursorKind
    for name in sorted(called):
        fd = ext.funcs[name]
        for outer in fd.cursor.walk_preorder():
            if outer.kind != CK.FOR_STMT:
                continue
            trips, parametric = ext._loop_trips(outer)
            if parametric or trips <= 1:
                continue
            body = list(outer.get_children())[-1]
            statements = list(body.get_children()) if body.kind == CK.COMPOUND_STMT else [body]
            for index, inner in enumerate(statements):
                if inner.kind != CK.FOR_STMT:
                    continue
                burst, unknown = ext._loop_trips(inner)
                if unknown or burst < 1:
                    continue
                access = [info for node in inner.walk_preorder() if (info := ext._member_call(node))]
                if not access or any(method != "read" for _, method in access):
                    continue
                following = [info for stmt in statements[index + 1:] for node in stmt.walk_preorder()
                             if (info := ext._member_call(node))]
                outputs = sorted({obj for obj, method in following if method == "write"})
                if not outputs:
                    continue
                inner_body = list(inner.get_children())[-1]
                children = list(inner_body.get_children())
                first_statement = children[0].extent.start.line if children else inner_body.extent.end.line
                directives = lines[inner_body.extent.start.line - 1:first_statement]
                if any(re.match(r"\s*#pragma\s+HLS\s+loop_flatten\s+off\b", line, re.I) for line in directives):
                    continue
                for lineno in range(inner_body.extent.start.line, first_statement + 1):
                    line = lines[lineno - 1]
                    if not re.match(r"\s*#pragma\s+HLS\s+pipeline\b", line, re.I):
                        continue
                    if re.search(r"\bstyle\s*=\s*(?:frp|flp)\b", line, re.I):
                        continue
                    # Do not edit macros or commented directives.
                    if "//" in line or "/*" in line or "\\" in line:
                        continue
                    replacement = (re.sub(r"\bstyle\s*=\s*stp\b", "style=frp", line, flags=re.I)
                                   if re.search(r"\bstyle\s*=", line) else line + " style=frp")
                    found[lineno] = PipelineRisk(name, lineno, trips, burst * len(access),
                                                tuple(sorted({obj for obj, _ in access})),
                                                tuple(outputs), line, replacement)
    return [found[line] for line in sorted(found)]


def repair_source(path, *, top=None, clang_args=None, policy="frp"):
    """Return transformed text and an auditable edit list; never overwrite input."""
    if policy not in ("frp", "phase_barrier"):
        raise ValueError(f"unknown pipeline repair policy: {policy}")
    risks = find_pipeline_risks(path, top=top, clang_args=clang_args)
    lines = Path(path).read_text().splitlines(keepends=True)
    edits = []
    for risk in risks:
        original = lines[risk.pragma_line - 1]
        assert original.rstrip("\r\n") == risk.original
        ending = "\r\n" if original.endswith("\r\n") else "\n" if original.endswith("\n") else ""
        replacement = risk.replacement if policy == "frp" else risk.original + ending + "#pragma HLS loop_flatten off"
        lines[risk.pragma_line - 1] = replacement + ending
        edits.append(dict(asdict(risk), policy=policy, replacement=replacement))
    return "".join(lines), edits
