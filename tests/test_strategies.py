"""Choosing the fix automatically (strategies.py), `fix`/`undo` on every chip family, and finding re-branded dongles."""
import os

import pytest

from rtl_nocd import cli, usbio
from rtl_nocd.chips import CHIPS, RTL8821C
from rtl_nocd.efuse import decode
from rtl_nocd.patterns import ALREADY_FIXED, MATCH, NO_PATCH, UNKNOWN
from rtl_nocd.strategies import CONFIRMED, LIKELY, UNTESTED, choose, plan
from sim import FakeChip
from sim_more import FakeAxChip

DUMPS = os.path.join(os.path.dirname(__file__), "..", "community-dumps")
MAC = bytes.fromhex("A1B2C3D4E5F6")
BOOT_ON = "300B8201" "303B4000" "308D0800" "30EE2680" "31EB4826"
BOOT_OFF = "300B8200" "303B0000" "308D0000" "30EE2480" "31EB4822"


def ax_map(entries):
    return (bytes.fromhex("FFFFFFFF" + entries + "3910") + MAC + bytes.fromhex("C1F8")).ljust(1216, b"\xFF")


def dump(name):
    p = os.path.join(DUMPS, name)
    if not os.path.exists(p):
        pytest.skip("community dumps not present")
    return cli.load_file(p)


# --------------------------------------------------------------------------- what is chosen for each dump

EXPECTED = {
    "tenda-u9.json": (MATCH, "ac-boot", LIKELY),
    "RTL8821CU-no-cd.json": (NO_PATCH, "", ""),
    "noname.600M.Wireless.USB.Adapter_RTL8811CU_without.CD_report.json": (NO_PATCH, "", ""),
    "comfast-cf-826f.json": (UNKNOWN, "", ""),
    "wifi4-free-driver-RTL8188GU-RTL8710BU-0bda-b711-complete.txt": (UNKNOWN, "", ""),
    "RTL8832AU.txt": (MATCH, "ax-boot", LIKELY),
    "EDUP_EP-AX1696_RTL8832AU_without_CD_report.json": (NO_PATCH, "", ""),
    "RTL8832BU-with-cd.txt": (MATCH, "ax-boot", CONFIRMED),
    "TP-Link.TX20U_with.CD_report.json": (MATCH, "ax-boot", CONFIRMED),
    "rtl8832bu-after.json": (MATCH, "ax-boot", CONFIRMED),
    "rtl8832bu-after-ax-boot.json": (ALREADY_FIXED, "ax-boot", CONFIRMED),
    "RTL8832BU-no-cd.txt": (NO_PATCH, "", ""),
    "RTL8832CU.txt": (MATCH, "ax-boot", LIKELY),
    "noname_WiFi6E.AX5400.USB.Adapter_RTL8832CU_with_CD_report.json": (MATCH, "ax-boot", LIKELY),
    "RTL8851BU.txt": (MATCH, "ax-boot", LIKELY),
    "TP-Link.TX10UB_with.CD_report.json": (MATCH, "ax-boot", LIKELY),
    "RTL8912AU.txt": (MATCH, "ax-boot", UNTESTED),
    "EDUP.EP-BE1703S_RTL8912AU_with.CD_report.json": (MATCH, "ax-boot", UNTESTED),
}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_choice_for_each_dump(name):
    s = dump(name)
    st = choose(s.dec, s.chip)
    assert (st.status, st.name, st.confidence) == EXPECTED[name], st.reason


def test_every_dump_has_an_expectation():
    if not os.path.isdir(DUMPS):
        pytest.skip("community dumps not present")
    names = {f for f in os.listdir(DUMPS) if not f.startswith(".")}
    assert names - set(EXPECTED) <= {"wifi4-free-driver-RTL8188GU-RTL8710BU-0bda-b711.txt"}


def test_w69_is_confirmed(before, after):
    st = choose(decode(before, RTL8821C), RTL8821C)
    assert (st.status, st.name, st.confidence) == (MATCH, "ac-boot", CONFIRMED)
    assert choose(decode(after, RTL8821C), RTL8821C).status == ALREADY_FIXED


def test_tenda_gets_the_w69_bytes_and_ends_like_a_no_cd_dongle():
    s, ref = dump("tenda-u9.json"), dump("noname.600M.Wireless.USB.Adapter_RTL8811CU_without.CD_report.json")
    st = choose(s.dec, s.chip)
    p = plan(s.dec, s.chip, st.fix)
    assert p.data == bytes.fromhex("0721001A6E041000")
    after = decode(bytes(a & b for a, b in zip(s.phys, s.phys[:p.start] + p.data + s.phys[p.start + len(p.data):])),
                   s.chip)
    assert bytes(after.logical[:16]) == bytes(ref.dec.logical[:16])     # same chip ID block as the no-CD RTL8811CU


def test_8852a_leaves_0x01c_alone():
    s = dump("RTL8832AU.txt")
    st = choose(s.dec, s.chip)
    assert sorted(st.fix) == [0x005, 0x042, 0x070, 0x0F5]
    assert plan(s.dec, s.chip, st.fix).data == bytes.fromhex("300B8200" "308D0000" "30EE2480" "31EB4822")


def test_partly_burned_map_is_finished():
    half = ax_map(BOOT_ON + "300B8200" "303B0000")
    st = choose(decode(half, CHIPS["8852b"]), CHIPS["8852b"])
    assert st.status == MATCH and st.fix == {0x042: 0x00, 0x070: 0x24, 0x0F5: 0x22}
    assert any("part-way" in n for n in st.notes)


def test_odd_layout_is_unknown():
    odd = ax_map(BOOT_ON.replace("30EE2680", "30EE2780"))
    assert choose(decode(odd, CHIPS["8852b"]), CHIPS["8852b"]).status == UNKNOWN


# --------------------------------------------------------------------------- fix / undo end to end, simulated

class FakeDev:
    bus, address = 1, 2

    def __init__(self, pid, vid=0x0BDA):
        self.idVendor, self.idProduct = vid, pid


@pytest.fixture
def device(monkeypatch, tmp_path):
    def setup(chip, pid, answer, vid=0x0BDA):
        monkeypatch.setattr(cli, "open_device", lambda args: FakeDev(pid, vid))
        monkeypatch.setattr("rtl_nocd.usbio.UsbRegs", lambda dev: chip)
        monkeypatch.setattr("rtl_nocd.usbio.kernel_driver_active", lambda dev: False)
        monkeypatch.setattr("builtins.input", lambda prompt: answer)
        monkeypatch.chdir(tmp_path)
        return chip
    return setup


def boot(efuse, key="8852b"):
    lg = decode(bytes(efuse), CHIPS[key]).logical
    return [lg[a] for a in (0x005, 0x01C, 0x042, 0x070, 0x0F5)]


def test_fix_8852b_is_confirmed_and_needs_no_flag(device):
    chip = device(FakeAxChip(ax_map(BOOT_ON)), 0xB832, "BURN-E5F6")
    assert cli.main(["fix"]) == cli.EXIT_OK
    assert bytes(v for _, v in chip.burns) == bytes.fromhex(BOOT_OFF)
    assert boot(chip.efuse) == [0x00, 0x00, 0x00, 0x24, 0x22]
    assert cli.main(["fix"]) == cli.EXIT_OK and len(chip.burns) == 20          # already fixed: nothing more
    assert cli.main(["undo"]) == cli.EXIT_OK
    assert boot(chip.efuse) == [0x01, 0x40, 0x08, 0x26, 0x26]


@pytest.mark.parametrize("key,pid", [("8852c", 0xC832), ("8851b", 0xB851)])
def test_fix_likely_needs_unproven(device, key, pid, capsys):
    chip = device(FakeAxChip(ax_map(BOOT_ON), key=key), pid, "EXPERIMENT-E5F6")
    assert cli.main(["fix"]) == cli.EXIT_STOP and not chip.burns
    assert "--unproven" in capsys.readouterr().out
    assert cli.main(["fix", "--dry-run"]) == cli.EXIT_OK and not chip.burns
    assert cli.main(["fix", "--unproven"]) == cli.EXIT_OK
    assert boot(chip.efuse, key) == [0x00, 0x00, 0x00, 0x24, 0x22]


def test_unproven_needs_the_experiment_code(device):
    chip = device(FakeAxChip(ax_map(BOOT_ON), key="8852c"), 0xC832, "BURN-E5F6")
    assert cli.main(["fix", "--unproven"]) == cli.EXIT_STOP and not chip.burns


def test_fix_8821c_factory_pattern(device):
    s = dump("tenda-u9.json")
    chip = device(FakeChip(s.phys), 0xC811, "EXPERIMENT-0000")      # MAC zeroed in the report
    assert cli.main(["fix"]) == cli.EXIT_STOP and not chip.burns
    assert cli.main(["fix", "--unproven"]) == cli.EXIT_OK
    lg = decode(bytes(chip.efuse), RTL8821C).logical
    assert (lg[0x006], lg[0x008], lg[0x00C]) == (0x21, 0x6E, 0x10)
    st = choose(decode(bytes(chip.efuse), RTL8821C), RTL8821C)
    assert (st.status, st.name, st.confidence) == (ALREADY_FIXED, "ac-boot", LIKELY)


def test_fix_on_ax_does_not_detach_the_driver(device, monkeypatch):
    device(FakeAxChip(ax_map(BOOT_ON)), 0xB832, "BURN-E5F6")
    monkeypatch.setattr("rtl_nocd.usbio.kernel_driver_active", lambda dev: True)
    monkeypatch.setattr("rtl_nocd.usbio.detach_kernel_drivers", lambda dev: pytest.fail("must stay bound"))
    assert cli.main(["fix"]) == cli.EXIT_OK


def test_no_fix_for_read_only_chips(device):
    s = dump("comfast-cf-826f.json")
    assert cli.main(["fix", "--dry-run", "--file", os.path.join(DUMPS, "comfast-cf-826f.json")]) == cli.EXIT_STOP
    assert s.chip.writable is False


def test_file_dry_run_of_tx20u():
    p = os.path.join(DUMPS, "TP-Link.TX20U_with.CD_report.json")
    dump("TP-Link.TX20U_with.CD_report.json")
    assert cli.main(["fix", "--dry-run", "--file", p]) == cli.EXIT_OK


# --------------------------------------------------------------------------- re-branded dongles (--vid)

def test_rebranded_ids_identify_the_chip(device):
    chip = device(FakeAxChip(ax_map(BOOT_ON)), 0x0100, "BURN-E5F6", vid=0x35BC)     # TP-Link TX20U
    assert cli.main(["fix"]) == cli.EXIT_OK and len(chip.burns) == 20


def test_unknown_vendor_needs_chip(device, capsys):
    device(FakeAxChip(ax_map(BOOT_ON)), 0x0001, "BURN-E5F6", vid=0x1234)
    assert cli.main(["check"]) == cli.EXIT_STOP
    assert cli.main(["check", "--chip", "8852b"]) == cli.EXIT_OK


class _Dev:
    def __init__(self, v, p):
        self.idVendor, self.idProduct, self.bus, self.address = v, p, 1, 1


@pytest.fixture
def bus(monkeypatch):
    devs = [_Dev(0x0BDA, 0xC820), _Dev(0x0BDA, 0x1234), _Dev(0x35BC, 0x0100), _Dev(0x3625, 0x010B),
            _Dev(0x1234, 0x0001), _Dev(0x05AC, 0x8104)]

    class Core:
        NoBackendError = Exception

        @staticmethod
        def find(find_all, backend):
            return iter(devs)

    class Usb:
        core = Core
    monkeypatch.setattr(usbio, "usb", Usb)


def ids(devs):
    return [(d.idVendor, d.idProduct) for d in devs]


def test_find_default_includes_known_rebranded(bus):
    assert ids(usbio.find()) == [(0x0BDA, 0xC820), (0x35BC, 0x0100), (0x3625, 0x010B)]


def test_find_vid_takes_any_product_of_that_vendor(bus):
    assert ids(usbio.find(vid=0x1234)) == [(0x1234, 0x0001)]
    assert ids(usbio.find(vid=0x0BDA)) == [(0x0BDA, 0xC820), (0x0BDA, 0x1234)]
    assert ids(usbio.find(vid=0x0BDA, pid=0x1234)) == [(0x0BDA, 0x1234)]
    assert ids(usbio.find(pid=0x1234)) == [(0x0BDA, 0x1234)]


def test_readme_table_is_current():
    if not os.path.isdir(DUMPS):
        pytest.skip("community dumps not present")
    import subprocess
    import sys
    tool = os.path.join(os.path.dirname(__file__), "..", "tools", "dump_table.py")
    r = subprocess.run([sys.executable, "-I", tool, "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
