"""rtl-nocd: check, and if it matches the known pattern, turn off the virtual CD of an RTL8821CU dongle."""
import argparse
import datetime
import hashlib
import json
import os
import re
import signal
import sys

from . import __version__
from .chips import CHIPS, MAC_LEN, MAC_OFFSET, REG_SYS_CFG2, chip_name
from .efuse import EfuseError, EfuseIO, apply_plan, decode, late_entries, plan_change, rewrites
from .patterns import ALREADY_FIXED, MATCH, detect

EXIT_OK, EXIT_ERR, EXIT_STOP = 0, 1, 3


def hexs(b: bytes) -> str:
    return " ".join(f"{x:02X}" for x in b)


def hexdump(b: bytes, base=0) -> str:
    return "\n".join(f"0x{base + i:03X}  {hexs(b[i:i + 8])}  {hexs(b[i + 8:i + 16])}" for i in range(0, len(b), 16))


def mac_of(logical) -> str:
    return ":".join(f"{x:02X}" for x in logical[MAC_OFFSET:MAC_OFFSET + MAC_LEN])


# ------------------------------------------------------------------------------------------ data sources

class Snapshot:
    """Everything read from one dongle (or loaded from a file)."""

    def __init__(self, phys: bytes, chip_id: int, usb_id: str = "", mode: str = "", regs: bytes = b""):
        self.phys, self.chip_id, self.usb_id, self.mode, self.regs = phys, chip_id, usb_id, mode, regs
        self.chip = CHIPS.get(chip_id)
        self.dec = decode(phys, self.chip) if self.chip else None


def load_file(path: str) -> Snapshot:
    text = open(path, encoding="utf-8", errors="replace").read()
    if text.lstrip().startswith("{"):
        j = json.loads(text)
        return Snapshot(bytes.fromhex(j["physical"]), int(j["chip_id"], 0), j.get("usb", ""), j.get("mode", ""))
    if re.fullmatch(r"\s*[0-9a-fA-F]{1024}\s*", text):  # bare hex of the 512-byte physical map
        return Snapshot(bytes.fromhex(text.strip()), 0x09, "", "from hex file")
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
    devs = usbio.find(pid=pid, address=args.device)
    if not devs:
        raise SystemExit("No Realtek RTL8821CU/8811CU dongle found (0bda:1a2b, 0bda:c820, ...). "
                         "Run `rtl-nocd list`, or give --pid.")
    if len(devs) > 1:
        raise SystemExit("More than one dongle found; pick one with --device BUS:ADDR:\n  " +
                         "\n  ".join(usbio.describe(d) for d in devs))
    return devs[0]


def read_snapshot(dev, with_regs=True) -> Snapshot:
    from . import usbio
    regs = usbio.UsbRegs(dev)
    chip_id = regs.read8(REG_SYS_CFG2)
    rdump = bytes(regs.read8(a) for a in range(0x100)) if with_regs else b""
    if chip_id not in CHIPS:
        return Snapshot(b"", chip_id, f"{dev.idVendor:04x}:{dev.idProduct:04x}", "", rdump)
    io = EfuseIO(regs)
    chip = CHIPS[chip_id]
    a = io.read(0, chip.efuse_size)
    b = io.read(0, chip.efuse_size)
    if a != b:
        raise SystemExit("Two eFuse reads disagree; the USB link or the chip is not reliable. Nothing done.")
    mode = "virtual CD" if dev.idProduct == usbio.CD_PID else "Wi-Fi"
    return Snapshot(a, chip_id, f"{dev.idVendor:04x}:{dev.idProduct:04x}", mode, rdump)


def get_snapshot(args) -> Snapshot:
    if getattr(args, "file", None):
        return load_file(args.file)
    return read_snapshot(open_device(args))


# ------------------------------------------------------------------------------------------ commands

def cmd_list(args):
    from . import usbio
    devs = usbio.find(pid=int(args.pid, 16) if args.pid else None)
    if not devs:
        print("No known Realtek RTL8821CU/8811CU dongle found.")
        return EXIT_OK
    for d in devs:
        line = usbio.describe(d)
        try:
            regs = usbio.UsbRegs(d)
            cid = regs.read8(REG_SYS_CFG2)
            cd = regs.read8(0x0070) & 0x02
            line += f"\n    chip: {chip_name(cid)}; CD flag (0x070 bit 1): {1 if cd else 0}"
        except Exception as e:
            line += f"\n    registers not readable: {e}"
        print(line)
    return EXIT_OK


def report(s: Snapshot, keep_mac=False) -> dict:
    out = {"tool": f"rtl-nocd {__version__}", "time": datetime.datetime.now(datetime.timezone.utc).isoformat(),
           "usb": s.usb_id, "mode": s.mode, "chip_id": f"0x{s.chip_id:02X}", "chip": chip_name(s.chip_id)}
    if s.regs:
        out["registers_0x000_0x0FF"] = s.regs.hex()
    if not s.chip:
        return out
    phys = bytearray(s.phys)
    logical = bytearray(s.dec.logical)
    if not keep_mac:
        for a in range(MAC_OFFSET, MAC_OFFSET + MAC_LEN):
            for p in s.dec.phys_of(a):
                phys[p] = 0x00
            logical[a] = 0x00
        out["mac_redacted"] = True
    v = detect(s.dec, s.chip)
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

    out.update({
        "physical": bytes(phys).hex(),
        "logical": bytes(logical).hex(),
        "decoded_clean": s.dec.clean, "decode_error": s.dec.error,
        "used": s.dec.end, "free": s.dec.free(s.chip),
        "verdict": v.status, "reason": v.reason,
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
    print(f"Chip:    {chip_name(s.chip_id)}")
    if not s.chip:
        print("This chip is not supported yet. Please send `rtl-nocd dump -o report.json` to the project.")
        return None
    d = s.dec
    print(f"eFuse:   {len(d.entries)} entries, {d.end} bytes used, {d.free(s.chip)} free"
          + ("" if d.clean else f"  ** does not decode cleanly: {d.error}"))
    print(f"Block 0x000-0x00F: {hexs(d.logical[0:8])}  {hexs(d.logical[8:16])}")
    v = detect(d, s.chip)
    rw = rewrites(d)
    if rw:
        print("Changed after first programming (later eFuse entries override earlier ones):")
        for r in rw:
            redact = MAC_OFFSET <= r.addr < MAC_OFFSET + MAC_LEN
            tag = "   <- CD signature byte" if r.addr in s.chip.cd_signature else ""
            print(f"  {r.describe(redact)}{tag}")
    else:
        print("Changed after first programming: nothing (every byte was written once)")
    print(f"Verdict: {v.status}: {v.reason}")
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
    if v.status == MATCH:
        p = plan_change(s.dec, s.chip, v.fix)
        print(f"`rtl-nocd fix` would burn {p.describe()}")
    elif v.status == ALREADY_FIXED:
        p = plan_change(s.dec, s.chip, v.undo)
        print(f"The CD is off. `rtl-nocd undo` would burn {p.describe()} to bring it back.")
    else:
        print("Nothing to burn. If this dongle shows a CD, please send `rtl-nocd dump -o report.json`.")
    return EXIT_OK


def cmd_burn(args, direction):
    from . import usbio
    if args.file and not args.dry_run:
        raise SystemExit("--file works only with --dry-run")
    dev = None if args.file else open_device(args)
    if dev is not None and dev.idProduct == usbio.CD_PID and not args.dry_run:
        raise SystemExit("The dongle is in virtual CD mode (0bda:1a2b). Eject the CD first so it comes back as "
                         "Wi-Fi (Finder/Explorer eject, or `eject` on Linux), then run this again.")
    if dev is not None and usbio.kernel_driver_active(dev):
        if args.dry_run:
            print("Note: a kernel driver is bound to the dongle; a real burn will detach it first.")
        else:
            print("Detaching the Linux kernel driver from the dongle for the burn.")
            usbio.detach_kernel_drivers(dev)
    s = load_file(args.file) if args.file else read_snapshot(dev, with_regs=False)
    v = print_check(s)
    if v is None:
        return EXIT_STOP
    chip, d = s.chip, s.dec

    if direction == "fix":
        if v.status == ALREADY_FIXED:
            print("Already fixed; nothing to do.")
            return EXIT_OK
        if v.status != MATCH:
            print("STOP: the known pattern is not there, so there is nothing this tool can safely burn.")
            return EXIT_STOP
        changes = v.fix
    else:
        if v.status == MATCH:
            print("The CD is already on; nothing to undo.")
            return EXIT_OK
        if v.status != ALREADY_FIXED:
            print("STOP: `undo` only reverses a fix that is visible in this eFuse's history.")
            return EXIT_STOP
        changes = v.undo

    # Guards
    p = plan_change(d, chip, changes)
    touched = {a for _, words in p.entries for a, _, _ in words}
    allowed = {a & ~1 for a in chip.cd_signature}
    if not touched or not touched <= allowed:
        print(f"STOP: the plan touches words {sorted(touched)} outside the signature words {sorted(allowed)}.")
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
    if not after.clean or after.logical != expect:
        print("STOP: simulating the burn does not give exactly the intended logical map.")
        return EXIT_STOP

    print()
    print(f"Plan ({direction}): " + ", ".join(f"0x{a:03X} {d.logical[a]:02X} -> {val:02X}" for a, val in changes.items()))
    print(f"Burn {p.describe()}")
    print(f"Block 0x000-0x00F after: {hexs(after.logical[0:8])}  {hexs(after.logical[8:16])}")
    print(f"Free after: {after.free(chip)} bytes")
    if args.dry_run:
        print("Dry run: nothing was written.")
        return EXIT_OK

    # Backup, preflight, confirmation
    from .usbio import UsbRegs
    io = EfuseIO(UsbRegs(dev))
    mac = mac_of(d.logical)
    os.makedirs(args.backup_dir, exist_ok=True)
    tag = hashlib.sha256(mac.encode()).hexdigest()[:8]
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    bpath = os.path.join(args.backup_dir, f"rtl-nocd-{tag}-{stamp}.json")
    with open(bpath, "w") as f:
        json.dump(report(s, keep_mac=True), f, indent=2)
    print(f"Backup of the full eFuse (with MAC) written to {bpath}")
    try:
        io.preflight()
    except EfuseError as e:
        print(f"STOP: preflight failed: {e}")
        return EXIT_STOP
    print("Preflight OK (eFuse controller idle, programming LDO responds).")

    code = "BURN-" + mac.replace(":", "")[-4:]
    print()
    print("This PERMANENTLY writes the dongle's eFuse. It cannot be erased. This direct-USB write path is")
    print("EXPERIMENTAL (the original fix went through Realtek's driver). Keep the dongle plugged in until done.")
    if input(f"Type {code} to go ahead: ").strip() != code:
        print("Not confirmed; nothing written.")
        return EXIT_STOP

    old_sigint = signal.signal(signal.SIGINT, signal.SIG_IGN)  # a half-written entry is worse than none
    try:
        for k, b in enumerate(p.data):
            addr = p.start + k
            try:
                got = io.write_byte(addr, b)
            except Exception as e:
                print(f"FAILED writing physical 0x{addr:03X}: {e}")
                print("Do NOT unplug. Run `rtl-nocd dump --keep-mac -o after.json` and report it.")
                return EXIT_ERR
            print(f"  0x{addr:03X} <- {b:02X}  read back {got:02X}")
            if got != b:
                print(f"FAILED: 0x{addr:03X} reads back {got:02X}, wanted {b:02X}. Stopped.")
                print("Do NOT unplug. Run `rtl-nocd dump --keep-mac -o after.json` and report it.")
                return EXIT_ERR
    finally:
        signal.signal(signal.SIGINT, old_sigint)

    final = decode(io.read(0, chip.efuse_size), chip)
    if not final.clean or final.logical != expect:
        print("RESULT: the eFuse does NOT read back as planned. Do not unplug; run "
              "`rtl-nocd dump --keep-mac -o after.json` and report it.")
        return EXIT_ERR
    print("RESULT: written and read back OK.")
    print("Unplug the dongle, wait a few seconds, plug it in again, and run `rtl-nocd list`:")
    print("it should now come up as " + ("Wi-Fi (not 0bda:1a2b)." if direction == "fix" else "the virtual CD again."))
    return EXIT_OK


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rtl-nocd", description=__doc__)
    ap.add_argument("--version", action="version", version=f"rtl-nocd {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def dev_opts(p, file_ok=True):
        p.add_argument("--device", metavar="BUS:ADDR", help="pick one dongle when several are plugged in")
        p.add_argument("--pid", metavar="HEX", help="USB product ID, if your dongle uses one not in the list")
        if file_ok:
            p.add_argument("--file", "-f", help="work offline from a `dump` JSON or a driver realraw dump")

    p = sub.add_parser("list", help="list Realtek dongles and their mode")
    dev_opts(p, file_ok=False)
    p = sub.add_parser("dump", help="read the eFuse and write a report (MAC redacted)")
    dev_opts(p)
    p.add_argument("-o", "--output", help="write JSON here instead of the screen")
    p.add_argument("--keep-mac", action="store_true", help="do not redact the MAC address")
    p = sub.add_parser("check", help="look for the virtual-CD pattern (read only)")
    dev_opts(p)
    p.add_argument("-v", "--verbose", action="store_true", help="list every eFuse entry")
    for name, h in (("fix", "turn the virtual CD off (PERMANENT eFuse write)"),
                    ("undo", "turn the virtual CD back on (PERMANENT eFuse write)")):
        p = sub.add_parser(name, help=h)
        dev_opts(p)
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
