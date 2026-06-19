"""Frontends that turn external descriptions into a :class:`streamguard.ir.Program`."""

import os

from .yaml_frontend import load_program as load_yaml
from .yaml_frontend import parse_program

_CPP_EXTS = {".cpp", ".cc", ".cxx", ".cp", ".c", ".h", ".hpp", ".hh"}


def load_program(path: str, **kwargs):
    """Load a :class:`Program` from a YAML IR file or an HLS C++ source file,
    dispatched by file extension. C++-only keyword args (``top``, ``clang_args``,
    ``kind``, ``witness``, ``std``) are ignored for YAML inputs."""
    ext = os.path.splitext(path)[1].lower()
    if ext in _CPP_EXTS:
        from .cpp_frontend import load_program as load_cpp

        return load_cpp(path, **kwargs)
    return load_yaml(path)


__all__ = ["load_program", "load_yaml", "parse_program"]
