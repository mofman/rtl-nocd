"""Simulated rtw89 (Wi-Fi 6) and RTL8710B chips: just enough register behaviour to read the eFuse."""
import struct


class _Regs:
    def __init__(self):
        self.regs = bytearray(0x10000)
        self.writes = []                     # (addr, width, value), every register write

    def read8(self, a):
        return self.regs[a]

    def read16(self, a):
        return struct.unpack_from("<H", self.regs, a)[0]

    def read32(self, a):
        return struct.unpack_from("<I", self.regs, a)[0]

    def write8(self, a, v):
        self.writes.append((a, 8, v))
        self.regs[a] = v & 0xFF

    def write16(self, a, v):
        self.writes.append((a, 16, v))
        struct.pack_into("<H", self.regs, a, v & 0xFFFF)


class FakeAxChip(_Regs):
    """rtw89 DDV eFuse: answers only while the power cut is open (0x0000 bits 14/15 set, bit 8 clear) on chips
    that need it; data in 0x0030 bits 0-7 with bit 29 (ready) set."""

    def __init__(self, phys: bytes, key="8852b", iso=0x0100, cc=0x00, cv=1, bank=0):
        super().__init__()
        self.efuse = bytearray(phys) + bytearray([0xFF]) * (1216 - len(phys))
        self.key = key
        struct.pack_into("<H", self.regs, 0x0000, iso)
        self.regs[0x00CC] = cc
        struct.pack_into("<I", self.regs, 0x00F0, cv << 12)
        struct.pack_into("<I", self.regs, 0x0038, bank << 8)
        struct.pack_into("<I", self.regs, 0x03F0, 0x220 << 16)   # whole system active (powered on)
        struct.pack_into("<I", self.regs, 0x0068, 1 << 16)       # BT enabled
        struct.pack_into("<I", self.regs, 0x0030, 1 << 29)       # controller idle/ready
        self.burns = []                      # (addr, value) programmed
        self.bt_during_burn = []             # BT_DISN_EN state at each burn

    def _open(self):
        if self.key == "8852a":
            return (self.read32(0x0038) >> 8) & 3 == 0
        iso = self.read16(0x0000)
        return bool(iso & (1 << 14)) and bool(iso & (1 << 15)) and not iso & (1 << 8) and self.regs[0xCC] & 4

    def write32(self, a, v):
        self.writes.append((a, 32, v))
        if a == 0x0030 and not v & (1 << 29):
            addr = (v >> 16) & 0x7FF
            mode = (v >> 30) & 3
            if mode == 2:                    # program: needs the unlock code and the power cut open
                if self.regs[0xCF] == 0x69 and self._open_write():
                    self.efuse[addr] &= v & 0xFF
                    self.burns.append((addr, v & 0xFF))
                    self.bt_during_burn.append(bool(self.read32(0x0068) & (1 << 16)))
                    v |= 1 << 29
            elif self._open():
                v = (v & ~0xFF) | self.efuse[addr] | (1 << 29)
        struct.pack_into("<I", self.regs, a, v & 0xFFFFFFFF)

    def _open_write(self):
        iso = self.read16(0x0000)
        ok = bool(iso & (1 << 14)) and bool(iso & (1 << 15)) and self.regs[0xCC] & 4
        return ok if self.key == "8852a" else ok and not iso & (1 << 8)


class Fake8710B(_Regs):
    def __init__(self, phys: bytes):
        super().__init__()
        self.efuse = bytearray(phys) + bytearray([0xFF]) * (512 - len(phys))

    def write32(self, a, v):
        self.writes.append((a, 32, v))
        struct.pack_into("<I", self.regs, a, v & 0xFFFFFFFF)
        if a == 0x806C and v == 0x85000000:
            addr = self.read32(0x80F8)
            struct.pack_into("<I", self.regs, 0x809C, self.efuse[addr])
            struct.pack_into("<I", self.regs, 0x806C, v & ~(1 << 31))
