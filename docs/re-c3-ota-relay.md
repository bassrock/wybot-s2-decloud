# C3 "iot" image: downstream OTA relay, robot path, opcode tables

Static RE of `IOT_DS20_C3MINI_H0_2025_06_09_V2.2.20.bin` (ESP-IDF 5.1.2, RISC-V). Raw Ghidra
import plus `riscv32-esp-elf-objdump` on the `c3seg/` dumps. Nothing was published, flashed or
sent to any device. Function names are Ghidra `FUN_ram_<addr>`; global context struct is
`G = *(0x3fc9cb1c)` ("deviceId" struct in older notes); per-board struct `B(i) = G + i*0xc0`
(fields below are given as `+off` from `G`, e.g. `+0x300` = type byte of slot 0).

Confidence tags: **[H]** read directly from code, **[M]** strong inference, **[L]** guess.

String-address gotcha (re-confirmed): objdump prints DROM refs 8 bytes low; Ghidra raw import has
the same shift, so its inline string literals are the tail of the *previous* string (e.g. Ghidra
shows `"12:45"` where the real ref is `"power"`). All strings below are the true ones.

---

## 1. Board model

### Board-type IDs (byte at `B(i)+0x300`) [H]
`FUN_4200ff50` (type -> name) / `FUN_42010000` (name -> type):

| type | boardID string | what it is on a DS20 system |
|---|---|---|
| `0x00` | `power` | (not on DS20) |
| `0x01` | `robot` | robot GD32 motor MCU (`WYBOT_S2P_main`) |
| `0x02` | `led` | (not on DS20) |
| `0x03` | `sonar_robot` | (not on DS20) |
| `0x04` | `sonar_station` | dock lower MCU (`DS20_Lower_MCU`) |
| `0x0b` | `PH` | (F1/skimmer family) |
| `0x7f` | `iot` | this ESP32-C3 |
| `0xff` | `none` | empty slot |
| other | `"%d"` | printed as a number, so **boardID `"9"` = type 9 = dock upper MCU** (`DS20_Upper_MCU`) |

### Board slots [H/M]
- 8 slots, stride `0xc0`, type at `+0x300`. Index lookup by type: `FUN_4200ca20`.
- Slot 0 = iot. Slots 2..7 are filled from the MCU's answer to UART cmd `0x13` (board list, parser
  `FUN_4200c2fa`: payload = pairs `[type][x]`, up to 6 pairs). Slot 1 is pre-seeded and is the
  robot **[M]** (matches the `iot, robot, sonar_station, 9` order the dock reports over MQTT, and
  `FUN_42015498` queries `GET_PRODUCT_INFO(type=1)` whenever the robot-present bit is set).
- Installed versions come from the UART cmd `0x01` reply (parser `FUN_4200c448`, needs plen 19):
  `[type][hwA][hwB][hwC][swA][swB][swC][uid 12 bytes]`, stored as `+0x304 hwA, +0x305 hwB,
  +0x309 hwC, +0x306/7/8 swA/B/C` (exactly the bytes the offer guard `FUN_4200704a` compares).
  For type 1 (robot) the 12-byte UID is also saved as a hex string at `G+0x919`.

---

## 2. Downstream (non-iot) OTA relay  (Goal 1)

### 2.1 Where the image goes
- Orchestrator `FUN_4200869a` (state `G+0x904`), download `FUN_42007486` + task `FUN_4200796a`.
- For a non-iot board the HTTP download is written raw (4-byte prefix included) into the **data
  partition labelled `firmware_1`** (`esp_partition_find_first(DATA, ANY, "firmware_1")`, label
  built as `"%s1"` + `"firmware_"`). Max size **0x40000 (256 KiB)**; iot instead goes to `ota_<n>`
  (limit 0x1d0000). [H]
- After download the C3 MD5s the partition contents and compares with the offer's `md5`
  (`FUN_420078dc`, stored at `B+0x39f`). The md5 is over the whole file **including** the 4-byte
  prefix (matches the CDN md5s, e.g. robot `d9d09af3...`). [H]
- **4-byte prefix** = `u32 LE` payload length, excluding itself. Verified on all three GD32 files
  (robot 122554 = 4 + 122550, lower 45918 = 4 + 45914, upper 45114 = 4 + 45110). The relay reads
  it from partition offset 0 as the total and streams bytes from offset 4. No trailing CRC. [H]

### 2.2 Transport: plain AA55 frames on UART0 to the dock MCU [H]
Every relay command goes through `FUN_42014748(class=0xb, cmd, payload, len)` -> serial queue
`0x3fc9cb34` -> "com" task -> `FUN_42013c24`, with framing selector 0, i.e. the normal
`AA 55 00 | cmd | len LE16 | payload | sum8` frame on UART0 (GPIO21/20, 115200). **The first
payload byte of every relay command is the target board TYPE** (1 robot, 4 sonar_station,
9 upper). The C3 never addresses the robot or the lower MCU directly; the MCU on UART0 routes by
that byte. The opcode names come from the vendor's own string table (`FUN_420072e8`,
`PROTOCOL_BLT_*`).

| cmd | name (vendor string) | C3 -> MCU payload | expected MCU reply (same cmd) |
|---|---|---|---|
| `0x01` | `GET_PRODUCT_INFO` | `[type]` | 19 B version/UID block (see 1) |
| `0x0a` | `OTA_START` | `[type][total_len u32 LE]` | `[type][status]`, **status 0 = ok** |
| `0x0c` | `OTA_GET_STATUS` | `[type]` | `[type][status]`, **need status 5** (ready) |
| `0x0b` | `OTA_TRANS_PACKAEG` (sic) | `[type][offset u32 LE][data <=128 B]` | `[type][status]` or `[type][status][offset u32 LE]`; **status 0 = ack**. If the 6-byte form echoes a different offset, status is forced to 2 (treated as NAK) |
| `0x0d` | `OTA_UPDATE_OVER` | `[type]`; **robot (type 1) only: `[1][md5 16 B]`** | `[type][status]`, **need status 3** |
| `0x0e` | `OTA_RESET` | `[type]` | `[type][status]`; non-robot: any reply = ok. Robot: **0x0d = done**, `0x00`/`0x0c` = failed, anything else = still busy (C3 re-sends) |

Reply handler: `FUN_42006708` (cmd 0x0a..0x0e) and `FUN_42006674` (cmd 0x01); both check that
`payload[0]` maps to the board currently being flashed (`FUN_420065a4`).

### 2.3 Relay state machine `FUN_420081ce` (ctx `*(0x3fc9cac0)`, 0x44 bytes) [H]
Started by orchestrator state 4 (`FUN_42007b16` opens `firmware_1`, reads the prefix); ticked from
the main loop (~10 ms loop delay). Each step helper sends once, then polls its reply flag.

| state | action | timeout per try | retry limit -> errCode | progress posted |
|---|---|---|---|---|
| 2 -> 3 | init | | | |
| 3 | `GET_PRODUCT_INFO(type)` | 10 s | 11 timeouts -> `0x72` | 1 |
| 4 | `OTA_START(type,len)` | 10 s | 11 timeouts or 11 non-zero statuses -> `0x73` | 2 |
| 5 | wait | 3 s | | |
| 6 | `OTA_GET_STATUS(type)`, loop until status 5 | 10 s | 11 -> `0x74` | 4 |
| 7 | `OTA_TRANS_PACKET`, chunk = min(128, remaining), next chunk only after ack | **2 s** | 11 timeouts or 31 NAKs -> `0x75` | 4 + 90*offset/len, posted at ~20/30/.../80 % milestones |
| 8 | `OTA_UPDATE_OVER` (robot: +md5), need status 3 | 10 s | 11 -> `0x76` | 96 |
| 9 | `OTA_RESET` (robot: poll until 0x0d) | 10 s | 11 -> `0x77` | 97 |
| 10 | wait | 3 s | | |
| 11 | `GET_PRODUCT_INFO(type)` again (re-read version) | 10 s | 11 -> `0x78` | 99 |
| 0x0d | success -> orchestrator posts 100 | | | |
| 0x0c | failure -> orchestrator posts `post_errcode` | | | |

Other: `0x71` = `firmware_1` partition not found. If low-power mode is active (`G+0xa21` set and
`G+0xa24 == 1`) the machine is short-circuited to "success" (aborts quietly). Throughput is
ack-paced: one 128 B chunk per round trip (a 120 KB robot image is ~960 chunks).

### 2.4 Recipe to replicate a downstream flash from our ESPHome bridge [M]
1. Optional: `0x13` to learn board types; `0x01 [type]` to read the current version.
2. `0x0a [type][len]` with `len` = prefix value (file size - 4). Wait for `[type][00]`.
3. Wait 3 s, then `0x0c [type]` until `[type][05]`.
4. For offset 0..len step 128: `0x0b [type][off LE32][file[4+off : 4+off+n]]`, wait for status 0
   (2 s timeout, resend same chunk on timeout/NAK).
5. `0x0d [type]` (robot: `0x0d [01][md5 of whole .bin]`), wait for status 3.
6. `0x0e [type]`; for the robot keep re-sending until status `0x0d`.
7. Wait 3 s, `0x01 [type]` to confirm the new version.
Unverified on hardware. Risk is real (a GD32 with a half-written app may need SWD); test on the
dock's own MCUs only after a dry run that stops at step 3, and never against the robot first.

### 2.5 The robot (type 1) is different, and why that matters [M/L]
Only for the robot the C3 (a) sends the image md5 with `OTA_UPDATE_OVER` and (b) polls
`OTA_RESET` until the target reports `0x0d`, treating `0x0c`/`0x00` as failure. `0x0c`/`0x0d` are
exactly this C3's own relay-machine fail/success codes, and the intermediate values match its
states 2..11. The most consistent reading: **the robot-side endpoint is the robot's own ESP32-C3
running this same relay code**: it buffers the image in its own `firmware_1`, verifies the md5, then
flashes its GD32 itself, and the dock polls its progress state. [M]. The non-robot boards (4, 9) are
GD32 bootloaders that ack directly [M]. Not yet checked from the GD32 side.

### 2.6 Alternate framings (`A5 ...` and `55 AA 02 ...`) [H for format, M for purpose]
Builders: `FUN_42014f0e` (selector 1) and `FUN_42014be8` (selector 2). RX parsers run in parallel
on the same UART0 byte stream (`FUN_42013cfc`): AA55 `FUN_4201404c`, A5 `FUN_42014d4c`, 55AA02
`FUN_420149ae`.

| framing | wire format | RX accepts | RX goes to |
|---|---|---|---|
| type0 | `AA 55 00 cmd lenLE16 data sum` | any cmd != 0xff | full dispatcher (table 4.1) |
| type1 | `A5 N cmd data[N-1] sum` (N counts cmd+data, 1..0x21) | cmd 0x10..0x15 | class 0xc: forwarded upstream raw |
| type2 | `55 AA 02 cmd lenLE16 data sum` | cmd 0..3 | class 0x10 |

`sum` = 8-bit sum of every preceding byte in all three. **No TX path in this DS20 image selects
selector 1 or 2**: all 14 serial builders hard-code 0. So on a DS20 none of the four boards uses
them; they're shared-codebase framings for other WyBot products/peripherals [M]. One quirk:
`55 AA 02` cmd `0x02 [mode][secs]` sets `G+0xa4c`, which **mutes all AA55 TX** for `secs*1000` ms
(only type2 frames still go out). That looks like a production-jig or bus-handover hook [L].

---

## 3. How the robot reaches the dock  (Goal 2)

**Conclusion [H]: the dock C3 is a BLE peripheral only and talks to everything, robot included,
through the MCU on UART0. There's no BLE central / GATT client role.**
- `iot_ble_init` (`FUN_4200bd42`) registers one GAP callback and two GATTS apps. No
  `gattc_register_callback`, no scan. The GAP callback (`0x4200b4f4`) handles only adv-data/
  scan-rsp-data set, adv start and adv stop (events 0, 1, 6, 17). It has **no SCAN_RESULT
  handling**. The `btc_gattc_*` strings are just Bluedroid library code that got linked in.
- There's no `WYS2P` / `WYS2P-` name-prefix string anywhere in DROM.
- Robot data arrives as ordinary UART0 reports: the MCU's `0x05` DP reports (class 0x11) are
  forwarded unchanged to MQTT `send_transparent_data` and BLE notify. The robot is board type 1
  behind the MCU.
- When the robot-present bit (`*(0x3fc9cbf8)+0x110` bit 1) is set, the C3 runs three "robot
  sync" loops over UART0 (`thunk 0x420064fc` group):
  - `FUN_42015498`: `0x01 [01]` -> robot hw/sw/UID.
  - `FUN_4201598e`: `0x11 []` -> MCU answers `0x11` with 12 bytes (robot id/UID) [M].
  - `FUN_4201579c`: **pushes the dock's Wi-Fi credentials to the robot**: `0x2a <ssid>`, then
    `0x2b <password>`, then `0x1d [u32][u16]` (from `G+0xa40/0xa44`; meaning unknown [L]), 500 ms
    apart, each echoed back by the MCU (`0x2a/0x2b/0x1d`, class 7, which set bits 0/1/2). It retries
    every 30 s until all three are acked. This is how a docked robot's own C3 gets Wi-Fi [M].
- Physical layer between the dock MCU and the robot (contacts, RF or acoustic) can't be seen from
  the C3. That needs the dock_upper/lower GD32 images.

The `0x00FF/0xFF01` and `0x00EE/0xEE01` UUIDs are this C3's **own GATT server**:
- `0xEE01` (app 1, `FUN_4200b684`) is the **command channel**. Writes are reassembled (up to 0x410 B,
  3 s inter-fragment timeout, `FUN_4200c0a6`) into the same `AA 55 00 cmd lenLE data sum` frame,
  then mapped by `FUN_420175f4`.
- `0xFF01` (app 0, `FUN_4200b96c`) is the **notify channel**. Writes there only toggle the CCCD.
  All replies go out as notifications on its handle via `FUN_4200bef0`.
- Device name is built from `"DS20------"` + the MAC. The MQTT id (`445332302d2d` + BT MAC) uses
  the same prefix.

---

## 4. Opcode tables  (Goal 3)

### 4.1 UART0, MCU -> C3 (RX mapper `FUN_42018dba`) [H]
| cmd | class -> handler | meaning |
|---|---|---|
| 0x00 | 8 (dropped) | heartbeat reply (`10 10 00` live) |
| 0x01 | 0xb, or 7 if `data[0]==0x10` | GET_PRODUCT_INFO reply (version + UID) |
| 0x02, 0x03 | 5 (`FUN_42005ece`) | 0x02: ack of the C3's net-status push. 0x03: MCU asks the C3 to reset/re-provision Wi-Fi (C3 sets `+0x2b9`, replies `0x03 []`) [M] |
| 0x04, 0x09 | dropped | echoes of C3 write/query |
| 0x05..0x08, 0x0f, 0x12, others | 0x11 | DP report, transparently forwarded to MQTT + BLE |
| 0x0a..0x0e | 0xb | OTA relay replies (section 2) |
| 0x10, 0x11, 0x1d, 0x2a, 0x2b | 7 | robot-sync replies (section 3) |
| 0x13 | 0xb | board list `[type][x]...` |
| 0x1b, 0x1c | 0xd or 0x11 | time-sync request (C3 answers with `0x1b`/`0x1c`) |
| 0x24 | 6 | keep-alive/permission handshake (C3 sends `0x24 [01]` every 10 s while `G+0x93` set) [M] |
| 0x2f | 0x12 (`FUN_4200aa40`) | MCU button: enter BLE pairing/provisioning (C3 replies `0x2f`, 600 s window) [M] |
| 0x46 | 0xf | factory reset (see 4.3) |
| 0x50 | 0xc | (forwarded) |

### 4.2 UART0, C3 -> MCU builders (`0x42014234..0x42014748`) [H]
`0x01 [type]` product info, `0x02 [a][b]` net/cloud status (every 3 s on change, `FUN_4200605a`),
`0x03 []` reprovision ack, `0x04 dp...` DP write, `0x09 ids...` DP query, `0x0a..0x0e` OTA,
`0x11 []` robot id, `0x13 []` board list (3 s/15 s poll, `FUN_42006c70`), `0x1b [7 B]` time
(`yy-100, mon+1, mday, ...`), `0x1c [8 B]` time+weekday/tz, `0x1d [u32][u16]`, `0x24 [1]`,
`0x2a ssid`, `0x2b pass`, `0x2f []`, `0x46 [type]`.

### 4.3 BLE (`0xEE01` write), app -> C3 (mapper `FUN_420175f4`) [H]
| cmd | class | handling |
|---|---|---|
| 0x01 | 0xb (10 if `data[0]==0x7f`) | GET_PRODUCT_INFO, passthrough to UART; for `0x7f` answered by C3 |
| 0x03 | 0x12 | **apply Wi-Fi**: `esp_wifi_set_config` with stored ssid/pass; reply `0x03 [00 ok / 01 fail]`, then STA connect, 60 s window |
| 0x0a..0x0e | 0xb (10 if board `0x7f`) | **BLE OTA**: for MCU boards it's a transparent passthrough to UART0 (C3 sets a "reply-to-BLE" flag, 20 s timeout each; `0x0a` also pauses the cloud OTA tick via `G+0x911`). For `0x7f` the C3 OTAs itself (class 10) |
| 0x10 | 6 | (handshake, see UART 0x24 group) [L] |
| 0x12 | 0xc | (A5-family passthrough) [L] |
| 0x13 | 0xb | board list, answered by C3: `[type][x]` pairs (`FUN_420069e4`) |
| 0x1c, 0x1d | 0xd | time set from app [M] |
| 0x2a | 0x12 | SSID (<=32 B); reply `0x2a [00]` |
| 0x2b | 0x12 | password (<=64 B); reply `0x2b [01]` (as coded) |
| 0x2c | 0x12 | connection status; reply `0x2c [connected][bssid 6][ssid_len][ssid]` |
| 0x2d | 0x12 | **Wi-Fi scan**; reply `0x2d [N<=10] N x ([rssi][ssid 33 B])` |
| 0x2e | 0x12 | begin provisioning (stop STA); reply `0x2e` |
| 0x2f | 0x12 | end provisioning (BLE stays up 1,200,000 ms = 20 min); reply `0x2f` |
| 0x3f | 9 | not handled by the dispatcher (dropped) |
| 0x46 | 0xf | **factory reset**: `[0x7f]` erases partition `sys_data` + `nvs_flash_erase`, replies `0x46 [7f 00]`; other types forwarded to UART as `0x46` (`FUN_420094fc`) |
| anything else (0x04 write, 0x09 query, ...) | 0x11 | transparent DP passthrough to UART0 |

MQTT (source 2, classifier `FUN_420124be`): `recv_transparent_cmd_data` and `recv_transparent_query_data`
go to class 0x11 (UART passthrough). `low_power_cmd` goes to class 0x11 (low-power queue).
`reply_all_firmware_info` goes to the offer parser `FUN_420111aa`, and `reply_request_all_firmware_info`
goes to `FUN_420114c2`. `recv_start_update` goes to `FUN_420114a2`, and `notify_ready_to_update_reply`
goes to class 9.

### 4.4 `post_errcode` / `post_update_progress` [H]
- Progress topic `/device/OTA/post_update_progress/<id>` sends `{"boardID":"<name>","progress":N}` (`FUN_4201105e`).
- Error topic `/device/OTA/post_errcode/<id>` sends `{"boardID":"<name>","errCode":N}` (`FUN_42011104`). It's sent from
  orchestrator state 7 (download failed) or 8 (relay failed) with `B+0x3bc`.

| errCode | stage | meaning |
|---|---|---|
| 1 | download | target partition lookup failed (`ota_` / `firmware_1`) |
| 2 | download | HTTP open/fetch failed or status != 200 |
| 3 | download | partition missing, or Content-Length >= partition limit (256 KiB MCU / 0x1d0000 iot), or erase failed |
| 4 | download | read failed after 10 retries (100..1000 ms backoff) |
| 5 | download | flash write error |
| 6 | download | **MD5 mismatch** |
| 8 | download | other HTTP-client error |
| 0x71 | relay | `firmware_1` partition not found |
| 0x72 | relay | no GET_PRODUCT_INFO reply (step 3) |
| 0x73 | relay | OTA_START timeout / rejected |
| 0x74 | relay | GET_STATUS never reached 5 |
| 0x75 | relay | chunk timeout (11) or NAK (31) |
| 0x76 | relay | UPDATE_OVER not acked with 3 |
| 0x77 | relay | OTA_RESET failed (robot reported 0/0x0c, or timeout) |
| 0x78 | relay | no product-info after reboot |

`FUN_420100e8` treats 0..8 and 0x71..0x78 as valid codes.

### 4.5 Diagnostics / test hooks found
- No hidden debug/factory DP and no shell on UART0 or BLE. Logging is on USB-Serial-JTAG only.
- UART0 has IDF pattern detection for `+++` (`uart_enable_pattern_det_baud_intr(0,'+',3,...)`).
  The pattern event only drains and discards data, so it's leftover example code [H].
- The `55 AA 02` "mute AA55 TX for N s" hook (2.6) and the `0x46` factory reset (4.3) are the
  only test-ish controls.
- HTTP REST fields seen: `deviceId, serialNum, powerSn, metadata, auth, token, timezone, bind,
  docSta, devSta, permission, online` (`api.wybotpool.com`, not traced further).

---

## Key function index
| addr | role |
|---|---|
| `4200869a` | board OTA orchestrator (states 0-8) |
| `42008966` | OTA tick (skipped while `G+0x911` = BLE OTA active) |
| `42007486` / `4200796a` | HTTP download setup / task (errCodes 1-8) |
| `420078dc` | md5 check of downloaded partition vs offer |
| `42007b16` | relay ctx init, opens `firmware_1`, reads the 4-byte length |
| `420081ce` | **MCU relay state machine** (errCodes 0x71-0x78) |
| `4200814c, 42007c4e, 42007de2, 42007cec, 42007efe/42007e70, 42008072/42007fe4` | step senders 0x01, 0x0a, 0x0c, 0x0b, 0x0d (robot/other), 0x0e (robot/other) |
| `42006708`, `42006674` | relay reply handlers |
| `42014748` | generic AA55 command enqueue |
| `42013c24` | serializer (selector 0/1/2) + `uart_write_bytes(0, ...)` |
| `42013cfc` | UART0 RX, three parallel framers |
| `42018dba` | UART cmd -> class map |
| `420175f4` | BLE cmd -> class map |
| `4200b96c` / `4200b684` | GATTS handlers, service 0xFF (notify) / 0xEE (command) |
| `4200adc2` | BLE Wi-Fi provisioning (0x03, 0x2a-0x2f) |
| `4201579c` | Wi-Fi creds push to robot (0x2a/0x2b/0x1d) |
| `42005c4a` | message class dispatcher |
| `4200ff50` / `42010000` | board type <-> name |
