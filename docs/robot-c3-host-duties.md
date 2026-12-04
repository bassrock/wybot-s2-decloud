# Robot C3: what the host must do for the GD32 (replacement-firmware spec)

Static RE only (2026-11-28). Nothing was sent to, or flashed on, any device.

Sources:
- C3 side: BASIC image `IOT_BASIC_C3MINI_H0_2025_05_28_V2.2.20.bin`, decompile
  `wybot_firmware/decomp/iot_basic_c3.c`, segments `c3seg_basic/`. Global context `G = *(0x3fc9c8d4)`.
  Cross-checked against DS20 (`dock_iot_c3.c`) where noted.
- GD32 side: `WYBOT_S2P_main_V1.7.22`, decompile `decomp2/robot_0x08004000.c` + `decomp2/dpcb.c`.
  Main object `M = *(0x0800a3bc)` (0x20001a7c), state singleton `S = M+0x14`, robot state byte `*(M+0x4f8)`.

Caveat: the robot C3 live-reports hw 7.127.0 / sw 2.2.19, a build we do not have. Everything C3-side
below is from BASIC 2.2.20; the GD32 side is the exact installed image (1.7.22).

Tags: **[C]** read in code, **[I]** inferred, **[G]** guess.

---

## 1. Pins and UART

| Item | Value | Ref |
|---|---|---|
| GD32 link | **UART0, TX GPIO21, RX GPIO20, 115200 8N1, no flow control**, 1 KB RX/TX buffers, event queue 5 | `FUN_42013850`: `uart_driver_install(0,0x400,0x400,5,..)`, `uart_param_config` (baud 0x1C200, 8 bit, no parity, 1 stop), `uart_set_pin(0,21,20,-1,-1)` (`FUN_42070430`) [C] |
| Same as dock? | **Yes**, identical call in DS20 (`FUN_4207579a(0,0x15,0x14,..)`) [C] | |
| Pattern detect | `uart_enable_pattern_det(0,'+',3,..)` on UART0 (AT-style `+++`), not used by the AA55 path [C] | `FUN_42013850` |
| RX task | `iot_uart_event_check_task` (`FUN_42013434`) [C] | |
| Other GPIO | **GPIO10 only**: `gpio_config` mask 0x400, output, no pulls (`FUN_42013b94` -> `gpio_config` `FUN_4206f204`) [C] | called from `app_main` (`FUN_42005d94`) |
| GPIO10 behaviour | Toggled every 500 ms from boot (counter 0 to 0x78), so it blinks for about 60 s and then stays **low**; `FUN_4201390a` forces it low early [C]. Same code exists in DS20 [C]. Meaning: **status LED** [I] | `FUN_420139a2`, `gpio_set_level` = `FUN_4206f0ac` |
| GD32 reset / BOOT0 / power enable / wake | **None in BASIC.** The only `gpio_config` caller is GPIO10, the only `gpio_set_level` callers are GPIO10 and `uart_set_pin`. No LEDC, RMT, ADC, I2C or SPI-master driver strings [C]. A 1 Hz toggle for 60 s would be impossible on an NRST line with a working robot, and BOOT0 toggling without a reset does nothing [I] | |

Consequence: from the C3 we cannot reset the GD32 or force its ROM/bootloader. GD32 recovery stays
"UART 0x0A upgrade path" or SWD.

Side note on the GD32 (not C3-controlled): HAL `vt+0x2c(idx,level)` (`FUN_08005948`) drives
idx0 = PC15, idx4 = PB2, idx5 = PB15 (GPIOC 0x40011000 / GPIOB 0x40010C00 BOP/BC). idx5 is toggled in
the state-0x0D shutdown path [C], so PB15 is probably the power-hold latch [G].

---

## 2. Unprompted C3 -> GD32 traffic

All frames are `AA 55 00 cmd lenLE16 payload sum8`, written directly with `uart_write_bytes`
(`FUN_42070910`) by small builders around `0x4201359e`. Frame builder `FUN_4200b852`. All of it runs
from `iot_main_task` (`FUN_42005d44`, 10 ms loop). Paused while an OTA is in progress (`G+0x897` cloud
OTA, `G+0x898` relay OTA) [C].

| cmd | Payload | When | Reply handling | Ref |
|---|---|---|---|---|
| `0x00` heartbeat | empty | Interval starts at 1000 ms (DRAM init `0x3e8` at gp-0x7c8). Reply within 3 s -> next in **15 s**; no reply after 3 s -> **1 s retries** [C] | GD32 replies cmd 0 `[S+0x678, S+0x679, S+0x67a]`. C3 stores the 3 bytes in the robot slot (`G+0x304/0x30c/0x313`) and sets `G+0x94=1` (MCU present) [C] | `FUN_420065e2` |
| `0x02` net status | `[net, ble]` | On change, then **re-sent every 3 s until the GD32 acks with cmd 0x02**. Initial cached value 0xFE forces one send after boot [C] | Ack (cmd 2) clears the resend flag (`FUN_42005eb2`) [C] | `FUN_4200603e`, sender `FUN_42013606` |
| `0x01` product info | `[type]` (1 = robot) | Per board slot: every **6 s** until answered, then every **60 s** while answers come within 3 s [C] | 19 B `[type][hw3][sw3][uid12]`; for type 1 the UID becomes the cloud id (`FUN_4200bbc0`) [C] | `FUN_42006a66` |
| `0x24` model | `[01]` | Every 10 s while `G+0x93` is set (hw major not in the C3's model table, true for hw 42) [C] | `[01]"WYS2P"`, stored at `G+0x7c`, used for the BLE name [C] | `FUN_42006380` |

`net` byte (`FUN_42005f3a`) [C]: 0 = not provisioned or MCU asked for a network reset; 5 = provisioned,
no Wi-Fi; 2 = Wi-Fi join failed (30 s timeout flag `G+0x2c1`); 3 = got IP, MQTT down; **4 = got IP and
MQTT connected** (`G+0x2f5`). `ble` byte = `G+0x2e2`, set on BLE GAP connect, cleared on disconnect [I].

Sent only in response to GD32-originated frames [C]:
- MCU `0x03` -> C3 sets `G+0x2c5` (net reset), answers `0x03` empty, and re-sends `0x02` with net=0
  (`FUN_42005eb2`, sender `FUN_42013642`).
- MCU `0x1b` -> C3 answers `0x1b [valid][yy][mm][dd][hh][mi][ss]` (yy = year-2000, valid = SNTP synced
  `G+0x935`) (`FUN_42013676`).
- MCU `0x1c` -> C3 answers `0x1c [tzok][yy][mm][dd][hh][mi][ss][wd]` (wd 1..7, Sunday = 7, tzok =
  `G+0x936` = cloud timezone fetched) (`FUN_420136fe`). Also triggered by MCU 0x20-0x23 / 0xf1 when
  forwarded upstream (`FUN_420096a6`).
- MCU `0x2f` -> provisioning window (MQTT reconnect slows to 10 min), class 0x12.

**The C3 never queries (0x09) or writes (0x04) DPs on its own.** Every 0x04/0x09 on the wire comes from
BLE or MQTT pass-through (section 3). There is no unprompted DP42 or DP113 write anywhere in BASIC [C].

---

## 3. What the GD32 actually needs from the host

### 3.1 The 0x695 b2 / b7 watchdogs are NOT host watchdogs [C]
`FUN_08015944` registers DP callbacks per link:
- USART1 (38400, sub-board) DP-callback list (`M+0x40`): **0x2A (DP42), 0x71 (DP113)**, 0x45, 0x70, 9, 0xCE.
- USART0 (115200, C3 host) DP-callback list (`M+0x3c`): 1, 0x14, 0x48-0x4C, 2-8, 0x0B, 0x13, 0x0E, 9, 10, 0x7F, 0x91.

The DP42/DP113 callback (`FUN_08013a64`, tail) stamps `M+0x4fc = now` and sets `S+0x679 b2`. It only
fires for DP42/DP113 reports/writes **arriving from the USART1 sub-board**. Writes of DP42 from the host
are stored (`FUN_0801d230`) but do not refresh the timer. `M+0x500` (the 10 s b7 timer) is stamped
only by USART1 cmd `0x73` (`FUN_08013224`), which also sets `S+0x679 b3`.

So in `FUN_080120ec`:
- `0x695 b2` = "sub-board stopped sending DP42/DP113 for > 1 s". On timeout it also zeroes `S+0x650`,
  `S+0x7e2`, `S+0x7e5` (a dead-man stop on that feed) [C].
- `0x695 b7` = "sub-board 0x73 telemetry missing > 10 s" [C].

Live robot read (DP68 = `80 20 00 00 ...`) has both clear, consistent with a healthy sub-board.
`re-robot-mcu.md` 2.3 should be amended: b2/b7 belong to USART1, and `0x695 b5` is also set by RTC
object (`M+0x490`) failures in `FUN_08011e90`, not only storage reads.

### 3.2 Host-dependent behaviour that does exist [C unless marked]
1. **Heartbeat (0x00) is optional.** No GD32 code times out on missing heartbeats. The reply only
   reports flags: `S+0x679 b2` (sub-board DP feed alive) and `b3` (sub-board 0x73 alive). `S+0x67a` is
   cleared after each reply.
2. **cmd 0x02 drives the "connected hold" state.** `0x02` stores its two bytes at `S+0x6a4` (net) and
   `S+0x6a5` (ble) and is acked. `FUN_080124f0` (every 100 ms):
   - ble == 1 and state == 2 -> state **0x0B** (once per BLE session, latch `S+0x6a7`).
   - net == 4 and state == 2 and a host 0x04/0x09 has been seen (`S+0x6a6`) -> state 0x0B.
   - net != 4 and ble != 1 -> clear `S+0x6a6`; state 0x0B -> back to 2.
3. **Host activity timer.** Every host `0x04` or `0x09` sets `S+0x6a6=1`, `S+0x6a8=now`
   (`FUN_0801ccc4`). In state 0x0B, more than **600 000 ms (10 min)** without host 0x04/0x09 -> state 6,
   then after 1.5 s state 0x0D: stats and faults saved, power latch released (`FUN_08014ee4`) [I: robot
   powers down]. So a host that claims "online" (net 4 or ble 1) must keep polling, or it will put the
   robot to sleep after 10 min.
4. **State 2 is the autonomous standby** [I]: `FUN_08013104` moves 2 -> 3 (clean) on its own trigger,
   and `FUN_08014ee4` moves 2 -> 1 on low battery. Holding the robot in 0x0B appears to suspend that.
5. **No wall-clock time is needed by the GD32 itself.** Its RTC object is reset at boot to a fixed
   epoch (year field 0x7a, `FUN_08011e90`) and used only for relative wake alarms (DP19 hours ->
   `vt+0x10` alarm, then state 6). The GD32 never builds a 0x1b/0x1c frame [C]. But unknown commands
   from the USART1 sub-board are relayed up to the host (`FUN_0801c71c` default case) and host replies
   with unknown cmds are relayed down (`FUN_0801ccc4` default), so if the sub-board asks for time with
   0x1b/0x1c the C3 answers it [I]. Whether the sub-board ever asks is unknown [G].
6. **GD32 pushes unsolicited frames** [C]: cmd `0x05` (DP1 report) when `S+0x82a` is set, and cmd
   `0x50 [S+0x100d]` when that byte changes (`FUN_08015808`). Host TX is flushed every 200 ms.

### 3.3 Minimal host-duty spec for our firmware
- Must: UART0 GPIO21/20 115200 8N1; parse and drain everything the GD32 sends (it TX-queues replies and
  pushes 0x05/0x50).
- Should: heartbeat `AA 55 00 00 00 00 FF` every 15 s (1 s while unanswered) to detect a dead MCU.
- Should: send `0x02 [net, ble]` on change, resend every 3 s until acked. Pick deliberately:
  - `[00 00]` or `[03 00]` = "offline". The GD32 stays in autonomous standby (state 2); no 10 min
    timer applies. **Safest default.**
  - `[04 00]` = "cloud online". Then poll DPs (0x09) at least every few minutes, or the robot drops to
    sleep 10 min after the last poll. Our bridge polls every few seconds anyway, so this is fine as long
    as polling never stalls.
- Should: answer MCU `0x03` with `0x03` empty, then report net=0. Answer MCU `0x1b`/`0x1c` with the
  formats in section 2 when we have SNTP time (log them; they may never happen).
- Optional: `0x01 [01]` at boot (version + UID), `0x24 [01]` (model string).
- Not needed: DP42/DP113 pushes. (GPIO10 is NOT optional: it must be driven LOW on boot as the
  active-low GD32 link enable, see the CORRECTION below.)

---

## 4. BLE bridge (EE01 write / FF01 notify)

Frames on BLE use the same AA55 framing (live-confirmed on both units). BLE mapper `FUN_42013a12`
(source 3) assigns a class by cmd [C]:

| BLE cmd | Class | Handling |
|---|---|---|
| `0x01`, `0x0A`-`0x0E` with payload[0] = `0x7F` | 10 | C3 self-info / self-OTA, local |
| `0x01`, `0x0A`-`0x0E` other target | 0x11 | forwarded to GD32 |
| `0x03`, `0x2A`-`0x2F` | 0x12 | Wi-Fi provisioning, local |
| `0x10` | 6 | group id, local |
| `0x12` / `0x13` / `0x1D` / `0x3F` | 0xC / 0xB / 0xD / 9 | local (0x13 = version table, 0x1D stored and unused) |
| `0x46` | 0xF | `[7F]` = C3 factory reset (erases `sys_data`); other target forwarded to GD32 (`FUN_42009292`) |
| **everything else** (0x00, 0x02, 0x04, 0x09, 0x20-0x24, ...) | 0x11 | **raw pass-through** |

Pass-through (`FUN_420099bc` -> `FUN_420137d4(0x11,cmd,payload,len)`): same cmd and payload, re-framed
with a fresh checksum, no filtering or rate limiting [C]. It marks "pending" flags for 0x01 and
0x0A-0x0E (`G+0x8b0..0x8d8`) so the matching GD32 replies go back to BLE instead of the C3's own relay
machine.

Upstream (`FUN_4201306e` UART mapper, then `FUN_420096a6`) [C]: GD32 frames are classed as
0x00 -> heartbeat handler; 0x02/0x03 -> local; **0x04/0x09 dropped**; 0x24 -> local model; 0x01 and
0x0A-0x0E -> BLE only if a BLE/MQTT request is pending, else local; 0x1B/0x1C -> local time reply;
everything else (0x05 DP reports, 0x50, relayed sub-board frames) -> re-framed with the same cmd and
**notified on FF01 when a BLE client is connected (`G+0x2e2`)**, and also sent to MQTT.

To keep a BLE bridge in our firmware: forward EE01 frames verbatim to UART0 (excluding 0x7F-targeted
self-OTA and the provisioning cmds), forward GD32 frames verbatim to FF01, and report `ble=1` in cmd
0x02 while connected only if we also accept the 10 min host-activity rule in 3.2. Consider a denylist
for `0x0A` (GD32 upgrade), `0x20` (factory blob write) and `0x22` (test mode): stock passes them.

---

## 5. Image compatibility (esptool 5.7.0 `image-info`)

| Field | BASIC 2.2.20 | DS20 2.2.20 |
|---|---|---|
| Size | 1 457 728 B | 1 479 168 B |
| Chip id | 5 (ESP32-C3) | 5 |
| Flash | **4MB, DIO, 80m** | same |
| Chip rev | **min v0.3, max v0.99** | same |
| eFuse blk rev | 0.0 - 0.0 | same |
| Entry | 0x4038040e, 6 segments | same layout |
| App desc | `IOT_main`, `2.2.17-37-g856b397`, IDF **v5.1.2-dirty** | `IOT_main`, `2.2.17-39-g5880d4e-dirty`, IDF v5.1.2-dirty |
| secure_version | **0** | 0 |
| Footer | checksum + appended SHA-256 valid, **no signature block** after it | same |

Security notes:
- No signature block, no `secure_boot` strings, no flash-encryption API strings in the app, and stock
  OTA images are plaintext and unsigned, so Secure Boot v2 and flash encryption are off [I; eFuse
  summary still unread]. `ota-security.md` has the same conclusion.
- `secure_version` 0 with no anti-rollback strings: anti-rollback is off [I]. Ours must stay at 0
  anyway (ESPHome default) so that even an enabled check cannot reject it.
- No app rollback (`mark_app_valid` absent, see `ota-flashing.md`): a bad image is not reverted.

What our ESPHome (esp-idf) build must match for the stock IDF 5.1.2 2nd-stage bootloader:
- **Chip ESP32-C3, flash_size 4MB, DIO, 80 MHz.** The bootloader configures flash from its own header,
  but keep the app header identical to avoid surprises.
- **min_chip_rev <= v0.3** (ESPHome/IDF default `ESP32C3_REV_MIN_3` is fine) and **max_chip_rev >=
  the real chip rev** (chip is <= v0.99 because stock boots; ESPHome's v1.99 is fine).
- **App image < 0x180000 B (1 572 864)**: BASIC's OTA slots are 1.5 MB (ota_0 at 0x10000, ota_1 at
  0x190000), and BLE self-OTA `0x0A` rejects `len >= 0x180000`. Target < 1.4 MB for margin (the dock
  build is about 0.9 MB). This is tighter than the dock's 0x1d0000 limit.
- Plain unsigned app, valid checksum + appended SHA-256 (normal ESPHome `firmware.ota.bin`); no
  encryption; eFuse block rev window must include 0.0 (default).
- WyBot's partition table stays in place; ESPHome finds `nvs`/`otadata` by label at runtime, proven on
  the dock (`ota-flashing.md`). Note: on the robot `boot_other_slot` does NOT reach stock again. The
  stock C3 firmware (2.2.19) was overwritten by the first ESPHome OTA and is in no catalog, so stock is
  unrecoverable.

---

## Replacement firmware must do
- [ ] UART0, TX GPIO21, RX GPIO20, 115200 8N1. Drive GPIO10 LOW on boot (active-low GD32 link enable; see the CORRECTION below).
- [ ] Heartbeat `0x00` every 15 s (1 s while unanswered); flag the MCU as offline when it stops answering.
- [ ] Send `0x02 [net, ble]` after boot and on change, resend every 3 s until acked. Default `[00 00]`
      (offline, autonomous standby). Use `[04 00]` only if DP polling (0x04/0x09) is guaranteed at least
      every few minutes, else the robot sleeps 10 min after the last poll.
- [ ] Answer MCU `0x03` with `0x03` empty (then report net=0); answer `0x1b`/`0x1c` with SNTP local time;
      log any unknown GD32-originated cmd.
- [ ] Poll DPs with `0x09` as on the dock; accept unsolicited `0x05` and `0x50`.
- [ ] Optional: `0x01 [01]` and `0x24 [01]` at boot for version, UID and model.
- [ ] Do NOT expect DP42/DP113 or 0x695 b2/b7 to be our job (USART1 sub-board feeds).
- [ ] Optional BLE bridge: EE01 -> UART verbatim, UART -> FF01 verbatim, with a denylist for 0x0A/0x20/0x22.
- [ ] Build: ESP32-C3, 4MB DIO 80m, min rev <= v0.3, secure_version 0, unsigned, unencrypted,
      `firmware.ota.bin` < 1.5 MB (aim < 1.4 MB), bench-validated before any OTA.

## CORRECTION 2026-11-28 (live): GPIO10 is the GD32 link ENABLE, not an LED

Confirmed on the real robot after the takeover. With our firmware leaving GPIO10 floating, the GD32
was silent on the UART (full active pin scan over every pin at 115200 = zero genuine replies, only
adjacent-pin echo and USB-pin noise). Driving **GPIO10 LOW** (its stock end-state) made the GD32
immediately answer 0x01 with its product-info frame
(`AA 55 00 01 13 00 01 2A 0D 02 01 07 16 <12B UID> 8D` = board 1, hw 42.13.2, sw 1.7.22) on the
**same pins as the dock: C3 TX GPIO21, C3 RX GPIO20, 115200 8N1**.

So GPIO10 is an active-low enable/reset for the GD32 UART link (the BASIC image's "LED that blinks
then stays low" was this line settling low = link enabled). The functional image must drive GPIO10
low before the bridge starts (wybot-robot-bridge.yaml: gpio output `gd32_link_enable` + on_boot
turn_off at priority 900). Full robot DP telemetry then flows (battery, currents, PWM, faults, IMU).
