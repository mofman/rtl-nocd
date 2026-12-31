"""Pick how to turn the virtual CD off for this chip and this eFuse, and say how well that is proven.

`check` shows the choice, `fix` and `undo` act on it. There are two fixes, one per chip generation. Each sets the
bytes that switch the CD on to the values dongles without a CD hold:

  ac-boot   Wi-Fi 5 (RTL8821C): 0x006, 0x008, 0x00C -> 21 6E 10.
            CONFIRMED when this dongle's own history shows it held those values before a late patch (W69: several
            dongles fixed with `rtl-nocd fix`). LIKELY when the CD bits were written at the factory (Tenda U9): the
            burn is the same 8 bytes, but this dongle never ran with those values.
  ax-boot   Wi-Fi 6/7: the power-on bytes 0x005, 0x01C, 0x042, 0x070, 0x0F5 -> the no-CD values (AX_BOOT).
            On the RTL8852A, 0x01C stays 40, as on the no-CD RTL8832AU. CONFIRMED on the RTL8852B (one RTL8832BU,
            2026-12-13); LIKELY on the RTL8852A/C and RTL8851B; UNTESTED on the RTL8922A (Wi-Fi 7), whose write
            path has never been used on real hardware.

The confidence depends on the chip and on this dongle's history. Anything but CONFIRMED needs `fix --unproven`.
"""
from dataclasses import dataclass, field

from .chips import AX, BE, HALMAC, Chip
from .efuse import Decoded, plan_change
from .experiments import AX_BOOT, plan_ax
from .patterns import ALREADY_FIXED, MATCH, NO_PATCH, UNKNOWN, detect

CONFIRMED = "confirmed"   # this change removed the CD on a real dongle with this chip
LIKELY = "likely"         # strong evidence from dumps, but never burned on this chip
UNTESTED = "untested"     # the change or the write path has never been used on this chip


@dataclass
class Strategy:
    name: str                # "" when there is nothing to do
    status: str              # MATCH (fix possible), ALREADY_FIXED (undo possible), NO_PATCH, UNKNOWN
    reason: str
    confidence: str = ""
    evidence: str = ""
    fix: dict = field(default_factory=dict)    # {logical addr: value}
    undo: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)

    @property
    def addrs(self) -> set:
        return set(self.fix) | set(self.undo)


# ------------------------------------------------------------------------------------------- RTL8821C

# Block 0x000-0x00F of every RTL8821C dongle seen; None = differs between units (0x00B) or is the CD signature.
_8821C_BLOCK = (0x29, 0x81, 0x00, 0xBC, 0x09, 0x00, None, 0x00, None, 0x04, 0xA4, None, None, 0x00, 0x30, 0x0B)
_8821C_CD = {0x006: 0x31, 0x008: 0x6F, 0x00C: 0x12}
_8821C_OFF = {0x006: 0x21, 0x008: 0x6E, 0x00C: 0x10}   # factory no-CD RTL8821CU and RTL8811CU, and W69 after its fix

EVIDENCE_LATE = ("several W69 RTL8821CU dongles have been fixed with this tool (first on 2026-11-22, through "
                 "Realtek's driver); they start as Wi-Fi")
EVIDENCE_FACTORY = ("the CD bits were written at the factory, so this dongle never ran without them. Two factory no-CD dongles (an RTL8821CU and an RTL8811CU) hold these values, and their block "
                    "0x000-0x00F then equals this one's apart from 0x00B. Never burned on a dongle like this one")


def _block_like_known(dec: Decoded) -> bool:
    return all(v is None or dec.logical[a] == v for a, v in enumerate(_8821C_BLOCK))


def _rtl8821c(dec: Decoded, chip: Chip) -> Strategy:
    v = detect(dec, chip)
    factory_cd = all(dec.history(a) and dec.history(a)[0][1] == _8821C_CD[a] for a in _8821C_CD)
    if v.status in (MATCH, ALREADY_FIXED):         # values from this dongle's own history (21 6E 10 on every one seen)
        conf, ev = (LIKELY, EVIDENCE_FACTORY) if factory_cd else (CONFIRMED, EVIDENCE_LATE)
        return Strategy("ac-boot", v.status, v.reason, conf, ev, v.fix, v.undo, v.notes)
    # CD bits set in the first programming: no earlier value to go back to, so use the factory no-CD values.
    cur = {a: dec.logical[a] for a in _8821C_CD}
    written_once = all(len({x for _, x in dec.history(a)}) == 1 for a in range(16) if dec.history(a))
    if cur == _8821C_CD and written_once and _block_like_known(dec):
        return Strategy("ac-boot", MATCH,
                        "CD bits written in the first programming: " + ", ".join(
                            f"0x{a:03X} {_8821C_CD[a]:02X} -> {_8821C_OFF[a]:02X}" for a in _8821C_CD),
                        LIKELY, EVIDENCE_FACTORY, dict(_8821C_OFF), notes=v.notes)
    return Strategy("", v.status, v.reason, notes=v.notes)


# ------------------------------------------------------------------------------------------- Wi-Fi 6 / 7

_ALL = tuple(a for a, *_ in AX_BOOT)
# chip key -> (bytes of AX_BOOT to change, confidence, evidence)
AX_PLAN = {
    "8852b": (_ALL, CONFIRMED,
              "removed the CD on an unbranded RTL8832BU, Wi-Fi still works (2026-12-13). The values are those of "
              "the no-CD Brostrend AX4L, written by its maker in the same way"),
    "8852a": ((0x005, 0x042, 0x070, 0x0F5), LIKELY,
              "a no-CD EDUP AX1696 (RTL8832AU) has none of these four set and runs with these values; 0x01C = 40 is "
              "on it too, so it is left alone. Never burned on an RTL8852A"),
    "8852c": (_ALL, LIKELY,
              "both RTL8832CU dongles seen hold the same CD values as the RTL8832BU this fixed. No no-CD RTL8852C "
              "has been seen, and it has never been burned on one"),
    "8851b": (_ALL, LIKELY,
              "both RTL8851BU dongles seen hold the same CD values as the RTL8832BU this fixed. No no-CD RTL8851B "
              "has been seen, and it has never been burned on one"),
    "8922a": (_ALL, UNTESTED,
              "the RTL8912AU holds the same CD values, and Realtek's Wi-Fi 7 header names the same bits. Neither "
              "the change nor this tool's Wi-Fi 7 write path (from Realtek's Windows driver) has been used on a "
              "real chip"),
}


def _ax_boot(dec: Decoded, chip: Chip) -> Strategy:
    use, conf, ev = AX_PLAN[chip.key]
    fields = [f for f in AX_BOOT if f[0] in use]
    if any(e.header[0] >> 4 != 0x3 for e in dec.entries):
        return Strategy("", UNKNOWN, "an entry has a header not of the 0x3_ form Realtek's writer uses")
    ever_cd = {a: any(v == cd for _, v in dec.history(a)) for a, cd, *_ in fields}
    for a, cd, nocd, other, _ in fields:
        cur, pair = dec.logical[a], dec.logical[a ^ 1]
        if cur not in (cd, nocd) or pair != other:
            if not any(ever_cd.values()):
                return Strategy("", NO_PATCH, "the power-on bytes do not hold the CD values; this dongle probably "
                                              "has no virtual CD")
            return Strategy("", UNKNOWN, f"0x{a:03X} = {cur:02X} with 0x{a ^ 1:03X} = {pair:02X}; expected "
                                         f"{cd:02X} or {nocd:02X} with {other:02X}. Not a layout seen before")
    on = {a: nocd for a, cd, nocd, *_ in fields if dec.logical[a] == cd}
    names = {a: bit for a, *_, bit in fields}
    if on:
        reason = "CD power-on values found: " + ", ".join(f"0x{a:03X} ({names[a]})" for a in on)
        notes = []
        if len(on) < len(fields):
            notes.append("only some of the bytes still hold the CD value: an earlier burn stopped part-way? "
                         "This finishes it")
        notes.append("these bytes control how the chip powers up; if a burn stops part-way, do not unplug: run "
                     "the same command again")
        return Strategy("ax-boot", MATCH, reason, conf, ev, on, notes=notes)
    if all(ever_cd.values()):
        return Strategy("ax-boot", ALREADY_FIXED, "the CD values are in the history and have been cleared",
                        conf, ev, undo={a: cd for a, cd, *_ in fields})
    return Strategy("", NO_PATCH, "the power-on bytes hold the no-CD values and never held the CD ones")


# ------------------------------------------------------------------------------------------- entry points

def choose(dec: Decoded, chip: Chip) -> Strategy:
    if dec is None or not dec.clean:
        return Strategy("", UNKNOWN, f"the eFuse map does not decode cleanly: {dec.error if dec else 'no map'}")
    if chip.key == "8821c":
        return _rtl8821c(dec, chip)
    if chip.key in AX_PLAN:
        return _ax_boot(dec, chip)
    v = detect(dec, chip)
    return Strategy("", v.status if v.status != MATCH else UNKNOWN, v.reason or "no fix known for this chip",
                    notes=v.notes)


def plan(dec: Decoded, chip: Chip, changes: dict):
    """The new eFuse entries for {logical addr: value}, in the form Realtek's own writer uses for this chip."""
    if chip.family == HALMAC:
        return plan_change(dec, chip, changes)
    if chip.family in (AX, BE):
        return plan_ax(dec, chip, changes)
    raise ValueError(f"no writer for {chip.name}")
