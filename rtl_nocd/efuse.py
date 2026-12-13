"""Realtek (halmac family) eFuse: decoding the physical map, and reading/writing it through chip registers.

Ported from halmac_efuse_88xx.c (eeprom_parser_88xx, read_hw_efuse_88xx, write_hw_efuse_88xx,
proc_pg_efuse_88xx) and halmac_common_8821c.c (cfg_ldo25_8821c).

The physical eFuse is append-only. Each entry is a header (1 byte, or 2 for blocks >= 16) followed by the
2-byte words its word-enable mask names (a 0 bit means "word present"). Entries are applied in order, so a
later entry overrides an earlier one. The first 0xFF header marks the end.
"""
import time
from dataclasses import dataclass, field

from .chips import AX, BE, Chip

# Registers (halmac_reg2.h / halmac_bit2.h)
REG_EFUSE_CTRL = 0x0030          # bit 31 EF_FLAG, bits 8-17 address, bits 0-7 data
REG_LDO_EFUSE_CTRL = 0x0034      # +1 bits 0-1: eFuse bank; +3 bit 7: 2.5 V LDO for programming (8821C)
REG_PMC_DBG_CTRL2 = 0x00CC       # +3: write-unlock code 0x69
EF_FLAG = 1 << 31
EF_ADDR_SHIFT = 8
EF_ADDR_MASK = 0x3FF
EF_DATA_MASK = 0xFF
UNLOCK_CODE = 0x69
POLL_TIMEOUT_S = 1.0


class EfuseError(Exception):
    pass


# --------------------------------------------------------------------------------------------- decoding

@dataclass
class Entry:
    index: int                 # 1-based, in write order
    phys: int                  # physical offset of the header
    header: bytes
    block: int                 # logical block (8 bytes each)
    word_en: int               # 4 bits, 0 = word present
    words: list = field(default_factory=list)   # (logical addr, phys addr of 1st data byte, b0, b1)

    @property
    def size(self) -> int:
        return len(self.header) + 2 * len(self.words)

    def describe(self) -> str:
        hdr = " ".join(f"{b:02X}" for b in self.header)
        ws = "; ".join(f"0x{a:03X}={b0:02X} {b1:02X}" for a, _, b0, b1 in self.words) or "(no words)"
        return f"#{self.index:<3} phys 0x{self.phys:03X} [{hdr}] block 0x{self.block * 8:03X}: {ws}"


@dataclass
class Decoded:
    entries: list
    end: int                   # physical offset of the first free byte (the 0xFF end header)
    logical: bytearray
    clean: bool                # parsed to an 0xFF end marker without errors
    error: str = ""

    def free(self, chip: Chip) -> int:
        return max(0, chip.usable_end - self.end)

    def history(self, addr: int) -> list:
        """Every value written to logical byte addr, in order: [(entry index, value), ...]."""
        out = []
        for e in self.entries:
            for a, _, b0, b1 in e.words:
                if a == addr:
                    out.append((e.index, b0))
                elif a + 1 == addr:
                    out.append((e.index, b1))
        return out

    def phys_of(self, addr: int) -> list:
        """Physical offsets holding data for logical byte addr (for redaction)."""
        out = []
        for e in self.entries:
            for a, p, _, _ in e.words:
                if a == addr:
                    out.append(p)
                elif a + 1 == addr:
                    out.append(p + 1)
        return out


@dataclass
class Rewrite:
    """A logical byte whose value changed after it was first programmed."""
    addr: int
    steps: list                # [(entry index, phys offset, value)], consecutive repeats collapsed; [0] is the first

    def describe(self, redact=False) -> str:
        def val(v):
            return "xx" if redact else f"{v:02X}"
        idx, ph, v0 = self.steps[0]
        s = f"0x{self.addr:03X}  first {val(v0)} (#{idx} @0x{ph:03X})"
        prev = v0
        for idx, ph, v in self.steps[1:]:
            bits = ""
            if not redact:
                add, rem = v & ~prev & 0xFF, prev & ~v & 0xFF
                bits = " ".join(x for x in (f"+{add:02X}" if add else "", f"-{rem:02X}" if rem else "") if x)
                bits = f" [{bits}]"
            s += f"  ->  {val(v)} (#{idx} @0x{ph:03X}){bits}"
            prev = v
        return s


def rewrites(dec: "Decoded") -> list:
    """Every logical byte that later entries changed after its first programming, in address order."""
    hist = {}
    for e in dec.entries:
        for a, p, b0, b1 in e.words:
            for addr, ph, v in ((a, p, b0), (a + 1, p + 1, b1)):
                steps = hist.setdefault(addr, [])
                if not steps or steps[-1][2] != v:
                    steps.append((e.index, ph, v))
    return [Rewrite(a, s) for a, s in sorted(hist.items()) if len(s) > 1]


def late_entries(dec: "Decoded") -> dict:
    """{entry index: [logical addrs it changed after first programming]}."""
    out = {}
    for r in rewrites(dec):
        for idx, _, _ in r.steps[1:]:
            out.setdefault(idx, []).append(r.addr)
    return out


def decode(phys: bytes, chip: Chip) -> Decoded:
    """Decode the physical map as eeprom_parser_88xx does (or rtw89, for Wi-Fi 6 and 7 chips)."""
    if chip.family in (AX, BE):
        return decode_rtw89(phys, chip)
    logical = bytearray([0xFF]) * chip.logical_size
    entries = []
    i = 0
    limit = chip.usable_end - 1
    while True:
        if i >= len(phys):
            return Decoded(entries, i, logical, False, "ran off the end of the physical map")
        start = i
        hdr = phys[i]
        if hdr == 0xFF:
            return Decoded(entries, i, logical, True)
        if (hdr & 0x1F) == 0x0F:
            i += 1
            hdr2 = phys[i]
            if hdr2 == 0xFF:
                return Decoded(entries, start, logical, False,
                               f"extended header at 0x{start:03X} has no second byte")
            block = ((hdr2 & 0xF0) >> 1) | ((hdr >> 5) & 0x07)
            word_en = hdr2 & 0x0F
            header = bytes([hdr, hdr2])
        else:
            block = (hdr & 0xF0) >> 4
            word_en = hdr & 0x0F
            header = bytes([hdr])
        i += 1
        if i >= limit:
            return Decoded(entries, start, logical, False, f"entry at 0x{start:03X} runs into the protected area")
        e = Entry(len(entries) + 1, start, header, block, word_en)
        for w in range(4):
            if (word_en >> w) & 1:
                continue
            addr = block * 8 + w * 2
            if addr + 1 >= chip.logical_size:
                return Decoded(entries, start, logical, False, f"entry at 0x{start:03X} names block 0x{addr:03X}")
            if i + 1 >= len(phys):
                return Decoded(entries, start, logical, False, f"entry at 0x{start:03X} is cut off")
            b0, b1 = phys[i], phys[i + 1]
            logical[addr], logical[addr + 1] = b0, b1
            e.words.append((addr, i, b0, b1))
            i += 2
        entries.append(e)


def rtw89_header(chip: Chip, block: int, word_en: int) -> bytes:
    """The entry header Realtek's tools write: 2 bytes on Wi-Fi 6, 3 on Wi-Fi 7 (block = logical address >> 3)."""
    if chip.family == AX:
        return bytes([0x30 | (block >> 4), ((block & 0x0F) << 4) | word_en])
    # rtw89 efuse_be.c: bits 23-20 constant 3, 19-17 page, 16-4 block within the page, 3-0 word mask
    page, blk = block >> 13, block & 0x1FFF
    return ((0x3 << 20) | (page << 17) | (blk << 4) | word_en).to_bytes(3, "big")


def decode_rtw89(phys: bytes, chip: Chip) -> Decoded:
    """rtw89 rtw89_dump_logical_efuse_map: entries start after chip.phys_start security bytes; each has a 2-byte
    header, block = (h1 & 0x0F) << 4 | h2 >> 4, word mask = h2 & 0x0F; a header with either byte 0xFF ends it.
    Wi-Fi 7 (rtw89_eeprom_parser_be): the same with the 3-byte header of rtw89_header()."""
    hlen = 2 if chip.family == AX else 3
    logical = bytearray([0xFF]) * chip.logical_size
    entries = []
    i = chip.phys_start
    limit = chip.usable_end
    while True:
        if i + hlen - 1 >= min(len(phys), limit):
            return Decoded(entries, i, logical, False, "ran off the end of the physical map")
        hdr = bytes(phys[i:i + hlen])
        if 0xFF in hdr:
            return Decoded(entries, i, logical, True)
        start = i
        v = int.from_bytes(hdr, "big")
        block = (v >> 4) & 0xFF if hlen == 2 else (((v >> 17) & 7) << 13) | ((v >> 4) & 0x1FFF)
        e = Entry(len(entries) + 1, start, hdr, block, v & 0x0F)
        i += hlen
        for w in range(4):
            if (e.word_en >> w) & 1:
                continue
            addr = e.block * 8 + w * 2
            if i + 1 > limit - 1 or addr + 1 >= chip.logical_size:
                return Decoded(entries, start, logical, False, f"entry at 0x{start:03X} is out of range")
            b0, b1 = phys[i], phys[i + 1]
            logical[addr], logical[addr + 1] = b0, b1
            e.words.append((addr, i, b0, b1))
            i += 2
        entries.append(e)


# --------------------------------------------------------------------------------------------- planning

@dataclass
class Plan:
    start: int                 # physical offset of the first new byte
    data: bytes                # bytes to burn, in order
    entries: list              # [(header bytes, [(logical addr, b0, b1), ...])]

    def describe(self) -> str:
        parts = []
        for hdr, words in self.entries:
            parts.append(" ".join(f"{b:02X}" for b in hdr + bytes(x for _, b0, b1 in words for x in (b0, b1))))
        return f"at physical 0x{self.start:03X}: " + " | ".join(parts) + f"  ({len(self.data)} bytes)"


def plan_change(dec: Decoded, chip: Chip, changes: dict) -> Plan:
    """Minimal new entries that set logical bytes {addr: value}, as program_efuse_88xx would write them.

    Only blocks 0-15 (normal 1-byte headers) are supported; that covers 0x000-0x07F.
    """
    target = bytearray(dec.logical)
    for a, v in changes.items():
        if not 0 <= a < 0x80:
            raise EfuseError(f"0x{a:03X} is outside 0x000-0x07F; not supported")
        target[a] = v
    data = bytearray()
    entries = []
    for block in range(0x80 // 8):
        base = block * 8
        present = 0
        words = []
        for w in range(4):
            a = base + w * 2
            if target[a:a + 2] != dec.logical[a:a + 2]:
                if not chip.word_writable(a):
                    raise EfuseError(f"word 0x{a:03X} is masked off in Realtek's MP mask")
                present |= 1 << w
                words.append((a, target[a], target[a + 1]))
        if not present:
            continue
        hdr = bytes([(block << 4) | (present ^ 0x0F)])
        entries.append((hdr, words))
        data += hdr + bytes(x for _, b0, b1 in words for x in (b0, b1))
    return Plan(dec.end, bytes(data), entries)


def apply_plan(phys: bytes, plan: Plan) -> bytes:
    """What the physical map would read after burning plan (eFuse bits can only go 1 -> 0)."""
    out = bytearray(phys)
    for k, b in enumerate(plan.data):
        out[plan.start + k] &= b
    return bytes(out)


# --------------------------------------------------------------------------------------------- hardware

class EfuseIO:
    """eFuse access through a register interface with read8/read32/write8/write32."""

    def __init__(self, regs):
        self.r = regs

    def _poll(self, want_set: bool) -> int:
        t0 = time.monotonic()
        while True:
            v = self.r.read32(REG_EFUSE_CTRL)
            if bool(v & EF_FLAG) == want_set:
                return v
            if time.monotonic() - t0 > POLL_TIMEOUT_S:
                raise EfuseError(f"eFuse controller timed out (0x0030 = 0x{v:08X})")

    def wifi_bank(self):
        """switch_efuse_bank_88xx(HALMAC_EFUSE_BANK_WIFI)."""
        v = self.r.read8(REG_LDO_EFUSE_CTRL + 1)
        if v & 0x03:
            self.r.write8(REG_LDO_EFUSE_CTRL + 1, v & ~0x03)
            if self.r.read8(REG_LDO_EFUSE_CTRL + 1) & 0x03:
                raise EfuseError("could not select the Wi-Fi eFuse bank")

    def ldo25(self, on: bool):
        """cfg_ldo25_8821c."""
        v = self.r.read8(REG_LDO_EFUSE_CTRL + 3)
        self.r.write8(REG_LDO_EFUSE_CTRL + 3, (v | 0x80) if on else (v & ~0x80 & 0xFF))

    def ldo25_state(self) -> bool:
        return bool(self.r.read8(REG_LDO_EFUSE_CTRL + 3) & 0x80)

    def read(self, offset: int, size: int) -> bytes:
        """read_hw_efuse_88xx."""
        self.wifi_bank()
        self.ldo25(False)
        v32 = self.r.read32(REG_EFUSE_CTRL)
        out = bytearray()
        for addr in range(offset, offset + size):
            v32 &= ~(EF_DATA_MASK | (EF_ADDR_MASK << EF_ADDR_SHIFT)) & 0xFFFFFFFF
            v32 |= (addr & EF_ADDR_MASK) << EF_ADDR_SHIFT
            self.r.write32(REG_EFUSE_CTRL, v32 & ~EF_FLAG & 0xFFFFFFFF)
            out.append(self._poll(True) & EF_DATA_MASK)
        return bytes(out)

    def preflight(self):
        """Check, without burning, that the programming controls respond: the LDO bit toggles and reads back."""
        self.wifi_bank()
        was = self.ldo25_state()
        self.ldo25(True)
        on = self.ldo25_state()
        self.ldo25(False)
        off = self.ldo25_state()
        if was:
            raise EfuseError("2.5 V eFuse LDO was already on before we touched it; something else is using it")
        if not on or off:
            raise EfuseError("2.5 V eFuse LDO bit (0x0037 bit 7) does not respond; refusing to program")
        v = self.r.read32(REG_EFUSE_CTRL)
        if not v & EF_FLAG:
            raise EfuseError(f"eFuse controller is not idle (0x0030 = 0x{v:08X})")

    def write_byte(self, offset: int, value: int) -> int:
        """write_hw_efuse_88xx, then read the byte back. Returns the value read back."""
        self.r.write8(REG_PMC_DBG_CTRL2 + 3, UNLOCK_CODE)
        try:
            self.ldo25(True)
            v32 = self.r.read32(REG_EFUSE_CTRL)
            v32 &= ~(EF_DATA_MASK | (EF_ADDR_MASK << EF_ADDR_SHIFT)) & 0xFFFFFFFF
            v32 |= ((offset & EF_ADDR_MASK) << EF_ADDR_SHIFT) | (value & EF_DATA_MASK)
            self.r.write32(REG_EFUSE_CTRL, v32 | EF_FLAG)
            self._poll(False)
        finally:
            self.r.write8(REG_PMC_DBG_CTRL2 + 3, 0x00)
            self.ldo25(False)
        return self.read(offset, 1)[0]
