"""EXPERIMENTAL single-byte eFuse changes, to test which bit turns the virtual CD off. PERMANENT and UNTESTED.

Each experiment changes exactly one logical byte (one 2-byte word entry in the eFuse) and refuses to run unless
the dongle's current eFuse is exactly in the state the experiment was designed from.

  00c      RTL8821C / RTL8192F: 0x00C 12 -> 10 (clear bit 0x02). The RTL8192FU (Comfast CF-826F) shows this bit
           as its only late patch; on the RTL8821C W69 it was one of three bits cleared together.
  ax-late  Wi-Fi 6 (8852A/B/C, 8851B): set the byte Realtek first programmed as FE, and the dongle maker
           rewrote last (0x48F; 0x471 on the 8852A), back to FE. Every CD dongle seen cleared its bit 0x04;
           the one no-CD dongle kept FE.

--undo reverses either, while eFuse space lasts: it sets the byte back to the value it held just before.
"""
from dataclasses import dataclass, field

from .chips import AX, HALMAC, Chip
from .efuse import Decoded, EfuseError, Plan, apply_plan, decode, plan_change


@dataclass
class Proposal:
    addr: int
    old: int
    new: int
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
}


def target(name: str, dec: Decoded, chip: Chip, undo=False):
    """(addr, new value, notes) for this experiment on this eFuse, or raise Stop."""
    if chip.key not in EXPERIMENTS[name]:
        raise Stop(f"experiment {name} is not for {chip.name}")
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
            return a, 0x10, notes
        if cur != 0x10 or 0x12 not in hist:
            raise Stop("nothing to undo: 0x00C is not 10 after having been 12")
        return a, 0x12, notes
    a = late_addr(chip)
    cur, hist = dec.logical[a], _distinct(dec, a)
    if dec.logical[a - 1] != 0xC1:
        raise Stop(f"0x{a - 1:03X} is {dec.logical[a - 1]:02X}, not C1; not the layout this was designed from")
    if not undo:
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
        return a, 0xFE, notes
    if cur != 0xFE or len(hist) < 3:
        raise Stop(f"nothing to undo: 0x{a:03X} was not set back to FE by an experiment")
    return a, hist[-2], notes


def plan_ax(dec: Decoded, chip: Chip, addr: int, value: int) -> Plan:
    """proc_write_log_efuse (mac_ax): one entry for the word holding addr; the other byte keeps its value."""
    blk, w = addr >> 3, (addr & 7) >> 1
    word = addr & ~1
    b0, b1 = dec.logical[word], dec.logical[word + 1]
    if addr & 1:
        b1 = value
    else:
        b0 = value
    hdr = bytes([0x30 | (blk >> 4), ((blk & 0x0F) << 4) | ((1 << w) ^ 0x0F)])
    return Plan(dec.end, hdr + bytes([b0, b1]), [(hdr, [(word, b0, b1)])])


def propose(name: str, phys: bytes, dec: Decoded, chip: Chip, undo=False) -> Proposal:
    if not dec.clean:
        raise Stop(f"the eFuse map does not decode cleanly: {dec.error}")
    addr, new, notes = target(name, dec, chip, undo)
    if chip.family == AX:
        if any(e.header[0] >> 4 != 0x3 for e in dec.entries):
            raise Stop("an existing entry has a header not of the 0x3_ form Realtek's writer uses; not touching it")
        plan = plan_ax(dec, chip, addr, new)
    elif chip.family == HALMAC:
        # the RTL8192F has no published MP mask; this experiment writes only word 0x00C, which the 8821C mask allows
        unmasked = Chip(**{**chip.__dict__, "mp_mask": bytes([0xFF] * 32)}) if not chip.mp_mask else chip
        try:
            plan = plan_change(dec, unmasked, {addr: new})
        except EfuseError as e:
            raise Stop(str(e))
    else:
        raise Stop(f"no writer for {chip.name}")
    words = {a for _, ws in plan.entries for a, _, _ in ws}
    if words != {addr & ~1} or len(plan.entries) != 1:
        raise Stop(f"plan touches words {sorted(words)}, expected only 0x{addr & ~1:03X}")
    if len(phys) < chip.efuse_size:
        raise Stop(f"the physical map is {len(phys)} bytes, expected {chip.efuse_size}")
    if any(b != 0xFF for b in phys[plan.start:plan.start + len(plan.data)]):
        raise Stop("the space after the last entry is not blank")
    if dec.free(chip) < len(plan.data) + 16:
        raise Stop(f"only {dec.free(chip)} bytes free")
    after = decode(apply_plan(phys, plan), chip)
    expect = bytearray(dec.logical)
    expect[addr] = new
    if not after.clean or after.logical != expect or len(after.entries) != len(dec.entries) + 1:
        raise Stop("simulating the burn does not give exactly the intended logical map")
    return Proposal(addr, dec.logical[addr], new, plan, after, notes)
