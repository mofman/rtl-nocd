"""`rtl-nocd experiment`: the plans, the guards, and the write sequences against simulated chips."""
import os

import pytest

from rtl_nocd import cli
from rtl_nocd.chips import CHIPS
from rtl_nocd.efuse import decode
from rtl_nocd.experiments import EXPERIMENTS, Stop, propose, target
from sim import FakeChip
from sim_more import FakeAxChip

def full(phys, size):
    return phys + b"\xFF" * (size - len(phys))


DUMPS = os.path.join(os.path.dirname(__file__), "..", "community-dumps")
MAC = bytes.fromhex("A1B2C3D4E5F6")

# rtw89 map like the CD dongles: Realtek writes C1 FE at 0x48E, the maker rewrites it with the MAC as C1 F8.
AX_CD_END = 4 + 3 * 4 + 2 + 8         # security bytes, three 4-byte entries, the MAC entry
AX_CD = full(bytes.fromhex("FFFFFFFF" "303B4000" "390EDA0B" "3917C1FE" "3910") + MAC + bytes.fromhex("C1F8"), 1216)
# RTL8832BU-like CD map: the five power-on words, then MAC. BOOT_OFF is what the no-CD AX4L holds, byte for byte.
BOOT_ON = "300B8201" "303B4000" "308D0800" "30EE2680" "31EB4826"
BOOT_OFF = "300B8200" "303B0000" "308D0000" "30EE2480" "31EB4822"
BU_CD = full(bytes.fromhex("FFFFFFFF" + BOOT_ON + "3910") + MAC + bytes.fromhex("C1F8"), 1216)
BU_END = 4 + 20 + 10


def test_ax_plan_matches_realtek_entry_form():
    chip = CHIPS["8852c"]
    p = propose("ax-late", AX_CD, decode(AX_CD, chip), chip)
    assert p.changes == [(0x48F, 0xF8, 0xFE)]
    assert p.plan.data == bytes.fromhex("3917C1FE") and p.plan.start == AX_CD_END


def test_8852a_plan_uses_0x471():
    chip = CHIPS["8852a"]
    phys = full(bytes.fromhex("FFFFFFFF" "38EEC1FE" "38EEC1FA"), 1216)
    p = propose("ax-late", phys, decode(phys, chip), chip)
    assert p.changes[0][0] == 0x471 and p.plan.data == bytes.fromhex("38EEC1FE")


@pytest.mark.parametrize("phys,why", [
    (bytes.fromhex("FFFFFFFF" "3917C1FE" "FFFF"), "already FE"),
    (bytes.fromhex("FFFFFFFF" "3917C1FA" "3917C1F8" "FFFF"), "expected FE first"),
    (bytes.fromhex("FFFFFFFF" "3917C1FE" "3917C1FC" "FFFF"), "bit 0x04 set"),
    (bytes.fromhex("FFFFFFFF" "3917C2FE" "3917C2F8" "FFFF"), "not C1"),
])
def test_ax_guards(phys, why):
    chip = CHIPS["8852c"]
    phys = full(phys, 1216)
    with pytest.raises(Stop, match=why):
        propose("ax-late", phys, decode(phys, chip), chip)


def test_short_map_refused():
    chip = CHIPS["8852c"]
    with pytest.raises(Stop, match="expected 1216"):
        propose("ax-late", AX_CD[:40], decode(AX_CD[:40] + b"\xFF", chip), chip)


@pytest.mark.parametrize("chip", ["8821c", "8192f", "8710b"])
def test_no_experiment_for_wifi5_and_older(chip):
    """00c (0x00C alone) was removed: on the RTL8821C, fix clears all three CD bytes, as on the W69."""
    with pytest.raises(Stop, match="not for"):
        target("ax-boot", None, CHIPS[chip])
    assert "00c" not in EXPERIMENTS


# --------------------------------------------------------------------------- end to end on simulated chips

class FakeDev:
    idVendor, bus, address = 0x0BDA, 1, 2

    def __init__(self, pid):
        self.idProduct = pid


@pytest.fixture
def device(monkeypatch, tmp_path):
    def setup(chip, pid, answer):
        monkeypatch.setattr(cli, "open_device", lambda args: FakeDev(pid))
        monkeypatch.setattr("rtl_nocd.usbio.UsbRegs", lambda dev: chip)
        monkeypatch.setattr("rtl_nocd.usbio.kernel_driver_active", lambda dev: False)
        monkeypatch.setattr("builtins.input", lambda prompt: answer)
        monkeypatch.chdir(tmp_path)
        return chip
    return setup


def test_ax_experiment_end_to_end(device):
    chip = device(FakeAxChip(AX_CD, key="8852c"), 0xC832, "EXPERIMENT-E5F6")
    regs_before = (chip.read16(0x0000), chip.read8(0x00CC), chip.read8(0x00CF), chip.read32(0x0068))
    assert cli.main(["experiment", "ax-late"]) == cli.EXIT_OK
    assert chip.burns == list(zip(range(AX_CD_END, AX_CD_END + 4), bytes.fromhex("3917C1FE")))
    assert chip.bt_during_burn == [False] * 4                       # BT held off while programming
    assert (chip.read16(0x0000), chip.read8(0x00CC), chip.read8(0x00CF), chip.read32(0x0068)) == regs_before
    d = decode(bytes(chip.efuse), CHIPS["8852c"])
    assert d.logical[0x48F] == 0xFE and bytes(d.logical[0x488:0x48E]) == MAC

    # and back again
    assert cli.main(["experiment", "ax-late", "--undo"]) == cli.EXIT_OK
    assert decode(bytes(chip.efuse), CHIPS["8852c"]).logical[0x48F] == 0xF8


def test_ax_experiment_refuses_unpowered_chip(device):
    chip = FakeAxChip(AX_CD, key="8852c")
    chip.regs[0x03F0:0x03F4] = (0).to_bytes(4, "little")
    device(chip, 0xC832, "EXPERIMENT-E5F6")
    assert cli.main(["experiment", "ax-late"]) == cli.EXIT_STOP
    assert not chip.burns


def test_ax_experiment_wrong_code_writes_nothing(device):
    chip = device(FakeAxChip(AX_CD, key="8852c"), 0xC832, "EXPERIMENT")
    assert cli.main(["experiment", "ax-late"]) == cli.EXIT_STOP
    assert not chip.burns


def test_ax_experiment_dry_run(device):
    chip = device(FakeAxChip(AX_CD, key="8852c"), 0xC832, "EXPERIMENT-E5F6")
    assert cli.main(["experiment", "ax-late", "--dry-run"]) == cli.EXIT_OK
    assert not chip.burns


def test_experiment_on_8821c_cannot_be_forced_to_ax(device, before):
    device(FakeChip(before), 0xC820, "EXPERIMENT-0000")
    with pytest.raises(SystemExit, match="reports itself"):
        cli.main(["experiment", "ax-late", "--chip", "8852b"])


@pytest.mark.parametrize("name,exp,data", [
    ("RTL8832BU-with-cd.txt", "ax-boot", BOOT_OFF), ("RTL8832CU.txt", "ax-late", "3917C1FE"),
    ("RTL8851BU.txt", "ax-late", "3917C1FE"), ("RTL8832AU.txt", "ax-late", "38EEC1FE")])
def test_community_dump_plans(name, exp, data):
    p = os.path.join(DUMPS, name)
    if not os.path.exists(p):
        pytest.skip("community dumps not present")
    s = cli.load_file(p)
    assert propose(exp, s.phys, s.dec, s.chip).plan.data == bytes.fromhex(data)


# --------------------------------------------------------------------------- ax-boot

B = CHIPS["8852b"]
BOOT_ADDRS = (0x005, 0x01C, 0x042, 0x070, 0x0F5)


def boot(efuse):
    lg = decode(bytes(efuse), B).logical
    return [lg[a] for a in BOOT_ADDRS]


def test_ax_boot_end_to_end_and_undo(device):
    chip = device(FakeAxChip(BU_CD), 0xB832, "EXPERIMENT-E5F6")
    assert cli.main(["experiment", "ax-boot"]) == cli.EXIT_OK
    assert chip.burns == list(zip(range(BU_END, BU_END + 20), bytes.fromhex(BOOT_OFF)))
    assert boot(chip.efuse) == [0x00, 0x00, 0x00, 0x24, 0x22]
    assert cli.main(["experiment", "ax-boot"]) == cli.EXIT_STOP            # nothing left to do
    assert cli.main(["experiment", "ax-boot", "--undo"]) == cli.EXIT_OK
    assert boot(chip.efuse) == [0x01, 0x40, 0x08, 0x26, 0x26]


def test_ax_boot_stops_at_a_bad_entry_and_can_be_finished(device, monkeypatch):
    from rtl_nocd import writers
    chip = device(FakeAxChip(BU_CD), 0xB832, "EXPERIMENT-E5F6")
    real, calls = writers.AxEfuseWriter.write_bytes, []

    def flaky(self, start, data):
        calls.append(start)
        if len(calls) == 3:
            raise writers.EfuseError("timed out")
        return real(self, start, data)
    monkeypatch.setattr(writers.AxEfuseWriter, "write_bytes", flaky)
    assert cli.main(["experiment", "ax-boot"]) == cli.EXIT_ERR
    assert len(chip.burns) == 8 and boot(chip.efuse) == [0x00, 0x00, 0x08, 0x26, 0x26]
    assert cli.main(["experiment", "ax-boot"]) == cli.EXIT_OK              # only the remaining three
    assert len(chip.burns) == 20 and boot(chip.efuse) == [0x00, 0x00, 0x00, 0x24, 0x22]


def test_ax_boot_guards():
    odd = BU_CD.replace(bytes.fromhex("30EE2680"), bytes.fromhex("30EE2780"))
    with pytest.raises(Stop, match="0x070 = 27"):
        propose("ax-boot", odd, decode(odd, B), B)
    pair = BU_CD.replace(bytes.fromhex("300B8201"), bytes.fromhex("300B8301"))
    with pytest.raises(Stop, match="0x004 = 83"):
        propose("ax-boot", pair, decode(pair, B), B)
    with pytest.raises(Stop, match="not for"):
        propose("ax-boot", BU_CD, decode(BU_CD, CHIPS["8852c"]), CHIPS["8852c"])


def test_ax_late_ruled_out_on_8852b_but_undo_works():
    with pytest.raises(Stop, match="ruled out"):
        propose("ax-late", BU_CD, decode(BU_CD, B), B)
    done = full(BU_CD[:BU_END].replace(bytes.fromhex("3910") + MAC, bytes.fromhex("3917C1FE3910") + MAC)
                + bytes.fromhex("3917C1FE"), 1216)
    assert propose("ax-late", done, decode(done, B), B, undo=True).changes == [(0x48F, 0xFE, 0xF8)]


def test_ax_boot_on_the_real_after_dump_matches_the_no_cd_dongle():
    a, n = (os.path.join(DUMPS, f) for f in ("rtl8832bu-after.json", "RTL8832BU-no-cd.txt"))
    if not (os.path.exists(a) and os.path.exists(n)):
        pytest.skip("community dumps not present")
    s, ref = cli.load_file(a), cli.load_file(n)
    p = propose("ax-boot", s.phys, s.dec, s.chip)
    assert p.plan.start == 0x11E and p.plan.data == bytes.fromhex(BOOT_OFF)
    assert p.plan.data == ref.phys[0x086:0x09A]                  # the AX4L maker's own five entries
    assert p.after.logical[:0x100] == ref.dec.logical[:0x100]    # whole power-on area now equals the AX4L's
