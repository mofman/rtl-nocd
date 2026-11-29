"""Decoder, detector and planner against the real W69 dongle's eFuse (MAC zeroed)."""
from rtl_nocd.chips import RTL8821C
from rtl_nocd.efuse import apply_plan, decode, plan_change
from rtl_nocd.patterns import ALREADY_FIXED, MATCH, NO_PATCH, UNKNOWN, detect

PATCHED = bytes.fromhex("298100BC090031006F04A4341200300B")
FACTORY = bytes.fromhex("298100BC090021006E04A4341000300B")


def test_decode_before(before):
    d = decode(before, RTL8821C)
    assert d.clean and d.end == 0xAE and d.free(RTL8821C) == 242
    assert bytes(d.logical[:16]) == PATCHED


def test_decode_after(after):
    d = decode(after, RTL8821C)
    assert d.clean and d.end == 0xB6 and d.free(RTL8821C) == 234
    assert bytes(d.logical[:16]) == FACTORY


def test_fix_plan_matches_what_the_driver_burned(before, after):
    d = decode(before, RTL8821C)
    v = detect(d, RTL8821C)
    assert v.status == MATCH and v.fix == {0x006: 0x21, 0x008: 0x6E, 0x00C: 0x10}
    p = plan_change(d, RTL8821C, v.fix)
    assert p.start == 0xAE and p.data == bytes.fromhex("0721001A6E041000")
    assert apply_plan(before, p) == after


def test_already_fixed_and_undo_plan(after):
    d = decode(after, RTL8821C)
    v = detect(d, RTL8821C)
    assert v.status == ALREADY_FIXED and v.undo == {0x006: 0x31, 0x008: 0x6F, 0x00C: 0x12}
    p = plan_change(d, RTL8821C, v.undo)
    assert p.start == 0xB6 and p.data == bytes.fromhex("0731001A6F041200")
    assert bytes(decode(apply_plan(after, p), RTL8821C).logical[:16]) == PATCHED


def test_no_patch_when_factory_only(before):
    phys = bytearray(before)
    phys[0xA6:0xAE] = b"\xff" * 8          # drop the late patch
    v = detect(decode(bytes(phys), RTL8821C), RTL8821C)
    assert v.status == NO_PATCH


def test_unknown_when_other_bytes_patched(before):
    phys = bytearray(before)
    phys[0xAE:0xB1] = bytes([0x0E, 0x28, 0x81])   # late rewrite of 0x000
    v = detect(decode(bytes(phys), RTL8821C), RTL8821C)
    assert v.status == UNKNOWN


def test_unknown_when_bits_set_from_the_start(before):
    phys = bytearray(before)
    phys[0xA6:0xAE] = b"\xff" * 8
    phys[0x2C] = 0x31                         # factory entry already had the CD bit at 0x006
    phys[0x2F], phys[0x33] = 0x6F, 0x12
    v = detect(decode(bytes(phys), RTL8821C), RTL8821C)
    assert v.status == UNKNOWN


def test_unclean_map_is_unknown(before):
    phys = bytearray(before)
    phys[0xAE] = 0x0F                         # dangling extended header
    v = detect(decode(bytes(phys), RTL8821C), RTL8821C)
    assert v.status == UNKNOWN
