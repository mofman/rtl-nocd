"""EXPERIMENTAL eFuse changes, to test which bits turn the virtual CD off. PERMANENT, may brick the dongle.

Each experiment changes only the bytes listed here, and refuses to run unless the dongle's current eFuse is
exactly in the state the experiment was designed from.

  00c      RTL8821C / RTL8192F: 0x00C 12 -> 10 (clear bit 0x02). The RTL8192FU (Comfast CF-826F) shows this bit
           as its only late patch; on the RTL8821C W69 it was one of three bits cleared together.
  ax-boot  RTL8852B: set the five power-on bytes that differ between a CD and a no-CD RTL8832BU to the
           no-CD dongle's values (see AX_BOOT). WORKED on an RTL8832BU (13 December 2026: CD gone, Wi-Fi works).
           Which of the five is the switch is not known; a subset has never been tried.
           RTL8922A (RTL8912AU, Wi-Fi 7): same five CD values, same change, but NEVER TRIED: neither the change nor
           this tool's write sequence (taken from Realtek's Windows driver) has been run on a real one.
  ax-late  Wi-Fi 6: 0x48F (0x471 on the 8852A) back to FE. RULED OUT on the RTL8832BU (12 December 2026: burned and
           read back correctly, Wi-Fi still works, CD still there), so refused on the RTL8852B except to --undo.

--undo sets the bytes back, while eFuse space lasts.
"""
from dataclasses import dataclass, field

from .chips import AX, BE, HALMAC, Chip
from .efuse import Decoded, EfuseError, Plan, apply_plan, decode, plan_change, rtw89_header


@dataclass
class Proposal:
    changes: list              # [(logical addr, old value, new value)]
    plan: Plan
    after: Decoded
    notes: list = field(default_factory=list)


class Stop(Exception):
    pass


def _distinct(dec, addr):
    out = []
    for _, v in dec.history(addr):
        if not out or out[-1] != v:
            out.append(v)
    return out


def late_addr(chip: Chip) -> int:
    return 0x471 if chip.key == "8852a" else 0x48F


EXPERIMENTS = {
    "00c": ("8821c", "8192f"),
    "ax-late": ("8852a", "8852b", "8852c", "8851b"),
    "ax-boot": ("8852b", "8922a"),
}

# The low eFuse bytes are power-on defaults of the registers at the same addresses (names: Realtek mac_reg_ax.h).
# (addr, value on the CD dongle, value on the no-CD Brostrend AX4L, the word's other byte, register bit)
AX_BOOT = (
    (0x005, 0x01, 0x00, 0x82, "APFN_ONMAC"),
    (0x01C, 0x40, 0x00, 0x00, "R_DIS_PRST"),
    (0x042, 0x08, 0x00, 0x00, "BOOT_MODE"),
    (0x070, 0x26, 0x24, 0x80, "RES_USB_MASS_STORAGE_DESC"),
    (0x0F5, 0x26, 0x22, 0x48, "AUTO_WLPON"),
)


def _ax_boot(dec: Decoded, undo: bool):
    changes, done = {}, []
    for a, cd, nocd, other, bit in AX_BOOT:
        cur, pair = dec.logical[a], dec.logical[a ^ 1]
        if cur not in (cd, nocd) or pair != other:
            raise Stop(f"0x{a:03X} = {cur:02X} with 0x{a ^ 1:03X} = {pair:02X}; expected {cd:02X} or {nocd:02X} "
                       f"with {other:02X}. Not the layout this was designed from")
        old, new = (nocd, cd) if undo else (cd, nocd)
        if cur == new:
            done.append(a)
        elif undo and cd not in _distinct(dec, a):
            raise Stop(f"0x{a:03X} was never {cd:02X} on this dongle; nothing to undo")
        else:
            changes[a] = new
    if not changes:
        raise Stop("all five bytes already have the target values; nothing to do")
    notes = [f"0x{a:03X}: {bit}" for a, _, _, _, bit in AX_BOOT if a in changes]
    if done:
        notes.append("already at the target value, so skipped: " + ", ".join(f"0x{a:03X}" for a in done))
    notes.append("these bits control how the chip powers up; an interrupted burn can leave an untested mix. "
                 "If it stops part-way, do not unplug: run the same command again to finish")
    return changes, notes


def target(name: str, dec: Decoded, chip: Chip, undo=False):
    """({addr: new value}, notes) for this experiment on this eFuse, or raise Stop."""
    if chip.key not in EXPERIMENTS[name]:
        raise Stop(f"experiment {name} is not for {chip.name}")
    if name == "ax-boot":
        changes, notes = _ax_boot(dec, undo)
        if chip.family == BE:
            notes.append("UNTESTED on this chip: these are the values that removed the CD on an RTL8832BU. No no-CD "
                         "dump of this chip has been seen")
            notes.append("UNTESTED write path: this tool has never written a real Wi-Fi 7 chip. Its sequence was "
                         "copied from the machine code of Realtek's Windows driver")
        return changes, notes
    notes = []
    if name == "00c":
        a = 0x00C
        cur, hist = dec.logical[a], _distinct(dec, a)
        if not undo:
            if cur != 0x12:
                raise Stop(f"0x00C is {cur:02X}, not 12; this experiment is only for dongles in that state")
            if 0x10 not in hist:
                notes.append("0x00C has never been 10 on this dongle: the target value comes from other dongles "
                             "(W69 factory value, Comfast's first value), not from this one's history")
            return {a: 0x10}, notes
        if cur != 0x10 or 0x12 not in hist:
            raise Stop("nothing to undo: 0x00C is not 10 after having been 12")
        return {a: 0x12}, notes
    a = late_addr(chip)
    cur, hist = dec.logical[a], _distinct(dec, a)
    if dec.logical[a - 1] != 0xC1:
        raise Stop(f"0x{a - 1:03X} is {dec.logical[a - 1]:02X}, not C1; not the layout this was designed from")
    if not undo:
        if chip.key == "8852b":
            raise Stop("ax-late is ruled out on the RTL8852B: it was burned on an RTL8832BU and the CD stayed. "
                       "Use ax-boot")
        if cur == 0xFE:
            raise Stop(f"0x{a:03X} is already FE; nothing to do")
        if len(hist) < 2 or hist[0] != 0xFE:
            raise Stop(f"0x{a:03X} history is {' -> '.join(f'{v:02X}' for v in hist)}; expected FE first, then a "
                       "later change")
        if cur & 0x04:
            raise Stop(f"0x{a:03X} = {cur:02X} has bit 0x04 set; the CD pattern seen has it clear")
        changed = cur ^ 0xFE
        notes.append(f"0x{a:03X} {cur:02X} -> FE changes bits {changed:02X}"
                     + ("" if changed in (0x04, 0x06) else ": more than the suspected bit 0x04"))
        notes.append("this change did NOT remove the CD on an RTL8832BU, so it is unlikely to here")
        return {a: 0xFE}, notes
    if cur != 0xFE or len(hist) < 3:
        raise Stop(f"nothing to undo: 0x{a:03X} was not set back to FE by an experiment")
    return {a: hist[-2]}, notes


def plan_ax(dec: Decoded, chip: Chip, changes: dict) -> Plan:
    """proc_write_log_efuse (mac_ax): one entry per changed word; a word's other byte keeps its value."""
    target_map = bytearray(dec.logical)
    for a, v in changes.items():
        target_map[a] = v
    data, entries = bytearray(), []
    for word in sorted({a & ~1 for a in changes}):
        blk, w = word >> 3, (word & 7) >> 1
        b0, b1 = target_map[word], target_map[word + 1]
        hdr = rtw89_header(chip, blk, (1 << w) ^ 0x0F)
        entries.append((hdr, [(word, b0, b1)]))
        data += hdr + bytes([b0, b1])
    return Plan(dec.end, bytes(data), entries)


def propose(name: str, phys: bytes, dec: Decoded, chip: Chip, undo=False) -> Proposal:
    if not dec.clean:
        raise Stop(f"the eFuse map does not decode cleanly: {dec.error}")
    changes, notes = target(name, dec, chip, undo)
    if chip.family in (AX, BE):
        if any(e.header[0] >> 4 != 0x3 for e in dec.entries):
            raise Stop("an existing entry has a header not of the 0x3_ form Realtek's writer uses; not touching it")
        plan = plan_ax(dec, chip, changes)
    elif chip.family == HALMAC:
        # the RTL8192F has no published MP mask; this experiment writes only word 0x00C, which the 8821C mask allows
        unmasked = Chip(**{**chip.__dict__, "mp_mask": bytes([0xFF] * 32)}) if not chip.mp_mask else chip
        try:
            plan = plan_change(dec, unmasked, changes)
        except EfuseError as e:
            raise Stop(str(e))
    else:
        raise Stop(f"no writer for {chip.name}")
    words = {a for _, ws in plan.entries for a, _, _ in ws}
    want = {a & ~1 for a in changes}
    if words != want or len(plan.entries) != len(want):
        raise Stop(f"plan touches words {sorted(words)}, expected {sorted(want)}")
    if len(phys) < chip.efuse_size:
        raise Stop(f"the physical map is {len(phys)} bytes, expected {chip.efuse_size}")
    if any(b != 0xFF for b in phys[plan.start:plan.start + len(plan.data)]):
        raise Stop("the space after the last entry is not blank")
    if dec.free(chip) < len(plan.data) + 16:
        raise Stop(f"only {dec.free(chip)} bytes free")
    after = decode(apply_plan(phys, plan), chip)
    expect = bytearray(dec.logical)
    for a, v in changes.items():
        expect[a] = v
    if not after.clean or after.logical != expect or len(after.entries) != len(dec.entries) + len(want):
        raise Stop("simulating the burn does not give exactly the intended logical map")
    return Proposal([(a, dec.logical[a], v) for a, v in sorted(changes.items())], plan, after, notes)
