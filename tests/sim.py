"""A simulated RTL8821C: register file plus the eFuse controller at 0x0030, as halmac drives it."""
import struct

from rtl_nocd.efuse import EF_FLAG, REG_EFUSE_CTRL


class FakeChip:
    def __init__(self, phys: bytes, chip_id=0x09, ldo_works=True):
        self.efuse = bytearray(phys)
        self.regs = bytearray(0x10000)
        self.regs[0x00FC] = chip_id
        self.regs[0x0030:0x0034] = struct.pack("<I", 0xB160AEFF)  # idle value seen on the real dongle
        self.ldo_works = ldo_works
        self.burns = []                      # (addr, value) programmed

    def read8(self, a):
        return self.regs[a]

    def read16(self, a):
        return struct.unpack_from("<H", self.regs, a)[0]

    def read32(self, a):
        return struct.unpack_from("<I", self.regs, a)[0]

    def write16(self, a, v):
        struct.pack_into("<H", self.regs, a, v & 0xFFFF)

    def write8(self, a, v):
        if a == 0x0037 and not self.ldo_works:
            return
        self.regs[a] = v & 0xFF

    def write32(self, a, v):
        struct.pack_into("<I", self.regs, a, v & 0xFFFFFFFF)
        if a == REG_EFUSE_CTRL:
            addr = (v >> 8) & 0x3FF
            if v & EF_FLAG:              # program
                if self.regs[0x00CF] == 0x69 and self.regs[0x0037] & 0x80:
                    self.efuse[addr] &= v & 0xFF
                    self.burns.append((addr, v & 0xFF))
                v &= ~EF_FLAG
            else:                        # read
                v = (v & ~0xFF) | self.efuse[addr] | EF_FLAG
            struct.pack_into("<I", self.regs, a, v & 0xFFFFFFFF)
