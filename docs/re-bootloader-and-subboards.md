# Bootloader hunt, robot/dock sub-boards, robot C3 image

Static analysis only, 2026-11-28. Nothing was flashed, published or connected to. The only network
access was plain HTTP downloads of images already listed in the public catalog
(`wybot_firmware/firmware_urls.tsv`); every one matched its catalog MD5.

Confidence tags (same as `re-robot-mcu.md`): **[C]** read directly from code/constants,
**[I]** strong inference, **[G]** guess that needs bench validation.

Working files (not committed):
- Downloads: `/Users/daniel/Personal/homeassistant-dev/wybot_firmware/siblings/` (+ `siblings/stripped/*.img`, prefix removed)
- Decompiles at `0x08004000`: `/Users/daniel/Personal/homeassistant-dev/wybot_firmware/decomp_sib/*.c`
  (made with `ghidra2/SeedAndExport.java`, same method as `decomp2/robot_0x08004000.c`)

## 1. Bootloader: none of the cataloged images contains one

### 1.1 Downloaded siblings
| File | Size | MD5 (= catalog) | Prefix = len-4 | SP | Reset | Link base |
|---|---|---|---|---|---|---|
| `power123H_main_V0.7.8_new.bin` | 30 638 | `67c89242...` | yes | `0x20002000` | `0x0800A261` | `0x08004000` |
| `WY210C_main_V1.5.8_new.bin` | 99 370 | `9459d2b1...` | yes | `0x20008000` | `0x08019F15` | `0x08004000` |
| `WYBOT_S1_main_domestic_V1.4.17_new.bin` | 100 114 | `9e4d8a23...` | yes | `0x20008000` | `0x0801A26D` | `0x08004000` |
| `WYF1_main_V1.1.13_new.bin` | 74 646 | `0f5a8bc7...` | yes | `0x20008000` | `0x0801352D` | `0x08004000` |
| `DS20_Upper_MCU_V1.6.4_new.bin` | 44 346 | `77642e5f...` | yes | `0x20002000` | `0x08004A0D` | `0x08004000` |
| `IOT_WYF1_C127_H0_2025_10_23_V2.2.29.bin` | 1 451 456 | `93efc6ff...` | n/a (ESP-IDF image) | | | |

The catalog has 11 entries, and these 6 plus the 5 we already had are all of them. No entry has a
"boot", "bl", "iap" or "full" name, and no file is bigger than its app.

### 1.2 Checks run on every GD32 image (ours + siblings) [C]
- **Link base.** Each reset vector only lands inside the image if the base is `0x08004000`. Each app
  also writes VTOR = `0x08004000` (a literal or `nvic_vector_table_set(0x08000000, 0x4000)`). The
  power board (GD32F330) and the S1/WY210C/WYF1 robots use the same 16 KB-bootloader layout, so
  this is a WyBot-wide design.
- **Embedded images.** A scan for Cortex-M vector tables (SP in SRAM plus reset/NMI/HardFault odd
  pointers into flash) at every 4-byte offset found only each file's own table at offset 4, in the
  GD32 images and in all three C3 images. No bootloader is bundled inside an app or inside a C3 image.
- **Calls into the bootloader.** No image has any literal in `0x08000000-0x08003FFF` (apart from the
  VTOR base), so no app calls a bootloader API or jump table.
- **Flash-programming code.** `0x45670123` appears as a literal once per app (twice in the dock
  upper, whose SystemInit also unlocks for option bytes). `0xCDEF89AB` appears as a literal only in
  the dock images (the others build it in code). That unlock is used for the flag page and settings. No app has a chunk-write loop, and the 0x0B/0x0C/0x0D handlers in all the
  siblings are the same stubs as in our robot app (reply with a status byte, or forward when the
  target id is not theirs).
- **Flags.** Every app (all five siblings included) has `0x11223344` (upgrade requested) and
  `0x32547697` (app confirmed). The S2P writes them at a fixed `0x080FF000`. All the others use the
  last 1 KB page (`0x08000000 + (flash_KB-1)*1024`, computed from `0x1FFFF7E0`). The power board's
  0x0A handler matches the dock's: write the flag and length, reply `0A [00 00]`, reset. On boot it
  rewrites the flag to the "confirmed" value.

**Conclusion [C]: the public catalog has no bootloader image and no full-flash image.** The
bootloader half of the update protocol (chunk write 0x0B, status 0x0C = 5 "ready", verify 0x0D,
reset 0x0E = 0x0D "ok") stays known only from the C3 sender side (`re-robot-mcu.md` §1.3). The
siblings confirm that every WyBot MCU uses the same app-side handshake, so the bootloader is most
likely one shared design across boards [I]. They do not show its internals.

### 1.3 What an SWD dump needs
Pulling `0x08000000-0x08003FFF` over SWD is the only practical way to get the bootloader. A ROM ISP
read also works if read protection is off (see below).

| Board | MCU (from RE) | SWD pins | App's effect on debug pins | Notes |
|---|---|---|---|---|
| Robot main (`WYS2P`) | GD32F303 XL-class, 1 MB [I] | PA13 SWDIO, PA14 SWCLK, NRST, GND, 3V3 | App calls `gpio_pin_remap_config(SWJ_SWDPENABLE)` (`FUN_08005d7c`, literal `0x00300200`): **JTAG off, SWD kept** [C] | FWDGT starts early (`FUN_08005d34`), so connect under reset (`reset_config srst_only srst_nogate connect_assert_srst`) |
| Dock lower (id 4) | GD32F30x/E10x-class M4F | PA13/PA14 | Same SWDPENABLE remap (`lower_s.c` line ~2414) [C] | FWDGT is fed in the main loop |
| Dock upper (id 9) | GD32F1x0 | PA13/PA14 (default AF) | No remap block on F1x0. Whether PA13/14 get reused as GPIO was not checked [G] | See the option-byte note below |

Read-protection check (do this before anything else, read-only):
1. Halt under reset and read **FMC_OBSTAT `0x4002201C`**. On the F30x, bit 1 = SPC (read protection
   on). On the F1x0 the upper's own SystemInit reads bits [2:1]: `00` = no protection,
   `01` = level 1, `11` = **level 2 (permanent; the debug port is disabled, so no dump is possible)**
   [C, from `upper_s.c` `FUN_0800b8f0`].
2. Read the option bytes at **`0x1FFFF800`** (16 B). SPC byte `0xA5` = unprotected.
3. Also save the UID `0x1FFFF7E8` (F30x) / `0x1FFFF7AC` (F1x0) and flash size `0x1FFFF7E0`.
4. If unprotected, dump `0x08000000` for 16 KB (the bootloader) plus the whole flash (1 MB on the
   robot) and keep it as the restore image. With OpenOCD, the `stm32f1x` flash driver handles these
   GD32 parts. `dump_image` works without it.
5. **If SPC is set, stop.** Clearing level 1 forces a mass erase that destroys the bootloader and the
   app, and level 2 cannot be cleared at all.

Gotcha [C]: the dock upper's SystemInit **rewrites the option-byte user byte on every boot** when
OBSTAT bit 13 is set. It keeps the current SPC level (it writes `0xA5` or `0xBB` back). Do not
interrupt power right after reset while that runs. It is a possible bricking window during bench
work.

ROM ISP alternative: BOOT0 = 1 and BOOT1 (PB2) = 0 enter the GD32 system-memory bootloader on USART0
PA9/PA10 (stm32flash-compatible, 0x7F autobaud). It can read flash only when SPC is off, so it gives
the same answer as SWD. On the robot, PA9/PA10 are not the C3 link (the C3 link is remapped to
PB6/PB7), so they would need probing on the board [G].

## 2. Sub-boards

### 2.1 Robot USART1 (PA2/PA3, 38400) = the robot's acoustic modem, `sonar_robot` (board type 3) [I, high]
Both protocol objects are bound to the **same** USART1 port object in `FUN_08015944`: the `5A`
parser (`FUN_0801c3a0`) and an `AA 55 00` link (`FUN_0801c5d4`). So it is one physical peer [C].

What the robot sends to it (scheduler `FUN_080126d4`, sender `FUN_0801c920`) [C]:
| cmd | Payload | Cadence |
|---|---|---|
| `0x72` | empty | every pass |
| `0x74` | empty | when `S+0x100b` set |
| `0x76` | 1 B flag byte `S+0x100c` (bit0 idle/charging states, bit3 dock state, bit2 state 0xF special) | on change, and every ~100 passes |
| `0x7C` | 1 B **`S+0x600` = robot battery %** (the same byte that blocks DP0 writes when < 21) | every ~100 passes |
| `0x7E` | 1 B **work-state symbol** `S+0x1335` | every ~30 passes |
| `0x78` | 2 B `S+0x1002` (1000 ms reply window) | when flagged |
| `0x70` | u16 = DP38 minus the surface baseline (**depth**) | sender present, trigger not traced |
| `0x09` / `0x04` | DP query of DP113/DP114, DP write of DP128 | periodic (`FUN_0801267c`, `FUN_08012990`, `FUN_080129ec`) |
| `0x01`, `0x0A-0x0E` | relayed from the C3 when target id != 1 | on OTA |

`0x7E` symbol mapping (robot side): robot state 1 -> 5, state 4 -> 4, state 0 -> 6 or 7, state 3 ->
0/1/2/3 by sub-state. The dock lower's acoustic decoder (`re-dock-mcus.md` §1.6) maps the robot
work-state symbol **4->4, 5->1, 6->0x12, 7->0, else 3**, and reports 5 when docked. That is the
same code space. The battery byte matches the dock's acoustic "battery % nibbles" too. So this board
turns robot state and battery into the 58 kHz uplink [I].

What it sends back (handler `FUN_0801c71c`) [C]: cmd `0x04` **DP writes into the robot** (parser
`FUN_0801d63c`). These are the dock's acoustic downlink commands: start, mode, drive DP9, return
DP11. That is why DP9/DP0/DP11 have callbacks on the USART1 side. It also sends `0x05` DP reports,
`0x73` a 44 B telemetry block (DP115-126), `0x75` a 100 B info/log blob (served to the C3 as cmd
0x60), `0x79` 3 B, and acks `0x77/0x7D/0x7F`. If the link is silent for more than 1 s, fault
`0x694 b6` is set.

`5A` sub-protocol on the same wire [C]: the request is `5A 00 00 5A` (only cmd 0 is ever sent). The
response is `5A 00 len<=20 data sum8`. data[0..1] -> DP38 (u16, range-checked 5000-20000 with
water-in/out baselines; it looks like **absolute pressure/depth**), data[2..3] -> DP41 (with the
writable offset DP67) [G: **water temperature** with a calibration offset]. It is probably a small
sensor front-end on the sonar board. It could also be a second MCU sharing the line [G].

Cross-check across the family [C]: the WY210C app has an identical USART1 38400 block (both parsers,
same callbacks 1/0x0A-0x0E/0x73/0x92-0x94, DP callbacks 42/113/69/112/9/206). The S1 (WY200) has
the 38400 AA55 port but **no `5A` parser**. The WYF1 has no 38400 port at all. So the pressure/temp
`5A` front-end arrived with the S2/WY210C generation.

No catalog image is this board. Its firmware would be the catalog's `sonar_robot` entry, which this
catalog does not list [C].

### 2.2 `power123H` (GD32F330C8, board type 0 "power"): not part of the S2/DS20 system [C]
- USART0 PA9/PA10 at **115200** carries the `AA 55 00` link, and the board answers board id **0**.
  The cmd 0x01 reply is `00 | 00 06 00 | 00 07 08 | UID@0x1FFFF7AC` (hw 0.6.0, sw 0.7.8). It handles
  the C3-style commands: 0x02 network status -> LEDs, 0x1C time set, 0x20/0x21 config blob, 0x04/0x09
  DPs, 0x0A-0x0E OTA.
- USART1 PA2/PA3 at **2400 baud** (with an enable/DE GPIO) is a second `AA 55` link, where
  non-local frames are forwarded [I]. The very low rate suggests a long-cable or power-line data
  link [G].
- It drives WS2812 LEDs (timer compare 0x1A/0x47 bit encoding) and has a key/IR-style code state
  machine (codes 0xA2-0xDB).
- It owns DPs 0-0x25, 0x4D, 0x4E, 0x60, 0x83, 0xCA. It owns **none of 50, 72, 209**, which the dock
  lower polls downstream.

The baud rates do not match the robot's USART1 (38400) and the DP set does not match what the dock
lower expects, so it is neither unknown device. It is the C3-facing MCU of another product line
("power1_170") [I].

### 2.3 Dock lower USART1 (115200): still unidentified [C that no catalog image fits]
The lower polls DP209/50/13 (+1/72 while charging) and reads "robot data link up" from the
downstream DP209 bit1. **No cataloged image serves DP209.** That includes all four robot mains (their
DP tables stop at 0xCB/0xCC/0xCF) and power123H. The 2026-11-28 live read had DP209 = 00 (link
never up). Two options remain [G]: (a) a robot-link module that is not in the catalog, or (b) an
unpopulated or factory port. A logic-analyzer look at the lower's PA2/PA3 header would settle it in
minutes.

## 3. The robot's own ESP32-C3 image
- The catalog has no iot entry with productModel WYS2P or WY450 [C].
- **`IOT_BASIC_C3MINI_H0_2025_05_28_V2.2.20.bin` (catalog productModel "C1", hw 0.127.0) is the
  generic robot-side C3 image [I].** Unlike the DS20 image, it has a robot model table.
  `FUN 0x4200F29A` maps the robot MCU's cmd-0x01 **hw-major byte** to a model name: 0 `WY450`,
  1 `WY350`, 2 `WY300`, 3 `WY200`, 4 `WY3165`, 5 `WY100`, 6 `WY100PS`, 7 `WY100MS`, 8 `WY130`,
  9 `WY350SP`, 10 `WY3052P`, 0x12 `WY200D2`, anything else -> "none" plus an unknown-model flag [C].
  Its caller is the product-info parser at `0x4200BBE0` (payload[0] = board 1, payload[1] = hw
  major) [C]. The board-name table `0x4200F200` is the same as the DS20 image's.
- Cross-check: the S1 (catalog WY200) reports hw 3.0.0, and 3 maps to `WY200` [C]. **Our WYS2P
  reports hw 42.13.2, and 42 is not in the table**, so this build would flag the model as unknown
  unless the model comes from robot cmd 0x24 (`"WYS2P"`) instead [I]. So BASIC 2.2.20 is the best
  candidate for the robot's C3, but it is **not confirmed**. A WYS2P-specific iot build may exist
  that the catalog (fetched for the dock) never listed. Treat "robot C3 = DS20 V2.2.20" as wrong,
  and "robot C3 = BASIC V2.2.20" as plausible but unconfirmed [G]. The real answer comes from
  reading `esp_app_desc` (project name + version) off the robot C3 over its UART0 bootloader
  (esptool `read_flash`, read-only).

## 4. Next steps (ranked)
1. SWD read-protection check on the **dock upper** (easiest to reach), then dump its first 16 KB.
   If SPC is off, the robot's bootloader is very likely the same design.
2. Logic-analyzer capture on the dock lower USART1 (PA2/PA3) to settle 2.3.
3. On the robot board: a passive sniff of USART1 (PA2/PA3, 38400) to confirm the `0x7E`/`0x7C`
   uplink feed and the `5A` pressure/temp values. Then `esptool read_flash` on the robot C3 for
   section 3.
