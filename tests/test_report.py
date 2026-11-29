"""What `check` and `dump` show about bytes changed after first programming, and MAC redaction."""
from rtl_nocd import cli
from rtl_nocd.chips import MAC_OFFSET, RTL8821C
from rtl_nocd.efuse import decode, late_entries, rewrites


def test_rewrites_before(before):
    d = decode(before, RTL8821C)
    rw = {r.addr: [v for _, _, v in r.steps] for r in rewrites(d)}
    assert rw == {0x006: [0x21, 0x31], 0x008: [0x6E, 0x6F], 0x00C: [0x10, 0x12]}
    assert late_entries(d) == {24: [0x006], 25: [0x008, 0x00C]}


def test_rewrites_after_show_both_changes(after):
    rw = {r.addr: [v for _, _, v in r.steps] for r in rewrites(decode(after, RTL8821C))}
    assert rw[0x006] == [0x21, 0x31, 0x21]


def test_dump_redacts_mac_everywhere(before):
    phys = bytearray(before)
    d = decode(before, RTL8821C)
    mac = bytes([0x54, 0xC9, 0xE0, 0x12, 0x34, 0x56])
    for k, a in enumerate(range(MAC_OFFSET, MAC_OFFSET + 6)):
        for p in d.phys_of(a):
            phys[p] = mac[k]
    r = cli.report(cli.Snapshot(bytes(phys), 0x09), keep_mac=False)
    text = str(r).upper()
    assert "C9 E0 12" not in text and "12 34 56" not in text and mac.hex().upper() not in text
    assert "34 56" not in " ".join(r["entries"]).upper()
    assert len(r["late_entries"]) == 2 and r["changed_after_first_programming"][0]["addr"] == "0x006"
