"""The register-level read/write sequences and the whole `fix` command, against a simulated chip."""
import pytest

from rtl_nocd import cli
from rtl_nocd.chips import RTL8821C
from rtl_nocd.efuse import EfuseError, EfuseIO
from sim import FakeChip


class FakeDev:
    idVendor, idProduct, bus, address = 0x0BDA, 0xC820, 1, 2


def test_read_physical(before):
    assert EfuseIO(FakeChip(before)).read(0, 512) == before


def test_write_byte_needs_unlock_and_ldo(before):
    chip = FakeChip(before)
    io = EfuseIO(chip)
    assert io.write_byte(0xAE, 0x07) == 0x07
    assert chip.regs[0x00CF] == 0 and not chip.regs[0x0037] & 0x80   # locked and LDO off afterwards


def test_preflight_refuses_dead_ldo(before):
    with pytest.raises(EfuseError):
        EfuseIO(FakeChip(before, ldo_works=False)).preflight()


@pytest.fixture
def wired(monkeypatch, tmp_path):
    def setup(phys, answer):
        chip = FakeChip(phys)
        monkeypatch.setattr(cli, "open_device", lambda args: FakeDev())
        monkeypatch.setattr("rtl_nocd.usbio.UsbRegs", lambda dev: chip)
        monkeypatch.setattr("rtl_nocd.usbio.kernel_driver_active", lambda dev: False)
        monkeypatch.setattr("builtins.input", lambda prompt: answer)
        monkeypatch.chdir(tmp_path)
        return chip
    return setup


def test_fix_end_to_end(wired, before, after):
    chip = wired(before, "BURN-0000")           # MAC is zeroed in the fixture
    assert cli.main(["fix"]) == cli.EXIT_OK
    assert bytes(chip.efuse) == after
    assert chip.burns == list(zip(range(0xAE, 0xB6), bytes.fromhex("0721001A6E041000")))


def test_fix_dry_run_writes_nothing(wired, before):
    chip = wired(before, "BURN-0000")
    assert cli.main(["fix", "--dry-run"]) == cli.EXIT_OK
    assert bytes(chip.efuse) == before and not chip.burns


def test_fix_wrong_code_writes_nothing(wired, before):
    chip = wired(before, "BURN")
    assert cli.main(["fix"]) == cli.EXIT_STOP
    assert bytes(chip.efuse) == before


def test_fix_on_fixed_dongle_is_noop(wired, after):
    chip = wired(after, "BURN-0000")
    assert cli.main(["fix"]) == cli.EXIT_OK
    assert not chip.burns


def test_undo_end_to_end(wired, after):
    chip = wired(after, "BURN-0000")
    assert cli.main(["undo"]) == cli.EXIT_OK
    assert chip.burns == list(zip(range(0xB6, 0xBE), bytes.fromhex("0731001A6F041200")))
