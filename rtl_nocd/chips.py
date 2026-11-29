"""Chips the tool knows, and what it knows about each.

Only chips listed in CHIPS can be written. The chip is identified by the low byte of register 0x00FC
(REG_SYS_CFG2), which halmac reads as the hardware chip ID.
"""
from dataclasses import dataclass, field

REG_SYS_CFG2 = 0x00FC

# halmac hardware chip IDs, for naming only (halmac_type.h). Only 0x09 is supported.
CHIP_NAMES = {
    0x09: "RTL8821C (RTL8821CU / RTL8811CU)",
    0x0A: "RTL8822B",
    0x13: "RTL8822C",
}


@dataclass(frozen=True)
class Chip:
    name: str
    efuse_size: int      # physical eFuse bytes (Wi-Fi bank)
    protect_size: int    # reserved tail; entries must end before efuse_size - protect_size - 1
    logical_size: int    # logical map ("EEPROM") bytes
    mp_mask: bytes       # Realtek's MP mask: 1 byte per 16 logical bytes, high nibble = first 8 bytes
    # Late-patch signature seen on driver-free (virtual CD) dongles: logical address -> bits the dongle maker
    # added after factory programming. Clearing them turned the CD off on a W69/YH-3 RTL8821CU dongle.
    cd_signature: dict = field(default_factory=dict)

    @property
    def usable_end(self) -> int:
        return self.efuse_size - self.protect_size

    def word_writable(self, addr: int) -> bool:
        """Is the 2-byte logical word at addr writable under the MP mask?"""
        row = self.mp_mask[addr >> 4]
        nib = (row >> 4) if (addr & 0x8) == 0 else (row & 0x0F)
        return bool((nib >> ((addr & 0x7) >> 1)) & 1)


# Array_MP_8821C_MUSB, hal/efuse/rtl8821c/HalEfuseMask8821C_USB.c (morrownr/8821cu-20210916)
_MASK_8821C_USB = bytes([
    0xFF, 0xF3, 0xEF, 0x9E, 0x70, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x03, 0xF7, 0x00, 0x00, 0x00,
    0xFF, 0xFF, 0xFF, 0xFF, 0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
])

RTL8821C = Chip(
    name=CHIP_NAMES[0x09],
    efuse_size=512,
    protect_size=96,
    logical_size=512,
    mp_mask=_MASK_8821C_USB,
    cd_signature={0x006: 0x10, 0x008: 0x01, 0x00C: 0x02},
)

CHIPS = {0x09: RTL8821C}

# Logical offsets (8821C USB)
MAC_OFFSET = 0x107
MAC_LEN = 6


def chip_name(chip_id: int) -> str:
    return CHIP_NAMES.get(chip_id, f"unknown chip ID 0x{chip_id:02X}")
