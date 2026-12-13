"""Chips the tool knows, and what it knows about each.

Only chips with writable=True can be written (today: the RTL8821C). The others can be read and checked.

How a chip is identified (see cli.identify):
  * halmac-era chips (RTL8821C, RTL8192F): the low byte of register 0x00FC (REG_SYS_CFG2).
  * rtw89 Wi-Fi 6 and Wi-Fi 7 chips and the RTL8710B: by USB product ID in Wi-Fi mode (as the Linux drivers do), or with
    --chip. In virtual-CD mode every dongle shows 0bda:1a2b, so these need an eject first or --chip.
"""
from dataclasses import dataclass, field

REG_SYS_CFG2 = 0x00FC

# halmac hardware chip IDs read from 0x00FC (halmac_type.h). 0x0D was read from an RTL8192FU (Comfast CF-826F).
CHIP_NAMES = {
    0x09: "RTL8821C (RTL8821CU / RTL8811CU)",
    0x0A: "RTL8822B",
    0x0D: "RTL8192F",
    0x13: "RTL8822C",
}

HALMAC = "halmac"      # 1-byte headers (2 for blocks >= 16); eFuse controller at 0x0030, bit 31 = done
AX = "ax"              # rtw89: 4 security bytes, then 2-byte headers; 0x0030 bits 16-26 address, bit 29 ready
BE = "be"              # rtw89 Wi-Fi 7: 3-byte headers with a page number; logical address = page << 16 | offset
R8710B = "8710b"       # rtl8xxxu 8710B: halmac-style headers, read through indirect registers


@dataclass(frozen=True)
class Chip:
    key: str
    name: str
    family: str
    efuse_size: int      # physical eFuse bytes (Wi-Fi bank)
    protect_size: int    # reserved tail; entries must end before efuse_size - protect_size - 1
    logical_size: int    # logical map ("EEPROM") bytes
    mac_offset: int      # logical offset of the MAC address (redacted in reports)
    mp_mask: bytes = b""  # Realtek's MP mask: 1 byte per 16 logical bytes, high nibble = first 8 bytes
    # Late-patch signature seen on driver-free (virtual CD) dongles: logical address -> bits the dongle maker
    # added after factory programming. Clearing them turned the CD off on a W69/YH-3 RTL8821CU dongle.
    cd_signature: dict = field(default_factory=dict)
    writable: bool = False
    phys_start: int = 0  # first physical byte holding entries (rtw89: sec_ctrl_efuse_size)
    reg_id: int = -1     # value of 0x00FC low byte, for halmac-era chips
    leads: tuple = ()    # what is suspected (not known) about this chip's CD switch; shown by `check`

    @property
    def usable_end(self) -> int:
        return self.efuse_size - self.protect_size

    def word_writable(self, addr: int) -> bool:
        """Is the 2-byte logical word at addr writable under the MP mask?"""
        if not self.mp_mask:
            return False
        row = self.mp_mask[addr >> 4]
        nib = (row >> 4) if (addr & 0x8) == 0 else (row & 0x0F)
        return bool((nib >> ((addr & 0x7) >> 1)) & 1)


# Array_MP_8821C_MUSB, hal/efuse/rtl8821c/HalEfuseMask8821C_USB.c (morrownr/8821cu-20210916)
_MASK_8821C_USB = bytes([
    0xFF, 0xF3, 0xEF, 0x9E, 0x70, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x03, 0xF7, 0x00, 0x00, 0x00,
    0xFF, 0xFF, 0xFF, 0xFF, 0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
])

RTL8821C = Chip(
    key="8821c", name=CHIP_NAMES[0x09], family=HALMAC,
    efuse_size=512, protect_size=96, logical_size=512, mac_offset=0x107,
    mp_mask=_MASK_8821C_USB,
    cd_signature={0x006: 0x10, 0x008: 0x01, 0x00C: 0x02},
    writable=True, reg_id=0x09,
)

# Read only, apart from `experiment 00c`. The Comfast dump has chip data at 0x1EE-0x1FF; the same 96-byte tail as on
# the RTL8821C is kept clear.
RTL8192F = Chip(
    key="8192f", name="RTL8192F (RTL8192FU)", family=HALMAC,
    efuse_size=512, protect_size=96, logical_size=512, mac_offset=0x107, reg_id=0x0D,
    leads=("Comfast CF-826F: late patch 0x00C 10 -> 12 (bit 0x02), the same bit as the RTL8821C's 0x00C",),
)

_AX_LEADS = (
    "five power-on bits are set on every CD dongle seen: 0x042 BOOT_MODE, 0x070 RES_USB_MASS_STORAGE_DESC, "
    "0x005 APFN_ONMAC, 0x0F5 AUTO_WLPON, 0x01C R_DIS_PRST. Clearing all five removed the CD on an RTL8832BU "
    "(`experiment ax-boot`); not tried on the other Wi-Fi 6 chips",
    "ruled out on an RTL8832BU: 0x48F back to FE did not remove the CD",
)


def _ax(key, name, logical_size, mac_offset):
    # rtw89 chip_info: sec_ctrl_efuse_size 4, physical_efuse_size 1216; the parser stops 4 bytes before the end
    return Chip(key=key, name=name, family=AX, efuse_size=1216, protect_size=4, logical_size=logical_size,
                mac_offset=mac_offset, phys_start=4, leads=_AX_LEADS)


RTL8852A = _ax("8852a", "RTL8852A (RTL8852AU / RTL8832AU)", 1536, 0x438)
RTL8852B = _ax("8852b", "RTL8852B (RTL8852BU / RTL8832BU)", 2048, 0x488)
RTL8852C = _ax("8852c", "RTL8852C (RTL8852CU / RTL8832CU)", 2048, 0x488)
RTL8851B = _ax("8851b", "RTL8851B (RTL8851BU / RTL8831BU)", 2048, 0x488)

# rtw89 rtw8922a chip_info: physical_efuse_size 0x1300, logical_efuse_size 0x70000; USB block at 0x30000, MAC at its
# 0x078. 0x1300 is also limit_efuse_size in Realtek's Windows driver; the bank goes on to 0x1800, which we leave alone.
RTL8922A = Chip(
    key="8922a", name="RTL8922A (RTL8922AU / RTL8912AU)", family=BE,
    efuse_size=0x1300, protect_size=4, logical_size=0x70000, mac_offset=0x30078, phys_start=4,
    leads=("an RTL8912AU holds the same five power-on values (0x005, 0x01C, 0x042, 0x070, 0x0F5) that kept the CD on "
           "an RTL8832BU. Changing them is untested on this chip",),
)

# rtl8xxxu struct rtl8710bu_efuse: rtl_id 0x8195, MAC at 0x11A, VID/PID at 0x1C0. The one full dump has chip data
# outside the entries at physical 0x0EE-0x0F8 (0x0F8 = package type in rtl8xxxu), so entries must end before 0x0EE.
RTL8710B = Chip(
    key="8710b", name="RTL8710B (RTL8188GU / RTL8710BU)", family=R8710B,
    efuse_size=512, protect_size=512 - 0xEE, logical_size=512, mac_offset=0x11A,
    leads=("no late patch seen; a dump of a no-CD dongle is needed to compare the reserved bytes",),
)

CHIPS = {c.key: c for c in (RTL8821C, RTL8192F, RTL8852A, RTL8852B, RTL8852C, RTL8851B, RTL8922A,
                             RTL8710B)}
BY_REG_ID = {c.reg_id: c for c in CHIPS.values() if c.reg_id >= 0}

# USB product IDs (vendor 0bda) in Wi-Fi mode, from the Linux drivers' device tables, for chips that cannot be
# identified by register.
PID_CHIP = {
    **{p: "8852a" for p in (0x8832, 0x885A, 0x885C)},
    **{p: "8852b" for p in (0xB832, 0xB83A, 0xB852, 0xB85A, 0xA85B)},
    **{p: "8852c" for p in (0xC832, 0xC85A, 0xC85D)},
    **{p: "8851b" for p in (0xB831, 0xB851)},
    0x8912: "8922a",
    0xB711: "8710b",
}

# Logical offsets (8821C USB); kept for the 8821C code paths and tests.
MAC_OFFSET = RTL8821C.mac_offset
MAC_LEN = 6


def chip_name(chip_id: int) -> str:
    return CHIP_NAMES.get(chip_id, f"unknown chip ID 0x{chip_id:02X}")


def resolve(x):
    """A Chip from a Chip, a key ('8852b'), or a 0x00FC register ID. None if unknown."""
    if isinstance(x, Chip):
        return x
    if isinstance(x, str):
        k = x.lower()
        return CHIPS.get(k[3:] if k.startswith("rtl") else k)
    if isinstance(x, int):
        return BY_REG_ID.get(x)
    return None
