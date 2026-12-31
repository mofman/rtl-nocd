"""Read-only support for chips other than the RTL8821C: decoding, the register sequences, and the write lockout."""
import os

import pytest

from rtl_nocd import cli
from rtl_nocd.chips import CHIPS
from rtl_nocd.efuse import EfuseError, decode
from rtl_nocd.readers import AxEfuseReader, R8710bEfuseReader
from sim_more import Fake8710B, FakeAxChip

DUMPS = os.path.join(os.path.dirname(__file__), "..", "community-dumps")
MAC = bytes.fromhex("A1B2C3D4E5F6")

# A small rtw89 map: 4 security bytes, 0x01C = 40 00, VID at 0x480, MAC at 0x488, C1 FE at 0x48E, end.
AX_PHYS = (bytes.fromhex("FFFFFFFF" "303B4000" "390EDA0B" "3918") + MAC + bytes.fromhex("3917C1FE" "FFFF"))


def test_ax_decode():
    d = decode(AX_PHYS, CHIPS["8852b"])
    assert d.clean and len(d.entries) == 4 and d.end == len(AX_PHYS) - 2
    assert d.logical[0x01C] == 0x40 and d.logical[0x480:0x482] == b"\xDA\x0B"
    assert bytes(d.logical[0x488:0x48E]) == MAC and d.logical[0x48F] == 0xFE


def test_ax_header_with_one_ff_byte_ends_the_map():
    d = decode(bytes.fromhex("FFFFFFFF" "303B4000" "30FF1234"), CHIPS["8852b"])
    assert d.clean and len(d.entries) == 1


@pytest.mark.parametrize("key,iso,cc,cv", [("8852b", 0x0100, 0x00, 1), ("8852b", 0x0100, 0x00, 0),
                                           ("8852c", 0x4100, 0x04, 2), ("8851b", 0x0100, 0x00, 0)])
def test_ax_reader_reads_and_restores(key, iso, cc, cv):
    chip = FakeAxChip(AX_PHYS, key=key, iso=iso, cc=cc, cv=cv)
    before = (chip.read16(0x0000), chip.read8(0x00CC), chip.read32(0x0038))
    assert AxEfuseReader(chip, CHIPS[key]).read(0, len(AX_PHYS)) == AX_PHYS
    assert (chip.read16(0x0000), chip.read8(0x00CC), chip.read32(0x0038)) == before
    if key == "8852b" and cv == 0:          # 8852B cut A also needs OTP burst mode, as rtw89 does
        assert any(a == 0x0038 and v & (1 << 19) for a, _, v in chip.writes)


def test_ax_reader_8852a_bank_select():
    chip = FakeAxChip(AX_PHYS, key="8852a", bank=1)
    assert AxEfuseReader(chip, CHIPS["8852a"]).read(0, 16) == AX_PHYS[:16]
    assert (chip.read32(0x0038) >> 8) & 3 == 1       # bank put back
    assert not any(a == 0x0000 for a, _, _ in chip.writes)


def test_ax_reader_timeout_restores(monkeypatch):
    monkeypatch.setattr("rtl_nocd.readers.POLL_TIMEOUT_S", 0.01)
    chip = FakeAxChip(AX_PHYS)
    chip._open = lambda: False                      # a chip that will not answer unpowered
    with pytest.raises(EfuseError, match="did not answer"):
        AxEfuseReader(chip, CHIPS["8852b"]).read(0, 4)
    assert chip.read16(0x0000) == 0x0100 and chip.read8(0x00CC) == 0


def test_ax_reader_only_touches_known_registers():
    chip = FakeAxChip(AX_PHYS)
    AxEfuseReader(chip, CHIPS["8852b"]).read(0, len(AX_PHYS))
    assert {a for a, _, _ in chip.writes} <= {0x0000, 0x0030, 0x0038, 0x00CC}


def test_8710b_reader():
    phys = bytes.fromhex("0C9581C216" "3D0002") + b"\xFF"
    chip = Fake8710B(phys)
    assert R8710bEfuseReader(chip, CHIPS["8710b"]).read(0, len(phys)) == phys
    assert {a for a, _, _ in chip.writes} == {0x80F8, 0x806C}


# --------------------------------------------------------------------------- the CLI with a simulated device

class FakeDev:
    idVendor, bus, address = 0x0BDA, 1, 2

    def __init__(self, pid):
        self.idProduct = pid


@pytest.fixture
def ax_device(monkeypatch, tmp_path):
    def setup(pid=0xB832, **kw):
        chip = FakeAxChip(AX_PHYS, **kw)
        monkeypatch.setattr(cli, "open_device", lambda args: FakeDev(pid))
        monkeypatch.setattr("rtl_nocd.usbio.UsbRegs", lambda dev: chip)
        monkeypatch.setattr("rtl_nocd.usbio.kernel_driver_active", lambda dev: False)
        monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("must not ask to burn"))
        monkeypatch.chdir(tmp_path)
        return chip
    return setup


def test_dump_ax_by_pid_redacts_mac(ax_device, tmp_path, capsys):
    ax_device()
    assert cli.main(["dump", "-o", "r.json"]) == cli.EXIT_OK
    text = (tmp_path / "r.json").read_text()
    assert '"chip_key": "8852b"' in text and '"writable": true' in text
    assert '"verdict": "UNKNOWN"' in text and '"fix_strategy": null' in text
    assert MAC.hex() not in text.lower()


def test_cd_mode_needs_chip_option(ax_device, capsys):
    ax_device(pid=0x1A2B)
    assert cli.main(["check"]) == cli.EXIT_STOP
    assert "--chip" in capsys.readouterr().err
    assert cli.main(["check", "--chip", "8852b"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "read only" not in out and "Lead (unconfirmed)" in out and "UNKNOWN" in out


def test_chip_option_cannot_override_halmac_id(ax_device):
    chip = ax_device()
    chip.regs[0x00FC] = 0x09                         # the chip says it is an RTL8821C
    with pytest.raises(SystemExit, match="reports itself"):
        cli.main(["check", "--chip", "8852b"])


@pytest.mark.parametrize("cmd", ["fix", "undo"])
def test_no_writes_on_ax(ax_device, cmd):
    chip = ax_device()
    assert cli.main([cmd]) == cli.EXIT_STOP
    assert all(a != 0x0030 or not v & (1 << 31) for a, _, v in chip.writes)


def test_8710b_full_dump():
    """The first dump of this dongle stopped at 0x047; the full one adds chip data at 0x0EE-0x0F8, not entries."""
    base = os.path.join(DUMPS, "wifi4-free-driver-RTL8188GU-RTL8710BU-0bda-b711")
    if not os.path.exists(base + "-complete.txt"):
        pytest.skip("community dumps not present")
    part, full = cli.load_file(base + ".txt"), cli.load_file(base + "-complete.txt")
    assert full.dec.clean and full.dec.logical == part.dec.logical and full.dec.end == 0x47
    assert full.phys[0xF8] == 0xFE
    assert full.dec.free(full.chip) == 0xEE - 0x47
    assert all(b == 0xFF for b in full.phys[0x47:0xEE])


def test_no_burn_plan_for_8192f_file(tmp_path):
    p = os.path.join(DUMPS, "comfast-cf-826f.json")
    if not os.path.exists(p):
        pytest.skip("community dumps not present")
    assert cli.main(["fix", "--dry-run", "--file", p]) == cli.EXIT_STOP


# --------------------------------------------------------------------------- the community dumps, if present

@pytest.mark.parametrize("name,key", [("RTL8832AU.txt", "8852a"), ("RTL8832BU-no-cd.txt", "8852b"),
                                      ("RTL8832BU-with-cd.txt", "8852b"), ("RTL8832CU.txt", "8852c"),
                                      ("RTL8851BU.txt", "8851b"),
                                      ("wifi4-free-driver-RTL8188GU-RTL8710BU-0bda-b711.txt", "8710b")])
def test_community_dump_matches_driver(name, key):
    p = os.path.join(DUMPS, name)
    if not os.path.exists(p):
        pytest.skip("community dumps not present")
    s = cli.load_file(p)
    assert s.chip.key == key and s.dec.clean and s.driver_mismatch == []
