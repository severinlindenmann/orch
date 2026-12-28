"""The filter of system calls, run here step by step as the kernel runs it."""

import struct

import pytest

from orch_reach import calls


def verdict(machine: str, call: int, first: int = 0, arch: int | None = None) -> int:
    code = calls.rules(machine)
    steps = [struct.unpack_from("=HBBI", code, i) for i in range(0, len(code), 8)]
    data = struct.pack("<IIQQ", call, calls.SYSTEMS[machine][0] if arch is None else arch, 0, first)
    a = at = 0
    while True:
        kind, yes, no, k = steps[at]
        at += 1
        if kind == 0x20:
            a = struct.unpack_from("<I", data, k)[0]
        elif kind == 0x06:
            return k >> 16
        else:
            at += yes if (a == k if kind == 0x15 else a >= k) else no


ALLOW, REFUSE = 0x7FFF, 5


@pytest.mark.parametrize("machine", calls.SYSTEMS)
def test_only_the_calls_a_command_needs(machine):
    _, socket_call, closed = calls.SYSTEMS[machine]
    assert verdict(machine, 1) == ALLOW
    assert [f for f in range(50) if verdict(machine, socket_call, f) == ALLOW] == [1, 2, 10, 16]
    assert all(verdict(machine, c) == REFUSE for c in (425, 426, 427, *closed, 0x40000000 + 41))
    assert verdict(machine, 1, arch=0x40000003) == REFUSE  # 32-bit programs have other numbers


def test_an_unknown_processor_has_no_sandbox():
    assert calls.rules("riscv64") is None
