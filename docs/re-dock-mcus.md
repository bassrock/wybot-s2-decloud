# DS20 dock MCUs: static RE (lower "sonar_station" + upper "9")

Static analysis only (Ghidra 12.1.4 headless + rizin), 2026-11-28. No hardware or network touched.
Confidence tags: **[H]** read directly from code/constants, **[M]** strong inference, **[L]** educated guess.

## 0. Method fixes vs. the earlier decompile (important)

- **Both apps are linked at `0x0800_4000`, not `0x0800_0000`.** The vectors point at `0x0800_47d1` / `0x0800_4a0d`,
  literal pools reference `0x0800_4000..0x0800_F3xx`, and `main` calls `nvic_vector_table_set(0x08000000, 0x4000)`
  (VTOR = `0x0800_4000`) as its first act. A **16 KB bootloader at `0x0800_0000` is not part of these images**.
  The old `decomp/dock_*.c` (loaded at `0x0800_0000`, 66-71 functions) is therefore wrong; the corrected
  decompile is `wybot_firmware/decomp2/{lower,upper}_s.c` (270 / 341 functions), produced by
  `wybot_firmware/ghidra2/run.sh` (`Prep.java` maps RAM/peripheral/SCS blocks and seeds every vector;
  `Export.java` finds missed `push {..,lr}` prologues and dumps per-function peripheral refs to `*_refs.txt`).
  `*_s.c` has literal-pool `DAT_` names rewritten to `G_xxxxx` (= RAM `0x2000_xxxx`), `F_` (flash), `PER_` (MMIO).
- **Lower** = GD32F30x/E10x-class **Cortex-M4F @ 120 MHz** (FPU instructions present, `SystemCoreClock` .data =
  120 000 000), STM32F1-style peripheral map, 32 KB RAM, GD32 SPL. **[H]**
- **Upper** = GD32F1x0-class Cortex-M3, STM32F0-style map (GPIOs at `0x4800_0x00`), 8 KB RAM, GD32 SPL. **[H]**
- No strings in either image (no printf/log). Board ids come from the C3 image: its id<->name table
  (`FUN_ram_4200ff50`/`FUN_ram_42010000`) gives `0 power, 1 robot, 2 iot, 3 sonar_robot, 4 sonar_station`, other ids
  printed as numbers, which is why the upper's catalog boardID is literally `"9"`. **[M]** (string pointers in that
  decompile are shifted by one; mapping reconstructed from strncmp lengths.)

---

## 1. LOWER MCU: `DS20_Lower_MCU_V1.5.6` (board id 4, "sonar_station", hw 1.0.1)

### 1.1 Role summary
The lower MCU is the **acoustic (ultrasonic) modem and wireless-charger supervisor**. It (a) transmits 58 kHz
ultrasonic command/beacon bursts into the water, (b) demodulates the robot's ultrasonic reply pulses with an ADC
analog-watchdog envelope detector, (c) supervises a charging-transmitter module over a small `A5` UART protocol and
measures charger rail voltage/current, and (d) is a DP router: it answers a set of robot-ish DPs itself (from acoustic
data + charger state) and relays every other frame between its upstream RS-485 link and a downstream UART.

### 1.2 Peripherals and pins [H unless noted]
| Peripheral | Config | Pins | Use |
|---|---|---|---|
| USART0 `0x40013800` | **57600** 8N1, DMA0 ch3 TX, RX IRQ ring | PA9 TX / PA10 RX, **PA8 = RS-485 DE** (set before DMA TX, cleared in TC IRQ `IRQ37_Handler 0x08004f1c`) | **Upstream link to the upper MCU** (full command set, section 1.4) |
| USART1 `0x40004400` | **115200**, DMA0 ch6 TX | PA2 / PA3 | **Downstream relay link** (robot-side; polled every 1 s, section 1.5) |
| USART2 `0x40004800` | **115200**, DMA0 ch1 TX | PB10 / PB11 (pull-up) | `A5` protocol to charger-transmitter module (section 1.7) |
| TIMER3 `0x40000800` | PWM, `FUN_0800c250(58000)` -> **58 kHz, 50 % duty**, ch0 | PB6 | Ultrasonic transducer drive. `FUN_08009eec` = PWM0 mode for 150 us then force-high = one burst |
| GPIO PA5 | push-pull | PA5 | 8-cycle pre-burst pattern, half-periods 300..700 us from table `0x0800f2a8` (4 selectable patterns), `FUN_0800f164` [M: transducer/driver keying or dock-ID preamble] |
| ADC0 `0x40012400` ch7 | continuous, DMA0 ch0 into 100-sample ring `0x20000b94`, **analog watchdog** | PA7 | Hydrophone envelope; watchdog IRQ (`IRQ18_Handler 0x0800499c`) timestamps threshold crossings (1024 / 256 counts, x3 while charging, `FUN_08005f68`) |
| ADC1 `0x40012800` inserted ch6/ch8/ch4 | round-robin from TIMER6 | PA6, PB0, PA4 | ch6 = charge current, ch8 = rail voltage (x11 divider), ch4 = 2.5 V reference (ratiometric correction when 2793..3411 counts) |
| TIMER5 `0x40001000` | 100 kHz tick, reload rewritten per symbol | - | Acoustic TX symbol scheduler (`FUN_08009f04`, 16-state jump table) |
| TIMER6 `0x40001400` | 10 kHz / 100 -> **10 ms tick** | - | 5 s beacon cadence, 1 s housekeeping, ADC1 channel sequencing (`IRQ55_Handler 0x08004d84`) |
| SysTick | **1 MHz** (`SystemCoreClock/1e6`) | - | 64-bit microsecond clock `0x200000b8` used for pulse timing |
| FWDGT `0x40003000` | fed each main-loop pass | - | watchdog |
| GPIO in PB9 | debounced x5 (`FUN_08006194`) | PB9 | Robot-present / dock-detect input -> enables PB5, reported as DP212 [M] |
| GPIO in PB12, PB13 | debounced, edge counters (cap 250) at `0x200001cb/1cd` | PB12/13 | unidentified switches/hall inputs [L] |
| GPIO out PB5 | `FUN_0800610c` (state `0x200001cf`) | PB5 | Charger-module power enable [M] |
| GPIO out PB7 (OD), PA0 | init only | | [L] |

### 1.3 Firmware entry points [H]
`Reset_Handler 0x080047d0` -> `main 0x080051b0`. Main loop: `FWDGT feed`, `FUN_08009110` (1 s downstream poll +
both AA55 parsers + acoustic command queueing), `FUN_0800bb10` (factory test, only when test mode set),
`FUN_08006e04` (A5 charger protocol + charge detection), `FUN_08006194` (inputs), `FUN_080052bc` (rail-voltage
hysteresis -> charger on/off), `FUN_08005420` (watchdog thresholds), `FUN_080054a4` (**self-reset if the current
reading is frozen for 120 s**, i.e. ADC stuck -> `NVIC_SystemReset`).

### 1.4 Upstream link (USART0, RS-485, 57600): `AA 55` frame dispatch [H]
Frame = `AA 55 00 cmd len_lo len_hi payload[len] sum8` (same framing the C3 uses; builder `FUN_0800976c`,
max payload 0xA0, sum over header+payload). Parser `FUN_08009374` -> dispatcher `FUN_08008adc` (jump table
`0x08008afc`, cmd 1..0x26). Unlisted commands are **forwarded verbatim to the downstream link**.

| cmd | condition | action |
|---|---|---|
| `0x01` | `payload[0]==4` | **Get version/ID**: reply cmd 1, 19 B: `04 01 00 01 01 05 06` + 12-byte GD32 UID (`0x1FFFF7E8`) = `[board 4][hw 1.0.1][sw 1.5.6][UID]`. Other targets forwarded. |
| `0x04` | - | **Write DP** (`FUN_0800786c` -> `FUN_080072f4`, section 1.6). Also forwarded downstream if the robot link flag is up and the DP is not 221. |
| `0x05` | - | ignored |
| `0x09` | - | **Query DP** list (`FUN_08007e0c`): locally-owned DPs answered as one cmd-5 report; all others re-sent downstream as cmd 9 |
| `0x0A` | `payload[0]==4` | **Enter bootloader** (section 1.9). |
| `0x25` | `payload[0]==4` | **Factory test mode on/off** (`0x20000ad8 = payload[1]`), reply cmd 0x25 `[09, state]` |
| `0x26` | `payload[0]==4`, test mode on | **Run test item** `payload[1]` (2..7) with `payload[2]*100` ms param; result reply cmd 0x26 `[09, item, result]` (result 0 fail / 1 pass / 2 / 0xFF pending) |

### 1.5 Downstream link (USART1, 115200) [H]
- Every 1 s (`FUN_08009110`) the lower sends **cmd 9 query `D1 32 0D`** (DP209, DP50, DP13), plus `01 48` (DP1,
  DP72) while the robot is on the charger (table `0x0800f288`). Suppressed for 20 s while a downstream OTA is
  in progress (`0x20000253`).
- Dispatcher `FUN_08008e44` (table `0x08008e6c`):
  - cmd 1 to id 4 -> version reply sent downstream; other ids forwarded upstream.
  - cmd 4 and cmd 9 from downstream are **dropped** (downstream cannot write/query the lower).
  - **cmd 5 reports** -> `FUN_08007a30`: DPs 1, 13, 50, 72, 209 are captured into RAM (`FUN_0800777c`) and
    *not* forwarded (the lower re-serves them with its own overrides); every other reported DP is forwarded upstream.
  - cmd 0x0A/0x0B/0x0D (OTA start/data/end, see 1.9) forwarded upstream and used to set/clear the OTA-busy flag.
  - cmd 0x13 -> reply cmd 0x13 `[04 01]` (presence/ping answer).
  - anything else forwarded upstream.
- Captured robot fields: DP209 bit1 -> "robot data link up" (`0x20000244`), bit2 -> `0x20000250`; DP50 2 bytes
  (`0x20000248`); DP13 4 bytes (`0x2000024c`); DP1 mode; DP72.

### 1.6 DPs owned by the lower [H for encoding, M/L for meaning]
Reports are `dp type len data` (types: 0 raw, 1 bool, 2 int LE, 4 enum).

| DP | type/len | source | meaning |
|---|---|---|---|
| 0 | enum/1 | acoustic robot state `0x2000004e` mapped 4->4, 5->1, 6->0x12, 7->0, else 3; forced 1 when on charger | cleaning status (as seen through the acoustic link). **Explains the "DP0 flickers while cleaning" observation**: it is only as fresh as the last acoustic telemetry frame. |
| 1 | enum/1 | last mode written / robot-reported | cleaning mode |
| 13 | bitmap/4 | robot DP13 copy, byte2 bit4 = `0x20000089`, byte2 bit3 = acoustic status flag `0x2000047d` | robot status bitmap + dock-side flags |
| 50 | raw/2 | `[charge_state][batt%]`: batt% from **acoustic telemetry** (`0x20000480`, 0..100) or, if 0 and the robot data link is up, robot-reported DP50; charge_state = "charging established" (`0x200001e9`) when docked | robot battery |
| 72 | bool/1 | `0x20000044` (skipped if 0xFF) | robot feature toggle (written via DP72) [L] |
| 209 | enum/1 | bit0 = docked OR acoustic link synced, bit1 = robot data link up, bit2 = downstream flag, bit3 = acoustic sync while docked | link/presence status |
| 210 | int/4 | rail voltage x1000 (`0x2000019c`, ADC1 ch8 x 3.3/4095 x 11) | charger rail voltage, mV [M]. **Shadowed**: the upper answers DP210 itself (dock battery mV), so the C3 never sees this one. |
| 211 | int/4 | `0x20000170` = ((5.0 - 3*Vadc)/1.56)*1000, IIR-filtered, valid if > -100 | **charge current, mA** [M]; live -1..180 noise matches an idle sensor |
| 212 | enum/1 | PB9 debounced | robot present / dock contact [M] |
| 213 | enum/1 | charger module reports coupling (`0x200001e8`, A5 byte 12 debounced x5) | **docked on charger** [H for source] |
| 214 | enum/1 | `0x2000004e` (init 5, forced 5 when docked) | **robot work-state code from acoustic telemetry**, not a fixed "dock type". It reads 5 because 5 = docked/charging. [M] (pywybot's "5 = solar dock type" is probably a coincidence of a docked robot) |
| 220 | raw/6 | `[PB5 on][I>800 mA][u16 A][u16 B]` from A5 reply bytes 4..7 | charger-module telemetry [M] |
| 221 | raw/3 | *written* from upstream; echoed back | dock-battery flags; byte0==1 && byte2 bit1 -> raises the ADC detector threshold x3 [M] |

DP **writes** handled (`FUN_080072f4`), each converted to an acoustic command (section 2):
DP0 (3=start -> cmd 1, 4=return -> cmd 10; replies DP0=0xFF "starting"), DP1 mode 0..8 (cmd 7 + value),
DP9 2-byte drive joystick (100,100 = neutral; quantized to cmd 2..6), DP11 return-to-dock (cmd 10, replies 1),
DP12 (cmd 7 + 8), DP72 (cmd 7 + 9/10), DP78 (4 -> cmd 10, 5 -> cmd 1), DP161 (cmd 12 + byte, sent 3x),
DP221 (stored, no acoustic). All acoustic commands are dropped while test mode is on.

### 1.7 Charger-transmitter module link (USART2, `A5` protocol) [H framing, M meaning]
- Request: `A5 01 cmd sum` (sum8 of preceding bytes). `0x10` = status poll (every 1 s while PB5 power is on),
  `0x11` and `0x12` = output control (sent from the rail-voltage hysteresis in `FUN_080052bc`/`FUN_08007034`
  and the timed sequence `FUN_080071e8`). Thresholds in .data: **27.2 V / 25.7 V** hysteresis, x5 one-second
  debounce. [M: 0x12 = enable, 0x11 = disable/hold]
- Reply cmd `0x10` (`FUN_08006cc0`): bytes 4-5 and 6-7 two big-endian u16 (reported in DP220), byte 8/9/10
  status bytes, **byte 12 = receiver coupled (0/1)** -> after 5 consistent replies sets "docked" (DP213), which
  also forces DP0=1, DP214=5 and the x3 acoustic threshold (charger noise).
- "Charging established" = docked AND current > 800 mA (500 + 300 from .data) for 2 s.
- The module is a separate board, its firmware is not in this repo (the cloud catalog's `power` entry
  `GD32F330C8` "power123H" is a different product line). [L that the A5 module is the Qi TX controller]

### 1.8 Factory self-test (cmd 0x25 / 0x26) [H mechanics, M meaning]
Item 2: PA5 pattern + burst loop; 3: hydrophone watchdog sees >= 3 pulses at 0x200 threshold; 4: acoustic
query (cmd 8) and decoder success count; 5: PB9 input toggles; 6: A5 module answers >= 3 polls; 7: decode at
0x100/0xC00 thresholds. Results come back as cmd 0x26 `[09][item][result]`.

### 1.9 Firmware update path (lower) [H app side, L bootloader side]
- Trigger: upstream (or downstream) cmd `0x0A` with payload `[04][u32 image_size]`.
  Guards: size > 2, **rail voltage > 23.5 V**, and the robot not mid-charge-handshake.
- `FUN_08006570` erases the **last 1 KB flash page** (address = `0x08000000 + (FLASH_KB-1)*1024`, flash size read
  from `0x1FFFF7E0`) and writes `{0x11223344, size, 8 B, 16 B config}`; replies cmd 0x0A `[.., 00]` (0x04 = refused),
  waits for TX, 100 ms, `NVIC_SystemReset` (`FUN_08006534`). The bootloader at `0x08000000` then takes the image.
- On normal boot `FUN_080066b8` rewrites the magic to **`0x32547697`** ("app confirmed") preserving the other
  fields; bytes 16..31 of that page also hold a persistent setting (`0x200001f0`, `FUN_0800680c`/`FUN_0800684a`).
- Cmds `0x0B` (data) and `0x0D` (end) are only *relayed* by the app (they target the bootloader / other boards).
  **Chunk size, CRC and erase strategy live in the 16 KB bootloader, which is not in these downloads.** The C3
  image is the sender and would show them (future work: xref the C3's AA55 builder for cmd 0x0B).
- No signature or encryption anywhere on the app side.

---

## 2. HOW ROBOT DATA REACHES THE DOCK

**Answer: an ultrasonic (58 kHz) acoustic link through the water, run by the lower MCU, using pulse-interval
coding.** This is the "sonar" in `sonar_station` / `sonar_robot`. It is not Qi in-band data, IR, RF, or contacts.
[H for mechanism, M for symbol semantics]

**Downlink (dock -> robot)** `FUN_08009f04` (TIMER5 IRQ state machine) + `FUN_08009110` (queueing):
- Each "ping" = PA5 preamble pattern (`FUN_0800f164`) + 150 us burst of 58 kHz PWM on PB6.
- Symbols are encoded in the time between pings, scheduled by rewriting the TIMER5 reload (5 ms per value step).
- Command codes in the event queue (`0x20000278`): 1 start, 2-6 drive directions, 7 "parameter follows"
  (value from a second queue, e.g. mode), 8 short status query, 9 ack/sync, 10 return to dock, 11 telemetry
  query, 12 value command (DP161).
- **Beacon**: TIMER6 fires a query every 5 s cycling 8, 8, 11 (status, status, full telemetry). This is also
  the homing beacon the robot steers to [M].

**Uplink (robot -> dock)** `IRQ18_Handler` -> `FUN_08005844` -> `FUN_0800a638`:
- ADC0 ch7 (PA7, hydrophone envelope) with the analog watchdog; each rising crossing is timestamped with the
  1 MHz clock into a 20-entry ring; crossings < 5 ms apart are merged (glitch/echo filter).
- The dock knows how many reply pulses to expect from the query it sent (`0x20000486`): 2 (ack, interval
  100 ms +/- 2.5 ms), 3 (status), 7 (telemetry).
- Each value is sent as a **pair of intervals** that must agree: `v = (t1 - 107.5 ms)/5 ms` and
  `v = (145 ms - t2)/5 ms` (3-pulse) or `(225 ms - t2)/5 ms` (7-pulse). Mismatched pairs are discarded.
- 3-pulse reply: status symbol 0..6 (`0x20000487`) driving flags `0x2000047c..47f` (one of them is DP13 byte2 bit3).
- 7-pulse reply: low nibble + high nibble = **robot battery %** (accepted if <= 100, -> DP50 byte1) and a third
  symbol = **robot work state** (-> DP0 via the mapping above, and DP214).
- Throughput is a few bytes every 5 s. That is why only battery + state are "live" while cleaning, and why
  DP0/DP209 flicker: the frame is lost whenever the robot is out of acoustic line of sight.

**Everything else** (serial, config, counters such as DP111/116/216, the 57-DP sweep) is not acoustic. It comes
from the **downstream UART (USART1)**, relayed in both directions by the lower (section 1.5), and that path is
only populated when the far end has a session with the robot. See section 4 for the open question of what that
far end is.

---

## 3. UPPER MCU: `DS20_Upper_MCU_V1.6.6` (board id 9, hw 0.12.1)

Re-decompiled with jump-table overrides (`FixJT.java`); GD32F130/150-class, GD32 SPL.

### 3.1 Role summary [H]
The upper MCU is **the "MCU" the C3 talks to**, and the dock's **power manager / UI**: it measures the dock's
7S Li-ion battery and solar panel, enables solar charging, runs the sleep/wake power state machine, drives the
RGB LEDs, buzzer and buttons, and bridges the C3 to the lower MCU over RS-485.

### 3.2 Links [H]
| USART | Pins | Baud | Peer |
|---|---|---|---|
| USART0 `0x40013800` | PA9 / PA10 | **115200** | **ESP32-C3** (GPIO21/20). RX only accepted while awake (power state 1 or 3). |
| USART1 `0x40004400` | PA2 / PA3, **PA7 = RS-485 DE** (high during TX, low on TC) | **57600** | **Lower MCU** USART0 (RS-485 pair, PA8 DE on the lower) |

Same `AA 55 00 cmd len payload sum8` framing on both. Board ids in payload[0]: 9 = upper, 4 = lower.

**C3 -> upper** (`FUN_0800a1b4`): 00 heartbeat answered locally (`10 10 00`); 01 version if id 9
(`09 | 00 0C 01 | 01 06 06 | UID@0x1FFFF7AC`) else forwarded; 02 empty ack, payload[1] = C3 network status
(drives LED); 04 write DP, snooped locally then **always forwarded** to the lower; 05 dropped; 09 query DP
(local/cached DPs answered, rest re-queried from the lower); 0A update request (section 3.6), forwarded if
id != 9; 13 reply `04 01 09 01` [L: board-presence list]; everything else forwarded unless factory mode.

**Lower -> upper** (`FUN_08009f68`): 01 version for id 9; 05 reports, cached DPs absorbed and the remainder
forwarded to the C3; 0A/0B/0D update traffic passed to the C3 with a busy flag (20 s timeout) that pauses the
upper's polling; 25/26 factory-test results; 04/09 dropped; others forwarded to the C3.

**Upper's own polling** (`FUN_0800a62c`, every 500 ms while awake): writes DP221 (dock battery) to the lower
and queries the lower for DPs 13, 50, 209, 212, 213, 220, 0, 214 (table `0x0800eb68`), so those are served to
the C3 from a cache.

### 3.3 DPs answered by the upper (`FUN_0800969c`)
| DP | type/len | meaning |
|---|---|---|
| 0, 13, 50, 209, 212, 213, 214, 220 | as lower | cached copies of the lower's values (13 byte2 bit4 overwritten locally) [H] |
| 161 | raw/1 | persisted setting in the flash parameter page (+0x10), 0..10, default 5 [H], meaning unknown |
| **210** | int/4 | **dock battery mV** (ADC ch8/PB0, x11) [H]. Shadows the lower's DP210. |
| **216** | int/4 | **solar panel mV** (ADC ch5/PA5, x11) [H] |
| **217** | int/4 | **battery charge current mA** (ADC ch1/PA1, 5 mOhm shunt, gain-39 amp) [H] |
| **221** | raw/3 | `[charge_state][dock SOC %][flags]`; flags bit0 charging, bit1 solar present, bit2 charging==1, bit3 charge-enable [H] |

All other ids (incl. DP211 = lower's charger current, and every robot DP) are forwarded to the lower.

**Live-data note [M]:** the logged DP221 `01 00 0A` = state 1, SOC 0 %, solar present + charge enable, and
(SUPERSEDED by the 2026-11-28 live read below: DP210 = 28 962 mV, pack healthy.) DP210 reading 5..27 means the **battery-voltage sense reads ~0 V** (a 7S pack should read ~25 000). That points
at a disconnected/dead dock pack or a broken PB0 divider; the dock stays up only because solar is present.

### 3.4 Hardware [H unless noted]
- ADC (4 ch x 16 averaged, ratiometric to a 2.5 V ref on ch4/PA4, IIR 0.8/0.2): battery V (PB0), current
  (PA1), solar V (PA5, also an EXTI wake source).
- SOC (`FUN_08005d58`): 7S Li-ion table 19.6 V = 0 % ... 29.37 V = 100 %, moves at most 1 % per 90 s.
- Thresholds (.data `0x0800ef6c`): 23.5 V min for update (and recall below it), 20.0 V shutdown without solar,
  27.2/25.7 V check-in hysteresis, solar present 28.5 V on / 18.0 V off, 28.0 V full, 100 mA charging,
  1100 mA high current.
- Charger: external IC; status inputs PB3 (charging, low) and PA15 (full, low); **PF1 = solar charge enable**,
  state machine `FUN_08006748` (needs solar > battery + 0.5 V). No MPPT/PWM in this MCU.
- **WS2812-type RGB LEDs** on PA8 (TIMER0 CH0 800 kHz + DMA); states: off, idle, robot charging, docked, alert
  (DP13), sleep, returning (DP0==4), low-battery refusal, updating.
- Buzzer PA12 (~2.7 kHz from TIMER13). Heartbeat toggle PB5. 100 Hz tick TIMER16.
- Buttons PA6, PB1 (EXTI wake). Button 0 long event -> writes **DP78 = 05** (start; refused if robot battery
  <= 20 %), button 1 -> **DP78 = 04** (recall) [M]. The upper also sends DP78=04 itself after 10 min (solar) or
  3 h idle-undocked, or when the dock battery is under 23.5 V.
- Rails: PA11 power latch, PB4/PB6/PB7 rail enables (PB7 probably C3/lower power) [M].
- **Power states** (`FUN_08004f28`): 0 off (battery < 20 V or 300 s disconnected), 1 awake, 2 deep sleep
  (WFI, RTC alarm about once a minute, button/EXTI/solar wake), 3 short check-in. This is why the C3 link goes
  dark: the upper stops accepting UART bytes outside states 1/3.

### 3.5 Diagnostics / factory
No fault-code tables and no hidden debug commands. Factory test is entered by a two-button sequence within
10 s; it drives the lower's cmd 0x25/0x26 test items (section 1.8) and shows pass/fail on the LEDs.

### 3.6 Firmware update (upper) [H app side]
Identical scheme to the lower: cmd `0x0A [09][u32 size]` (size > 2; from the C3 also battery > 23.5 V and robot
not mid-charge) -> write `{0x11223344, size}` to the last 1 KB flash page (FMC key `0x45670123`, `FUN_0800c148`),
reply `0A [09 00]` (`[09 04]` = refused), 100 ms, `NVIC_SystemReset`. On boot the app rewrites the magic to
`0x32547697`. Chunking/CRC are in the absent bootloader.

---

## 4. Topology (combined)

```
ESP32-C3 --UART0 115200--> UPPER (id 9, power/UI) --RS-485 57600--> LOWER (id 4, sonar) --USART1 115200--> ? (robot-side relay)
                                                                     |-- USART2 115200 "A5" --> charger-TX module
                                                                     '-- 58 kHz transducer + hydrophone <~~ water ~~> robot "sonar_robot"
```
- A C3 DP query is answered by the upper (dock power DPs), else by the lower (acoustic/charger DPs), else it
  goes out the lower's USART1. Robot-originated reports flow back the same way.
- **Open question [L]:** what sits on the lower's USART1. It answers robot DPs (209/50/13/1/72 and the rest
  of the 57-DP sweep such as 54/59/65/111/116/205) and can report "robot data link up" (DP209 bit1), so it is a
  gateway to the robot that is only sometimes connected (a radio or contact/charge-pad link module). It is not
  either MCU here, and its firmware is not in the catalog. Tracing the harness or sniffing that UART would
  settle it.

## 5. Practical takeaways for the local bridge
- DP0/DP50/DP214 while cleaning are acoustic-telemetry derived (refresh about every 5 s, lost out of acoustic
  range); keep using DP111/battery-trend for "is cleaning".
- DP214 = 5 is most likely "robot docked/charging" state, not a dock-type constant.
- New useful entities: DP216 solar mV, DP217 dock charge mA, DP211 robot-charger current mA, DP210 dock battery
  mV, DP221 `[state][SOC][flags]` (byte1 is SOC; it is genuinely 0 on this unit because battery V reads 0).
- Both MCUs can be put into their bootloaders with cmd 0x0A + target id, but without the bootloader protocol
  (cmd 0x0B data / 0x0D end, format unknown) that only bricks the update until power-cycled into the loader.
  Do not send 0x0A.


## Live BLE read 2026-11-28 10:47 (stock dock, read-only sweep: cmd 0x00/0x01/0x13/0x24/0x09 only)
Via the dock C3's BLE (EE01 write, replies on FF01; each over-BLE query is acked with cmd 0x1C `00`).
Robot was NOT advertising (not reachable by BLE).
| DP | raw | decoded |
|---|---|---|
| 0 | 01 | robot state stopped |
| 50 | 0010 | charge_state 0, **robot battery 16%** |
| 131 | d33e0000 | worktime 16083 s |
| 70 | a6210b6b | dock clock 2026-11-28 10:47:02 (correct) |
| 13 | 00000000 | no fault bits |
| 210 | 22710000 | **dock battery 28 962 mV** (healthy; the ~0 V reading earlier was not a dead pack) |
| 216 | 47720000 | solar/rail 29 255 mV |
| 217 | 26010000 | dock charge 294 mA |
| 211 | 6c000000 | robot-charger current 108 mA |
| 212 | 01 | robot present input high |
| 213 | 00 | **NOT seated on charger** |
| 214 | 05 | |
| 220 | 010000002800 | charger-module telemetry |
| 221 | 016407 | state 1, dock SOC 100% |
Also answered: 1=02, 17, 18, 77, 79 (schedule), 135, 140, 147, 161=05, 209=00, 222=01, 223, 224, 240=0xa70a, 242-247.
Robot-internal diagnostics (DP59 battery mV, DP60-62 currents, DP87-89 motor PWM, DP68 fault block) are NOT
relayed by the dock when the robot is off the charger; they need the robot's own BLE or a docked robot.
