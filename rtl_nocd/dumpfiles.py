"""Parse eFuse dumps printed by Linux drivers, for `--file`.

* rtw89 (Wi-Fi 6) debug output: "physical efuse map:", "dav physical efuse map:" and "logical efuse map:", each
  followed by hexdump lines "00000010: ff ff ...".
* rtl8xxxu 8710BU debug output: "addr 0x000 = 0x0c" lines for the physical map, then a "logical map:" hexdump.

Bytes redacted as "xx" are read as 0x00, as `rtl-nocd dump` redacts the MAC.
"""
import re

REDACTED = -1

_HEX_LINE = re.compile(r"(?:^|\s)([0-9a-fA-F]{8}):((?:\s+(?:[0-9a-fA-F]{2}|xx)){1,16})")
_RTW89_CHIP = re.compile(r"rtw89_(8852a|8852b|8852c|8851b)[a-z]*", re.I)


def _b(tok):
    return REDACTED if tok.lower() == "xx" else int(tok, 16)


def parse_hexdump(lines) -> dict:
    """{offset: byte} from hexdump lines; REDACTED for 'xx'."""
    out = {}
    for ln in lines:
        m = _HEX_LINE.search(ln)
        if not m:
            continue
        base = int(m.group(1), 16)
        for k, tok in enumerate(m.group(2).split()):
            out[base + k] = _b(tok)
    return out


def sections(text) -> dict:
    """rtw89 dump -> {'physical': [lines], 'dav physical': [lines], 'logical': [lines]}."""
    out, cur = {}, None
    for ln in text.splitlines():
        m = re.search(r"((?:dav )?physical|logical) efuse map:", ln)
        if m:
            cur = m.group(1)
            out[cur] = []
        elif cur:
            out[cur].append(ln)
    return out


def to_bytes(d: dict, size: int) -> bytes:
    return bytes(0 if d.get(i, 0xFF) == REDACTED else d.get(i, 0xFF) for i in range(size))


class TextDump:
    def __init__(self, phys: dict, chip_key, driver_logical: dict, source: str):
        self.phys, self.chip_key, self.driver_logical, self.source = phys, chip_key, driver_logical, source


def parse_text(text: str):
    """A TextDump, or None if the text is not a recognised driver dump."""
    if "physical efuse map:" in text:
        s = sections(text)
        m = _RTW89_CHIP.search(text)
        return TextDump(parse_hexdump(s.get("physical", [])), m.group(1).lower() if m else None,
                        parse_hexdump(s.get("logical", [])), "rtw89 dump")
    if re.search(r"addr 0x[0-9a-f]+ = 0x[0-9a-fx]{2}", text):
        phys = {int(a, 16): _b(v) for a, v in re.findall(r"addr 0x([0-9a-f]+) = 0x([0-9a-fx]{2})", text)}
        logical = parse_hexdump(text.split("logical map:", 1)[1].splitlines()) if "logical map:" in text else {}
        key = "8710b" if re.search(r"8710b|8188gu", text, re.I) else None
        return TextDump(phys, key, logical, "rtl8xxxu dump")
    return None


def mismatches(logical: bytes, driver_logical: dict) -> list:
    """Logical offsets where our decode disagrees with the map the driver printed (redacted bytes ignored)."""
    return [a for a, v in driver_logical.items()
            if v != REDACTED and a < len(logical) and logical[a] != v and a < 0x800]  # 0x800+: rtw89 DAV bank
