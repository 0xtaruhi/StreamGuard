"""IR validation and YAML frontend error handling."""

import pytest

from streamguard.frontend import parse_program
from streamguard.ir import ProgramError


def test_parse_basic_roundtrip():
    p = parse_program(
        """
        name: t
        actors:
          A: {kind: finite, body: [{write: x, count: 3}]}
          B: {kind: finite, body: [{read: x}]}
        channels:
          x: {src: A, dst: B, width: 16}
        """
    )
    assert p.name == "t"
    assert p.writers("x") == ["A"] and p.readers("x") == ["B"]
    assert p.channels["x"].width == 16


def test_loop_is_supported():
    p = parse_program(
        """
        name: t
        actors:
          A: {kind: finite, body: [{loop: 4, body: [{write: x}]}]}
          B: {kind: finite, body: [{loop: 4, body: [{read: x}]}]}
        channels:
          x: {src: A, dst: B}
        """
    )
    # 4 atomic writes after unrolling.
    from streamguard.automaton import build_automaton

    au = build_automaton(p.actors["A"])
    assert au.length == 4


def test_undeclared_channel_rejected():
    with pytest.raises(ProgramError):
        parse_program(
            """
            name: t
            actors:
              A: {body: [{write: ghost}]}
            channels: {}
            """
        )


def test_src_must_write_channel():
    with pytest.raises(ProgramError):
        parse_program(
            """
            name: t
            actors:
              A: {body: [{read: x}]}
              B: {body: [{read: x}]}
            channels:
              x: {src: A, dst: B}
            """
        )


def test_multiple_writers_rejected():
    with pytest.raises(ProgramError):
        parse_program(
            """
            name: t
            actors:
              A: {body: [{write: x}]}
              B: {body: [{write: x}]}
              C: {body: [{read: x}]}
            channels:
              x: {src: A, dst: C}
            """
        )


def test_op_must_have_exactly_one_kind():
    with pytest.raises(ProgramError):
        parse_program(
            """
            name: t
            actors:
              A: {body: [{write: x, read: y}]}
            channels:
              x: {src: A, dst: A}
            """
        )
