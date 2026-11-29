"""Detect the "late patch" that turns on the driver-free virtual CD.

On the dongle this was found on (W69 / YH-3, RTL8821CU), the eFuse holds the normal factory programming,
then two later entries that add one bit each to logical 0x006, 0x008 and 0x00C. Setting those three bytes
back to the values they held before the patch made the dongle start as Wi-Fi.

The detector only proposes values the dongle's own eFuse history already contains.
"""
from dataclasses import dataclass, field

from .chips import Chip
from .efuse import Decoded

MATCH = "MATCH"                  # late patch present: fix proposed
ALREADY_FIXED = "ALREADY-FIXED"  # patch present in history, current values are the pre-patch ones: undo possible
NO_PATCH = "NO-PATCH"            # signature bits never set: this dongle doesn't use this switch
UNKNOWN = "UNKNOWN"              # something else: send a dump


@dataclass
class Verdict:
    status: str
    reason: str
    fix: dict = field(default_factory=dict)     # {logical addr: value} for `fix`
    undo: dict = field(default_factory=dict)    # {logical addr: value} for `undo`
    notes: list = field(default_factory=list)


def _distinct(hist):
    """Collapse consecutive equal values: [(idx, v), ...] -> [v, ...]."""
    out = []
    for _, v in hist:
        if not out or out[-1] != v:
            out.append(v)
    return out


def detect(dec: Decoded, chip: Chip) -> Verdict:
    if not dec.clean:
        return Verdict(UNKNOWN, f"the eFuse map does not decode cleanly: {dec.error}")
    sig = chip.cd_signature
    if not sig:
        return Verdict(UNKNOWN, "no known signature for this chip")

    notes = []
    for a in range(16):
        seq = _distinct(dec.history(a))
        if len(seq) > 1:
            notes.append(f"0x{a:03X}: " + " -> ".join(f"{v:02X}" for v in seq))

    # Other bytes of block 0x000-0x00F changed late? Then this is not the pattern we know.
    for a in range(16):
        if a in sig:
            continue
        if len(_distinct(dec.history(a))) > 1:
            return Verdict(UNKNOWN, f"0x{a:03X} was also rewritten after factory programming; not the known pattern",
                           notes=notes)

    cur = {a: dec.logical[a] for a in sig}
    seqs = {a: _distinct(dec.history(a)) for a in sig}

    if all(cur[a] & bits == bits for a, bits in sig.items()):
        fix = {}
        for a, bits in sig.items():
            seq = seqs[a]
            if len(seq) < 2:
                return Verdict(UNKNOWN, f"0x{a:03X} has the CD bit but no earlier value to go back to "
                                        "(set in the first programming)", notes=notes)
            prev = seq[-2]
            if prev != cur[a] & ~bits & 0xFF:
                return Verdict(UNKNOWN, f"0x{a:03X} went {prev:02X} -> {cur[a]:02X}, not just the CD bit "
                                        f"0x{bits:02X} added", notes=notes)
            fix[a] = prev
        return Verdict(MATCH, "late patch found: " + ", ".join(
            f"0x{a:03X} {fix[a]:02X} -> {cur[a]:02X}" for a in sig), fix=fix, notes=notes)

    if all(cur[a] & bits == 0 for a, bits in sig.items()):
        if all((cur[a] | bits) in seqs[a] for a, bits in sig.items()):
            undo = {a: cur[a] | bits for a, bits in sig.items()}
            return Verdict(ALREADY_FIXED, "the late patch is in the history and has already been reversed",
                           undo=undo, notes=notes)
        if not any(v & bits for a, bits in sig.items() for v in seqs[a]):
            return Verdict(NO_PATCH, "the CD bits are not set and never were; this dongle does not use this "
                                     "switch (or has no virtual CD)", notes=notes)

    return Verdict(UNKNOWN, "only some of the CD bits are set: " + ", ".join(
        f"0x{a:03X}={cur[a]:02X}" for a in sig), notes=notes)
