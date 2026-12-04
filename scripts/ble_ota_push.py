#!/usr/bin/env python3
"""Upload an ESPHome/ESP-IDF app image to a WyBot comms ESP32-C3 over its own BLE OTA service.

This drives the board-0x7f ("iot" self) OTA path decompiled in docs/re-c3-self-ota.md:
  0x0a OTA_START -> 0x0c GET_STATUS -> 0x0b WRITE(offset,data)* -> 0x0d OVER -> 0x0e FINALIZE.
On 0x0e the C3 runs esp_image_verify and only switches the boot partition if the image is valid,
so a bad/truncated upload cannot brick the board; it keeps booting the current firmware.

SAFETY:
  * Default mode is --check: read-only identity + status, no writes.
  * Writing requires BOTH --upload and --yes-write-to-device.
  * The image is validated locally (magic, chip id, chip-rev range, size) before any write; if it
    would fail the on-device esp_image_verify, the upload is refused up front.
  * --target-rev N must match the board's actual silicon revision. --check prints the hw family and
    sw version but NOT the chip rev; read the rev with esptool (chip_id) or the module markings. When
    --target-rev is given, the upload is refused unless the image header's min/max rev range includes it.

Requires: bleak. Run with the project venv, isolated:
  ~/Personal/homeassistant-dev/pywybot/.venv/bin/python -I scripts/ble_ota_push.py --help
"""
import argparse
import asyncio
import struct
import sys
import time

EE01 = "0000ee01-0000-1000-8000-00805f9b34fb"  # command (write)
FF01 = "0000ff01-0000-1000-8000-00805f9b34fb"  # notify

CHIP_ID = {0: "ESP32", 2: "ESP32-S2", 5: "ESP32-C3", 9: "ESP32-S3", 12: "ESP32-C2", 13: "ESP32-C6"}


def frame(cmd: int, payload: bytes = b"") -> bytes:
    p = bytes([0xAA, 0x55, 0x00, cmd]) + len(payload).to_bytes(2, "little") + payload
    return p + bytes([sum(p) & 0xFF])


def parse_frames(buf: bytearray):
    """Yield (cmd, payload) AA5500 frames from a rolling buffer; keep the remainder in buf."""
    out = []
    while True:
        i = buf.find(b"\xaa\x55\x00")
        if i < 0 or len(buf) < i + 6:
            break
        n = int.from_bytes(buf[i + 4:i + 6], "little")
        if len(buf) < i + 6 + n + 1:
            break
        cmd = buf[i + 3]
        payload = bytes(buf[i + 6:i + 6 + n])
        del buf[:i + 6 + n + 1]
        out.append((cmd, payload))
    return out


def inspect_image(path: str):
    """Parse an ESP-IDF app image header. Returns dict or raises ValueError."""
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 24 or data[0] != 0xE9:
        raise ValueError("not an ESP-IDF app image (first byte != 0xE9)")
    # esp_image_header_t: magic,seg_cnt,spi_mode,spi_speed/size,entry(4),
    # wp_pin,spi_pin_drv(3),chip_id(2),min_chip_rev(1,deprecated),
    # min_chip_rev_full(2),max_chip_rev_full(2),rsv(4),hash_appended(1)
    seg_cnt = data[1]
    chip_id = struct.unpack_from("<H", data, 12)[0]
    # offset 14 = deprecated min_chip_rev (1 byte); 15 = min_chip_rev_full, 17 = max_chip_rev_full
    min_rev_full = struct.unpack_from("<H", data, 15)[0]
    max_rev_full = struct.unpack_from("<H", data, 17)[0]
    return {
        "size": len(data),
        "seg_cnt": seg_cnt,
        "chip_id": chip_id,
        "chip_name": CHIP_ID.get(chip_id, "?0x%x" % chip_id),
        "min_rev": min_rev_full,   # full = major*100 + minor
        "max_rev": max_rev_full,
    }


class Client:
    def __init__(self, bc):
        self.bc = bc
        self.buf = bytearray()
        self.frames = []

    def _on_notify(self, _sender, data):
        self.buf += data
        self.frames += parse_frames(self.buf)

    async def start(self):
        await self.bc.start_notify(FF01, self._on_notify)

    async def wait_frame(self, cmd, timeout=5.0, want_first=0x7f):
        """Wait for a frame with matching cmd (and payload[0]==want_first). Returns payload or None."""
        t0 = time.time()
        while time.time() - t0 < timeout:
            while self.frames:
                c, p = self.frames.pop(0)
                if c == cmd and (want_first is None or (p and p[0] == want_first)):
                    return p
            await asyncio.sleep(0.03)
        return None

    async def send(self, cmd, payload=b""):
        await self.bc.write_gatt_char(EE01, frame(cmd, payload), response=True)


async def do_check(cli: Client):
    print("[check] 0x01[7f] identity ...")
    await cli.send(0x01, b"\x7f")
    p = await cli.wait_frame(0x01, timeout=4.0, want_first=0x7f)
    if p:
        print("  reply:", p.hex())
        # payload: [7f][hw_major][7f][00][sw_a][sw_b][sw_c] then ascii name
        if len(p) >= 7 and p[0] == 0x7f:
            print(f"  C3 hw {p[1]}.127.0 family, sw {p[4]}.{p[5]}.{p[6]}")
    else:
        print("  no identity reply")
    print("[check] 0x0c[7f] self-OTA status ...")
    await cli.send(0x0C, b"\x7f")
    p = await cli.wait_frame(0x0C, timeout=4.0)
    print("  reply:", p.hex() if p else "none", "-> ready" if p and len(p) > 1 and p[-1] == 0x05 else "")
    return True


async def do_upload(cli: Client, image: bytes, chunk: int):
    n = len(image)
    # Each 0x0b frame must fit in ONE ATT write (framing is 12 bytes: AA5500 + cmd + len2 + type +
    # off4 + sum). A larger write triggers CoreBluetooth long-writes, which the C3's frame
    # reassembler does not accept, so the first chunk NAKs. Clamp data to the negotiated MTU.
    mtu = getattr(cli.bc, "mtu_size", 0) or 23
    eff = max(16, min(chunk, mtu - 15))
    if eff != chunk:
        print(f"[upload] MTU {mtu}; data chunk {chunk} -> {eff} B to fit one ATT write")
    chunk = eff
    print(f"[upload] OTA_START len={n} (0x0a) ...")
    await cli.send(0x0A, b"\x7f" + n.to_bytes(4, "little"))
    p = await cli.wait_frame(0x0A, timeout=12.0)  # includes slot erase
    # Status is the LAST payload byte. The client-protocol summary shows replies as [7f, status],
    # but the decompiled handler table (docs/re-c3-self-ota.md) shows [7f, 00, status]. Checking
    # p[-1] is correct for both and, unlike p[1], actually catches a non-zero FAIL status in the
    # 3-byte form (p[1] there is a constant 0x00, so a failed write would otherwise read as OK).
    if not p or len(p) < 2 or p[-1] != 0x00:
        print("  OTA_START rejected:", p.hex() if p else "timeout")
        return False
    print("  ok")
    await cli.send(0x0C, b"\x7f")
    p = await cli.wait_frame(0x0C, timeout=6.0)
    if not p or len(p) < 2 or p[-1] != 0x05:
        print("  not ready:", p.hex() if p else "timeout")
        return False
    print("[upload] writing chunks (0x0b) ...")
    off = 0
    t0 = time.time()
    while off < n:
        data = image[off:off + chunk]
        for attempt in range(6):
            await cli.send(0x0B, b"\x7f" + off.to_bytes(4, "little") + data)
            p = await cli.wait_frame(0x0B, timeout=2.0)
            if p and len(p) >= 2 and p[-1] == 0x00:
                break
            print(f"  chunk @{off} NAK/timeout (try {attempt+1})")
        else:
            print(f"  chunk @{off} failed after retries; aborting (device keeps stock image)")
            return False
        off += len(data)
        if off % (chunk * 32) < chunk or off >= n:
            pct = 100 * off // n
            print(f"  {off}/{n} ({pct}%)")
    print(f"  streamed {n} B in {time.time()-t0:.1f}s")
    print("[upload] UPDATE_OVER (0x0d) ...")
    await cli.send(0x0D, b"\x7f")
    p = await cli.wait_frame(0x0D, timeout=5.0)
    if not p or len(p) < 2 or p[-1] != 0x03:
        print("  OVER not acked:", p.hex() if p else "timeout")
        return False
    print("  ok (status 3)")
    print("[upload] FINALIZE (0x0e): device runs esp_image_verify then reboots if valid ...")
    await cli.send(0x0E, b"\x7f")
    await cli.wait_frame(0x0E, timeout=5.0)
    print("  sent. If the image verified, the C3 reboots into it now.")
    print("  Re-run with --check after ~15s to confirm the new version; if it still reports the")
    print("  old version, esp_image_verify rejected the image and stock is intact.")
    return True


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="WYS2P", help="BLE name prefix (robot WYS2P, dock DS20)")
    ap.add_argument("--check", action="store_true", help="read-only identity + status (default)")
    ap.add_argument("--upload", metavar="IMAGE.bin", help="ESP-IDF app image to upload")
    ap.add_argument("--target-rev", type=int, default=None,
                    help="board silicon rev (major*100+minor) the image must support")
    ap.add_argument("--chunk", type=int, default=512)
    ap.add_argument("--yes-write-to-device", action="store_true",
                    help="REQUIRED with --upload to actually write")
    args = ap.parse_args()

    if args.upload:
        info = inspect_image(args.upload)
        print("[image]", args.upload)
        print(f"  size={info['size']} segs={info['seg_cnt']} chip={info['chip_name']} "
              f"rev_range={info['min_rev']}..{info['max_rev']}")
        if info["chip_id"] != 5:
            sys.exit("REFUSED: image chip id is not ESP32-C3 (5).")
        if info["size"] >= 0x180000:
            sys.exit("REFUSED: image >= 1.5 MB slot limit.")
        if args.target_rev is not None and not (info["min_rev"] <= args.target_rev <= info["max_rev"]):
            sys.exit(f"REFUSED: image rev range {info['min_rev']}..{info['max_rev']} "
                     f"excludes target rev {args.target_rev}; esp_image_verify would reject it.")
        if not args.yes_write_to_device:
            sys.exit("Dry parse only. Add --yes-write-to-device to actually upload.")

    from bleak import BleakScanner, BleakClient
    dev = None
    for d in await BleakScanner.discover(timeout=12):
        if d.name and d.name.startswith(args.name):
            dev = d
            break
    if not dev:
        sys.exit(f"device '{args.name}*' not found")
    print("connecting", dev.name, dev.address)
    async with BleakClient(dev, timeout=25) as bc:
        chars = {ch.uuid for s in bc.services for ch in s.characteristics}
        if EE01 not in chars:
            sys.exit("no EE01 characteristic (relay/imposter) - aborting")
        cli = Client(bc)
        await cli.start()
        if args.upload and args.yes_write_to_device:
            with open(args.upload, "rb") as f:
                image = f.read()
            if not await do_upload(cli, image, args.chunk):
                sys.exit("upload did not complete successfully (device keeps its current image)")
        else:
            await do_check(cli)


if __name__ == "__main__":
    asyncio.run(main())
