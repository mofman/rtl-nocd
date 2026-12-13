"""Read-only eFuse access for chips other than the RTL8821C. Nothing here can program the eFuse.

Each reader follows the Linux driver for its chip, and restores every register bit it changes, even on error.

* rtw89 (Wi-Fi 6: RTL8851B, RTL8852A/B/C): efuse.c rtw89_dump_physical_efuse_map_ddv, with
  rtw89_enable/disable_efuse_pwr_cut_ddv and rtw89_switch_efuse_bank. rtw89 powers the MAC on before it
  reads; we do not, because the eFuse controller sits in the always-on system block. If a chip refuses to
  read that way, the poll times out and we say so; nothing is left changed.
* rtw89 Wi-Fi 7 (RTL8922A: RTL8922AU/RTL8912AU): efuse_be.c rtw89_dump_physical_efuse_map_ddv_be, 4 bytes at a time.
  As above we do not power the chip on, nor switch Bluetooth off as rtw89 does around the read.
* RTL8710B (RTL8188GU): rtl8xxxu 8710b.c rtl8710b_read_efuse8, which the driver runs before power-on.
* RTL8192F: the halmac-style controller at 0x0030, as for the RTL8821C (efuse.EfuseIO.read), which has been
  used on a real RTL8192FU.
"""
import time

from .chips import AX, BE, HALMAC, R8710B, Chip
from .efuse import EfuseError, EfuseIO

POLL_TIMEOUT_S = 1.0

# rtw89 reg.h
R_AX_SYS_ISO_CTRL = 0x0000
B_AX_PWC_EV2EF_B15 = 1 << 15
B_AX_PWC_EV2EF_B14 = 1 << 14
B_AX_ISO_EB2CORE = 1 << 8
R_AX_EFUSE_CTRL = 0x0030
B_AX_EF_RDY = 1 << 29
B_AX_EF_ADDR_SHIFT = 16
B_AX_EF_ADDR_MASK = 0x7FF            # GENMASK(26, 16)
R_AX_EFUSE_CTRL_1 = 0x0038           # also R_AX_EFUSE_CTRL_1_V1
B_AX_EF_CELL_SEL_MASK = 0x3 << 8     # 8852A bank select; 0 = Wi-Fi
B_AX_EF_BURST = 1 << 19
R_AX_PMC_DBG_CTRL2 = 0x00CC
B_AX_SYSON_DIS_PMCR_AX_WRMSK = 1 << 2
R_AX_SYS_CFG1 = 0x00F0
CHIP_VER_SHIFT = 12                  # B_AX_CHIP_VER_MASK GENMASK(15, 12); 0 = CHIP_CAV

# rtw89 reg.h, Wi-Fi 7. 0x0000, 0x00CC and 0x00F0 have the same bits as above.
R_BE_EFUSE_CTRL = 0x0030             # bit 29 ready, bits 0-15 address
B_BE_EF_ADDR_MASK = 0xFFFF
R_BE_EFUSE_CTRL_1_V1 = 0x0034        # 4 data bytes
R_BE_EFUSE_CTRL_2_V1 = 0x00A4
B_BE_EF_BURST = 1 << 19

# rtl8xxxu regs.h (8710B registers below 0x100 are reached at 0x8000 + addr over USB)
REG_EFUSE_INDIRECT_CTRL_8710B = 0x806C
REG_USB_HOST_INDIRECT_DATA_8710B = 0x809C
REG_USB_HOST_INDIRECT_ADDR_8710B = 0x80F8
EFUSE_READ_OFFSET = 0x85000000


class AxEfuseReader:
    """rtw89 DDV eFuse read. The register sequence is volatile (lost at unplug) and fully undone afterwards."""

    def __init__(self, regs, chip: Chip):
        self.r, self.chip = regs, chip

    def _poll(self):
        t0 = time.monotonic()
        while True:
            v = self.r.read32(R_AX_EFUSE_CTRL)
            if v & B_AX_EF_RDY:
                return v
            if time.monotonic() - t0 > POLL_TIMEOUT_S:
                raise EfuseError(f"eFuse controller did not answer (0x0030 = 0x{v:08X}); this chip may need "
                                 "to be powered on by its driver first. Use the driver's dump instead.")

    def read(self, offset: int, size: int) -> bytes:
        r = self.r
        restore = []                                  # (width, addr, original value), undone in reverse
        try:
            if self.chip.key == "8852a":
                v = r.read32(R_AX_EFUSE_CTRL_1)
                if v & B_AX_EF_CELL_SEL_MASK:
                    restore.append((32, R_AX_EFUSE_CTRL_1, v))
                    r.write32(R_AX_EFUSE_CTRL_1, v & ~B_AX_EF_CELL_SEL_MASK)
                    if r.read32(R_AX_EFUSE_CTRL_1) & B_AX_EF_CELL_SEL_MASK:
                        raise EfuseError("could not select the Wi-Fi eFuse bank")
            else:
                cc = r.read8(R_AX_PMC_DBG_CTRL2)
                iso = r.read16(R_AX_SYS_ISO_CTRL)
                restore.append((8, R_AX_PMC_DBG_CTRL2, cc))
                restore.append((16, R_AX_SYS_ISO_CTRL, iso))
                r.write8(R_AX_PMC_DBG_CTRL2, cc | B_AX_SYSON_DIS_PMCR_AX_WRMSK)
                r.write16(R_AX_SYS_ISO_CTRL, iso | B_AX_PWC_EV2EF_B14)
                time.sleep(0.001)
                r.write16(R_AX_SYS_ISO_CTRL, (iso | B_AX_PWC_EV2EF_B14 | B_AX_PWC_EV2EF_B15) & ~B_AX_ISO_EB2CORE)
                cv = (r.read32(R_AX_SYS_CFG1) >> CHIP_VER_SHIFT) & 0xF
                if self.chip.key == "8852b" and cv == 0:
                    c1 = r.read32(R_AX_EFUSE_CTRL_1)
                    restore.append((32, R_AX_EFUSE_CTRL_1, c1))
                    r.write32(R_AX_EFUSE_CTRL_1, c1 | B_AX_EF_BURST)
            out = bytearray()
            for addr in range(offset, offset + size):
                r.write32(R_AX_EFUSE_CTRL, ((addr & B_AX_EF_ADDR_MASK) << B_AX_EF_ADDR_SHIFT) & ~B_AX_EF_RDY)
                out.append(self._poll() & 0xFF)
            return bytes(out)
        finally:
            for width, addr, v in reversed(restore):
                if addr == R_AX_SYS_ISO_CTRL:
                    # rtw89's disable order: EB2CORE back first, then B15, wait, then B14
                    cur = r.read16(addr)
                    cur = (cur & ~B_AX_ISO_EB2CORE) | (v & B_AX_ISO_EB2CORE)
                    r.write16(addr, cur)
                    cur = (cur & ~B_AX_PWC_EV2EF_B15) | (v & B_AX_PWC_EV2EF_B15)
                    r.write16(addr, cur)
                    time.sleep(0.001)
                    r.write16(addr, (cur & ~B_AX_PWC_EV2EF_B14) | (v & B_AX_PWC_EV2EF_B14))
                elif width == 8:
                    r.write8(addr, v)
                elif width == 16:
                    r.write16(addr, v)
                else:
                    r.write32(addr, v)


class BeEfuseReader:
    """rtw89 Wi-Fi 7 DDV eFuse read. Volatile registers only, put back afterwards."""

    def __init__(self, regs, chip: Chip):
        self.r, self.chip = regs, chip

    def _word(self, addr: int) -> bytes:
        self.r.write32(R_BE_EFUSE_CTRL, addr & B_BE_EF_ADDR_MASK)
        t0 = time.monotonic()
        while True:
            v = self.r.read32(R_BE_EFUSE_CTRL)
            if v & B_AX_EF_RDY:
                return self.r.read32(R_BE_EFUSE_CTRL_1_V1).to_bytes(4, "little")
            if time.monotonic() - t0 > POLL_TIMEOUT_S:
                raise EfuseError(f"eFuse controller did not answer (0x0030 = 0x{v:08X}); this chip may need "
                                 "to be powered on by its driver first. Use the driver's dump instead.")

    def read(self, offset: int, size: int) -> bytes:
        r = self.r
        cc, iso = r.read8(R_AX_PMC_DBG_CTRL2), r.read16(R_AX_SYS_ISO_CTRL)
        c2 = r.read32(R_BE_EFUSE_CTRL_2_V1)
        # rtw89 leaves the power cut alone on cut A (CHIP_CAV)
        power_cut = (r.read32(R_AX_SYS_CFG1) >> CHIP_VER_SHIFT) & 0xF != 0
        try:
            r.write8(R_AX_PMC_DBG_CTRL2, cc | B_AX_SYSON_DIS_PMCR_AX_WRMSK)
            if power_cut:
                r.write16(R_AX_SYS_ISO_CTRL, iso | B_AX_PWC_EV2EF_B14)
                time.sleep(0.001)
                r.write16(R_AX_SYS_ISO_CTRL, iso | B_AX_PWC_EV2EF_B14 | B_AX_PWC_EV2EF_B15)
                r.write16(R_AX_SYS_ISO_CTRL, (iso | B_AX_PWC_EV2EF_B14 | B_AX_PWC_EV2EF_B15) & ~B_AX_ISO_EB2CORE)
            r.write32(R_BE_EFUSE_CTRL_2_V1, c2 | B_BE_EF_BURST)
            first = offset & ~3
            out = b"".join(self._word(a) for a in range(first, offset + size, 4))
            return out[offset - first:offset - first + size]
        finally:
            if power_cut:
                cur = r.read16(R_AX_SYS_ISO_CTRL)
                for bit in (B_AX_ISO_EB2CORE, B_AX_PWC_EV2EF_B15, B_AX_PWC_EV2EF_B14):     # rtw89's order
                    if bit == B_AX_PWC_EV2EF_B14:
                        time.sleep(0.001)
                    cur = (cur & ~bit) | (iso & bit)
                    r.write16(R_AX_SYS_ISO_CTRL, cur)
            r.write8(R_AX_PMC_DBG_CTRL2, cc)
            r.write32(R_BE_EFUSE_CTRL_2_V1, c2)


class R8710bEfuseReader:
    """rtl8710b_read_efuse8: address to 0x80F8, read command to 0x806C, wait for bit 31 to clear, data in 0x809C."""

    def __init__(self, regs, chip: Chip):
        self.r, self.chip = regs, chip

    def read(self, offset: int, size: int) -> bytes:
        r = self.r
        out = bytearray()
        for addr in range(offset, offset + size):
            r.write32(REG_USB_HOST_INDIRECT_ADDR_8710B, addr)
            r.write32(REG_EFUSE_INDIRECT_CTRL_8710B, EFUSE_READ_OFFSET)
            t0 = time.monotonic()
            while r.read32(REG_EFUSE_INDIRECT_CTRL_8710B) & (1 << 31):
                if time.monotonic() - t0 > POLL_TIMEOUT_S:
                    raise EfuseError(f"8710B eFuse read of 0x{addr:03X} timed out")
            out.append(r.read32(REG_USB_HOST_INDIRECT_DATA_8710B) & 0xFF)
        return bytes(out)


def reader_for(regs, chip: Chip):
    """An object with read(offset, size) for this chip's physical eFuse."""
    if chip.family == HALMAC:
        return EfuseIO(regs)
    if chip.family == AX:
        return AxEfuseReader(regs, chip)
    if chip.family == BE:
        return BeEfuseReader(regs, chip)
    if chip.family == R8710B:
        return R8710bEfuseReader(regs, chip)
    raise EfuseError(f"no reader for {chip.name}")


def reg_addr(chip, addr: int) -> int:
    """USB address of a low register: the 8710B needs 0x8000 added below 0x100."""
    return addr | 0x8000 if chip is not None and chip.family == R8710B and addr <= 0xFF else addr
