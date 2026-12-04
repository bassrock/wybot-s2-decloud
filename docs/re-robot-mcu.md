# Robot main MCU firmware RE (`WYBOT_S2P_main_V1.7.22_new.bin`)

This is static analysis only. No hardware or network was touched. Date: 2026-11-28.

Confidence tags:
- **[C]** confirmed: read directly from code or constants.
- **[I]** inferred: strong inference from code behaviour.
- **[G]** guess: plausible, still needs bench validation.

## 0. Corrections to earlier docs

- **The image is linked at `0x08004000`, not `0x08000000`** [C]. Three things show it:
  - The thumb-pointer and literal-pool scan only lines up at `0x08004000` (124 of 140 pointers land on `push` prologues, against 1 to 5 for any other base).
  - The reset vector `0x0801F77D` lies past the end of the image if it is based at 0x08000000.
  - HAL method `0x08005404` writes `SCB->VTOR = 0x08004000`.

  So a **16 KB bootloader at `0x08000000-0x08003FFF`** exists and is not in the download. The old decompile `decomp/robot_WYS2P.c` (based at 0x08000000, 209 functions) has every address wrong.

  The new decompile is at `/Users/daniel/Personal/homeassistant-dev/wybot_firmware/decomp2/robot_0x08004000.c` (590 functions). It was made with `ghidra2/SeedAndExport.java`, which seeds functions from the vector table and pointers and adds RAM/PERIPH/BOOT blocks. Project: `ghidra2/proj/robot4000`. `ghidra2/DecompAt.java` decompiles single addresses. The DS20 lower/upper dock MCU images also score best at `0x08004000`, so they almost certainly have the same bootloader layout.
- **The chip is not a GD32E103** [I]. Evidence:
  - The upgrade flag lives at flash `0x080FF000`, so flash is at least 1 MB.
  - FMC bank-1 registers (`0x40022044/4C/50/54`) are used, which means XL density.
  - TIMER8/9/10 (`0x40014C00/0x40015000/0x40015400`) are used.
  - SRAM is 96 KB (SP `0x20018000`).
  - The flash-size register `0x1FFFF7E0` is read and compared against 512 KB.

  This matches a **GD32F303xG-class (XL) part**, which also explains why this image is about 4x the others. `boards.md` should be updated.
- **The code is C++** [C]. It has vtables, `__cxa_guard` static init (`0x0801F754/0x0801F76C`) and a HAL singleton (`FUN_08005a6c`, vtable `0x08021800`). Most peripheral access goes through that HAL vtable, which is why the earlier peripheral scan found almost nothing.

## 1. Firmware update path

### 1.1 Memory map / flags [C]
| Item | Value | Ref |
|---|---|---|
| Bootloader | `0x08000000`, 16 KB (not in image) | VTOR write `0x08005404` |
| App | `0x08004000`, 122 550 B in this build | vector table |
| Upgrade flag page | `0x080FF000` (erased with `fmc_page_erase`, then word-programmed) | `FUN_080059fc` (HAL vt+0x80) |
| Flag word @`0x080FF000` | `0x11223344` = upgrade requested; `0x32547697` = app booted OK | `FUN_080059fc`, `FUN_0800542c` (vt+0x8c) |
| Arg word @`0x080FF004` | u32 from the 0x0A payload (= image length per the C3 sender) | `FUN_080059fc` |
| Unused getter | word at `(flashKB*1024 + 0x07FFFC00) + 4` (= `0x080FFC04` on 1 MB) | vt+0x90 `0x08005444`, no callers found |
| Reset | `NVIC_SystemReset` | vt+0x94 `0x0800545c` |
| FMC driver | unlock `0x0801fd88`, lock `0x0801fdd4`, page erase `0x0801fe7c`, word program `0x0801ff18` (GD32F30x std lib, dual bank) | |
| Watchdog | FWDGT started at init (`FUN_08005d34` -> `0x0801ffa4(800,4)` + `0xCCCC`); a FWDGT-reset flag (`rcu_flag 0x91D`) is checked at boot (vt+0x98) | |

When the app boots (`FUN_08015264`) and finds the flag == `0x11223344`, it rewrites the flag to `0x32547697` (vt+0x80 with param 1) and sets the robot state byte to 1 [C]. Taken together [I]: the bootloader leaves `0x11223344` in place after a flash, and the first app boot confirms it. The bootloader's own handling of the flag is not visible.

### 1.2 App side: entering the bootloader [C]
The host link is UART frame cmd `0x0A`, dispatched in `FUN_0801ccc4`:

- **Request:** `AA 55 00 0A 05 00 | 01 | L0 L1 L2 L3 | ck`. The first payload byte is the target board type (1 = this robot main MCU). The next 4 bytes are a u32 LE value. The C3 sends the image length (the .bin's 4-byte prefix value, `0x0001DEB6` for 1.7.22).
- The app ignores the request if its state byte `S+0x2ba == 0x0E` (already in pass-through/upgrade).
- It erases page `0x080FF000`, writes `0x11223344` and then `L` at `0x080FF004`, and reads both back to verify.
- **Reply:** cmd `0x0A`, payload `[0x01, status]`. status 0 = OK, 4 = flash write or verify failed.
- On success, the cmd-0x0A callback (`FUN_08013224`) saves runtime/stat data through the storage object (vt+0xe4/+0xdc), records a timestamp and calls `NVIC_SystemReset`. No extra delay is visible; the C3 waits 3 s.

The other upgrade opcodes are answered only by stubs while the app is running (payload[0]==1):
| cmd | App reply | Note |
|---|---|---|
| `0x0B` | `[01, 00]` (sets byte `0x3d7` to 0 and echoes) | data chunk, real handling in bootloader |
| `0x0C` | `[01, st]` where st = last 0x0A status (0/4) | "get status"; the **bootloader** answers `[01, 05]` = ready |
| `0x0D` | clears st, replies `[01, 00]` | "update over" (MD5) |
| `0x0E` | `[01, S+0x67b]` (1 byte) | "reset"; the bootloader answers status 0x0D on success |
| `0x01` | 19 bytes from `S+0x67b`: `[type=01, hw 42,13,2, sw 1,7,22, ...]` | product info |

If payload[0] is not 1, cmds `0x01` and `0x0A`-`0x0E` are **forwarded unchanged to the secondary UART** (USART1, see section 3). The app then sets `S+0x2ba = 0x0E` (pass-through mode). Replies from that board come back up to the host [C] (`FUN_0801c71c` -> `0x1016` queue). So the robot MCU is also the update relay for whatever board sits on USART1.

### 1.3 Full wire protocol (from the C3 sender side)
This was recovered from the DS20 C3 image. The upgrade state machine is `FUN_420081ce`, the senders are at `0x42007c4e`-`0x4200814c`, and the reply parser is `FUN_42006708`. All of it is [C] in the C3 code unless marked. Every frame is the normal `AA 55 00 | cmd | len LE | payload | sum8` at **115200 8N1, with no baud change**. Every reply payload[0] must equal the board type byte.

| Step | C3 sends | Expected reply | Timeout / retries |
|---|---|---|---|
| 1 | `01 [dev]` | any `01` reply (product info) | 10 s x 11 |
| 2 | `0A [dev, u32 LE image_len]` | `[dev, 0]` | 10 s, up to 10 retries on non-zero |
| 3 | (wait 3000 ms while the MCU resets into the bootloader) | | |
| 4 | `0C [dev]` (poll) | `[dev, 5]` = bootloader ready | 10 s x 11 |
| 5 | `0B [dev][u32 LE offset][data <= 128 B]` repeated; offset starts at 0 and counts image bytes **after** the 4-byte prefix | `[dev, st]` or `[dev, st, u32 offset]`; st 0 = next chunk; an offset mismatch means resend | 2000 ms; abort after 11 timeouts or 30 bad statuses |
| 5b | final `0B [dev][u32 offset=len]` with no data (not waited on) [I] | | |
| 6 | `0D [dev][16-byte MD5]` (robot only; other boards get `0D [dev]`) | `[dev, 3]` | 10 s x 11 |
| 7 | `0E [dev]` | robot: status `0x0D` = success, `0`/`0x0C` = fail, anything else = resend | 10 s x 11 |
| 8 | (wait 3000 ms) then `01 [dev]` | product info from the new app | 10 s x 11 |

- **Chunk size:** 128 data bytes, so the 0x0B payload is n+5 bytes.
- **The MD5 is the cloud catalog MD5.** I checked that it equals **MD5 of the whole .bin including the 4-byte length prefix**: `d9d09af304174c98a93ea63cb82b4f64` = `md5(WYBOT_S2P_main_V1.7.22_new.bin)`, while md5 of the stripped image is different [C]. What the bootloader hashes internally is unknown, so to be safe, send exactly what the stock C3 sends.
- **Board type bytes:** 0 power, 1 robot, 2 led, 3 sonar_robot, 4 sonar_station, 0x0B PH, 0x7F iot (the C3 itself, via esp_ota).
- The phone app can drive the same 0x0A-0x0E sequence over BLE pass-through (`PROTOCOL_BLT_OTA_START/TRANS_PACKAEG/GET_STATUS/UPDATE_OVER/RESET`).
- **Integrity:** the visible checks are the 8-bit frame sum, offset echo per chunk, and MD5 at the end. No signature is visible anywhere. Whether the bootloader enforces a vector-table sanity check or anything else is unknown, because the bootloader image is not available.

**Risk note:** the 16 KB bootloader is never rewritten by this path, so a failed app flash should leave the bootloader reachable (flag `0x11223344` is still set) [I]. Still, **do not test without an SWD fallback**. Pull a full 0x08000000 flash dump over SWD first if at all possible; that would also give us the bootloader.

## 2. Diagnostics: DP map

### 2.1 Host command opcodes handled on the C3 link (`FUN_0801ccc4`) [C]
| cmd | Behaviour |
|---|---|
| 0x00 | heartbeat; reply 3 bytes from `S+0x678` (`[0x0A-ish flags, S+0x679 flags, S+0x67a]`) |
| 0x01 | product info (19 B from `S+0x67b`): type 1, hw 42.13.2, sw 1.7.22, ... |
| 0x02 | store u16 payload at `S+0x6a4`; empty ack |
| 0x03 | ignored |
| 0x04 | write DPs (parser `FUN_0801d63c` -> `FUN_0801d230`); reply cmd 0x05 report of the written DPs |
| 0x05 | (from USART1 side only) DP report merged into the same table |
| 0x09 | query DPs; empty payload = default set {0-8, 0x14, 0x48-0x4C} (table `0x080217C0`), else the listed ids (max 64) |
| 0x0A-0x0E | upgrade (section 1) |
| 0x13 | reply 6 B from `S+0x68e` = `02 01 03 01 01 01` (u16s 0x0102, 0x0103, 0x0101; probably protocol/version triplet) [I] |
| 0x20 | **factory/config blob write**: copies payload (up to 0x22 B) to `S+0x6e3`; callback persists it via storage vt+0xd4, sets `S+0x706` = result [I: SN/config write] |
| 0x21 | reads that blob back |
| 0x22 | sets state `S+0x2ba = 9`, stores 2 bytes at `S+0x714`, replies 0x22; callback `FUN_080097ce(x,3)` [G: test/production mode] |
| 0x23 | ignored |
| 0x24 | payload `01` -> model string `"WYS2P"` (`S+0x708`) |
| 0x2D | relayed to USART1 with a 1000 ms reply window |
| 0x50 | ignored |
| 0x60 | reply 100 bytes from `S+0xf97` (filled by USART1 cmd 0x75); sets `S+0x100b` [G: sub-board info/log dump] |
| other | relayed to USART1 |

Command callbacks are registered for 1, 0x0A-0x0E, 0x20 and 0x22 (`FUN_08015944`). Callbacks for link-B cmds: 1, 0x0A-0x0E, 0x73, 0x92, 0x93, 0x94.

### 2.2 DP table
Report builder: `FUN_0801d7b8`. Write handler: `FUN_0801d230`. Write side effects: `FUN_08013a64`. Types: 0 raw, 1 bool, 2 int (LE, 4 bytes here), 4 enum (1 B), 5 bitmap. "W" means the DP is writable (with the length check shown). `S` is the state singleton `FUN_080119a8()`. Floats are reported as `int(x * 1000)`. **DP ids in this table are decimal**; opcodes elsewhere are hex.

| DP | type/len | Source | W | Meaning (confidence) |
|---|---|---|---|---|
| 0 | enum/1 | S+0x2ba | W len1 (blocked if state 0xF and `S+0x600`<21) | **robot state / command**. Values seen: 0xD default, 9 (cmd 0x22), 0xC, 6, 0xD (locks DP9/10), 0xE upgrade pass-through, 0xF (= charging; the error state is 7, per the re-robot-behaviour.md state table). **Any DP0 write clears fault bits 0x694 b0-b3 and 0x697 b0** [C] |
| 1 | enum/1 | S+0x2bb | W len1 | cleaning mode [I, matches dock DP1] (default 2) |
| 2 | enum/1 | S+0x1f9 | W len1, persisted | setting (default 3) [G] |
| 3 | int/4 | u16 S+0x1f1 | W len4 | setting, default 500 [G] |
| 4 | int/4 | u16 S+0x1f3 | W len4 | setting, default 300 [G] |
| 5 | int/4 | u16 S+0x1f7 | W len4 | setting, default 200 [G] |
| 6 | enum/1 | S+0x1fc | W len1, persisted | setting [G] |
| 7 | enum/1 | S+0x1fa | W len1, persisted | setting, default 1 [G] |
| 8 | enum/1 | S+0x1fb | W len4 | setting, default 30 [G] |
| 9 | raw/2 | S+0x209 | W len2 (not in state 6/0xD) | **manual drive**: two bytes centred on 100, converted to `(b1-100)*7` and `(100-b0)*10` speed/turn; timestamped [I] |
| 10 | raw/2 | S+0x202 | W len2 | manual/remote command companion to DP9 (clears state unless 0xC) [I] |
| 11 | raw/2 | S+0x588 | W len<=2 | **return-to-dock**: sets robot state 4 (unless state 7/4) [I, matches dock DP11] |
| 12 | raw/2 | S+0x7a4 | W len<=2 | config pair [G] |
| 13 | bitmap/4 | S+0x694 | - | **fault bitmap** (section 2.3) [C] |
| 14 | raw/2 | S+0x676 | W len<=2 | on/off of an actuator: value 0 -> `FUN_080096f8`, 1 -> `FUN_080097be` [G: light/pump] |
| 15 | int/4 | byte S+0x6b0 | (0x13 write) | part of DP19 |
| 16-18 | int/4 | constant 0 | accepted, no-op | placeholders |
| 19 | raw/3 | S+0x6ae | W len3 | 3-byte config [G] |
| 20 | enum/1 | S+0x2bc | W len1 | setting (in default query set) [G] |
| 21, 22 | enum/1 | S+0x2c3, 0x2c4 | W len1 | settings [G] |
| 23, 24 | int/4 | u32 S+0x36a, 0x372 | - | 32-bit counters [G: runtime/odometer] |
| 25, 26, 28, 30 | int/4 | u16 S+0x5d8/5da/5dc/5de | - | protocol-parser internals/counters [G] |
| 27, 29, 31 | enum/1 | S+0x5fa/5fb/5fc | - | status bytes [G] |
| 32-37 | int/4 | s16 S+0x598..0x5a2 | - | 6 signed axes [G: raw IMU accel/gyro] |
| 38 | int/4 | u16 S+0x630 | - | **USART1 sensor value** (5A protocol cmd 0): range-checked 5000-20000 / 8000-12000, tracked min/max, compared with water-entry baselines [I: absolute pressure/depth, probably 0.1 hPa] |
| 39, 40 | int/4 | u16 S+0x632 / 0x634 | - | max / min of DP38 [C] |
| 41 | int/4 | S+0x670 + S+0x672 | - | second sensor value + DP67 offset [I] |
| 42 | raw/4 | S+0x64e | W len4 | host-pushed u32 (copied to 0x646); feeds the 1 s watchdog `0x695 b2` [G: time sync/beacon] |
| 43 | raw/3 | S+0x652 | - | [G] |
| 44-48 | int/4 | float x1000 from `*(S+0x5d4)+{8,4,0,0xc,0x14}` | - | float block [G: attitude/heading] |
| 49 | enum/1 | `*(S+0x5d4)+0x18` | - | status [G] |
| 50 | raw/2 | S+0x5ff | - | [G] |
| 51-58 | int/4 | float x1000 from S+0xc,0x10,0x1c,0x20,0x24,0x28,0x14,0x18 | - | calibration gain/offset floats used by the ADC pipeline [I] |
| 59 | int/4 | s16 S+0x00 | - | **battery voltage (unit uncertain)**: ADC0 ch0 (PA0) x 3.3/4096 x 11 x 1000, IIR-filtered. Labelled mV, but the live value is 87, implausible for mV, so the mV unit is a guess [C formula; I meaning; G unit] |
| 60 | int/4 | s16 S+0x02 | - | current sensor A, ADC ch5 (PA5), cal gain/offset [I] |
| 61 | int/4 | s16 S+0x04 | - | current sensor B, ADC ch6 (PA6) [I] |
| 62 | int/4 | s16 S+0x06 | - | current sensor C, ADC ch1 (PA1); sum of 60+61+62 > 16000 sets fault b0 [C] |
| 63, 64 | int/4 | s16 halves of S+0x08 | - | derived 32-bit value from the current/energy accumulator [G] |
| 65, 66 | int/4 | u16 S+0x3b, 0x3e | - | baselines of DP38 captured on water-in/out edges (`FUN_0801bf28/0801bfb2`) [I] |
| 67 | int/4 | s16 S+0x672 | W len4 | offset added to S+0x670 (DP41) [C] |
| 68 | raw/16 | S+0x694 | - | full 16-byte fault/status block (DP13 is its first 4 bytes) [C] |
| 69 | raw/2 | S+0x6e1 | W len2 | 2-byte arg passed to object +0x70 vt+0x30 [G] |
| 70 | int/4 (raw ptr) | S+0x58c | - | [G] |
| 71 | bitmap/5 | S+0x1fd | - | 5-byte bitmap, persisted [G: schedule days/flags] |
| 72 | (none) | - | W len1 | write-only, callback only |
| 73-76 | enum/1 | S+0x2bd..0x2c0 | W len1; ranges 0-9, 10-19, 20-29, 30-39; persisted (failure sets 0x695 b4) | 4 tuning settings [G] |
| 79 | raw/12 | S+0x7a6 | - | [G] |
| 81-86 | int/4 | float x1000 S+0x5a4..0x5b8 | - | 6 floats [G: filtered IMU] |
| 87 | int/4 | s16 S+0x55a | - | **motor PWM, TIMER0 CH3** (signed drive motor) [C] |
| 88 | int/4 | s16 S+0x55c | - | **motor PWM, TIMER0 CH2** (signed drive motor) [C] |
| 89 | int/4 | s16 S+0x562 | - | **motor PWM, TIMER9 CH0** (unidirectional, pump/impeller) [C] |
| 90, 91 | int/4 | s16 S+0x550, 0x552 | - | motor block values [G: measured speed/current] |
| 92-95 | int/4 | S+0x30a..0x310 | - | [G] |
| 98 | raw/10 | S+0x2d3 | - | [G] |
| 99, 100 | enum/1 | S+0x37e, 0x37f | - | [G] |
| 101, 102 | int/4 | float x1000 at S+0x383/0x387 | - | [G] |
| 106 | raw/12 | S+0x216 | W len12 | 3 x u32 [G] |
| 107 | bitmap/2 | S+0x81c | W len2 | flags (bit1 cleared by sensor-loss logic) [G] |
| 110, 111 | int/4 | S+0x5e6, 0x5e8 | - | [G] |
| 112 | raw/var | 14-byte records at S+0x7b5 | W | [G: log/record] |
| 113 | raw/10 | S+0x7df | W | host-pushed; derives u16/u8/u16/u8 into S+0x646..0x64c [G: date/time]; also feeds watchdog 0x695 b2 |
| 114 | raw/6 | S+0x7e9 | W | [G] |
| 115-126 | int/4 | S+0x859, 0x837, 0x83b, 0x83f..0x855 | - | fields of the 44-byte block that USART1 cmd 0x73 delivers (0x859 = diff of two u32s) [I: sub-board telemetry] |
| 128 | raw/7 | S+0x7ef | - | [G] |
| 129, 130 | int/4 | float x1000 at S+0x2c/0x30 | - | cal floats [I] |
| 203, 204 | int/4 | S+0x820, 0x824 | - | [G] |
| 205 | int/4 | u32 S+0x601 | - | [G] |
| 240-242 | int/4 | bytes S+0x5fc..0x5fe | - | [G] |
| 243-247 | int/4 | constant 0 | - | placeholders |

DPs not listed here produce nothing. DPs 0x2A, 0x45, 0x70, 0x71, 9 and 0xCE are also registered as callbacks on the USART1 side.

### 2.3 Fault bitmap (DP13 = S+0x694..0x697, DP68 = 16 B) [C for the condition, I for the name]
| Bit | Set by | Condition |
|---|---|---|
| 0x694 b0 | `FUN_08010db0` | sum of currents DP60+61+62 > 16000 (over-current) |
| 0x694 b1 / b2 | `FUN_08006f2c` | drive motor A / B state == 6 after 3 reverse-and-retry cycles (stall) |
| 0x694 b3 | `FUN_08006eac` | third motor state == 6 (pump/brush stall) |
| 0x694 b4 | `FUN_08011b78` | sensor object (+0x58) init fails after 100 tries [G: IMU] |
| 0x694 b6 | `FUN_080120ec` | no valid 5A-sensor frame on USART1 for > 1 s |
| 0x694 b7 | `FUN_080161d4` | DP38 sensor value == 0 for > 10 s |
| 0x695 b2 | `FUN_080120ec` | no DP42/DP113 host update for > 1 s |
| 0x695 b3 | `FUN_08016aa0` | [G] |
| 0x695 b4 | `FUN_08013a64` and others | settings storage write failed |
| 0x695 b5 | `FUN_08011e90`, `FUN_08013224`, ... | storage read failed |
| 0x695 b7 | `FUN_080120ec` | no update of a second periodic feed for > 10 s |
| 0x697 b0-b4 | `FUN_08013d48` | navigation/behaviour faults [G] |

Non-zero fault bytes are logged to storage (`FUN_08014ee4` -> storage vt+200) and reloaded at boot (`FUN_08018eac`).

## 3. UARTs and peripherals [C unless marked]
| Port | Pins | Baud | Role |
|---|---|---|---|
| USART0 (0x40013800) | **TX PB6 / RX PB7** (remapped, RX pull-up); TX via DMA0 ch3, RX by IRQ | **115200** | **Host link to the C3** (MCU is the slave). `AA 55 00` protocol, dispatcher `FUN_0801ccc4`, TX queue `S+0x1016` [I: C3, since it carries heartbeat, DP query/write and the upgrade] |
| USART1 (0x40004400) | **TX PA2 / RX PA3**, polled TX, IRQ RX | **38400** | **Secondary bus; this MCU is the master.** Carries both the `AA 55 00` protocol (handler `FUN_0801c71c`; its DP reports merge into the table, and upgrade cmds are relayed when target byte != 1) and a small `5A` sensor protocol: request `5A cmd 00 sum`, response `5A 00 len<=20 data sum` (`FUN_0801c2d8`, `FUN_0801c36a`). The device identity is not confirmed [G: depth/pressure or sonar_robot sub-board] |
| USART2 (0x40004800) | TX PB10 / RX PB11 | - | init and IRQ code present, but no port object is created in this build [I: unused] |

Other peripherals:
- **ADC0**: 8-channel scan with DMA0 ch0 into RAM `0x200000B8`. Ranks: ch0 PA0, ch5 PA5, ch6 PA6, ch1 PA1, ch7 PA7, ch4 PA4, ch8 PB0, ch9 PB1. The getter averages 16 samples (`0x08005354`).
- **Motor PWM**: TIMER0 CH2/CH3 for the two drive motors (sign gives direction via GPIO, HAL vt+0x38) and TIMER9 CH0 for the pump. HAL vt+0x3c is `FUN_080056dc`.
- **Timestamp**: TIMER8 + TIMER10 counters combine into a 32-bit time (`0x080053ec`).

There is no hardware I2C/SPI base in any literal pool, so any IMU/EEPROM is bit-banged or sits behind USART1 [I].

## 4. Next steps
1. Use SWD on the robot board to dump the full flash (`0x08000000` 1 MB, which gets the bootloader and confirms the chip) before trying any UART update.
2. Bench-check 1.3 against the **dock** MCUs first: the same bootloader family, and the dock C3 bridge is already running ESPHome.
3. Decode the [G] DPs by polling during a real cleaning run.
