"""rtl-nocd: turn off the driver-free virtual CD of Realtek USB Wi-Fi dongles, permanently.

`check` reads the eFuse and picks the fix for the chip (RTL8821C, Wi-Fi 6 RTL8852A/B/C and RTL8851B, Wi-Fi 7
RTL8922A), saying how well it is proven. `fix` burns it; anything not yet confirmed on that chip needs --unproven.
RTL8192F and RTL8710B/8188GU can be read only.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import signal
import sys

from . import __version__
from .chips import BE, BY_REG_ID, CHIPS, HALMAC, MAC_LEN, PID_CHIP, REG_SYS_CFG2, VIDPID_CHIP, chip_name, resolve
from .efuse import EfuseError, EfuseIO, apply_plan, decode, late_entries, rewrites
from . import dumpfiles, strategies
from .patterns import ALREADY_FIXED, MATCH
from .strategies import CONFIRMED

EXIT_OK, EXIT_ERR, EXIT_STOP = 0, 1, 3


def hexs(b: bytes) -> str:
    return " ".join(f"{x:02X}" for x in b)


def hexdump(b: bytes, base=0) -> str:
    return "\n".join(f"0x{base + i:03X}  {hexs(b[i:i + 8])}  {hexs(b[i + 8:i + 16])}" for i in range(0, len(b), 16))


def mac_of(logical, chip=None) -> str:
    off = (chip or CHIPS["8821c"]).mac_offset
    return ":".join(f"{x:02X}" for x in logical[off:off + MAC_LEN])


# ------------------------------------------------------------------------------------------ data sources

class Snapshot:
    """Everything read from one dongle (or loaded from a file)."""

    def __init__(self, phys: bytes, chip, usb_id: str = "", mode: str = "", regs: bytes = b""):
        """chip: a Chip, a chip key ('8852b'), or the 0x00FC register ID (int)."""
        self.phys, self.usb_id, self.mode, self.regs = phys, usb_id, mode, regs
        self.chip = resolve(chip)
        self.chip_id = chip if isinstance(chip, int) else (self.chip.reg_id if self.chip else -1)
        self.dec = decode(phys, self.chip) if self.chip and phys else None
        self.driver_mismatch = None          # set for driver text dumps: [logical offsets that disagree]

    @property
    def chip_label(self) -> str:
        if self.chip:
            return self.chip.name
        return chip_name(self.chip_id) if self.chip_id >= 0 else "unknown chip"


def load_file(path: str, chip_override=None) -> Snapshot:
    text = open(path, encoding="utf-8", errors="replace").read()
    if text.lstrip().startswith("{"):
        j = json.loads(text)
        chip = chip_override or j.get("chip_key") or int(j["chip_id"], 0)
        return Snapshot(bytes.fromhex(j["physical"]), chip, j.get("usb", ""), j.get("mode", ""))
    if re.fullmatch(r"\s*[0-9a-fA-F]{1024}\s*", text):  # bare hex of the 512-byte physical map
        return Snapshot(bytes.fromhex(text.strip()), chip_override or 0x09, "", "from hex file")
    td = dumpfiles.parse_text(text)
    if td is not None:
        chip = resolve(chip_override or td.chip_key or "")
        if chip is None:
            raise SystemExit(f"{path}: cannot tell which chip this {td.source} is from; give --chip")
        s = Snapshot(dumpfiles.to_bytes(td.phys, chip.efuse_size), chip, "", f"from {td.source}")
        if td.driver_logical and s.dec:
            s.driver_mismatch = dumpfiles.mismatches(s.dec.logical, td.driver_logical,
                                                       0x800 if chip.family != BE else chip.logical_size)
        return s
    if chip_override and resolve(chip_override) not in (None, CHIPS["8821c"]):
        raise SystemExit(f"{path}: not a format known for {chip_override}")
    # Driver text dump (efuse_get realraw): "0xNN<tab>XX XX ..." lines; take the last realraw section if marked.
    if "realraw" in text:
        text = text.split("realraw")[-1]
    phys = bytearray([0xFF]) * 512
    seen = 0
    for line in text.splitlines():
        m = re.match(r"\s*0x([0-9a-fA-F]+)\s+((?:[0-9a-fA-F]{2}\s*)+)$", line)
        if not m:
            continue
        off = int(m.group(1), 16)
        for k, h in enumerate(m.group(2).split()):
            if off + k < 512:
                phys[off + k] = int(h, 16)
                seen += 1
        if off >= 0x1F0:
            break
    if seen < 512:
        raise SystemExit(f"{path}: found {seen} of 512 physical eFuse bytes")
    return Snapshot(bytes(phys), 0x09, "", "from driver dump")


def open_device(args):
    from . import usbio
    pid = int(args.pid, 16) if args.pid else None
    vid = int(args.vid, 16) if getattr(args, "vid", None) else None
    devs = usbio.find(vid=vid, pid=pid, address=args.device)
    if not devs:
        raise SystemExit("No known Realtek dongle found (0bda:1a2b, 0bda:c820, ...). Run `rtl-nocd list`, or give "
                         "--vid/--pid (a re-branded dongle may use its maker's USB IDs; see `lsusb`).")
    if len(devs) > 1:
        raise SystemExit("More than one dongle found; pick one with --device BUS:ADDR:\n  " +
                         "\n  ".join(usbio.describe(d) for d in devs))
    return devs[0]


def identify(dev, regs, chip_override=None):
    """(Chip or None, 0x00FC register ID). A halmac register ID always wins over --chip, so a wrong --chip can
    never send an RTL8821C down another chip's path, or another chip down the RTL8821C's write path."""
    from . import usbio
    reg_id = regs.read8(REG_SYS_CFG2)
    if reg_id in BY_REG_ID:
        chip = BY_REG_ID[reg_id]
        if chip_override and resolve(chip_override) is not chip:
            raise SystemExit(f"--chip {chip_override} given, but the chip reports itself as {chip.name}.")
        return chip, reg_id
    if chip_override:
        chip = resolve(chip_override)
        if chip is None or chip.family == HALMAC:
            raise SystemExit(f"--chip {chip_override}: not a chip this tool can identify that way "
                             f"(choose from {', '.join(k for k, c in CHIPS.items() if c.family != HALMAC)}).")
        return chip, reg_id
    if dev.idVendor == usbio.VID_REALTEK and dev.idProduct in PID_CHIP:
        return CHIPS[PID_CHIP[dev.idProduct]], reg_id
    if (dev.idVendor, dev.idProduct) in VIDPID_CHIP:
        return CHIPS[VIDPID_CHIP[(dev.idVendor, dev.idProduct)]], reg_id
    return None, reg_id


def read_snapshot(dev, with_regs=True, chip_override=None) -> Snapshot:
    from . import readers, usbio
    regs = usbio.UsbRegs(dev)
    chip, reg_id = identify(dev, regs, chip_override)
    usb_id = f"{dev.idVendor:04x}:{dev.idProduct:04x}"
    rdump = bytes(regs.read8(readers.reg_addr(chip, a)) for a in range(0x100)) if with_regs else b""
    if chip is None:
        if dev.idProduct == usbio.CD_PID:
            print("Note: in virtual-CD mode only RTL8821C/RTL8192F can be told apart by register. Eject the CD "
                  "first, or give --chip (8852a, 8852b, 8852c, 8851b, 8922a, 8710b).", file=sys.stderr)
        return Snapshot(b"", reg_id, usb_id, "", rdump)
    io = readers.reader_for(regs, chip)
    a = io.read(0, chip.efuse_size)
    b = io.read(0, chip.efuse_size)
    if a != b:
        raise SystemExit("Two eFuse reads disagree; the USB link or the chip is not reliable. Nothing done.")
    mode = "virtual CD" if dev.idProduct == usbio.CD_PID else "Wi-Fi"
    return Snapshot(a, chip, usb_id, mode, rdump)


def get_snapshot(args) -> Snapshot:
    chip = getattr(args, "chip", None)
    if getattr(args, "file", None):
        return load_file(args.file, chip)
    return read_snapshot(open_device(args), chip_override=chip)


# ------------------------------------------------------------------------------------------ commands

def cmd_list(args):
    from . import usbio
    devs = usbio.find(vid=int(args.vid, 16) if args.vid else None, pid=int(args.pid, 16) if args.pid else None)
    if not devs:
        print("No known Realtek dongle found.")
        return EXIT_OK
    for d in devs:
        line = usbio.describe(d)
        try:
            regs = usbio.UsbRegs(d)
            chip, cid = identify(d, regs)
            if chip is not None and chip.key == "8821c":
                cd = regs.read8(0x0070) & 0x02
                line += f"\n    chip: {chip.name}; CD flag (0x070 bit 1): {1 if cd else 0}"
            elif chip is not None:
                line += f"\n    chip: {chip.name}" + ("" if chip.writable else " (read only)")
            else:
                line += f"\n    chip: not identified (0x00FC = 0x{cid:02X}); eject the CD first, or use --chip"
        except Exception as e:
            line += f"\n    registers not readable: {e}"
        print(line)
    return EXIT_OK


def logical_hex(logical, chip):
    """The logical map as hex. Wi-Fi 7 maps are 448 KB and nearly all blank, so only each page's used part."""
    if chip.family != BE:
        return bytes(logical).hex()
    out = {}
    for page in range(0, len(logical), 0x10000):
        used = bytes(logical[page:page + 0x10000]).rstrip(b"\xFF")
        if used:
            out[f"0x{page:05X}"] = used.hex()
    return out


def report(s: Snapshot, keep_mac=False) -> dict:
    out = {"tool": f"rtl-nocd {__version__}", "time": datetime.datetime.now(datetime.timezone.utc).isoformat(),
           "usb": s.usb_id, "mode": s.mode,
           "chip_id": f"0x{s.chip_id:02X}" if s.chip_id >= 0 else None,
           "chip_key": s.chip.key if s.chip else None, "chip": s.chip_label}
    if s.regs:
        out["registers_0x000_0x0FF"] = s.regs.hex()
    if not s.chip:
        return out
    phys = bytearray(s.phys)
    logical = bytearray(s.dec.logical)
    mac_off = s.chip.mac_offset
    if not keep_mac:
        for a in range(mac_off, mac_off + MAC_LEN):
            for p in s.dec.phys_of(a):
                phys[p] = 0x00
            logical[a] = 0x00
        out["mac_redacted"] = True
    v = strategies.choose(s.dec, s.chip)
    rd = decode(bytes(phys), s.chip)          # decode the redacted copy, so no MAC leaks through the entries
    late = late_entries(rd)
    sig = s.chip.cd_signature

    def steps(r):
        out, prev = [], None
        for idx, ph, val in r.steps:
            st = {"entry": idx, "phys": f"0x{ph:03X}", "value": f"{val:02X}"}
            if prev is not None:
                st["bits_added"], st["bits_removed"] = f"{val & ~prev & 0xFF:02X}", f"{prev & ~val & 0xFF:02X}"
            out.append(st)
            prev = val
        return out

    if s.driver_mismatch is not None:
        out["driver_logical_mismatches"] = [f"0x{a:03X}" for a in s.driver_mismatch]
    out.update({
        "writable": s.chip.writable,
        "physical": bytes(phys).hex(),
        "logical": logical_hex(logical, s.chip),
        "decoded_clean": s.dec.clean, "decode_error": s.dec.error,
        "used": s.dec.end, "free": s.dec.free(s.chip),
        "verdict": v.status, "reason": v.reason,
        "fix_strategy": v.name or None, "fix_confidence": v.confidence or None,
        "changed_after_first_programming": [
            {"addr": f"0x{r.addr:03X}", "cd_signature_byte": r.addr in sig,
             "first": steps(r)[0], "later": steps(r)[1:]} for r in rewrites(rd)],
        "late_entries": [
            {"entry": e.index, "phys": f"0x{e.phys:03X}", "bytes": hexs(e.header + bytes(
                x for _, _, b0, b1 in e.words for x in (b0, b1))),
             "changes": [f"0x{a:03X}" for a in late[e.index]]} for e in rd.entries if e.index in late],
        "entries": [("* " if e.index in late else "  ") + e.describe() for e in rd.entries],
    })
    return out


def cmd_dump(args):
    s = get_snapshot(args)
    r = report(s, args.keep_mac)
    text = json.dumps(r, indent=2)
    if args.output:
        with open(args.output, "w") as f:
            f.write(text + "\n")
        print(f"Wrote {args.output}" + ("" if args.keep_mac else " (MAC redacted)"))
    else:
        print(text)
    return EXIT_OK


def print_check(s: Snapshot):
    print(f"Device:  {s.usb_id or '(file)'} {s.mode}")
    print(f"Chip:    {s.chip_label}" + ("" if not s.chip or s.chip.writable else "  (read only)"))
    if not s.chip:
        print("This chip is not supported yet. Please send `rtl-nocd dump -o report.json` to the project.")
        return None
    if s.driver_mismatch:
        print(f"WARNING: our decode disagrees with the driver's own logical map at {len(s.driver_mismatch)} "
              "byte(s); do not trust this result.")
    elif s.driver_mismatch is not None:
        print("Decode matches the logical map the driver printed.")
    d = s.dec
    print(f"eFuse:   {len(d.entries)} entries, {d.end} bytes used, {d.free(s.chip)} free"
          + ("" if d.clean else f"  ** does not decode cleanly: {d.error}"))
    print(f"Block 0x000-0x00F: {hexs(d.logical[0:8])}  {hexs(d.logical[8:16])}")
    v = strategies.choose(d, s.chip)
    rw = rewrites(d)
    if rw:
        print("Changed after first programming (later eFuse entries override earlier ones):")
        for r in rw:
            redact = s.chip.mac_offset <= r.addr < s.chip.mac_offset + MAC_LEN
            tag = "   <- CD signature byte" if r.addr in s.chip.cd_signature else ""
            print(f"  {r.describe(redact)}{tag}")
    else:
        print("Changed after first programming: nothing (every byte was written once)")
    print(f"Verdict: {v.status}: {v.reason}")
    if v.name:
        print(f"Fix:     {v.name}, {v.confidence.upper()}: {v.evidence}")
    for n in v.notes if v.name else ():
        print(f"  note: {n}")
    if not v.name:
        for lead in s.chip.leads:
            print(f"Lead (unconfirmed): {lead}")
    return v


def cmd_check(args):
    s = get_snapshot(args)
    v = print_check(s)
    if v is None:
        return EXIT_STOP
    if args.verbose:
        late = late_entries(s.dec)
        print("Entries in write order (* = changes bytes set by an earlier entry):")
        for e in s.dec.entries:
            mark = "*" if e.index in late else " "
            extra = ("   changes " + ", ".join(f"0x{a:03X}" for a in late[e.index])) if e.index in late else ""
            print(f" {mark} {e.describe()}{extra}")
    if not s.chip.writable:
        print("This chip is supported for reading only. Please send `rtl-nocd dump -o report.json` to the project,"
              " saying whether the dongle shows a CD.")
    elif v.name and v.status == MATCH:
        p = strategies.plan(s.dec, s.chip, v.fix)
        flag = "" if v.confidence == CONFIRMED else " --unproven"
        print(f"`rtl-nocd fix{flag}` would burn {p.describe()}")
    elif v.name and v.status == ALREADY_FIXED:
        p = strategies.plan(s.dec, s.chip, v.undo)
        print(f"The CD is off. `rtl-nocd undo` would burn {p.describe()} to bring it back.")
    else:
        print("Nothing to burn. If this dongle shows a CD, please send `rtl-nocd dump -o report.json`.")
    return EXIT_OK


UNPROVEN_WARNING = """\
*** NOT YET PROVEN ON THIS CHIP ({confidence}) ***  {evidence}.
eFuse bits can never be erased. The dongle may stop working, or stop showing up on USB at all, permanently.
Go ahead only with a dongle you are prepared to lose, and please report the result either way."""


def backup(s: Snapshot, backup_dir: str) -> str:
    mac = mac_of(s.dec.logical, s.chip)
    os.makedirs(backup_dir, exist_ok=True)
    tag = hashlib.sha256(mac.encode()).hexdigest()[:8]
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(backup_dir, f"rtl-nocd-{tag}-{stamp}.json")
    with open(path, "w") as f:
        json.dump(report(s, keep_mac=True), f, indent=2)
    return path


def write_plan(w, plan, per_entry: bool) -> bool:
    """Burn plan with writer w, checking each piece before the next. Ctrl-C is ignored meanwhile, as a half-written
    entry is worse than none. False (after telling the user what to do) if anything failed."""
    fail = "Do NOT unplug. Run `rtl-nocd dump --keep-mac -o after.json` and report it."
    old_sigint = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        if per_entry:
            start = plan.start
            for hdr, words in plan.entries:
                data = hdr + bytes(x for _, b0, b1 in words for x in (b0, b1))
                got = w.write_bytes(start, data)
                print(f"  0x{start:03X} <- {hexs(data)}  read back {hexs(got)}")
                if got != data:
                    print(f"FAILED: the bytes do not read back as written. Stopped. {fail}")
                    return False
                start += len(data)
        else:
            for k, b in enumerate(plan.data):
                addr = plan.start + k
                got = w.write_byte(addr, b)
                print(f"  0x{addr:03X} <- {b:02X}  read back {got:02X}")
                if got != b:
                    print(f"FAILED: 0x{addr:03X} reads back {got:02X}, wanted {b:02X}. Stopped. {fail}")
                    return False
    except Exception as e:
        print(f"FAILED during the write: {e}")
        print(fail)
        return False
    finally:
        signal.signal(signal.SIGINT, old_sigint)
    return True


def cmd_burn(args, direction):
    from . import readers, usbio, writers
    if args.file and not args.dry_run:
        raise SystemExit("--file works only with --dry-run")
    dev = None if args.file else open_device(args)
    if dev is not None and dev.idProduct == usbio.CD_PID and not args.dry_run:
        raise SystemExit("The dongle is in virtual CD mode (0bda:1a2b). Eject the CD first so it comes back as "
                         "Wi-Fi (Finder/Explorer eject, or `eject` on Linux), then run this again.")
    if args.file:
        s = load_file(args.file, args.chip)
    else:
        chip, _ = identify(dev, usbio.UsbRegs(dev), args.chip)
        # The RTL8821C is written with no driver attached. The Wi-Fi 6/7 chips must stay powered by theirs.
        if chip is not None and chip.family == HALMAC and usbio.kernel_driver_active(dev):
            if args.dry_run:
                print("Note: a kernel driver is bound to the dongle; a real burn will detach it first.")
            else:
                print("Detaching the Linux kernel driver from the dongle for the burn.")
                usbio.detach_kernel_drivers(dev)
        s = read_snapshot(dev, with_regs=False, chip_override=args.chip)
    st = print_check(s)
    if st is None:
        return EXIT_STOP
    chip, d = s.chip, s.dec
    if not chip.writable or (chip.family == HALMAC and s.chip_id != chip.reg_id):
        print(f"STOP: {chip.name} is supported for reading only. Nothing written.")
        return EXIT_STOP

    if direction == "fix":
        if st.status == ALREADY_FIXED:
            print("Already fixed; nothing to do.")
            return EXIT_OK
        if st.status != MATCH or not st.name:
            print("STOP: no known fix applies to this eFuse, so there is nothing this tool can safely burn.")
            return EXIT_STOP
        changes = st.fix
    else:
        if st.status == MATCH:
            print("The CD is already on; nothing to undo.")
            return EXIT_OK
        if st.status != ALREADY_FIXED or not st.name:
            print("STOP: `undo` only reverses a fix that is visible in this eFuse's history.")
            return EXIT_STOP
        changes = st.undo

    # Guards
    try:
        p = strategies.plan(d, chip, changes)
    except EfuseError as e:
        print(f"STOP: {e}")
        return EXIT_STOP
    touched = {a for _, words in p.entries for a, _, _ in words}
    allowed = {a & ~1 for a in st.addrs}
    if not touched or not touched <= allowed:
        print(f"STOP: the plan touches words {sorted(touched)} outside the strategy's words {sorted(allowed)}.")
        return EXIT_STOP
    if len(s.phys) < chip.efuse_size:
        print(f"STOP: the physical map is {len(s.phys)} bytes, expected {chip.efuse_size}.")
        return EXIT_STOP
    if any(b != 0xFF for b in s.phys[p.start:p.start + len(p.data)]):
        print("STOP: the space after the last entry is not blank.")
        return EXIT_STOP
    if d.free(chip) < len(p.data) + 16:
        print(f"STOP: only {d.free(chip)} bytes free; need {len(p.data)} plus a 16-byte margin.")
        return EXIT_STOP
    after = decode(apply_plan(s.phys, p), chip)
    expect = bytearray(d.logical)
    for a, val in changes.items():
        expect[a] = val
    if not after.clean or after.logical != expect or len(after.entries) != len(d.entries) + len(p.entries):
        print("STOP: simulating the burn does not give exactly the intended logical map.")
        return EXIT_STOP

    proven = st.confidence == CONFIRMED
    print()
    print(f"Plan ({direction}, {st.name}): "
          + ", ".join(f"0x{a:03X} {d.logical[a]:02X} -> {val:02X}" for a, val in sorted(changes.items())))
    print(f"Burn {p.describe()}")
    if chip.family == HALMAC:
        print(f"Block 0x000-0x00F after: {hexs(after.logical[0:8])}  {hexs(after.logical[8:16])}")
    print(f"Free after: {after.free(chip)} bytes")
    if not proven and not args.unproven:
        print(f"This fix is {st.confidence.upper()} on {chip.name}, not confirmed. To try it on a dongle you accept "
              "losing, add --unproven, and please report the result.")
        if not args.dry_run:
            print("STOP: nothing written.")
            return EXIT_STOP
    if args.dry_run:
        print("Dry run: nothing was written.")
        return EXIT_OK

    regs = usbio.UsbRegs(dev)
    if chip.family == HALMAC:
        w, per_entry = EfuseIO(regs), False
    elif chip.family == BE:
        w, per_entry = writers.BeEfuseWriter(regs, chip), True
    else:
        w, per_entry = writers.AxEfuseWriter(regs, chip), True
    print(f"Backup of the full eFuse (with MAC) written to {backup(s, args.backup_dir)}")
    try:
        w.preflight()
    except EfuseError as e:
        print(f"STOP: preflight failed: {e}")
        return EXIT_STOP
    print("Preflight OK.")

    mac = mac_of(d.logical, chip)
    print()
    if proven:
        code = "BURN-" + mac.replace(":", "")[-4:]
        print("This PERMANENTLY writes the dongle's eFuse. It cannot be erased. Keep the dongle plugged in until done.")
    else:
        code = "EXPERIMENT-" + mac.replace(":", "")[-4:]
        print(UNPROVEN_WARNING.format(confidence=st.confidence, evidence=st.evidence))
    if input(f"Type {code} to go ahead: ").strip() != code:
        print("Not confirmed; nothing written.")
        return EXIT_STOP

    if not write_plan(w, p, per_entry):
        return EXIT_ERR
    reader = w if chip.family == HALMAC else readers.reader_for(regs, chip)
    final = decode(reader.read(0, chip.efuse_size), chip)
    if not final.clean or final.logical != expect:
        print("RESULT: the eFuse does NOT read back as planned. Do not unplug; run "
              "`rtl-nocd dump --keep-mac -o after.json` and report it.")
        return EXIT_ERR
    print("RESULT: written and read back OK.")
    print("Unplug the dongle, wait a few seconds, plug it in again, and run `rtl-nocd list`:")
    print("it should now come up as " + ("Wi-Fi (not 0bda:1a2b)." if direction == "fix" else "the virtual CD again."))
    if not proven:
        print("Please report the result (CD or Wi-Fi, and whether Wi-Fi works), with `rtl-nocd dump -o after.json`.")
    return EXIT_OK


EXPERIMENT_WARNING = """\
*** EXPERIMENTAL ***  This burns a value that has NOT been shown to work on this chip. It is a test of a
hypothesis drawn from other dongles' eFuse dumps. eFuse bits can never be erased. The dongle may stop working,
or stop showing up on USB at all, permanently. This direct-USB write path has been used on one real dongle (an
RTL8832BU); on every other chip it has only been tested in simulation. Go ahead only with a dongle you are prepared to lose. Keep it plugged in until this finishes."""


def cmd_experiment(args):
    from . import experiments, readers, usbio, writers
    if args.file and not args.dry_run:
        raise SystemExit("--file works only with --dry-run")
    dev = None if args.file else open_device(args)
    if args.file:
        s = load_file(args.file, args.chip)
    else:
        regs = usbio.UsbRegs(dev)
        identify(dev, regs, args.chip)
        s = read_snapshot(dev, with_regs=False, chip_override=args.chip)
    v = print_check(s)
    if v is None:
        return EXIT_STOP
    chip = s.chip
    try:
        p = experiments.propose(args.name, s.phys, s.dec, chip, undo=args.undo)
    except experiments.Stop as e:
        print(f"STOP: {e}. Nothing written.")
        return EXIT_STOP
    print()
    print(f"Experiment {args.name}{' (undo)' if args.undo else ''}: "
          + ", ".join(f"0x{a:03X} {old:02X} -> {new:02X}" for a, old, new in p.changes))
    for n in p.notes:
        print(f"  note: {n}")
    print(f"Burn {p.plan.describe()}")
    print(f"Free after: {p.after.free(chip)} bytes")
    if args.dry_run:
        print("Dry run: nothing was written.")
        return EXIT_OK

    regs = usbio.UsbRegs(dev)
    if chip.family == BE:
        w = writers.BeEfuseWriter(regs, chip)
    else:
        w = writers.AxEfuseWriter(regs, chip)
    mac = mac_of(s.dec.logical, chip)
    print(f"Backup of the full eFuse (with MAC) written to {backup(s, args.backup_dir)}")
    try:
        w.preflight()
    except EfuseError as e:
        print(f"STOP: preflight failed: {e}")
        return EXIT_STOP
    print("Preflight OK.")
    print()
    print(EXPERIMENT_WARNING)
    code = "EXPERIMENT-" + mac.replace(":", "")[-4:]
    if input(f"Type {code} to go ahead: ").strip() != code:
        print("Not confirmed; nothing written.")
        return EXIT_STOP

    if not write_plan(w, p.plan, per_entry=True):
        return EXIT_ERR

    final = decode(readers.reader_for(regs, chip).read(0, chip.efuse_size), chip)
    if not final.clean or final.logical != p.after.logical:
        print("RESULT: the eFuse does NOT read back as planned. Do not unplug; run "
              "`rtl-nocd dump --keep-mac -o after.json` and report it.")
        return EXIT_ERR
    print("RESULT: written and read back OK.")
    print("Unplug the dongle, wait a few seconds, plug it in again, and run `rtl-nocd list` (and `lsusb`):")
    print("note whether it comes up as the CD (0bda:1a2b) or straight as Wi-Fi, and whether Wi-Fi still works.")
    return EXIT_OK


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rtl-nocd", description=__doc__)
    ap.add_argument("--version", action="version", version=f"rtl-nocd {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def dev_opts(p, file_ok=True):
        p.add_argument("--device", metavar="BUS:ADDR", help="pick one dongle when several are plugged in")
        p.add_argument("--vid", metavar="HEX", help="USB vendor ID, for a dongle with its maker's own IDs (any product "
                                                    "of that vendor unless --pid is given)")
        p.add_argument("--pid", metavar="HEX", help="USB product ID, if your dongle uses one not in the list")
        if file_ok:
            p.add_argument("--file", "-f", help="work offline from a `dump` JSON, a driver realraw dump, or an "
                                                "rtw89 / rtl8xxxu dmesg eFuse dump")

    def chip_opt(p):
        p.add_argument("--chip", choices=sorted(k for k, c in CHIPS.items() if c.family != HALMAC),
                       help="read-only chips that cannot be identified by register (needed in virtual-CD mode, "
                            "or for a dmesg dump that does not name the chip)")

    p = sub.add_parser("list", help="list Realtek dongles and their mode")
    dev_opts(p, file_ok=False)
    p = sub.add_parser("dump", help="read the eFuse and write a report (MAC redacted)")
    dev_opts(p)
    chip_opt(p)
    p.add_argument("-o", "--output", help="write JSON here instead of the screen")
    p.add_argument("--keep-mac", action="store_true", help="do not redact the MAC address")
    p = sub.add_parser("check", help="look for the virtual-CD pattern (read only)")
    dev_opts(p)
    chip_opt(p)
    p.add_argument("-v", "--verbose", action="store_true", help="list every eFuse entry")
    for name, h in (("fix", "turn the virtual CD off (PERMANENT eFuse write)"),
                    ("undo", "turn the virtual CD back on (PERMANENT eFuse write)")):
        p = sub.add_parser(name, help=h)
        dev_opts(p)
        chip_opt(p)
        p.add_argument("--dry-run", action="store_true", help="show what would be burned; write nothing")
        p.add_argument("--unproven", action="store_true",
                       help="allow a fix not yet confirmed on this chip (`check` says which); may brick the dongle")
        p.add_argument("--backup-dir", default="rtl-nocd-backups", help="where to save the eFuse backup")

    from .experiments import EXPERIMENTS
    p = sub.add_parser("experiment", help="EXPERIMENTAL eFuse test burns (PERMANENT, may brick)",
                       description="ax-late: Wi-Fi 6 0x48F "
                                   "(8852A: 0x471) back to FE; ruled out on RTL8832BU.  ax-boot: RTL8832BU/8852BU, five "
                                   "power-on bytes to the no-CD values (RTL8912AU/8922AU too: never tried there). See docs/community-dumps.md.")
    p.add_argument("name", choices=sorted(EXPERIMENTS))
    dev_opts(p)
    chip_opt(p)
    p.add_argument("--undo", action="store_true", help="set the bytes back to their values before the experiment")
    p.add_argument("--dry-run", action="store_true", help="show what would be burned; write nothing")
    p.add_argument("--backup-dir", default="rtl-nocd-backups", help="where to save the eFuse backup")

    args = ap.parse_args(argv)
    try:
        if args.cmd == "list":
            return cmd_list(args)
        if args.cmd == "dump":
            return cmd_dump(args)
        if args.cmd == "check":
            return cmd_check(args)
        if args.cmd == "experiment":
            return cmd_experiment(args)
        return cmd_burn(args, args.cmd)
    except KeyboardInterrupt:
        print("\nInterrupted.")
        return EXIT_ERR
    except Exception as e:
        from .usbio import UsbError
        if isinstance(e, (UsbError, EfuseError)):
            print(f"Error: {e}", file=sys.stderr)
            return EXIT_ERR
        raise


if __name__ == "__main__":
    sys.exit(main())
