<div align="center">

# rtl-nocd

**Turn off the driver-free virtual CD of Realtek USB Wi-Fi dongles, permanently.**

[![Python](https://img.shields.io/badge/python-3.8%2B-blue.svg?logo=python&logoColor=white)](pyproject.toml)
[![Hosts](https://img.shields.io/badge/hosts-macOS%20%7C%20Linux%20%7C%20Windows-lightgrey.svg)](#install)
[![Chips](https://img.shields.io/badge/chips-RTL8821CU%20%7C%20RTL8832AU%2FBU%2FCU%20%7C%20RTL8851BU%20%7C%20RTL8912AU-orange.svg)](#supported-chips)
[![Status](https://img.shields.io/badge/writes-experimental-red.svg)](#supported-chips)
[![License](https://img.shields.io/badge/license-GPL--2.0-blue.svg)](LICENSE)
[![Buy Me A Coffee](https://img.shields.io/badge/Buy%20Me%20A%20Coffee-donate-yellow.svg?logo=buymeacoffee)](https://buymeacoffee.com/mofman)

</div>

> [!WARNING]
> **`fix` and `undo` can brick your dongle, permanently.** They burn the chip's eFuse, which can never be
> erased. The bytes they change are read by the chip at power-on. If anything goes wrong while they are being
> written, the dongle may stop showing up on USB at all, and then it can never be read, repaired or written
> again. Examples: a bad value, a write that only partly takes, the dongle being unplugged, or a USB error.
>
> **This code has NOT been fully tested.** Two fixes have been confirmed on real dongles:
> - **RTL8821CU** (W69): `rtl-nocd fix` has been run by several people, and their dongles start as Wi-Fi.
> - **RTL8832BU** (unbranded AX1800): one dongle, through this tool's own Wi-Fi 6 write path.
>
> Everything else is inferred from eFuse dumps, and `fix` refuses it unless you add `--unproven`
> ([Supported chips](#supported-chips)).
>
> Use it only on a dongle you can afford to lose. Run `check` and `fix --dry-run` first, and read what they
> say. There is no warranty, and you use it entirely at your own risk (see the [licence](LICENSE)).

Many cheap dongles first appear as a CD drive (`0bda:1a2b`, "Realtek DISK") that holds Windows drivers. They
become Wi-Fi (`0bda:c820`, `0bda:b832` and similar) only after the CD is ejected. On Linux, embedded systems
and car head units, that means `usb_modeswitch` or an eject at every plug-in.

The CD is switched on by a few bits in the chip's eFuse, which the dongle maker sets. This tool reads the eFuse
and recognises which chip and which pattern it has. It then burns the values that a dongle without the CD runs
with, and the dongle starts straight as Wi-Fi.

- Pure Python. Works on macOS, Linux and Windows. No driver, no Docker, no VM.
- `list`, `check` and `dump` only read.
- `fix` and `undo` write the eFuse, which is **permanent**. They refuse to run unless every guard passes (below).

## Supported chips

There are two fixes, one per chip generation, and `check` chooses by itself. Each sets the bytes that switch the
CD on to the values that dongles without a CD hold:

- **`ac-boot`** (Wi-Fi 5, RTL8821C): 0x006, 0x008, 0x00C to `21 6E 10`.
- **`ax-boot`** (Wi-Fi 6 and 7): the five power-on bytes 0x005, 0x01C, 0x042, 0x070, 0x0F5 to the no-CD values.
  On the RTL8852A, 0x01C is left at `40`, because that is what the no-CD RTL8832AU holds there.

How sure we are depends on the chip, and on the dongle's own history:

- ✅ **confirmed:** the fix removed the CD on a real dongle with this chip. `fix` burns it.
- 🟡 **likely:** strong evidence from dumps, but never burned on this chip. `fix` needs `--unproven`.
- 🧪 **untested:** the change, or this tool's way of writing it, has never been used on this chip. `fix` needs
  `--unproven`.
- 🔒 **read only:** `check` and `dump` work; no fix yet.

### 📶 Wi-Fi 5

| Chip | Sold as | Fix | Confidence | What it burns | Evidence |
|---|---|---|---|---|---|
| RTL8821C | RTL8821CU, RTL8811CU | `ac-boot` | ✅ confirmed if the CD was a late patch<br>🟡 likely if set at the factory | 0x006, 0x008, 0x00C to `21 6E 10` | W69: several dongles fixed with `rtl-nocd fix`. Two factory no-CD dongles hold the same values |

### 📶 Wi-Fi 6

| Chip | Sold as | Fix | Confidence | What it burns | Evidence |
|---|---|---|---|---|---|
| RTL8852B | RTL8832BU, RTL8852BU | `ax-boot` | ✅ confirmed | five power-on bytes (0x005, 0x01C, 0x042, 0x070, 0x0F5) to the no-CD values | Unbranded AX1800: CD gone, Wi-Fi works. Values from the no-CD Brostrend AX4L |
| RTL8852A | RTL8832AU, RTL8852AU | `ax-boot` | 🟡 likely | the same, but 0x01C stays `40` (its no-CD value on this chip) | The no-CD EDUP AX1696 runs with these four values and with 0x01C as it is |
| RTL8852C | RTL8832CU, RTL8852CU | `ax-boot` | 🟡 likely | the five bytes | Same CD values as the RTL8832BU on both RTL8832CU dongles seen; no no-CD one seen |
| RTL8851B | RTL8851BU, RTL8831BU | `ax-boot` | 🟡 likely | the five bytes | Same CD values as the RTL8832BU on both RTL8851BU dongles seen; no no-CD one seen |

### 📶 Wi-Fi 7

| Chip | Sold as | Fix | Confidence | What it burns | Evidence |
|---|---|---|---|---|---|
| RTL8922A | RTL8912AU, RTL8922AU | `ax-boot` | 🧪 untested | the five bytes | Same CD values; this tool's Wi-Fi 7 write path has never run on a real chip |

### 📶 Wi-Fi 4

| Chip | Sold as | Fix | Confidence | What it burns | Evidence |
|---|---|---|---|---|---|
| RTL8192F | RTL8192FU | none | 🔒 read only | | One dongle seen: a late patch of one bit; no writer |
| RTL8710B | RTL8188GU, RTL8710BU | none | 🔒 read only | | One dongle seen, no pattern found yet |

A fix moves up to **confirmed** when someone reports that it worked on a real dongle. If you try an `--unproven`
fix, please report the result whichever way it went.

## Dongles analysed

Every dongle whose eFuse has been read. The verdict and fix columns are what `check` says about the latest dump
of that dongle today. The table is generated from `community-dumps/` by `tools/dump_table.py`, and the tests
fail if it is out of date. Details are in [docs/community-dumps.md](docs/community-dumps.md).

💿 sold with a CD · 🚫 sold without · ❓ not stated &nbsp;&nbsp; 🔧 CD found, fix available · ✅ already fixed ·
⚪ no CD pattern · ❔ unknown

<!-- dumps-table:start -->
### 📶 Wi-Fi 5

| Dongle | Chip | USB ID (Wi-Fi) | CD when bought | Verdict (latest dump) | Fix chosen | Result / note |
|---|---|---|---|---|---|---|
| JAPOO W69 (board YH-3) | RTL8821CU/RTL8811CU | `0bda:c820` | 💿 yes | ✅ ALREADY-FIXED | `ac-boot` ✅ confirmed | **Fixed** on several dongles with `rtl-nocd fix`: starts as Wi-Fi |
| Tenda U9 | RTL8821CU/RTL8811CU | `0bda:c811` | 💿 yes | 🔧 MATCH | `ac-boot` 🟡 likely |  |
| Unbranded RTL8821CU | RTL8821CU/RTL8811CU | `0bda:c820` | 🚫 no | ⚪ NO-PATCH | nothing to do |  |
| Unbranded 600M | RTL8821CU/RTL8811CU | `0bda:c811` | 🚫 no | ⚪ NO-PATCH | nothing to do |  |

### 📶 Wi-Fi 6

| Dongle | Chip | USB ID (Wi-Fi) | CD when bought | Verdict (latest dump) | Fix chosen | Result / note |
|---|---|---|---|---|---|---|
| Tenda U18 | RTL8852AU/RTL8832AU |  | 💿 yes | 🔧 MATCH | `ax-boot` 🟡 likely |  |
| EDUP EP-AX1696 | RTL8852AU/RTL8832AU | `0bda:8832` | 🚫 no | ⚪ NO-PATCH | nothing to do |  |
| Unbranded AX1800 | RTL8852BU/RTL8832BU | `0bda:b832` | 💿 yes | ✅ ALREADY-FIXED | `ax-boot` ✅ confirmed | **Fixed** 2026-12-13 (`experiment ax-boot`): starts as Wi-Fi, Wi-Fi works |
| TP-Link TX20U | RTL8852BU/RTL8832BU | `35bc:0100` | 💿 yes | 🔧 MATCH | `ax-boot` ✅ confirmed | Own USB IDs: found by default, or `--vid` |
| Brostrend AX4L | RTL8852BU/RTL8832BU |  | 🚫 no | ⚪ NO-PATCH | nothing to do | Source of the ax-boot values |
| Brostrend AX8 | RTL8852CU/RTL8832CU |  | 💿 yes | 🔧 MATCH | `ax-boot` 🟡 likely |  |
| Unbranded WiFi 6E AX5400 | RTL8852CU/RTL8832CU | `0bda:c832` | 💿 yes | 🔧 MATCH | `ax-boot` 🟡 likely |  |
| Unbranded RTL8851BU | RTL8851BU/RTL8831BU |  | 💿 yes | 🔧 MATCH | `ax-boot` 🟡 likely |  |
| TP-Link TX10UB | RTL8851BU/RTL8831BU | `3625:010b` | 💿 yes | 🔧 MATCH | `ax-boot` 🟡 likely | Own USB IDs: found by default, or `--vid` |

### 📶 Wi-Fi 7

| Dongle | Chip | USB ID (Wi-Fi) | CD when bought | Verdict (latest dump) | Fix chosen | Result / note |
|---|---|---|---|---|---|---|
| EDUP EP-BE1703S | RTL8922AU/RTL8912AU | `0bda:8912` | 💿 yes | 🔧 MATCH | `ax-boot` 🧪 untested |  |
| Unbranded RTL8912AU | RTL8922AU/RTL8912AU |  | ❓ | 🔧 MATCH | `ax-boot` 🧪 untested |  |

### 📶 Wi-Fi 4

| Dongle | Chip | USB ID (Wi-Fi) | CD when bought | Verdict (latest dump) | Fix chosen | Result / note |
|---|---|---|---|---|---|---|
| Comfast CF-826F | RTL8192FU | `0bda:f192` | 💿 yes | ❔ UNKNOWN | 🔒 none known | Late patch 0x00C 10 -> 12; no writer for this chip |
| Unbranded "WiFi4 free driver" | RTL8188GU/RTL8710BU | `0bda:b711` | 💿 yes | ❔ UNKNOWN | 🔒 none known |  |
<!-- dumps-table:end -->

To add a dongle, open an issue with:
- `rtl-nocd dump -o report.json` (from Wi-Fi mode if you can);
- the brand, model and seller, and whether it showed a CD when new;
- a photo of the board marking, if you can see it;
- after a `fix`: unplug, plug in again, then `rtl-nocd list`, and whether Wi-Fi works.

**Dumps from dongles that were sold without a CD are just as useful**, especially an RTL8832CU, RTL8851BU or
RTL8912AU: they would show the "off" values for those chips.

## Install

```bash
pip install git+https://github.com/mofman/rtl-nocd      # or: pip install .   from a clone
```

This pulls in `pyusb` and `libusb-package`, which bundles libusb. Nothing else is needed on macOS or Linux.

- **Linux:** run with `sudo`, or add a udev rule for the dongle's USB vendor ID (`0bda` for most).
- **Windows:** Windows has no generic USB access. Use [Zadig](https://zadig.akeo.ie) to install the **WinUSB**
  driver for the dongle in Wi-Fi mode. Afterwards, put the Realtek driver back from Device Manager. (A Wi-Fi 6
  or 7 dongle needs its own driver to be running while `fix` writes, so use Linux for those.)

## Run from source

```bash
git clone https://github.com/mofman/rtl-nocd
cd rtl-nocd
python3 -m venv .venv
.venv/bin/pip install -e .          # Windows: .venv\Scripts\pip install -e .
.venv/bin/rtl-nocd list             # Windows: .venv\Scripts\rtl-nocd list
```

Or activate the venv once (`source .venv/bin/activate`; on Windows, `.venv\Scripts\activate`) and type
`rtl-nocd` on its own. Because `-e` installs in editable mode, your changes to the source take effect without
reinstalling.

To run it without installing, install the two dependencies and run the package as a module from the
repository folder:

```bash
pip install pyusb libusb-package
python3 -m rtl_nocd check
```

Tests (no dongle needed; they use real eFuse maps and simulated chips):

```bash
.venv/bin/pip install -e '.[test]'
.venv/bin/python -m pytest -q
```

On Linux, `sudo rtl-nocd` will not find the venv's copy, so use `sudo .venv/bin/rtl-nocd …`.

## Use

```bash
rtl-nocd list                    # dongles found, their mode and chip
rtl-nocd check                   # read only: which pattern, which fix, how well proven
rtl-nocd fix --dry-run           # show exactly which bytes would be burned
rtl-nocd fix                     # burn a confirmed fix (asks you to type BURN-xxxx, from the MAC)
rtl-nocd fix --unproven          # burn a likely/untested fix (asks for EXPERIMENT-xxxx)
rtl-nocd undo                    # bring the CD back (burns newer entries with the old values)
rtl-nocd dump -o report.json     # full report, MAC redacted
```

`check` and `dump` work in either mode. `fix` and `undo` need the dongle in **Wi-Fi mode**, so eject the CD
first:
- macOS: eject "REALTEK" in Finder.
- Windows: eject the drive in Explorer.
- Linux: `eject /dev/srN` or `usb_modeswitch`.

**Wi-Fi 6 and 7 dongles** must also be powered on by their driver while `fix` writes. This is what Realtek's
own driver requires, and the tool checks it. On Linux: load rtw89 (or the vendor driver), then
`ip link set <iface> up` and `iw dev <iface> set power_save off`. Run `fix` with the driver still bound. The
RTL8821C is the other way round: `fix` detaches its driver first.

**Finding the dongle.** By default the tool looks for Realtek's vendor ID `0bda` with a known product ID, and
for re-branded IDs it knows (TP-Link TX10UB `3625:010b`, TX20U `35bc:0100`). Some makers burn their own USB IDs
into the eFuse. For one the tool does not know, give `--vid` (and `--pid`) from `lsusb`, and `--chip` if the
tool cannot tell the chip from them. In CD mode every dongle shows `0bda:1a2b`, and only the RTL8821C and
RTL8192F can be told apart by register. For the others, eject the CD first or give `--chip 8852b` (etc.).

Every command except `list` also takes `--file report.json` to work offline. It also reads a driver
`efuse_get realraw` dump, or an rtw89 or rtl8xxxu dmesg eFuse dump.

### Reading the report

`check` lists every logical byte that a later eFuse entry changed after it was first written. The first value
is normally the factory programming. Later values come from whoever wrote the chip afterwards, usually the
dongle maker. For each change it shows the entry number (`#`), the physical offset (`@`), and the bits added
(`+`) or removed (`-`). On the W69 after the fix:

```
Changed after first programming (later eFuse entries override earlier ones):
  0x006  first 21 (#6 @0x02C)  ->  31 (#24 @0x0A7) [+10]  ->  21 (#26 @0x0AF) [-10]   <- CD signature byte
  0x008  first 6E (#7 @0x02F)  ->  6F (#25 @0x0AA) [+01]  ->  6E (#27 @0x0B2) [-01]   <- CD signature byte
  0x00C  first 10 (#7 @0x033)  ->  12 (#25 @0x0AC) [+02]  ->  10 (#27 @0x0B4) [-02]   <- CD signature byte
Verdict: ALREADY-FIXED: the late patch is in the history and has already been reversed
Fix:     ac-boot, CONFIRMED: the same three bits were cleared on a W69 RTL8821CU ...
```

Here entries #24/#25 are the dongle maker's late patch (CD on), and #26/#27 are the fix (CD off). Add `-v` to
list every entry, with the late ones marked `*`.

`dump` puts the same information in the JSON, with `fix_strategy` and `fix_confidence`. MAC bytes are shown
as `xx`, or zeroed in the JSON, unless you pass `--keep-mac`.

| Verdict | Meaning |
|---|---|
| `MATCH` | The CD pattern is there; `Fix:` says what `fix` would burn and how well it is proven |
| `ALREADY-FIXED` | The fix is in the history; `undo` can bring the CD back |
| `NO-PATCH` | The CD values are not set and never were: probably no virtual CD |
| `UNKNOWN` | Anything else. Nothing will be burned. Please send `rtl-nocd dump -o report.json` |

## How it works

The physical eFuse is append-only, and later entries override earlier ones. Every fix therefore adds a few
small entries at the end. They have the same form that Realtek's own factory tool writes for that chip.

**RTL8821C.** Bytes 0x000-0x00F are chip settings that the ROM reads at power-on. On the W69 the factory wrote
`0x006=21`, `0x008=6E`, `0x00C=10`, and two later entries added one bit to each (`31`, `6F`, `12`). With those
bits set, the ROM runs a USB CD emulator from the dongle's SPI flash. With the factory values it starts as
Wi-Fi. It is not known which of the three bits is the switch, so all three always change together; no dongle has
been seen with only some of them set. The fix is two entries (8 bytes):

```
07 21 00          block 0, word 3      -> 0x006 = 21
1A 6E 04 10 00    block 1, words 0, 2  -> 0x008 = 6E, 0x00C = 10
```

**Wi-Fi 6 and 7 (rtw89 chips).** The low eFuse bytes hold power-on defaults for the registers at the same
addresses. All eight dongles known to have the CD, across five chips, set the same five. Realtek's register
headers name them:

| eFuse byte | CD | no CD | Register bit |
|---|---|---|---|
| 0x005 | `01` | `00` | `APFN_ONMAC` |
| 0x01C | `40` | `00` | `R_DIS_PRST` (also `40` on the no-CD RTL8832AU) |
| 0x042 | `08` | `00` | `BOOT_MODE` |
| 0x070 | `26` | `24` | `RES_USB_MASS_STORAGE_DESC` |
| 0x0F5 | `26` | `22` | `AUTO_WLPON` |

`ax-boot` writes one 4-byte entry per byte, e.g. `30 8D 00 00` for 0x042 (5 bytes each on Wi-Fi 7). They are
written one at a time, and each is read back before the next. If it stops part-way, run `fix` again: it sees
the bytes already done and burns only the rest.

The eFuse is read and written through the chip's eFuse controller registers, with the same USB vendor request
(0x05) as Realtek's drivers. The sequences are in `rtl_nocd/efuse.py` (RTL8821C, from `halmac_efuse_88xx.c`)
and `rtl_nocd/readers.py` / `rtl_nocd/writers.py` (Wi-Fi 6 from Realtek's `mac_ax` code; Wi-Fi 7 from Realtek's
Windows driver). The fixes are chosen in `rtl_nocd/strategies.py`.

## Guards

`fix` and `undo` burn nothing unless all of these hold:

1. The chip is identified: by register `0x00FC` for the RTL8821C, which `--chip` cannot override. Others are
   identified by USB ID or `--chip`.
2. Two full eFuse reads agree, and the map decodes cleanly to its end marker.
3. A fix applies: the verdict is `MATCH` for `fix`, or `ALREADY-FIXED` for `undo`. Every byte must hold exactly
   a value seen on CD dongles, and its partner byte in the same word the value seen with it.
4. The fix is **confirmed** for this chip, or you gave `--unproven`.
5. The new entries touch only the fix's own words. The space after the last entry is blank, and at least 16
   bytes stay free.
6. Simulating the burn gives exactly the intended logical map, with no other byte changed.
7. A backup of the full eFuse, MAC included, is saved to `rtl-nocd-backups/`.
8. Preflight passes: the eFuse controller is idle, and the programming supply (RTL8821C) or the chip's power-on
   state (Wi-Fi 6/7) is right.
9. You type `BURN-` (confirmed) or `EXPERIMENT-` (`--unproven`) plus the last 4 hex digits of the MAC.

Then each piece is written and read back, and the tool stops at the first mismatch. Ctrl-C is ignored during
the write. Finally the whole map is re-read and compared.

## Risks

- **eFuse bits cannot be erased.** `undo` works by adding newer entries, while space lasts.
- **The bytes changed are read by the hardware at power-on.** A wrong value could stop the dongle enumerating,
  after which it can never be read or written again. This is why every fix writes only values that a working
  dongle is known to run with.
- **A fix that is not confirmed for your chip is a test.** "Likely" rests on dumps from other dongles.
- These dongles cost about £8–£30. Don't try this on something you can't afford to lose.

## Experiments

`rtl-nocd experiment` keeps the raw test burns that the fixes came from: `ax-boot` (now also part of `fix`) and
`ax-late`, which is ruled out. They are documented in
[docs/community-dumps.md](docs/community-dumps.md#experiments-rtl-nocd-experiment-permanent-may-brick).
Use `fix` instead.

## Disclaimer

This project is not affiliated with or endorsed by Realtek Semiconductor Corp. or any dongle maker or seller.
Product names are used only to identify hardware. Burning an eFuse is permanent: the software is provided
without any warranty, and you use it entirely at your own risk.

## License

[GPL-2.0](LICENSE). The eFuse read and write sequences follow Realtek's drivers, which Realtek ships under
GPL-2.0 in its Linux drivers (`halmac_efuse_88xx.c`, `mac_ax` `efuse.c`).
