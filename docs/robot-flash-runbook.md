# Robot comms-C3 flash runbook (de-cloud, no teardown)

Goal: replace the robot ESP32-C3's stock cloud firmware with our ESPHome firmware over the
unauthenticated BLE self-OTA, without opening the sealed robot. Written to be run WITH Daniel; no
step here writes to the robot until the explicit `--yes-write-to-device` call in step 4.

## Why this is low risk
The self-OTA finalize (0x0e) calls esp_ota_set_boot_partition, which runs esp_image_verify first and
refuses to switch the boot slot on an invalid image (docs/re-c3-self-ota.md). There is no secure
boot, no anti-rollback and no MD5. So:
- A corrupt/truncated/incompatible upload leaves the robot booting its current stock firmware.
- The ONLY genuinely irreversible step is the first successful flash (stage-1). After that, every
  update is ESPHome OTA. There is no app-rollback net: the robot's stock bootloader has no rollback
  support, so a valid-but-wrong image is not auto-reverted. The only net is ESPHome safe mode (10
  failed boots), which needs the app to boot far enough to start its fallback AP.
Residual risk is a VALID image that boots but misbehaves. Stage-1 is connectivity-only (drives no
GPIO) and is validated on a spare first, which drives that near zero.

## Artifacts
- Stage-1 (first flash, connectivity only): build `esphome/wybot-robot.yaml`
  -> `.esphome/build/wybot-robot/build/wybot-robot.bin` (raw 0xE9 app image, ~890 KB).
- Stage-2 (functional bridge): build `esphome/wybot-robot-bridge.yaml` -> same path, ~924 KB.
  (Both use node name `wybot-robot`, so they share the build dir and the same OTA identity; rebuild
  whichever you intend to ship right before you ship it.)
- Uploader: `scripts/ble_ota_push.py` (bleak). Default mode is read-only.

Image constraints (all met by our build, verified with esptool): chip id 5, min chip rev v0.0,
secure_version 0, unsigned, < 0x180000 bytes. The uploader re-checks these before any write.

## Step 0 - read-only identity (safe, repeatable)
    python -I scripts/ble_ota_push.py --name WYS2P --check
Expect: `C3 hw 7.127.0 ... sw 2.2.19` and `7f05 -> ready`. Confirms the real robot (EE01 present)
and that the self-OTA handler answers.

## Step 1 - bench-validate stage-1 on a spare ESP32-C3-MINI-1 (USB)
    cd esphome && uvx esphome run wybot-robot.yaml        # pick the USB port
Confirm the spare boots, joins WiFi and appears in ESPHome/HA. Our image has max chip rev v1.99, so
it runs on the newer-revision spare that rejected the stock image. Do NOT skip this: it is the only
pre-flight that proves the exact binary boots.

## Step 2 - stage robot on the charger, in BLE range of the Mac
Robot out of the water, seated, awake. Re-run Step 0 and confirm RSSI is workable (move the Mac
closer if it is near -92). A dropped BLE link mid-upload is safe (resume from Step 3), but closer is
faster.

## Step 3 - dry pre-flight of the real image (no write)
    python -I scripts/ble_ota_push.py --upload esphome/.esphome/build/wybot-robot/build/wybot-robot.bin --target-rev 3
Expect `rev_range=0..199 ... Dry parse only`. Any `REFUSED` line here means do not proceed.

## Step 4 - flash the robot (the first irreversible step; Daniel's explicit go only)
    python -I scripts/ble_ota_push.py --name WYS2P \
        --upload esphome/.esphome/build/wybot-robot/build/wybot-robot.bin \
        --target-rev 3 --yes-write-to-device
Streams ~890 KB in MTU-minus-15 byte chunks (497 bytes at MTU 512), a few minutes over BLE, then
0x0d/0x0e. The C3 verifies and reboots into our image.

## Step 5 - confirm takeover
- Re-run Step 0: if it still reports sw 2.2.19, esp_image_verify rejected the image and stock is
  intact (investigate, do not retry blindly).
- If it took, the stock BLE service is gone; the robot C3 now joins WiFi as `wybot-robot` and shows
  up in ESPHome/HA. From here, flash stage-2 over ESPHome OTA (reversible):
    cd esphome && uvx esphome run wybot-robot-bridge.yaml   # OTA to wybot-robot

## Rollback / recovery
- Before stage-1 takeover: nothing to roll back; a failed upload keeps stock.
- After takeover: ESPHome OTA handles stage-2 updates, but there is no rollback net (the stock
  bootloader has no anti-rollback), so a valid-but-wrong image is not auto-reverted; the only net is
  ESPHome safe mode (10 failed boots), which needs the app to boot far enough to start its fallback AP.
  A hard brick would need opening the robot for a UART/USB reflash, which is why stage-1 is minimal
  and bench-validated.
