"""EXPERIMENTAL eFuse programming for chips other than the RTL8821C. Every byte written here is permanent.

Used only by `rtl-nocd experiment`. Each writer copies the vendor driver for its chip, step for step, and puts back
every register bit it changed (volatile registers only; nothing here can undo an eFuse write).

* RTL8192F: Realtek rtl8192fu (BrightX/rtl8192fu), rtw_efuse.c efuse_OneByteWrite with rtl8192f_hal_init.c
  Hal_EfusePowerSwitch(bWrite=TRUE). The SMIC branch of efuse_OneByteWrite never applies: read_chip_version_8192f
  only knows UMC and TSMC.
* rtw89 Wi-Fi 6 (8852A/B/C, 8851B): Realtek phl mac_ax efuse.c mac_write_efuse -> write_hw_efuse, with
  enable/disable_efuse_sw_pwr_cut_88xx(is_write=1) and cnv_efuse_state (morrownr/rtl8852bu-20250826,
  morrownr/rtl8852cu-20251113, fofajardo/rtl8851bu, lwfinger/rtl8852au for the 8852A differences).
  efuse_proc_ck refuses to write unless the MAC is powered on; we refuse unless 0x03F0 says the whole system is
  active (MAC_AX_SYS_ACT).
* rtw89 Wi-Fi 7 (8922A): no source is public. The sequence was read from the disassembly of Realtek's Windows driver
  (rtwlanu7.sys 5002.24.126.0, SHA-256 1063ea67...071f): proc_write_log_efuse_word_be (0x1404093e0) ->
  write_hw_efuse_be (0x140409f90), enable/disable_efuse_sw_pwr_cut_be (0x140405c30, 0x140404bb0), cnv_efuse_state_be
  (0x140404980). Register names are those of Realtek's mac_reg_be.h. Never yet run on a real chip by this tool.
"""
import time

from .chips import Chip
from .efuse import EfuseError, EfuseIO
from .readers import (B_AX_EF_ADDR_MASK, B_AX_EF_ADDR_SHIFT, B_AX_EF_CELL_SEL_MASK, B_AX_EF_RDY,
                      B_AX_ISO_EB2CORE, B_AX_PWC_EV2EF_B14, B_AX_PWC_EV2EF_B15, B_AX_SYSON_DIS_PMCR_AX_WRMSK,
                      B_BE_EF_ADDR_MASK, B_BE_EF_BURST, CHIP_VER_SHIFT, R_AX_EFUSE_CTRL, R_AX_EFUSE_CTRL_1,
                      R_AX_PMC_DBG_CTRL2, R_AX_SYS_CFG1, R_AX_SYS_ISO_CTRL, R_BE_EFUSE_CTRL, R_BE_EFUSE_CTRL_1_V1,
                      R_BE_EFUSE_CTRL_2_V1, AxEfuseReader, BeEfuseReader)

POLL_TIMEOUT_S = 1.0
UNLOCK_CODE = 0x69

# ---------------------------------------------------------------------------------------------- RTL8192F

REG_SYS_FUNC_EN = 0x0002
FEN_ELDR = 1 << 12
REG_SYS_CLKR = 0x0008
LOADER_CLK_EN = 1 << 5
ANA8M = 1 << 1
REG_EFUSE_CTRL = 0x0030
REG_EFUSE_TEST = 0x0034
REG_EFUSE_ACCESS = 0x00CF
VOLTAGE_V25 = 0x03


class R8192fEfuseWriter:
    def __init__(self, regs, chip: Chip):
        self.r, self.chip = regs, chip
        self.reader = EfuseIO(regs)

    def preflight(self):
        self.reader.preflight()            # LDO bit 0x0037[7] toggles and reads back; controller idle

    def _power(self, on: bool):
        r = self.r
        if on:
            r.write8(REG_EFUSE_ACCESS, UNLOCK_CODE)
            v = r.read16(REG_SYS_FUNC_EN)
            if not v & FEN_ELDR:
                r.write16(REG_SYS_FUNC_EN, v | FEN_ELDR)
            v = r.read16(REG_SYS_CLKR)
            if not v & LOADER_CLK_EN or not v & ANA8M:
                r.write16(REG_SYS_CLKR, v | LOADER_CLK_EN | ANA8M)
            t = r.read8(REG_EFUSE_TEST + 3)
            r.write8(REG_EFUSE_TEST + 3, ((t & 0x0F) | (VOLTAGE_V25 << 4)) | 0x80)
        else:
            r.write8(REG_EFUSE_ACCESS, 0x00)
            r.write8(REG_EFUSE_TEST + 3, r.read8(REG_EFUSE_TEST + 3) & 0x7F)

    def write_byte(self, offset: int, value: int) -> int:
        """efuse_OneByteWrite, then read the byte back. Returns the value read back."""
        r = self.r
        self._power(True)
        try:
            v = r.read32(REG_EFUSE_CTRL)
            v |= (1 << 21) | (1 << 31)
            v &= ~0x3FFFF & 0xFFFFFFFF
            v |= ((offset << 8) | value) & 0x3FFFF
            r.write32(REG_EFUSE_CTRL, v)
            time.sleep(0.001)
            t0 = time.monotonic()
            while r.read8(REG_EFUSE_CTRL + 3) & 0x80:
                if time.monotonic() - t0 > POLL_TIMEOUT_S:
                    raise EfuseError(f"eFuse program of 0x{offset:03X} timed out")
                time.sleep(0.001)
        finally:
            self._power(False)
        return self.reader.read(offset, 1)[0]


# ---------------------------------------------------------------------------------------------- rtw89 / AX

R_AX_WL_BT_PWR_CTRL = 0x0068
B_AX_BT_DISN_EN = 1 << 16
R_AX_IC_PWR_STATE = 0x03F0
WHOLE_SYS_PWR_STE_SHIFT = 16
WHOLE_SYS_PWR_STE_MASK = 0x3FF
MAC_AX_SYS_ACT = 0x220
MODE_WRITE = 2
B_AX_EF_MODE_SEL_SHIFT = 30


def ax_sys_power_state(regs) -> int:
    return (regs.read32(R_AX_IC_PWR_STATE) >> WHOLE_SYS_PWR_STE_SHIFT) & WHOLE_SYS_PWR_STE_MASK


class AxEfuseWriter:
    """write_bytes() programs a whole entry inside one power-cut window, as proc_write_log_efuse does."""

    def __init__(self, regs, chip: Chip):
        self.r, self.chip = regs, chip

    def preflight(self):
        st = ax_sys_power_state(self.r)
        if st != MAC_AX_SYS_ACT:
            raise EfuseError(f"the chip is not powered on (0x03F0 system state 0x{st:03X}, need 0x{MAC_AX_SYS_ACT:03X})."
                             " Realtek's driver refuses eFuse writes in this state, and so do we. Power it on with"
                             " its Wi-Fi driver (Linux: rtw89 loaded, `ip link set <iface> up`, power saving off),"
                             " then run this again without unplugging; the driver stays bound.")
        v = self.r.read32(R_AX_EFUSE_CTRL)
        if not v & B_AX_EF_RDY:
            raise EfuseError(f"eFuse controller is not idle (0x0030 = 0x{v:08X})")

    def _wait_act(self):
        for _ in range(100):                                     # BT_DIS_WAIT_CNT x BT_DIS_WAIT_US
            if ax_sys_power_state(self.r) == MAC_AX_SYS_ACT:
                return
            time.sleep(0.00005)
        raise EfuseError("whole-system power state did not return to active")

    def write_bytes(self, start: int, data: bytes) -> bytes:
        """Program data at physical start.., then read the range back with the read path. Returns what was read."""
        r, is_a = self.r, self.chip.key == "8852a"
        self.preflight()
        bt = r.read32(R_AX_WL_BT_PWR_CTRL)
        cc3 = r.read8(R_AX_PMC_DBG_CTRL2 + 3)
        cc = r.read8(R_AX_PMC_DBG_CTRL2)
        iso = r.read16(R_AX_SYS_ISO_CTRL)
        bank = r.read32(R_AX_EFUSE_CTRL_1) if is_a else None
        try:
            # cnv_efuse_state(PHY): BT off while the eFuse is in use, then wait for the system to be active
            if bt & B_AX_BT_DISN_EN:
                r.write32(R_AX_WL_BT_PWR_CTRL, bt & ~B_AX_BT_DISN_EN)
            self._wait_act()
            if is_a and bank & B_AX_EF_CELL_SEL_MASK:            # switch_efuse_bank(WIFI)
                r.write32(R_AX_EFUSE_CTRL_1, bank & ~B_AX_EF_CELL_SEL_MASK)
            # enable_efuse_sw_pwr_cut(is_write=1)
            r.write8(R_AX_PMC_DBG_CTRL2 + 3, UNLOCK_CODE)
            r.write8(R_AX_PMC_DBG_CTRL2, r.read8(R_AX_PMC_DBG_CTRL2) | B_AX_SYSON_DIS_PMCR_AX_WRMSK)
            r.write16(R_AX_SYS_ISO_CTRL, r.read16(R_AX_SYS_ISO_CTRL) | B_AX_PWC_EV2EF_B14)
            time.sleep(0.001)
            r.write16(R_AX_SYS_ISO_CTRL, r.read16(R_AX_SYS_ISO_CTRL) | B_AX_PWC_EV2EF_B15)
            if not is_a:
                r.write16(R_AX_SYS_ISO_CTRL, r.read16(R_AX_SYS_ISO_CTRL) & ~B_AX_ISO_EB2CORE)
            # write_hw_efuse, once per byte
            for k, value in enumerate(data):
                addr = start + k
                v = (value & 0xFF) | ((addr & B_AX_EF_ADDR_MASK) << B_AX_EF_ADDR_SHIFT)
                v &= ~B_AX_EF_RDY
                r.write32(R_AX_EFUSE_CTRL, v | (MODE_WRITE << B_AX_EF_MODE_SEL_SHIFT))
                t0 = time.monotonic()
                while not r.read32(R_AX_EFUSE_CTRL) & B_AX_EF_RDY:
                    if time.monotonic() - t0 > POLL_TIMEOUT_S:
                        raise EfuseError(f"eFuse program of 0x{addr:03X} timed out")
        finally:
            # disable_efuse_sw_pwr_cut(is_write=1), putting each bit back as it was
            cur = r.read16(R_AX_SYS_ISO_CTRL)
            if not is_a:
                cur = (cur & ~B_AX_ISO_EB2CORE) | (iso & B_AX_ISO_EB2CORE)
                r.write16(R_AX_SYS_ISO_CTRL, cur)
            cur = (cur & ~B_AX_PWC_EV2EF_B15) | (iso & B_AX_PWC_EV2EF_B15)
            r.write16(R_AX_SYS_ISO_CTRL, cur)
            time.sleep(0.001)
            r.write16(R_AX_SYS_ISO_CTRL, (cur & ~B_AX_PWC_EV2EF_B14) | (iso & B_AX_PWC_EV2EF_B14))
            r.write8(R_AX_PMC_DBG_CTRL2 + 3, cc3 if cc3 != UNLOCK_CODE else 0x00)
            r.write8(R_AX_PMC_DBG_CTRL2, (r.read8(R_AX_PMC_DBG_CTRL2) & ~B_AX_SYSON_DIS_PMCR_AX_WRMSK)
                     | (cc & B_AX_SYSON_DIS_PMCR_AX_WRMSK))
            if is_a and bank & B_AX_EF_CELL_SEL_MASK:
                r.write32(R_AX_EFUSE_CTRL_1, bank)
            # cnv_efuse_state(IDLE): BT back on if it was
            if bt & B_AX_BT_DISN_EN:
                r.write32(R_AX_WL_BT_PWR_CTRL, r.read32(R_AX_WL_BT_PWR_CTRL) | B_AX_BT_DISN_EN)
        return AxEfuseReader(r, self.chip).read(start, len(data))


# ---------------------------------------------------------------------------------------------- rtw89 / BE

class BeEfuseWriter(AxEfuseWriter):
    """Wi-Fi 7. Registers 0x0000, 0x0068, 0x00CC and 0x03F0 work as on the AX chips; the eFuse controller takes the
    address in 0x0030 bits 0-15 and 4 data bytes in 0x0034, where 0xFF bytes burn nothing."""

    def preflight(self):
        super().preflight()
        if (self.r.read32(R_AX_SYS_CFG1) >> CHIP_VER_SHIFT) & 0xF == 0:
            raise EfuseError("this is a cut A (pre-production) chip, which Realtek programs differently; not supported")

    def _program(self, addr: int, data: bytes):
        """write_hw_efuse_be: up to 4 bytes at any address, as one or two aligned dwords padded with 0xFF."""
        r = self.r
        first = addr & ~3
        padded = b"\xFF" * (addr - first) + data
        padded += b"\xFF" * (-len(padded) % 4)
        for k in range(0, len(padded), 4):
            dword = int.from_bytes(padded[k:k + 4], "little")
            if dword == 0xFFFFFFFF:
                continue
            r.write32(R_BE_EFUSE_CTRL_1_V1, dword)
            r.write32(R_BE_EFUSE_CTRL, ((first + k) & B_BE_EF_ADDR_MASK) | (MODE_WRITE << B_AX_EF_MODE_SEL_SHIFT))
            t0 = time.monotonic()
            while not r.read32(R_BE_EFUSE_CTRL) & B_AX_EF_RDY:
                if time.monotonic() - t0 > POLL_TIMEOUT_S:
                    raise EfuseError(f"eFuse program of 0x{first + k:03X} timed out")

    def write_bytes(self, start: int, data: bytes) -> bytes:
        """Program one entry inside one power-cut window, 4 bytes and then the rest singly, as
        proc_write_log_efuse_word_be does (3 header bytes + first value, then the second value). Then read it back."""
        r = self.r
        self.preflight()
        if start < self.chip.phys_start or start + len(data) > self.chip.usable_end:
            raise EfuseError(f"0x{start:03X}+{len(data)} is outside the writable eFuse area")
        bt = r.read32(R_AX_WL_BT_PWR_CTRL)
        cc3 = r.read8(R_AX_PMC_DBG_CTRL2 + 3)
        cc = r.read8(R_AX_PMC_DBG_CTRL2)
        iso = r.read16(R_AX_SYS_ISO_CTRL)
        c2 = r.read32(R_BE_EFUSE_CTRL_2_V1)
        try:
            # cnv_efuse_state_be: BT off while the eFuse is in use, then wait for the system to be active
            if bt & B_AX_BT_DISN_EN:
                r.write32(R_AX_WL_BT_PWR_CTRL, bt & ~B_AX_BT_DISN_EN)
            self._wait_act()
            # enable_efuse_sw_pwr_cut_be(is_write=1)
            r.write8(R_AX_PMC_DBG_CTRL2 + 3, UNLOCK_CODE)
            r.write8(R_AX_PMC_DBG_CTRL2, r.read8(R_AX_PMC_DBG_CTRL2) | B_AX_SYSON_DIS_PMCR_AX_WRMSK)
            r.write16(R_AX_SYS_ISO_CTRL, r.read16(R_AX_SYS_ISO_CTRL) | B_AX_PWC_EV2EF_B14)
            time.sleep(0.001)
            r.write16(R_AX_SYS_ISO_CTRL, r.read16(R_AX_SYS_ISO_CTRL) | B_AX_PWC_EV2EF_B15)
            r.write16(R_AX_SYS_ISO_CTRL, r.read16(R_AX_SYS_ISO_CTRL) & ~B_AX_ISO_EB2CORE)
            r.write32(R_BE_EFUSE_CTRL_2_V1, r.read32(R_BE_EFUSE_CTRL_2_V1) | B_BE_EF_BURST)
            self._program(start, data[:4])
            for k in range(4, len(data)):
                self._program(start + k, data[k:k + 1])
        finally:
            # disable_efuse_sw_pwr_cut_be(is_write=1), putting each bit back as it was
            cur = r.read16(R_AX_SYS_ISO_CTRL)
            for bit in (B_AX_ISO_EB2CORE, B_AX_PWC_EV2EF_B15, B_AX_PWC_EV2EF_B14):
                if bit == B_AX_PWC_EV2EF_B14:
                    time.sleep(0.001)
                cur = (cur & ~bit) | (iso & bit)
                r.write16(R_AX_SYS_ISO_CTRL, cur)
            r.write8(R_AX_PMC_DBG_CTRL2 + 3, cc3 if cc3 != UNLOCK_CODE else 0x00)
            r.write8(R_AX_PMC_DBG_CTRL2, (r.read8(R_AX_PMC_DBG_CTRL2) & ~B_AX_SYSON_DIS_PMCR_AX_WRMSK)
                     | (cc & B_AX_SYSON_DIS_PMCR_AX_WRMSK))
            r.write32(R_BE_EFUSE_CTRL_2_V1, (r.read32(R_BE_EFUSE_CTRL_2_V1) & ~B_BE_EF_BURST) | (c2 & B_BE_EF_BURST))
            # cnv_efuse_state_be(IDLE): BT back on if it was
            if bt & B_AX_BT_DISN_EN:
                r.write32(R_AX_WL_BT_PWR_CTRL, r.read32(R_AX_WL_BT_PWR_CTRL) | B_AX_BT_DISN_EN)
        return BeEfuseReader(r, self.chip).read(start, len(data))
