"""Wi-Fi 7 (RTL8922A: RTL8922AU/RTL8912AU): decode, read sequence, burn plan and write sequence."""
import os
import struct

import pytest

from rtl_nocd import cli, dumpfiles
from rtl_nocd.chips import CHIPS
from rtl_nocd.efuse import EfuseError, apply_plan, decode
from rtl_nocd.experiments import propose
from rtl_nocd.readers import BeEfuseReader
from rtl_nocd.writers import BeEfuseWriter
from sim_more import _Regs

CHIP = CHIPS["8922a"]
DUMP = os.path.join(os.path.dirname(__file__), "..", "community-dumps", "RTL8912AU.txt")
MAC = bytes.fromhex("A1B2C3D4E5F6")
# VID/PID and MAC in page 3, then the five CD words, as the RTL8912AU has them
BOOT_ON = "30000B8201" "30003B4000" "30008D0800" "3000EE2680" "3001EB4826"
BOOT_OFF = bytes.fromhex("30000B8200" "30003B0000" "30008D0000" "3000EE2480" "3001EB4822")
PHYS = bytes.fromhex("FFFFFFFF" "360083DA0B1289" "3600F8") + MAC + bytes.fromhex(BOOT_ON)
PHYS += b"\xFF" * (CHIP.efuse_size - len(PHYS))


class FakeBeChip(_Regs):
    """Answers 4 bytes at 0x0034 only in burst mode with the write mask lifted and (except cut A) the power cut open.
    Programs the 4 bytes in 0x0034 only if, as well, 0x00CF holds the unlock code. fail_after: stop answering then."""

    def __init__(self, phys=PHYS, cv=1):
        super().__init__()
        self.efuse = bytearray(phys)
        self.cv = cv
        self.burns = []                      # (aligned address, 4 bytes)
        self.bt_during_burn = []
        self.fail_after = None
        struct.pack_into("<I", self.regs, 0x0030, 1 << 29)
        struct.pack_into("<I", self.regs, 0x0068, 1 << 16)
        struct.pack_into("<I", self.regs, 0x03F0, 0x220 << 16)
        struct.pack_into("<H", self.regs, 0x0000, 0x0100)
        struct.pack_into("<I", self.regs, 0x00F0, cv << 12)

    def _open(self):
        iso = self.read16(0)
        cut = iso & 0xC000 == 0xC000 and not iso & 0x100
        return self.regs[0xCC] & 4 and self.read32(0xA4) & (1 << 19) and (cut or self.cv == 0)

    def write32(self, a, v):
        self.writes.append((a, 32, v))
        if a == 0x0030:
            addr, mode = v & 0xFFFF, v >> 30
            assert not v & 0x3FFF0000 and addr % 4 == 0 and mode in (0, 2)
            if mode == 2:
                assert self._open() and self.regs[0xCF] == 0x69, "program command outside the write window"
                if len(self.burns) != self.fail_after:
                    data = bytes(self.regs[0x34:0x38])
                    self.burns.append((addr, data))
                    self.bt_during_burn.append(bool(self.read32(0x68) & (1 << 16)))
                    for k, b in enumerate(data):
                        self.efuse[addr + k] &= b
                    v |= 1 << 29
            elif self._open():
                self.regs[0x34:0x38] = self.efuse[v:v + 4]
                v |= 1 << 29
        struct.pack_into("<I", self.regs, a, v)


def test_decode_pages():
    d = decode(PHYS, CHIP)
    assert d.clean and len(d.entries) == 7
    assert bytes(d.logical[0x30044:0x30048]) == bytes.fromhex("DA0B1289")
    assert bytes(d.logical[0x30078:0x3007E]) == MAC
    assert d.logical[0x042] == 0x08 and bytes(d.logical[0x0F4:0x0F6]) == b"\x48\x26"


@pytest.mark.parametrize("cv", [0, 1])
def test_reader_reads_and_restores(cv):
    c = FakeBeChip(cv=cv)
    before = bytes(c.regs[:0x30]) + bytes(c.regs[0x38:0x100])
    assert BeEfuseReader(c, CHIP).read(0, 0x40) == PHYS[:0x40]
    assert BeEfuseReader(c, CHIP).read(5, 6) == PHYS[5:11]
    assert bytes(c.regs[:0x30]) + bytes(c.regs[0x38:0x100]) == before
    assert {a for a, _, _ in c.writes} <= {0x0000, 0x0030, 0x00A4, 0x00CC}


def test_reader_timeout_restores(monkeypatch):
    monkeypatch.setattr("rtl_nocd.readers.POLL_TIMEOUT_S", 0.01)
    c = FakeBeChip()
    c._open = lambda: False
    with pytest.raises(EfuseError, match="did not answer"):
        BeEfuseReader(c, CHIP).read(0, 4)
    assert c.read16(0) == 0x0100 and c.regs[0xCC] == 0 and c.read32(0xA4) == 0


def test_plan():
    p = propose("ax-boot", PHYS, decode(PHYS, CHIP), CHIP)
    assert p.plan.data == BOOT_OFF
    assert any("UNTESTED" in n for n in p.notes)


class FakeDev:
    idVendor, idProduct, bus, address = 0x0BDA, 0x8912, 1, 2


@pytest.fixture
def device(monkeypatch, tmp_path):
    c = FakeBeChip()
    monkeypatch.setattr(cli, "open_device", lambda args: FakeDev())
    monkeypatch.setattr("rtl_nocd.usbio.UsbRegs", lambda dev: c)
    monkeypatch.setattr("rtl_nocd.usbio.kernel_driver_active", lambda dev: False)
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("must not ask to burn"))
    monkeypatch.chdir(tmp_path)
    return c


def test_dump_round_trips_and_redacts(device, tmp_path):
    assert cli.main(["dump", "-o", "r.json"]) == cli.EXIT_OK
    text = (tmp_path / "r.json").read_text()
    assert MAC.hex() not in text.lower() and "A1 B2" not in text and "A1B2" not in text and len(text) < 200_000
    s = cli.load_file("r.json")
    assert s.chip is CHIP and s.dec.clean and s.dec.logical[0x042] == 0x08


def test_dry_run_and_fix_write_nothing(device, capsys):
    assert cli.main(["experiment", "ax-boot", "--dry-run"]) == cli.EXIT_OK
    assert "30 00 8D 00 00" in capsys.readouterr().out
    assert cli.main(["fix"]) == cli.EXIT_STOP
    assert not device.burns


# ------------------------------------------------------------------------------------------------ writing

VOLATILE = list(range(0x30)) + list(range(0x38, 0x400))        # everything but the eFuse controller itself


@pytest.mark.parametrize("start,ops", [
    # one entry as Realtek sends it: 4 bytes split over aligned dwords, then the last byte alone; FF = untouched
    (0x200, ["200:30008D00", "204:00FFFFFF"]),
    (0x201, ["200:FF30008D", "204:00FFFFFF", "204:FF00FFFF"]),
    (0x202, ["200:FFFF3000", "204:8D00FFFF", "204:FFFF00FF"]),
    (0x203, ["200:FFFFFF30", "204:008D00FF", "204:FFFFFF00"]),
])
def test_writer_dwords(start, ops):
    c = FakeBeChip(PHYS)
    before = [c.regs[a] for a in VOLATILE]
    entry = bytes.fromhex("30008D0000")
    assert BeEfuseWriter(c, CHIP).write_bytes(start, entry) == entry
    assert [f"{a:03X}:{d.hex().upper()}" for a, d in c.burns] == ops
    assert c.efuse == PHYS[:start] + entry + PHYS[start + 5:]
    assert [c.regs[a] for a in VOLATILE] == before
    assert not any(c.bt_during_burn)


def test_writer_register_sequence():
    """The exact write order of Realtek's Windows driver, up to the first program command and after the last."""
    c = FakeBeChip(PHYS)
    BeEfuseWriter(c, CHIP).write_bytes(0x200, bytes.fromhex("30008D0000"))
    w = c.writes
    assert w[:9] == [(0x0068, 32, 0), (0x00CF, 8, 0x69), (0x00CC, 8, 0x04), (0x0000, 16, 0x4100), (0x0000, 16, 0xC100),
                     (0x0000, 16, 0xC000), (0x00A4, 32, 1 << 19), (0x0034, 32, 0x008D0030), (0x0030, 32, 0x80000200)]
    last = max(k for k, (a, _, v) in enumerate(w) if a == 0x0030 and v >> 30 == 2)
    assert w[last + 1:last + 8] == [(0x0000, 16, 0xC100), (0x0000, 16, 0x4100), (0x0000, 16, 0x0100), (0x00CF, 8, 0),
                                    (0x00CC, 8, 0), (0x00A4, 32, 0), (0x0068, 32, 1 << 16)]


def test_writer_refuses():
    entry = bytes.fromhex("30008D0000")
    c = FakeBeChip(cv=0)
    with pytest.raises(EfuseError, match="cut A"):
        BeEfuseWriter(c, CHIP).write_bytes(0x200, entry)
    c2 = FakeBeChip()
    struct.pack_into("<I", c2.regs, 0x03F0, 0)
    with pytest.raises(EfuseError, match="not powered on"):
        BeEfuseWriter(c2, CHIP).write_bytes(0x200, entry)
    c3 = FakeBeChip()
    with pytest.raises(EfuseError, match="outside"):
        BeEfuseWriter(c3, CHIP).write_bytes(0x12FA, entry)
    assert not c.writes and not c2.writes and not c3.writes


def test_writer_timeout_restores(monkeypatch):
    monkeypatch.setattr("rtl_nocd.writers.POLL_TIMEOUT_S", 0.01)
    c = FakeBeChip()
    c.fail_after = 1
    before = [c.regs[a] for a in VOLATILE]
    with pytest.raises(EfuseError, match="timed out"):
        BeEfuseWriter(c, CHIP).write_bytes(0x200, bytes.fromhex("30008D0000"))
    assert len(c.burns) == 1 and [c.regs[a] for a in VOLATILE] == before


def test_ax_boot_end_to_end_and_undo(device, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt: "EXPERIMENT-E5F6")
    end = decode(PHYS, CHIP).end
    assert cli.main(["experiment", "ax-boot"]) == cli.EXIT_OK
    assert device.efuse == PHYS[:end] + BOOT_OFF + PHYS[end + 25:]
    assert cli.main(["experiment", "ax-boot"]) == cli.EXIT_STOP                 # nothing left to do
    assert cli.main(["experiment", "ax-boot", "--undo"]) == cli.EXIT_OK
    assert decode(bytes(device.efuse), CHIP).logical == decode(PHYS, CHIP).logical


def test_rerun_finishes_after_stop_between_entries(device, monkeypatch):
    monkeypatch.setattr("rtl_nocd.writers.POLL_TIMEOUT_S", 0.01)
    monkeypatch.setattr("builtins.input", lambda prompt: "EXPERIMENT-E5F6")
    end = decode(PHYS, CHIP).end
    ops = FakeBeChip()
    for k in (0, 5):
        BeEfuseWriter(ops, CHIP).write_bytes(end + k, BOOT_OFF[k:k + 5])
    device.fail_after = len(ops.burns)                                         # dies right after entry 2
    assert cli.main(["experiment", "ax-boot"]) == cli.EXIT_ERR
    assert device.efuse == PHYS[:end] + BOOT_OFF[:10] + PHYS[end + 10:]
    device.fail_after = None
    assert cli.main(["experiment", "ax-boot"]) == cli.EXIT_OK
    assert device.efuse == PHYS[:end] + BOOT_OFF + PHYS[end + 25:]


def test_wrong_code_writes_nothing(device, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    assert cli.main(["experiment", "ax-boot"]) == cli.EXIT_STOP
    assert not device.burns


def test_community_dump():
    if not os.path.exists(DUMP):
        pytest.skip("community dumps not present")
    s = cli.load_file(DUMP)
    td = dumpfiles.parse_text(open(DUMP).read())
    assert s.chip is CHIP and s.dec.clean and s.driver_mismatch == []
    assert sum(1 for a in td.driver_logical if a >= 0x30000) > 2000     # the check compared both pages
    p = propose("ax-boot", s.phys, s.dec, CHIP)
    assert p.plan.start == 0x201 and p.plan.data == BOOT_OFF
    after = decode(apply_plan(s.phys, p.plan), CHIP)
    assert [a for a in range(0x100) if after.logical[a] != s.dec.logical[a]] == [0x005, 0x01C, 0x042, 0x070, 0x0F5]
