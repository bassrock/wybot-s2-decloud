# Robot ESP32-C3: no-open routes to ESPHome

Static RE only. Nothing was published, flashed or sent to any device or WyBot server while
writing this.

Images:
- **BASIC** = `IOT_BASIC_C3MINI_H0_2025_05_28_V2.2.20.bin` (catalog productModel `C1`, hw 0.127.0,
  app desc `IOT_main` / `2.2.17-37-g856b397`, built May 28 2025). This is the **primary target**: the
  best candidate for the robot's own C3 (see section 0).
- **DS20** = `IOT_DS20_C3MINI_H0_2025_06_09_V2.2.20.bin` (the dock's C3; same codebase, built
  `2.2.17-39-g5880d4e-dirty`, Jun 9 2025). It is used here only as the dock-side counterpart.

Tooling:
- Segment dumps: `wybot_firmware/c3seg_basic/` (new; `segments.tsv` has the load map. drom
  0x3c110020, dram 0x3fc94200, iram0 0x40380000, **iram1 0x40389c74**, irom 0x42000020).
- Ghidra decompile: `wybot_firmware/decomp/iot_basic_c3.c` (headless, `AddC3Blocks` with
  `C3SEG=c3seg_basic` and the iram1 base above).
- gp = 0x3fc94a00. The global context pointer is `G = *(0x3fc9c8d4)` in BASIC
  (`*(0x3fc9cb1c)` in DS20).
- **Address gotcha, explained:** `c3seg/drom.bin` (DS20) begins with the 8-byte segment header, so
  everything mapped from it is 8 high. That is the old "objdump prints 8 low" rule. The new
  `c3seg_basic/drom.bin` has no header, so BASIC addresses below are exact as printed.

Confidence: **[H]** read directly from code/data, **[M]** strong inference, **[L]** guess.
Each finding is tagged with the image it comes from: `(B)` BASIC, `(D)` DS20, `(B+D)` both.

---

## 0. Which image is on the robot

Evidence for BASIC (or a close BASIC-family build), not DS20:
- The DS20 image hard-codes its cloud id as hex(`"DS20--"`) + BT MAC (D, `FUN_4200bd42`) [H]. The
  robot under that id (`445332302d2dccba97932a96`) was silent in every scoped capture.
- BASIC builds its BLE name as `G+0x7c` (model) + `"-"` + BT MAC (B, `0x4200b62c`, `0x42006380`). The
  model comes from the robot MCU: first the hw-major table (`FUN_4200f2a2`), and when the value is
  unknown (our hw 42), from the MCU's `0x24 [01]"<model>"` reply (B, `FUN_4200619e`). The result is
  `WYS2P-CCBA97932A96`, exactly what the robot advertises [M]. Note that DS20 would produce the same
  name, so the name alone doesn't decide it.
- BASIC has a robot model table and no dock robot-sync code. DS20 has the reverse.

**Live discriminator (read-only):** send BLE `0x01 [7f]` to the robot (EE01). In BASIC the C3
answers this itself (B, `FUN_42008904`) with `[7f][00][7f][00][02][02][14]...`, meaning hw 0.127.0
and sw 2.2.20. DS20 would report hw 5.127.0. A different value means a third build. Re-check section
4 before writing anything.

---

## 1. Role

- **There is no runtime role switch** (B+D) [H]. No NVS key, sys_data field or board-type check
  selects "gateway" or "node". The dock and the robot run different builds of one codebase:
  - DS20: id = `DS20--`+BTMAC (hard-coded). It adds the robot-sync loops (pushes `0x2a/0x2b/0x1d` to
    the robot when the robot-present bit is set), the `api/docker/` endpoint, and the
    `bind/docSta/devSta` REST fields.
  - BASIC: id = the **robot MCU's 12-byte UID as 24 lowercase hex chars**. It is learned from the
    MCU's `0x01` reply for board type 1 (19-byte payload; B, `FUN_4200bbc0` / `FUN_4200bbe0`),
    written to `G+0`, persisted to `sys_data` (`FUN_42012862`) and flagged at `G+0x20`. Before that it
    defaults to `"factory"+"-"+BTMAC` (B, `0x4200b200`). The model is persisted at sys_data
    +0x22.
- BASIC sys_data record (`FUN_42012340` / `FUN_4201251c`) [H]: +0x00 id(32), +0x20 id-valid, +0x21,
  +0x22 model(8), +0x2a wifi-provisioned, +0x2b token(256), +0x12b token-valid, +0x12c group id(64,
  default `GP_ID_WYBOT`, set by BLE `0x10`), +0x16c, +0x16d SSID(34), +0x18f password(64), +0x1cf
  tz(12), +0x1db lat(12).
- **Behavior after Wi-Fi + IP (BASIC)** [H]:
  1. SNTP: `time.apple.com`, `time1.apple.com`, `time2.cloud.tencent.com`.
  2. MQTT: `app_main` already started the client at boot (`0x42005e2a` -> `FUN_42011aa6`). On
     `MQTT_EVENT_CONNECTED` it subscribes its 6 topics **only once `G+0x2c2` (got-IP) is set**
     (`FUN_42012154`). This does **not** depend on the HTTPS login.
  3. Login: POST `https://api.wybotpool.com/api/device/login`, retried every 60 s until a token is
     stored (`FUN_420063fe`).
  4. Timezone: GET `.../api/device/timezone/` with header `token <t>`, only once logged in, id-valid
     and MQTT up (`FUN_420090fc`).
- If never provisioned (`G+0xa2 == 0`, e.g. after a factory reset) the STA config defaults to
  **SSID `winnygoap`, password `winnygoap`** (B, `FUN_42009e76`) [H]. That is a factory-test AP.

## 2. LAN link

- **No local server, discovery or peer link in either image** (B+D) [H for absence]. There's no
  `esp_http_server` component (only the `ESP_ERR_HTTPD_*` names from the generic esp_err table), no
  mDNS, no UDP broadcast, no listen/accept users. The only sockets are esp-mqtt, esp_http_client
  (login, timezone, OTA download) and SNTP. **The robot C3 never talks to the dock C3 over IP.**
- **`0x1D`** (6 bytes = u32 LE + u16 LE) [H for flow, L for meaning]:
  - D: it arrives from the phone over BLE `0x1d` (`FUN_42009158`). The C3 stores it at
    `G+0xa40/0xa44`, persists it to sys_data (`FUN_4201532c`), echoes it on BLE and pushes it to the
    robot over UART.
  - B: it is accepted only from BLE (`FUN_42008fd6`, stored at `G+0x9b0/0x9b4`) and **never read**
    afterwards.
  - It is not an IPv4+port, because no socket code consumes it, and it is not a MAC. The BLE captures
    show `0x1c`/`0x1d` frames carrying `[01][yy][mm][dd][hh][mi][ss][wd]` time data, so a time or
    timezone value is the most likely meaning [L].
- **Dock-pushed Wi-Fi credentials are ignored by BASIC** [H]. The BASIC UART RX mapper
  (`FUN_4201306e`) sends `0x2a/0x2b/0x1d` from the MCU to class 0x11 (transparent upstream
  forwarding). Wi-Fi is applied only from BLE (`FUN_42013a12` -> class 0x12 -> `FUN_4200a604`, source
  3). From UART, class 0x12 handles only `0x2f`.

## 3. Cloud path (BASIC)

- **MQTT** [H]. The static config is in DRAM at `0x3fc946c8` (gp-0x338):
  - URI `mqtt://mqtt.wybotpool.com`, port 1883, every TLS/verification field zero, so **no TLS**.
  - user `wyindustry` + shared password (hard-coded).
  - keepalive 30 s.
  - client_id = `G` when `G+0x20` is set, otherwise the esp-mqtt default (`ESP32_%02x%02X%02X`).
  - LWT on `/will/<id>`.
  - The URI is **hard-coded, not taken from the login response**.
  - Reconnect interval (BEFORE_CONNECT): 10 s normally, 60 s without IP, **10 min after a UART
    `0x2f`, 20 min after a BLE `0x2f`** (provisioning windows).
- **Login** (`FUN_4200fe6c` body, `FUN_4200ff90` parse) [H]:
  - Request: `{"deviceId":<G>,"auth":md5hex("winny"+last 12 chars of G)}`.
  - Success requires `code==200`, `reason`, `message`, `metadata.token`. The token goes to `G+0xa3`
    and sys_data.
  - TLS: the request descriptor (`0x3fc94518`, flag at +0x1c = 1) makes the HTTP task set
    `crt_bundle_attach = esp_crt_bundle_attach` (`0x420716ce`, full Mozilla bundle at
    `0x3c12d8b5..0x3c13d2ee`). skip_cert_common_name_check stays 0. **The server certificate is
    verified and a fake login server cannot pass it** [H]. That doesn't matter, because the token
    only gates the timezone call: **MQTT and OTA never need a login.**
- **Every host and URL in BASIC:** `api.wybotpool.com:443` (`/api/device/login`,
  `/api/device/timezone/`), `mqtt.wybotpool.com:1883`, the three SNTP hosts above, and the OTA URL
  taken from the offer. DS20 adds `https://api.wybotpool.com/api/docker/`.
- **Why the robot "never shows up"** [M]:
  - Every probe used MAC-derived ids (`DS20--ccba97932a96` or a MAC filter). BASIC's id is the
    **robot MCU UID hex**, or `factory-CCBA97932A96` (uppercase) if the UID was never read.
  - Nothing in the code keeps it off the broker once it has an IP, so it has probably been connected
    under the UID id all along.
  - Secondary: right after the BLE provisioning attempts on 11-09 the reconnect interval was 20 min,
    which would explain silence in short windows.

## 4. OTA paths for the C3 itself

- **BLE self-OTA exists in BASIC** (board `0x7f`; also in DS20 per `re-c3-ota-relay.md` 4.3) [H].
  This corrects the 11-09 note "no BLE OTA", which was based on strings only.
  - The BLE mapper `FUN_42013a12` routes cmds `0x01, 0x0a..0x0e` with `data[0]==0x7f` to class 10.
    It is handled from the main loop (`FUN_42008e10` -> `FUN_42008d80`/`FUN_42008ca4`) whenever no
    cloud OTA apply is in progress (`G+0x897==0`).
  - Frames are the normal `AA 55 00 cmd lenLE16 payload sum8`, written to EE01. Replies are notified
    on FF01.

  | cmd | payload | C3 action | reply |
  |---|---|---|---|
  | `0x01` | `[7f]` | report itself | 19 B info (hw 0.127.0, sw 2.2.20) |
  | `0x0A` | `[7f][len u32]` | `esp_ota_get_next_update_partition`, opens `ota_N`, requires `len < 0x180000`, **erases the whole 1.5 MB slot** (`FUN_42008a20`) | `[7f][00 ok / 04 fail]`, then a 5-byte `[7f]...` |
  | `0x0B` | `[7f][off u32][data <=512 B]` | writes at `off` if that region is blank (0xFF); an identical resend is OK (`FUN_42008b86`) | `[7f][00 ok / 01 fail]` |
  | `0x0C` | `[7f]` | status | `[7f][05]` |
  | `0x0D` | `[7f]` | **no MD5/CRC check** | `[7f][03]` |
  | `0x0E` | `[7f]` | replies twice, `esp_ota_set_boot_partition` (runs `esp_image_verify`: magic, appended SHA256, chip rev), 2 s delay, `esp_restart` | `[7f]` x2 |

  - If the image fails verification, the boot partition doesn't change and it reboots into stock.
  - There is no authentication on BLE.
- **MQTT offer path (cloud or local broker), the same mechanism already proven on the dock** [H]:
  - Topic `/device/OTA/reply_all_firmware_info/<id>` -> subtype 4 -> `FUN_420104e6`.
  - Payload: `{"firmware":[{boardID:"iot", productModel, chipType, softwareVer > "2.2.20",
    hardwareVer "0.127.0" (must equal installed), url (<=128), MD5 (32 hex), manual:0}]}`.
  - `manual:0` skips the permission handshake (`recv_start_update {"permission":1}` sets
    `G+0x8a6`).
  - Download: `FUN_42007114` + task `FUN_42007618`. It writes raw into the next `ota_N` (slot
    0x180000 at 0x10000 / 0x190000), checks MD5, then calls `esp_ota_set_boot_partition` + restart.
  - The esp_http_client config uses only `cert_pem` = the **Espressif example CA** (CN "ESP", the one
    in esp-idf examples) and no bundle, so **plain `http://` URLs are accepted** [H].
  - No unsolicited-offer guard was found. The offer is parsed whenever it arrives [H].
- **UART:** the MCU cannot trigger a C3 self-update. UART `0x0a..0x0e` go to the MCU-relay/forward
  classes (`FUN_4201306e`) [H]. There's no URL-carrying opcode on UART or BLE.
- **Dock -> robot:** no iot relay. The dock's relay flashes only the robot's GD32 (board 1).

## 5. Ranked no-open routes

### #1 BLE self-OTA (`0x0A..0x0E [7f]`). No network, no cloud, no TLS.
- **Prerequisites:**
  - Robot out of the water, on the charger, within BLE range (it advertises `WYS2P-...` with EE01).
  - A client that handles reassembly, ack per chunk, 256 B chunks (must be <= 512) and a 3 s
    inter-fragment timeout.
  - An ESPHome `firmware.ota.bin` under 1.5 MB (about 0.9 MB today). It must carry the right Wi-Fi
    creds plus a fallback AP, keep `boot_other_slot`, and drive no GPIO in stage 1.
- **Read-only confirmation first:** `0x01 [7f]` (image identity) and `0x0C [7f]` (expect
  `[7f][05]`).
- **Brick risk:**
  - `0x0A` only erases the *inactive* slot (harmless to the running stock image).
  - A bad or failed transfer leaves boot unchanged.
  - The real risk is an image that verifies and boots but then can't be reached. The stock bootloader
    likely has no rollback, so the stock image stays in the other slot but is reachable only from our
    image. Mitigation: the same bench-validated stage-1 image used on the dock.
- **Needs live confirmation:**
  - The reply bytes.
  - The CCCD/notify setup on this unit (FF01 handle 0x0029, EE01 handle 0x002d).
  - That BLE stays up for a ~3-4 minute transfer.

### #2 Local MQTT takeover via DNS. Fully off the vendor's infrastructure.
- **Prerequisites:**
  - Learn the id read-only: `0x01 [01]` over BLE is passed through to the robot MCU and returns the
    UID. id = 24 lowercase hex chars.
  - Override DNS for `mqtt.wybotpool.com` only, for the robot's IP (UDM/AdGuard), pointing at a local
    broker on :1883 that accepts `wyindustry`/any password and any client id.
  - Leave `api.wybotpool.com` alone. **No fake login server is needed, and none could pass TLS**
    (cert bundle). Login failing is harmless.
  - Publish the offer above with an `http://<lan>/firmware.ota.bin` URL and `manual:0`.
- **Bonus:** this also gives fully local telemetry and control of the stock firmware
  (`send_transparent_data` / `recv_transparent_cmd_data`).
- **Brick risk:** the same as #1 after download. It adds the MD5 gate, which is safer.
- **Needs live confirmation:** that the robot does fresh DNS lookups (reconnect re-resolves), and the
  real id.

### #3 The same offer on WyBot's real broker (exactly the dock recipe, `scripts/ota_arm.py`).
- **Prerequisites:** the UID id, plus a scoped subscribe to the exact `/will/<id>` to confirm the
  robot is online.
- **Downsides:** it means publishing on vendor infrastructure with the shared credential, and it
  depends on the vendor broker staying up.

### Dead or not recommended
- **(b) Dock-relayed:** BASIC ignores UART Wi-Fi/OTA, and the dock relays only GD32 images [H].
- **Fake-login cloudcutter:** blocked by the cert bundle, and unnecessary.
- **Factory reset (`0x46 [7f]`)** to force the `winnygoap` SSID: it works in principle [H], but it
  erases sys_data/NVS (id, model, group binding) for no gain.

## Open items (live)
1. `0x01 [7f]` reply: settles whether the robot runs BASIC 2.2.20.
2. `0x01 [01]` reply: gives the robot UID, and so its cloud id.
3. Exact `/will/<uid>` retained value on the broker (passive, exact topic only).
4. Before any `0x0A`: bench-run the whole BLE OTA sequence against a spare C3 flashed with stock
   BASIC (`c3seg_basic`), to validate the client and the reply formats with zero risk to the robot.

## Live confirmation on the DOCK C3 (stock DS20 2.2.20), 2026-11-28, read-only
Over the dock's BLE (write EE01, notify FF01), only cmds 0x01/0x0C sent:
| tx | reply | meaning |
|---|---|---|
| `aa55000101007f80` (0x01 [7f]) | `aa5500011300 7f 05 7f 00 02 02 14 "DS20--3c8427565a1a" 32` | C3 self-info: hw 5.127.0, sw 2.2.20, cloud id |
| `aa55000c01007f8b` (0x0C [7f]) | `aa55000c0200 7f 05 91` | **self-OTA status = 05 (ready)**, exactly as predicted |
| `aa550001010009 0a` (0x01 [09]) | `...0001 1300 09 00 0c 01 01 06 06 <uid> ..` | upper MCU: hw 0.12.1, sw 1.6.6 + UID (passed through) |
Each non-DP command is also acked with cmd 0x1C `00`.
=> The unauthenticated BLE self-OTA mapper is live on stock firmware. This also means the DOCK could be
re-de-clouded over BLE alone (no MQTT forge needed). Robot confirmation (`0x01 [7f]` should report hw 0.127.0)
still needs the robot awake and in BLE range.

## Live robot read, 2026-11-28 14:40 (read-only, robot out of water, on charger)

Mac BLE straight to `WYS2P-...` (RSSI about -92, EE01 present, so the real robot and not a relay).

| Probe | Reply payload | Meaning |
|---|---|---|
| `0x01 [7f]` | `7f 07 7f 00 02 02 13` + empty name | robot C3 is **hw 7.127.0, sw 2.2.19**. NOT BASIC (0.127.0) and NOT DS20 (5.127.0): a third build that is in no catalog we have seen |
| `0x0C [7f]` | `7f 05` | self-OTA handler present and ready, same as the dock |
| `0x01 [01]` | `01 2a 0d 02 01 07 16` + 12 B UID | robot GD32 hw 42.13.2, sw 1.7.22 (the decompiled image is the one installed) |
| `0x13` | `7f 01 01 01 02 01 03 01` | version table |

Consequences:
- The BLE self-OTA route still stands (handler answers identically), but the opcode semantics were derived from the BASIC and DS20 builds. Before a real flash, confirm the 2.2.19 partition layout another way (bench on the spare C3 first, keep the stage-1 image under 1.5 MB, and expect esp_image_verify to be the only gate).
- The MQTT forged-offer route must use hardwareVer `7.127.0`, not `0.127.0`.

DP sweep (cmd 0x09, DP 0..255), notable values:
- **DP13 = 0x00002080**, DP68 = `80200000 80000008 80000008 80000008`.
  - 0x694 b7: DP38 sensor value == 0 for more than 10 s.
  - 0x695 b5: storage read failed.
- **DP38 = 0, DP39 (max) = 0, DP40 (min) = 20000**: the USART1 5A sensor has never produced an in-range (5000 to 20000) value since boot. 0x694 b6 is clear, so frames do arrive, they just carry 0. DP65/66 baselines = 10452 show it worked at some earlier water edge. Leading suspect for erratic cleaning and water-entry/dock logic.
- DP50 = `01 16`: charging, 22 % (dock had reported 16 % earlier).
- DP60/61/62 = -468 / 379 / -5, DP87-89 = 0 (motors idle), DP32-37 IMU alive (z about 17064, about 1 g), so 0x694 b4 clear.
- DP59 = 87 does not fit the "battery mV" reading; DP111 = 25098 looks like a pack voltage (25.1 V). DP59 label needs revisiting.
