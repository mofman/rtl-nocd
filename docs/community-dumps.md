# Community eFuse dumps: looking for the CD switch on other chips

Dumps from GitHub user dubhater and others, December 2026, in `community-dumps/`. The README's
[Dongles analysed](../README.md#dongles-analysed) table is generated from them (`tools/dump_table.py`), and what
`fix` does with each chip is in `rtl_nocd/strategies.py`. Reproduce the comparisons below with:

```bash
python3 -I tools/compare_dumps.py
```

The script decodes all four eFuse formats: halmac (8821C, 8192F), the rtl8xxxu dump of the 8710BU,
rtw89 AX (8851B, 8852A/B/C) and rtw89 BE (8922A). Every decoded logical map matches the one the driver itself printed, byte for
byte. The only bytes left over are 0x800+ in the 8852B/C dumps, which come from the separate DAV bank.

| Dump | Chip | CD? | Format |
|---|---|---|---|
| `tenda-u9.json` | RTL8811CU (`0bda:c811`) | yes | halmac |
| `RTL8821CU-no-cd.json` | RTL8821CU (`0bda:c820`), straight to Wi-Fi | **no** | halmac |
| `comfast-cf-826f.json` | RTL8192FU (`0bda:f192`) | yes | halmac |
| `wifi4-free-driver-…-b711.txt` | RTL8188GU / RTL8710BU (`0bda:b711`) | yes | rtl8xxxu, 1-byte headers; stops at 0x047 |
| `wifi4-free-driver-…-b711-complete.txt` | the same dongle, all 512 bytes | yes | the same, without the logical map |
| `RTL8851BU.txt` | RTL8851BU | yes | rtw89 AX |
| `RTL8832AU.txt` | RTL8832AU (Tenda U18) | yes | rtw89 AX |
| `RTL8832BU-with-cd.txt` | RTL8832BU (unbranded AX1800) | yes | rtw89 AX |
| `RTL8832CU.txt` | RTL8832CU (Brostrend AX8) | yes | rtw89 AX |
| `rtl8832bu-after.json` | the same unbranded RTL8832BU after `ax-late` | yes | rtl-nocd JSON |
| `rtl8832bu-after-ax-boot.json` | the same dongle after `ax-boot` too | **no** (removed) | rtl-nocd JSON |
| `RTL8912AU.txt` | RTL8912AU (rtw89 8922A, Wi-Fi 7) | not stated | rtw89 BE, 3-byte headers |
| `RTL8832BU-no-cd.txt` | RTL8832BU (Brostrend AX4L) | **no** | rtw89 AX |
| `noname.600M…RTL8811CU_without.CD_report.json` | RTL8811CU (`0bda:c811`), unbranded 600M | **no** | rtl-nocd JSON |
| `EDUP_EP-AX1696_RTL8832AU_without_CD_report.json` | RTL8832AU (`0bda:8832`), EDUP EP-AX1696 | **no** | rtl-nocd JSON |
| `noname_WiFi6E.AX5400…RTL8832CU_with_CD_report.json` | RTL8832CU (`0bda:c832`), unbranded AX5400 | yes | rtl-nocd JSON |
| `EDUP.EP-BE1703S_RTL8912AU_with.CD_report.json` | RTL8912AU (`0bda:8912`), EDUP EP-BE1703S | yes | rtl-nocd JSON |
| `TP-Link.TX20U_with.CD_report.json` | RTL8832BU, TP-Link TX20U (`35bc:0100`) | yes | rtl-nocd JSON |
| `TP-Link.TX10UB_with.CD_report.json` | RTL8851BU, TP-Link TX10UB (`3625:010b`) | yes | rtl-nocd JSON |

## 1. RTL8811CU (Tenda U9): same bytes as the W69, but no late patch

Block 0x000–0x00F:

```
                        00 01 02 03 04 05 06 07 08 09 0A 0B 0C 0D 0E 0F
W69 as bought (CD)      29 81 00 BC 09 00 31 00 6F 04 A4 34 12 00 30 0B
W69 after fix (Wi-Fi)   29 81 00 BC 09 00 21 00 6E 04 A4 34 10 00 30 0B
Tenda U9 (CD)           29 81 00 BC 09 00 31 00 6F 04 A4 10 12 00 30 0B
```

The Tenda has exactly the W69's CD values at 0x006, 0x008 and 0x00C. The only other difference in the block is
0x00B, which is not a signature byte. This supports the W69 result: the same three bits go with the CD on a
second vendor's RTL8821C.

The difference is that Tenda wrote 31/6F/12 in its main programming pass (entries #7 and #8), not as a late
patch. The eFuse never held 21/6E/10. So `rtl-nocd check` correctly reports UNKNOWN ("no earlier value to go
back to"), because the dongle's own history cannot vouch for the target values.

### 1b. A factory no-CD RTL8821CU: the W69's "after" values, from the factory

`RTL8821CU-no-cd.json` (December 2026) went straight to Wi-Fi (`0bda:c820`) and never had a CD. Its eFuse decodes
cleanly (23 entries, nothing rewritten), and `check` says `NO-PATCH`. Block 0x000–0x00F:

```
                        00 01 02 03 04 05 06 07 08 09 0A 0B 0C 0D 0E 0F
W69 after fix (Wi-Fi)   29 81 00 BC 09 00 21 00 6E 04 A4 34 10 00 30 0B
No-CD RTL8821CU         29 81 00 BC 09 00 21 00 6E 04 A4 34 10 00 30 0B
```

Byte for byte the W69 after its fix. Across the whole logical map of the four RTL8821C dongles (W69 before, W69
after, Tenda U9, this one), only **0x006, 0x008 and 0x00C** hold one value on both CD dongles and another on
both no-CD dongles; everything else that differs is per-unit calibration (TX power 0x022–0x044, 0x0B9–0x0BA) or
the MAC/serial area. So on the RTL8821C the three bits always go together: a factory no-CD part has all three
clear, a CD part has all three set. No dongle has ever been seen with only some of them set.

**The tool therefore changes all three, never fewer.** The one-byte experiment `00c` (0x00C alone) was removed.

### 1c. A factory no-CD RTL8811CU: the Tenda U9's "off" values

The unbranded 600M RTL8811CU (`0bda:c811`, the Tenda's ID) went straight to Wi-Fi. It holds `21 6E 10` at 0x006,
0x008 and 0x00C, and **`10` at 0x00B, as the Tenda does**. So its whole block 0x000–0x00F is exactly what the
Tenda's would be with the three CD bits cleared. Everything else that differs from the Tenda is calibration
(TX power 0x022–0x045, 0x0B9–0x0BA, 0x0C1, 0x1A0).

**The tool now does this: `fix` strategy `ac-boot`, the same as for the W69, rated LIKELY here (needs `--unproven`).** It applies when 0x006,
0x008 and 0x00C hold `31 6F 12`, nothing in 0x000–0x00F was ever rewritten, and the rest of the block is the one
every RTL8821C seen has (0x00B may differ). It burns the same 8 bytes as the W69 fix (`07 21 00`,
`1A 6E 04 10 00`). Nobody has tried it on a Tenda U9 yet.

## 2. RTL8192FU (Comfast CF-826F): one late bit, 0x00C bit 1

| Byte | First programming | Late patch (entry #4, physical 0x016: `1B 12 A0`) |
|---|---|---|
| 0x00C | `10` | `12` (bit 0x02 added) |

This dongle has a real late patch, as the W69 does, but it changes only **one** byte: the same bit as the W69's
0x00C change. 0x006 was `11` (bit 0x10 already set) from the first entry, and 0x008 bit 0 is clear (`A4`).

On the 8192F, 0x00C bit 1 on its own goes with the CD. That is a different chip, and its other two bytes do not
follow the RTL8821C pattern at all, so it says nothing about which of the 8821C's three bits matter. On the
RTL8821C, all three are always set or clear together (section 1b), and the tool changes all three.

**Fix candidate for this dongle:** 0x00C `12` → `10`, i.e. one entry `1B 10 A0` (3 bytes). The W69's
safeguard holds here too: the target value is in the dongle's own history. The tool does not know the 8192F
(MP mask unknown to it), so `fix` refuses it. There is no `rtl-nocd` path to burn this; the one-byte
experiment that could was removed.

## 3. Wi-Fi 6 (rtw89 AX chips): a late patch in the USB section, plus a set of main-pass bits

### 3a. The last entry clears bit 2 of the byte after the MAC

Realtek's own (chip-level) entries write `C1 FE` at 0x48E–0x48F (0x470–0x471 on the 8852A, whose USB section
starts at 0x430). Then:

| Dongle | CD? | 0x48F (8852A: 0x471) | Entry |
|---|---|---|---|
| RTL8832BU Brostrend AX4L | no | `FE`, never rewritten | – |
| RTL8832BU unbranded | yes | `FE` → `F8` | #48 of 48 (last) |
| RTL8832CU Brostrend AX8 | yes | `FE` → `F8` | #57 of 57 (last) |
| RTL8851BU unbranded | yes | `FE` → `81` | #39 of 40 |
| RTL8832AU Tenda U18 | yes | `FE` → `FA` | #42 of 42 (last) |

Every CD dongle rewrote this byte at the very end of programming, in the same entry as the MAC. Bit 2 (0x04)
is cleared on all four and set on the no-CD dongle. The no-CD dongle's MAC entry deliberately leaves this word
out (word mask covers 0x488–0x48D only).

**Tested and ruled out on the RTL8832BU** (12 December 2026, dubhater). `experiment ax-late` burned `39 17 C1 FE` at
0x11A. It read back correctly, 0x48F is the only logical byte that changed (`rtl8832bu-after.json`), and Wi-Fi
still works, but the CD is still there. The 8852A/C and 8851B were not tested. This was also the first real eFuse
write through this tool's Wi-Fi 6 path.

### 3b. Five power-on bits: CONFIRMED on the RTL8832BU

**Clearing all five removed the CD** (13 December 2026, dubhater, `experiment ax-boot`): the dongle starts straight as
Wi-Fi, and Wi-Fi still works. `rtl8832bu-after-ax-boot.json` shows exactly the 20 planned bytes burned at 0x11E, only
the five intended logical bytes changed, and 906 bytes still free. Which of the five is the switch is not known.
0x48F had already been set back to `FE` on this dongle; the AX4L has `FE` too, so whether that also matters is untested.

The same on all four CD dongles and different on the no-CD one. The report from the burned RTL8832BU includes
registers 0x000-0x0FF, and most programmed eFuse bytes there equal the register at the same address (0x01C, 0x06A,
0x070, 0x0F4, 0x0F8...). So this area appears to hold the registers' power-on defaults, and Realtek's register
header (`mac_reg_ax.h`) names the bits:

| eFuse byte | no-CD | CD (all four) | Register bit | Name |
|---|---|---|---|---|
| 0x042 | `00` | `08` | 0x0040 bit 19 | `BOOT_MODE` |
| 0x070 | `24` | `26` | 0x0070 bit 1 | `RES_USB_MASS_STORAGE_DESC` |
| 0x005 | `00` | `01` | 0x0004 bit 8 | `APFN_ONMAC` |
| 0x0F5 | `22` | `26` | 0x00F4 bit 10 | `AUTO_WLPON` |
| 0x01C | `00` | `40` | 0x001C bit 6 | `R_DIS_PRST` |

- When `BOOT_MODE` is set, Realtek's `mac_pwr_switch` and rtw89 clear it together with `APFN_ONMAC`, `AUTO_WLPON`
  and `R_DIS_PRST`: the same four bits.
- `RES_USB_MASS_STORAGE_DESC` has the same name and place as the RTL8821C bit that went 1 -> 0 on the W69 when its CD
  was ejected.
- The likely reading is one setting, "boot by itself from flash, as a CD". The burn supports this, but the names
  of the single bits are still only inferred from driver code.
- 0x2C1 (`21` on CD dongles, `01` on the no-CD one) also differs. rtw89 names that bit `ac_mode`, an RF setting.
  It is ruled out as the switch: the fixed dongle still has `21` and no CD.
- The AX4L is still the only Wi-Fi 6 dongle seen that was **sold** without a CD.

### 3b-2. A no-CD RTL8832AU (EDUP EP-AX1696): the "off" state is the blank one

The second Wi-Fi 6 dongle seen that was sold without a CD. It is the same chip as the Tenda U18 (CD), and the two
were programmed almost alike. The differences are:

| Byte | Tenda U18 (CD) | EDUP AX1696 (no CD) |
|---|---|---|
| 0x005, 0x042, 0x070, 0x0F5 | `01`, `08`, `26`, `26`, in entries #20-23 | never programmed (`FF`) |
| 0x01C | `40` | **`40`, the same** |
| 0x471 | `FE` → `FA` (last entry) | `FE` |

The rest is calibration. So the CD is an addition of four entries, and **0x01C = `40` alone does not make a CD**
on this chip. With those bytes blank, the live registers read `24` at 0x070 and `22` at 0x0F5. Those are the
AX4L's eFuse values. 0x005 and 0x042 read `00`, but the driver clears those bits anyway.

`fix` on an RTL8852A (strategy `ax-boot`, LIKELY) therefore burns only those four bytes, with the AX4L's values:
`30 0B 82 00`, `30 8D 00 00`, `30 EE 24 80`, `31 EB 48 22` (16 bytes). It leaves 0x01C as this no-CD dongle has
it. Blank bytes cannot be burned back to `FF`, so these are explicit values, not the blank state itself.

### 3b-3. More CD dongles: the same five values every time

| Dongle | Chip | 0x005 / 0x01C / 0x042 / 0x070 / 0x0F5 | 0x48F | Note |
|---|---|---|---|---|
| Unbranded AX5400 | RTL8832CU | `01 40 08 26 26` | `FE` → `F8` | like the Brostrend AX8 |
| TP-Link TX20U | RTL8832BU | `01 40 08 26 26`, same entries (#27-30) as the AX1800 | `FE` → `F8` | the confirmed `ax-boot` applies as is |
| TP-Link TX10UB | RTL8851BU | `01 40 08 26 26`, same entries (#22-25) as the unbranded RTL8851BU | `FE` → **`FC`** | CD with bit 0x04 **set**: 0x48F ruled out on the 8851B too |
| EDUP EP-BE1703S | RTL8912AU | `01 40 08 26 26`, same 69-entry layout as `RTL8912AU.txt` | – | a different unit (calibration differs), stated to have the CD |

That makes eight dongles known to have the CD, over five chips, all with the same five values (nine with the RTL8912AU whose CD was not stated).

**Both TP-Links use TP-Link's own USB IDs.** Late entries rewrite rtw89 logical 0x480-0x483, the USB vendor and
product ID: TX10UB `0bda:b851` → `3625:010b`, TX20U `0bda:b832` → `35bc:0100`. The tool knows both IDs. For other
re-branded dongles, give `--vid`.

### 3c. RTL8912AU (Wi-Fi 7): the same five values

This chip uses a newer format: 3-byte headers (`30 00 0B` = logical 0x004, words as before). Its
last six entries, at physical 0x1E3-0x200 and after the MAC, are:

| Entry | Logical | Value | On the 8832BU with CD |
|---|---|---|---|
| `30 00 0B 82 01` | 0x004 | `82 01` | same |
| `30 00 3B 40 00` | 0x01C | `40 00` | same |
| `30 00 8D 08 00` | 0x042 | `08 00` | same |
| `30 00 EE 26 80` | 0x070 | `26 80` | same |
| `30 01 2B 20 30` | 0x094 | `20 30` | not part of the set |
| `30 01 EB 48 26` | 0x0F4 | `48 26` | same |

Realtek's Wi-Fi 7 header (`mac_reg_be.h`) has the same five names at the same bits. So the same change is the obvious
candidate there, but nobody has tried it and there is no no-CD dump.

The tool reads this chip (`dump`, `check`; tested on this dump and in simulation, not yet on a real dongle) and plans the
change: `rtl-nocd experiment ax-boot --dry-run` shows 25 bytes, `30 00 0B 82 00`, `30 00 3B 00 00`, `30 00 8D 00 00`,
`30 00 EE 24 80`, `30 01 EB 48 22`.

**It can also burn them, but neither the change nor the write path has been tried on a real Wi-Fi 7 chip.** No source for
programming this eFuse is public (rtw89 only reads it), so the sequence comes from the machine code of Realtek's Windows
driver: `rtwlanu7.sys` 5002.24.126.0, from the ASUS ROG USB-BE92 package, SHA-256
`1063ea67e96f7e21edd2c79e0f32bdbf594ad24f68663283a16547a10f5d071f`. Its entry writer, `proc_write_log_efuse_word_be`,
builds exactly the entry form above and sends it as 4 bytes, then 1. Differences from Wi-Fi 6: the data goes to 0x0034 as
an aligned dword (FF = leave alone), the address to 0x0030 bits 0-15 with bit 31 set, and the burst bit (0x00A4 bit 19)
is on. The tool refuses cut A (pre-production) chips, which Realtek powers differently.

## 4. RTL8188GU / RTL8710BU (`0bda:b711`)

12 entries, nothing ever rewritten, no late patch. The ID at 0x000 is `95 81` (0x8195, Realtek's Ameba
family), not `29 81`: this is an Ameba-Z MCU acting as a USB Wi-Fi NIC.

Programmed bytes against rtl8xxxu's `struct rtl8710bu_efuse`:

| Logical | Value | Driver field |
|---|---|---|
| 0x000–0x001 | `95 81` | `rtl_id` (checked) |
| 0x002–0x003 | `C2 16` | reserved |
| 0x018–0x01B | `E0 00 00 02` | reserved |
| 0x020–0x02B | | TX power |
| 0x0C8–0x0CA | `20 20 16` | channel plan, xtal, thermal |
| 0x0CB–0x0CE | `05 00 00 00` | reserved |
| 0x11A–0x11F | MAC | |
| 0x131, 0x134 | `01`, `00` | rf_board_option, eeprom_version |
| 0x132–0x133, 0x136, 0x138–0x139 | `00 10`, `00`, `10 00` | reserved |
| 0x1C0–0x1C3 | `DA 0B 11 B7` | VID, PID |
| 0x1CC–0x1CD, 0x1D2–0x1D3 | `03 98`, `00 00` | reserved (USB section) |

If the CD is an eFuse setting, it is in one of the reserved bytes. By analogy with the 8821C, the system bytes
(0x002–0x003, 0x018–0x01B) and the USB-section bytes (0x1CC–0x1CD, 0x1D2–0x1D3) are the likeliest. Because
everything was written once, the dongle's own history has no "off" value to return to, so the W69 safety rule
cannot be applied. The CD may also be decided by the Ameba firmware/flash rather than the eFuse. Next step: a
dump of an 8188GU/8710BU dongle **without** a CD, then diff the reserved bytes.

The complete dump (the first one stopped at 0x047) has the same 12 entries, with blank space straight after them, so no
late patch was hidden in the missing part. It adds 8 programmed bytes outside the entries: 0x0EE-0x0EF `F5 E4` and
0x0F3-0x0F8 `FC 42 50 67 82 FE`. rtl8xxxu reads 0x0F8 as the chip's package type (`FE` = QFN48M_S, the SMIC one). The other seven are
not named in the driver. The RTL8811CU and
RTL8192FU dumps have a similar block 0x100 higher, with the same `FC` at 0x1F3, so this looks like Realtek's chip-level
data; nothing links it to the CD. So entries on this
chip have room only up to 0x0EE (167 bytes free), not 512.

The eFuse is read through different registers on this chip (`rtl8710b_read_efuse8`: indirect address/data registers,
not 0x0030). `rtl-nocd` can read it that way (untested on a real one), but has no writer for it.

## What would settle it

1. **A `fix --unproven` result on any LIKELY chip**: an RTL8832AU, RTL8832CU or RTL8851BU, or a Tenda U9
   (`ac-boot`). One good result moves that chip to CONFIRMED. A TP-Link TX20U needs no `--unproven`.
2. **No-CD dumps of the RTL8832CU, RTL8851BU and RTL8912AU**, to check the "off" values on those chips
   (the RTL8832AU's is in: 3b-2).
3. **A no-CD RTL8188GU dump**, and a no-CD RTL8192FU, to find any pattern on those chips. (The RTL8821C has two
   now: 1b, 1c.)

## Experiments (`rtl-nocd experiment`): PERMANENT, may brick

`ax-boot` is now also a `fix` strategy, chosen by `check` for every Wi-Fi 6/7 chip, so use `fix`. The experiments
below are kept for the record and for `--undo`.

Test burns for a volunteer with a dongle they accept losing. Each refuses to run unless the dongle's eFuse is
exactly in the state the experiment was designed from. Only `ax-late` and `ax-boot` have been run on real hardware, both on one RTL8832BU.

| Experiment | Chips | Change | Entries burned (from the community dumps) | Result |
|---|---|---|---|---|
| `ax-boot` | RTL8852B (8832BU) | 0x005 `01`→`00`, 0x01C `40`→`00`, 0x042 `08`→`00`, 0x070 `26`→`24`, 0x0F5 `26`→`22` | `30 0B 82 00`, `30 3B 00 00`, `30 8D 00 00`, `30 EE 24 80`, `31 EB 48 22` | **8832BU: CD gone, Wi-Fi works** |
| `ax-boot` | RTL8922A (8912AU) | the same five bytes | 25 bytes, see 3c | not run yet |
| `ax-late` | RTL8852A/C, RTL8851B (8852B: `--undo` only) | 0x48F (8852A: 0x471) back to `FE` | `39 17 C1 FE`; 8852A `38 EE C1 FE` | 8832BU: CD still there |

**`ax-boot`** burns the same 20 bytes, in the same order, as the maker of the no-CD Brostrend AX4L (its entries #27-31).
Afterwards 0x000-0x0FF equals the AX4L's. All five go together because that combination is known to work on an
RTL8832BU, and a subset has never been seen. **It is riskier than `ax-late`:** these bits control how the
chip powers up, and a bad mix might not enumerate. Entries are burned one at a time, each checked before the next.
If it stops part-way, **do not unplug**: run it again and it burns only what is left. If it then refuses, an entry
is half-written; keep the dongle plugged in and send a `dump`. A timed-out write may still have burned some bits.

The Wi-Fi 6 entries have exactly the form of Realtek's own first entries on these dongles (`39 17 C1 FE`,
`38 EE C1 FE`). They were built the way Realtek's driver builds them (`proc_write_log_efuse`).

There is no experiment for the RTL8821C or RTL8192F: on the RTL8821C, `fix` clears all three CD bytes together
(section 1b). Guards: `ax-late` needs the byte to have been `FE` first and changed later, with bit
0x04 clear and `C1` before it. On the RTL8851BU, `81` → `FE` changes bits 0x7F, not just 0x04, and the tool
says so. A chip that identifies itself as RTL8821C/RTL8192F by register cannot be sent down the Wi-Fi 6 path
with `--chip`.

### How to run

```bash
rtl-nocd dump -o before.json                       # keep this; MAC redacted
rtl-nocd experiment ax-boot --dry-run              # Shows the exact bytes; writes nothing
rtl-nocd experiment ax-boot                        # backup with MAC, preflight, then asks for EXPERIMENT-xxxx
# unplug, wait, plug in; then:
lsusb; rtl-nocd list; rtl-nocd dump -o after.json  # CD (0bda:1a2b) or straight Wi-Fi? Does Wi-Fi still work?
rtl-nocd experiment ax-boot --undo                 # if needed: sets the bytes back (another entry)
```

- **Wi-Fi 6:** Realtek's driver writes the eFuse only with the chip **powered on**. The tool checks this
  (0x03F0 whole-system state = `0x220`, active) and stops otherwise. To power it, eject the CD, load rtw89 and
  bring the interface up with power saving off (`iw dev <iface> set power_save off`). Then run the experiment
  without unplugging, with the driver still bound. Bluetooth is switched off for the burn and back on after,
  as Realtek's code does. The write path copies Realtek's `mac_write_efuse`, `write_hw_efuse` and
  `enable/disable_efuse_sw_pwr_cut` (vendor drivers rtl8852bu, rtl8852cu, rtl8851bu, rtl8852au).

### Reading the result

| After replug | Means |
|---|---|
| Wi-Fi, no CD, Wi-Fi works | the switch is among the bytes changed |
| still the CD | not these bytes alone; `--undo` it, or leave it, and report |
| does not enumerate | bricked; please report anyway, it rules this out |
