"""Register access to a Realtek USB Wi-Fi chip over USB control transfers (pyusb + libusb).

The 8821cu driver and rtw88 use vendor request 0x05: IN (0xC0) to read, OUT (0x40) to write, wValue = register
address, wIndex = 0. Control transfers on endpoint 0 need no claimed interface, so this works in virtual CD mode
and in Wi-Fi mode, without a Wi-Fi driver.
"""
import struct
import sys

try:
    import usb.core
    import usb.util
except ImportError:  # pragma: no cover
    usb = None

VID_REALTEK = 0x0BDA
REQ = 0x05
TIMEOUT_MS = 500

# Known IDs of RTL8821CU/RTL8811CU dongles. 0x1A2B is the ROM's virtual CD ("Realtek DISK").
KNOWN = {
    0x1A2B: "virtual CD (driver-free mode)",
    0xC820: "RTL8821CU Wi-Fi",
    0xC821: "RTL8821CU Wi-Fi",
    0xC82A: "RTL8821CU Wi-Fi",
    0xC82B: "RTL8821CU Wi-Fi",
    0xC82C: "RTL8821CU Wi-Fi",
    0xC811: "RTL8811CU Wi-Fi",
    0x8811: "RTL8811CU Wi-Fi",
    0xB820: "RTL8821CU Wi-Fi",
    0x2006: "RTL8821CU Wi-Fi",
}
# Other chips the tool can read (not write); the Linux drivers' device tables, vendor 0bda only.
KNOWN.update({
    0xF192: "RTL8192FU Wi-Fi",
    0xB711: "RTL8188GU/RTL8710BU Wi-Fi",
    0x8832: "RTL8852AU/8832AU Wi-Fi 6", 0x885A: "RTL8852AU Wi-Fi 6", 0x885C: "RTL8852AU Wi-Fi 6",
    0xB832: "RTL8852BU/8832BU Wi-Fi 6", 0xB83A: "RTL8852BU Wi-Fi 6", 0xB852: "RTL8852BU Wi-Fi 6",
    0xB85A: "RTL8852BU Wi-Fi 6", 0xA85B: "RTL8852BU Wi-Fi 6",
    0xC832: "RTL8852CU/8832CU Wi-Fi 6", 0xC85A: "RTL8852CU Wi-Fi 6", 0xC85D: "RTL8852CU Wi-Fi 6",
    0xB831: "RTL8851BU/8831BU Wi-Fi 6", 0xB851: "RTL8851BU Wi-Fi 6",
    0x8912: "RTL8912AU/8922AU Wi-Fi 7",
})
CD_PID = 0x1A2B

# Dongles whose maker burned its own USB IDs into the eFuse (rtw89 logical 0x480-0x483), so they do not show 0bda.
# (vendor, product) -> description; the chip for each is in chips.VIDPID_CHIP.
OEM = {
    (0x3625, 0x010B): "TP-Link TX10UB (RTL8851BU) Wi-Fi 6",
    (0x35BC, 0x0100): "TP-Link TX20U (RTL8852BU) Wi-Fi 6",
}


class UsbError(Exception):
    pass


def _backend():
    """Prefer the libusb bundled by the libusb-package wheel, so no system libusb is needed."""
    try:
        import libusb_package
        return libusb_package.get_libusb1_backend()
    except Exception:
        return None


def find(vid=None, pid=None, address=None):
    """Known dongles: Realtek (0bda) with a known product ID, or a known re-branded ID (OEM).
    vid: only that vendor, any product unless pid is given. pid alone: that Realtek product ID.
    address is 'bus:addr'."""
    if usb is None:
        raise UsbError("pyusb is not installed: pip install pyusb libusb-package")
    try:
        devs = list(usb.core.find(find_all=True, backend=_backend()))
    except usb.core.NoBackendError:
        raise UsbError("no libusb backend found: pip install libusb-package (or install libusb)")
    out = []
    for d in devs:
        v, p = d.idVendor, d.idProduct
        if vid is not None:
            ok = v == vid and (pid is None or p == pid)
        elif pid is not None:
            ok = v == VID_REALTEK and p == pid
        else:
            ok = (v == VID_REALTEK and p in KNOWN) or (v, p) in OEM
        if not ok:
            continue
        if address and f"{d.bus}:{d.address}" != address:
            continue
        out.append(d)
    return out


def label(dev) -> str:
    if dev.idVendor == VID_REALTEK:
        return KNOWN.get(dev.idProduct, "")
    return OEM.get((dev.idVendor, dev.idProduct), "")


def describe(dev) -> str:
    try:
        prod = usb.util.get_string(dev, dev.iProduct) if dev.iProduct else ""
    except Exception:
        prod = ""
    return (f"{dev.idVendor:04x}:{dev.idProduct:04x} bus {dev.bus} addr {dev.address} "
            f"{label(dev)} {('(' + prod + ')') if prod else ''}").rstrip()


class UsbRegs:
    def __init__(self, dev):
        self.dev = dev

    def _in(self, addr, n):
        try:
            data = self.dev.ctrl_transfer(0xC0, REQ, addr & 0xFFFF, 0, n, TIMEOUT_MS)
        except usb.core.USBError as e:
            raise UsbError(f"register read 0x{addr:04X} failed: {e}{_hint(e)}")
        if len(data) != n:
            raise UsbError(f"register read 0x{addr:04X}: short read ({len(data)} of {n})")
        return bytes(data)

    def _out(self, addr, payload):
        try:
            n = self.dev.ctrl_transfer(0x40, REQ, addr & 0xFFFF, 0, payload, TIMEOUT_MS)
        except usb.core.USBError as e:
            raise UsbError(f"register write 0x{addr:04X} failed: {e}{_hint(e)}")
        if n != len(payload):
            raise UsbError(f"register write 0x{addr:04X}: short write")

    def read8(self, addr):
        return self._in(addr, 1)[0]

    def read16(self, addr):
        return struct.unpack("<H", self._in(addr, 2))[0]

    def read32(self, addr):
        return struct.unpack("<I", self._in(addr, 4))[0]

    def write8(self, addr, v):
        self._out(addr, bytes([v & 0xFF]))

    def write16(self, addr, v):
        self._out(addr, struct.pack("<H", v & 0xFFFF))

    def write32(self, addr, v):
        self._out(addr, struct.pack("<I", v & 0xFFFFFFFF))


def kernel_driver_active(dev) -> bool:
    if not sys.platform.startswith("linux"):
        return False
    try:
        return any(dev.is_kernel_driver_active(i.bInterfaceNumber) for i in dev.get_active_configuration())
    except Exception:
        return False


def detach_kernel_drivers(dev):
    """Linux only: unbind a Wi-Fi driver (rtw88_8821cu, 8821cu) so it does not touch the chip meanwhile."""
    for i in dev.get_active_configuration():
        n = i.bInterfaceNumber
        try:
            if dev.is_kernel_driver_active(n):
                dev.detach_kernel_driver(n)
        except usb.core.USBError as e:
            raise UsbError(f"could not detach the kernel driver from interface {n}: {e}")


def _hint(e) -> str:
    s = str(e).lower()
    if "access" in s or "permission" in s or getattr(e, "errno", None) == 13:
        if sys.platform.startswith("linux"):
            return " (run with sudo, or add a udev rule for the dongle's USB vendor ID)"
        if sys.platform == "win32":
            return " (install the WinUSB driver for this device with Zadig)"
        return " (try sudo)"
    if "not supported" in s and sys.platform == "win32":
        return " (install the WinUSB driver for this device with Zadig)"
    return ""
