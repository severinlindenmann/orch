"""The system calls a command in the reach sandbox does not get (ORCH-5233).

Its network is closed off by a network of its own, but some ways out do not belong to any network: sockets to the
machine a virtual computer runs on, and the kernel's queue of requests, which opens sockets without asking this filter.
The account's key ring is not closed off either. The filter is a list of simple steps the kernel runs at each call."""

from __future__ import annotations

import platform
import struct

ALLOWED_FAMILIES = (1, 2, 10, 16)  # local, IPv4, IPv6, and the kernel's own answers about the network
_QUEUE = (425, 426, 427)  # io_uring, the same numbers everywhere
SYSTEMS = {  # the kernel's name of the processor, the number of `socket`, and what is closed: keys, bpf, faults, perf
    "x86_64": (0xC000003E, 41, (248, 249, 250, 321, 323, 298)),
    "aarch64": (0xC00000B7, 198, (217, 218, 219, 280, 282, 241)),
}
_ALLOW, _REFUSE, _NO_FAMILY = 0x7FFF0000, 0x00050001, 0x00050061


def rules(machine: str | None = None) -> bytes | None:
    """The filter for this processor; None where orch does not know its numbers (then there is no sandbox)."""
    known = SYSTEMS.get(machine or platform.machine())
    if known is None:
        return None
    arch, socket_call, closed = known
    load, equal, least, give = 0x20, 0x15, 0x35, 0x06
    steps = [(load, 0, 0, 4), (equal, 1, 0, arch), (give, 0, 0, _REFUSE), (load, 0, 0, 0)]
    steps += [(least, 0, 1, 0x40000000), (give, 0, 0, _REFUSE)]  # a second set of numbers for the same calls
    for call in (*_QUEUE, *closed):
        steps += [(equal, 0, 1, call), (give, 0, 0, _REFUSE)]
    steps += [(equal, 1, 0, socket_call), (give, 0, 0, _ALLOW), (load, 0, 0, 16)]
    for family in ALLOWED_FAMILIES:
        steps += [(equal, 0, 1, family), (give, 0, 0, _ALLOW)]
    steps.append((give, 0, 0, _NO_FAMILY))
    return b"".join(struct.pack("=HBBI", *s) for s in steps)
