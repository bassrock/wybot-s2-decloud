# Robot MCU behaviour RE: state machine, cleaning, return-to-dock, settings

Static analysis only of `WYBOT_S2P_main_V1.7.22_new.bin` (the installed version), linked at `0x08004000`.
Decompile: `wybot_firmware/decomp2/robot_0x08004000.c` (Ghidra project `ghidra2/proj/robot4000`). No device
was contacted. Date 2026-11-28. Builds on `re-robot-mcu.md` (DP table, faults, UARTs), `re-dock-mcus.md`
(acoustic link) and `re-app.md`.

Confidence: **[C]** read from code/constants, **[I]** strong inference, **[G]** guess needing bench data.
"S" is the state singleton (`FUN_080119a8`). "main" is the behaviour object `G_01a7c` (built in `FUN_08011a54`).

## 0. Structure in one paragraph

`FUN_0800a250` is the super-loop [C]. It calls about 40 periodic tasks, each self-rate-limited (period in ms):
RTC/boot `FUN_08011e90`, sensors `FUN_08012098` (10), LEDs `FUN_080122e0` (100), USART1 sonar scheduler
`FUN_080126d4`, start-from-dock `FUN_08013104` (100), nav sensing `FUN_08012a98` (100), **behaviour state machine
`FUN_08013d48` (100)**, manual `FUN_08014b08`, motor output `FUN_08012b8c`, network hold `FUN_080124f0`,
**battery/return trigger `FUN_08014c50` (1000)**, program selection `FUN_08013828`, **charge manager `FUN_0801527c`
(500)**, power/sleep `FUN_08014ee4` (100). Pointers fixed in `FUN_08011a54` [C]:

| main+ | points at | content |
|---|---|---|
| 0x4f8 | S+0x2ba | robot state (DP0) |
| 0x4bc | S+0x2a0 | nav block: +0x0c pitch, +0x18 posture class (S+0x2b8), +0x1a state, +0x1b DP1, +0x1c DP20, +0x1d..+0x20 DP73-76, +0x23 DP21, +0x24 DP22 |
| 0x4c0 | S+0x37e | motion command byte (DP99) + direction (DP100) |
| 0x4c4 | S+0x5d8 | battery block: +0 Vbat mV (DP25), +0xe charge current mA signed (DP110), +0x10 charger input mV (DP111), +0x22..0x24 motor A/B/pump status (DP27/29/31, 6 = stall), +0x27 DP50 byte0, +0x28 battery % (S+0x600), +0x29 coulomb count (DP205) |
| 0x4a8 | S+0x223 | motion config (speeds, ramps) |
| 0x4cc | S+0x202 | manual drive (DP10/DP9) |

## 1. Robot state machine (DP0 = S+0x2ba)

Values and names [C for transitions, I for names]:

| DP0 | Name | Entered from | Leaves to |
|---|---|---|---|
| 0 | manual / remote | DP9/DP10 write (unless state 0xC); acoustic drive codes 3-6 (5 frames) | DP0 write; idle timeout of manual frame (`FUN_08012b8c`) |
| 1 | idle / stopped | boot (`FUN_08015264`), seat check result, park-at-wall end, DP0 write | 2 (5 min idle while dock beacon code 8 heard in last 10 s, `FUN_08014ee4`), 6 (DP19 cycle set, after 10 s), 3 (acoustic start) |
| 2 | armed / auto-start | DP19 RTC alarm wake (`FUN_08011e90`), watchdog-reset resume (`S+0x7b2`), state 1 as above | 3 via `FUN_08013104` once launch sequence `FUN_0800f55c` succeeds; 1 at boot if Vbat < 22.5 V (`FUN_08014c50`); 6 if it cannot leave the dock (`FUN_0800f55c` writes state 6 after 7 / 3 failed drive-offs); 0xB (host cmd 0x02) |
| 3 | cleaning | DP0=3, acoustic start code 1 (5 frames), 2 -> 3 | 4 (battery, command, script op 0x44), 7 (fault) |
| 4 | returning | DP11 write, DP0=4, acoustic code 10 (5 frames), Vbat < 22.5 V, script op 0x44 | 1 (seated or gave up, park-at-wall done) |
| 6 | power-off pending (RTC alarm armed) | state 1 with DP19 cycle; 0xB after 600 s | 0xD after 1.5 s |
| 7 | error | over-current `0x694 b0`, behaviour codes `,` `.` `/`, `0x697 b6` (`FUN_08013d48` top) | DP0 write (clears 0x694 b0-b3, 0x697 b0) |
| 9 | factory test | host cmd 0x22 | |
| 0xB | network/pairing hold [G] | state 2 with host cmd 0x02 payload byte1 = 1, or byte0 = 4 (`FUN_080124f0`) | 2 when the status clears; 6 after 600 s |
| 0xC | special remote mode [G] | | |
| 0xD | off / sleep: saves stats, RTC, faults, then cuts power (HAL pin 4/5) | 6, 0x10 | power-on / RTC alarm |
| 0xE | OTA pass-through | cmd 0x0A-0x0E with target != 1 | 1 on cmd 0x0E |
| 0xF | charging | `FUN_0801527c`: receiver coupled flag `S+0x135a`==1 or charger input > 12000 mV, uptime >= 1.5 s | 0x10 on one sample < 12 V; 3 on start command if battery >= 21 % |
| 0x10 | charger lost | 0xF | 0xD after 3 s (`FUN_08014ee4`) |

Notes:
- **The DP0 write handler accepts any byte** (`FUN_0801d230`). The only guard is: state 0xF and battery < 21 % rejects the
  write (0x0801d3ba, `cmp r2,#0x14`) [C]. So the host can force 4 (return), 1 (stop), 3 (start) or even 0xD (off).
- Acoustic commands from the dock arrive as sonar-board frame 0x73 (`FUN_08013224`, code in `S+0x84d`, sequence in
  `S+0x84e`). A code acts only after **5 consecutive receptions** (`cmp r0,#4` at 0x0801365e) with gaps <= 3 s inside 8 s [C]:
  1 start, 3-6 drive, 8 status ping, 9 sync (sets `S+0x588`=2), 10 return, 0x70-0x76 program 0-6 into DP1, 0x78 spot.
- A watchdog (FWDGT) reset sets `S+0x7b2` (`rcu_flag 0x91D` read in the HAL init, decompile line ~2517) and
  makes 2 -> 3 immediate, with programs 0/10/30 switching to their "resume" behaviour 4/3 [C]. A crash mid-clean
  therefore resumes cleaning.

## 2. Cleaning programs and navigation

### 2.1 Program selection [C] (`FUN_08013828` -> `FUN_08012f44`)
DP1 picks which pattern DP feeds DP20 (the active program code); DP20 maps to behaviour DP21 / variant DP22:

| DP1 | Pattern source | DP20 values | Behaviour/variant |
|---|---|---|---|
| 0, 5, 6 | DP73 (0-9) | 0 / 1 / 2 | 1/0 (4/0 resume) / 5 / 7/0 |
| 1 floor | DP74 (10-19) | 10 / 11 / 12 / 13 | 1/1 (3/1 resume) / 0/2 / 0/3 / 0/4 |
| 2 wall | DP75 (20-29) | 20 / 21 | 1/0 / 0/3 |
| 3 waterline | DP76 (30-39) | 30 / 31 | 1/1 (4/1 resume) / 7/1 |
| 4 | fixed | 40 | 3/5 |

- In DP1=6 behaviour 5 becomes 0xB and 7 becomes 0xD; DP1=6 also scales drive speed 850/650 (eco/quick?) and DP1=5
  pins the pump at 1000 (`FUN_080077a8`) [C/G names]. Live: DP1=0, DP73=1 -> DP20=1, DP21=5, DP22=0, which matches.
- **DP numbering vs app** [I]: `re-app.md` says the app writes floor patterns 0x0A-0x0D to DP73 and wall 0x14/0x15 to
  DP74. The robot only accepts 0-9 on DP73, 10-19 on DP74, 20-29 on DP75, 30-39 on DP76 and silently ignores
  out-of-range values (returns "ok", stores nothing). Live values 1/12/21/31 agree with the robot ranges, so the app
  table in `re-app.md` is probably off by one DP. Writes with the wrong id are silently dropped.

### 2.2 Motion scripts [C] (`FUN_0800a510` planner, executor inlined in `FUN_08013d48` around 0x0800f8d0-0x0800fc50)
Each behaviour emits up to 15 records of 12 bytes at S+0x3a2: `{u8 op; f32 angle_rad; u16 speed; u32 dur_ms; s8 dir}`.
Ops: 0x00 straight until event (max dur), 0x09 timed drive, 0x0A timed drive then flip, 0x0B turn to heading+angle
(done at < 0.05 rad or 15 s), 0x0E/0x2A stop/hold, 0x0F settle for IMU (<= 8 s), 0x14 loop N (N from table
0x08021738 = 7/11/15, indexed by DP12), 0x44 end of script -> DP0=4 (go home).
- Behaviour 3: lawnmower turn (reverse 1.5 s, settle, +90 deg, shift 4-6 s, -90 deg, lane <= 150 s, literal 0x0800a500).
- Behaviour 5: reverse 3 s, settle, turn, straight to the wall.
- Behaviour 4: fan turns from angle table 0x080216e0 (30 deg x11 then 15), sign alternating every 12 legs.
- Behaviours 1/2/7/10 size legs from `nav+0xba` = half the last measured lane time (ring of 10 at `nav+0x90`, filled by
  the wall-hit code `FUN_08016aa0`).
- Spot (`FUN_0800e6bc`): square spiral, legs from table 0x080216f8 (3.0 to 13.5 s), repeated by op 0x14.
- Wall/climb scripts `FUN_0800e808`: climb time from DP5, DP6 (material) picks 3500/1200 vs 2500/600 ms timings.
- Sequencer `FUN_080170c8`: wall programs 20/21 capped at **30 min** (literal 0x08017540 = 0x1B7740), then switch to
  behaviour 5/0xB or 2. With no script running the direction flips every 6 min (literal 0x08014888) [C].
- **No overall clean-duration limit was found in the robot.** DP15 (clean time) and DP16 (delay) writes are accepted
  and discarded (`FUN_0801d230`, ids 0x0F-0x12 only check length) [C]. The session ends on battery, command, or a
  script op 0x44. A time limit, if any, is applied by the dock/C3 sending return.

### 2.3 Sensing
- **Posture class** `S+0x2b8` (`FUN_08016660`) [C]: pitch (deg) against lo/hi/110: 0 floor, 1/2 slope, 3/4 wall,
  5/6 past vertical (sign from roll). DP7=0: 25/45, DP7=2: 60/75, other: 40/65, DP7=1: lo = clamp(DP8+10, 40..60),
  hi = 50. **DP8 > 40 makes lo > hi and inverts the band** (`movw` hi = 50 at 0x080166a8) [C].
- **Wall hit** (`FUN_08016aa0`) [C/I]: posture enters slope/wall in the travel direction; wheels commanded but no
  motion (3-10 s); a current-like value above threshold for 5 s (DP107 bit9); a range pair `S+0x646..0x64c` below
  threshold for 0.8 s (DP107 bit2). `S+0x646..0x64c` is written from **host DP42/DP113**; 50 bad samples disables the
  feature and sets `0x695 b3` [I].
- **Climb timeout** (`FUN_08017804`) [C]: climbing > DP5 x 100 + 5000 ms (live 25 s) triggers the descend recovery.
- **Waterline / top of wall** (`FUN_080161d4`, `080162f0`, `08016370`, `08016570`, `08017920`) [C]: pressure (DP38)
  plateau/rise checks against surface baseline DP65 (+180/199). These run only while **DP107 bit1** is set, and
  `FUN_080161d4` clears bit1 (and sets `0x694 b7`) after DP38 reads 0 for 10 s. Live DP107 = 0x1FFD (default 0x1FFF)
  is exactly that [C]. Fallback without depth: a value > 800 during command 0x17 plus a sub-board range pair
  `S+0x847/0x849` [G].
- **Drive stall** (`FUN_08011800`): |I| > 300 debounced -> motor status 6 [C].

### 2.4 Escapes and the 0x697 bits (in `FUN_08013d48`, each gated by a DP107 bit) [C]
| Bit | Trigger / handler | Escape |
|---|---|---|
| 0x694 b1/b2 | drive stall, `FUN_08006f2c` (DP107 bit6) | reverse, flip, cmd 0x25 6 s; fatal after 3 cycles (`cmp r3,#2` at 0x08006fd2) |
| 0x694 b3 | pump stall, `FUN_08006eac` (bit5) | fatal after 2 |
| 0x697 b0 | pump jam, `FUN_08007054` | stop 5 s, reverse 8 s, 5 s, x5, then error state 7 |
| 0x697 b1 | entanglement, `FUN_08007220` (bit4) | reverse 8 s rising to 30 s |
| 0x697 b2 | wall slip, `FUN_080071a8` (bit3) | lowers grip gain by 0.1 [G] |
| 0x697 b3 | trapped, `FUN_08006b88` (bit7) | multi-step reverse + 60 deg turns |
| 0x697 b4 | climb timeout, `FUN_08007350` (bit8) | descend loop to the floor |

Only 0x697 b0 and b6 lead to state 7. b1-b4 are sticky latches (never cleared, logged at shutdown by
`FUN_08014ee4`): **reading DP13/DP68 after a run tells you which escapes fired**.

### 2.5 Likely causes of erratic cleaning [I]
1. Dead pressure sensor: waterline and top-of-wall detection are off, so climbs end only on the 25 s timeout or the
   110 deg class. Over/under-climbing and surface breaching follow.
2. One false wall hit halves the following legs (`nav+0xba` feedback loop), so coverage collapses into short legs.
3. Gyro drift over 30 min wall phases; with DP2 != 0 (live 3) the heading is never re-squared on wall contact.
4. DP8 > 40 band inversion (live 30 is fine).
5. SUPERSEDED (not a host duty): `0x695 b2` is fed by DP42/DP113 reports from the USART1 sub-board, not by
   host writes (robot-c3-host-duties.md 3.1), and on the live robot b2 is clear (healthy sub-board). Host
   writes of DP42/DP113 land in the wall-range inputs and can mis-drive behaviour, so do NOT feed DP42/DP113
   from the host.

## 3. Return-to-dock and docking

### 3.1 When it returns [C] (`FUN_08014c50`, every 1 s; `FUN_08013224`; DP11 callback)
- **Battery voltage, not percent.** In state 3, uptime >= 5 s, Vbat < **24000 mV** (`movw r2,#0x5dbf` at 0x08014d8e):
  if a dock frame was heard in the last 20 s (`S+0xf95`), the robot switches to program 10 (acoustic homing), sets
  `S+0x588`=2, clamps the shown % to 20. Without the link it keeps cleaning until Vbat < **22500 mV** (0x08014e72) and
  then sets state 4 with `S+0x588`=0, which is **park at a wall** (`FUN_0800f6c0`), then idle. No dock attempt.
- **Acoustic code 10** from the dock (5 consecutive frames), ignored in states 2, 6, 0xF, 0x10: state 4, `0x588`=2.
- **DP11 write**: state 4, payload copied to `S+0x588` (ignored in states 7 and 4). Value 1 (what the app sends) =
  wall-follow and wait for the link; **value 2 = acoustic homing immediately**.
- **DP0=4** directly.
- Battery % is a coulomb count (100 % = 18 720 000 mA s, about 5.2 Ah, 7S pack full at 28.5 V), re-synced to 10 % /
  20 % at the voltage thresholds, so % can jump.
- **Silent downgrade** (`FUN_080126d4`, `movw r0,#0x4e20` at 0x080128a8): after **20 s with no 0x73 frame** both
  `S+0xf95` and `S+0x588` clear; an acoustic return becomes park-at-wall, then idle [C].
- Starting from the dock is refused below 21 % (DP0 write 0x0801d3ba, acoustic start 0x080135f6) [C].

### 3.2 How it finds the dock [C structure, I meaning] (`FUN_08008660`, tail of `FUN_08013d48` when state 4 and `0x588`==2)
- Only acoustics plus IMU heading and posture. The sonar board (USART1, frame 0x73 block at `S+0x82b`) gives:
  DP115 = time difference between two hydrophones (sign = bearing); DP120/121 = two level/range values (mean > 650 far,
  < 381 near, trusted when DP117 `0x843` < 2000); DP125 second range; DP124 last downlink code.
- Steering `FUN_08008470`: heading nudges 1-30 deg, saturating at +/-1000.
- Phases (fresh frames only): 10 rotate-and-scan (7, or 5 after 30 s, samples of each sign; 90 s limit) -> 0xB, 0xC ->
  0xD track (slow down on DP42/DP113 wall cue; 25 s then back to search) -> 0x1E/0x1F on the wall (posture 3, needs
  6 frames within +/-4500 in 10 s; > 10 frames or timeout -> abort 0x29) -> 0x20/0x22 final climb at speed 450, distance
  from acoustics then depth (depth only when the pressure sensor is valid, `S+0x1349`) -> 0x23-0x26 centre (6-sample
  average, +/-1700; 50 s / 30 s timeouts assume contact) -> 0x21 final push 30 s.
- Overrides each tick: any posture change resets the phase; a > 1 s gap between calls resets to search; charge current
  > 400 mA or receiver flag jumps to contact (0x27); > 4 re-alignments -> abort 0x29 (reverse 5 s, then hold 0x2A
  with no exit except a posture change).
- **No overall time limit and no low-battery exit in state 4.**

### 3.3 Seated and charging [C]
- Seat check (phase 0x28): charge current >= 401 mA (`cmp.w r3,#0x190` at 0x080092ca) or receiver flag `S+0x135a`
  for 31 ticks (3.1 s). Success: state 1 and `S+0x100c|=4`, then the charge manager moves to 0xF. Failure: after 60 s
  (`movw r3,#0xea5f` at 0x08009288) back off 3 s and push again, **10 retries, then state 1 anyway** (idle near the dock).
- Charge receiver: a third protocol on the USART1 bus, request `A5 01 10 B6` every 1 s (`FUN_0801efd2`), reply cmd
  0x10 (`FUN_0801ef74`) fills `S+0x1351..0x135a` (0x135a = coupled, valid 2 s).
- Charge manager `FUN_0801527c` (500 ms): enters 0xF on coupled flag or Vin > 12000 mV (0x0801544c); one sample < 12 V
  -> 0x10 -> power off 3 s later. Taper pause when current < 300 mA (0x0801549e) or 300-450 mA for 5 counts; resumes
  when Vin >= Vbat - 499 or after 600 s. Full at Vin and Vbat >= 28501 mV. While charging and vertical
  (`S+0x100d`) the pressure baseline DP66 is re-captured hourly (`FUN_08012e68`, if DP38 in 8000-12000).

### 3.4 Plausible causes of "won't dock / won't charge" [I]
1. **Acoustic dropout > 20 s** permanently turns the return into a wall park, then idle. Nothing re-arms it.
2. **Frame-rate assumptions.** Phases 0x1F/0x24 and the 5-frame command rule need roughly 0.6-0.75 frames/s. The dock
   beacon in `re-dock-mcus.md` is one query per 5 s, so the on-wall phase would always abort and the centring phase
   would end in a blind push [G until the real cadence is measured].
3. **Late threshold.** 24.0 V under load (about 3.43 V/cell) plus unbounded search/retries can flatten the battery
   mid-homing; without a link it waits until 22.5 V and never tries to dock.
4. **Weak coupling.** < 400 mA fails the seat check (ends idle on or near the dock); in 0xF the 300 mA taper cut-off
   pauses charge for up to 10 min at a time.
5. **Posture flicker at the dock lip** (class 3 vs 4) and stall recoveries restart homing from search; over-current
   goes straight to state 7.
6. **Dead pressure sensor** removes the depth cues from the final approach (and the waterline logic).
7. **RTC fault** `0x695 b5` (live; object main+0x490 failed get/set/alarm, not storage as `re-robot-mcu.md` says): the
   DP19 cycle wake-up may never fire.
8. **Leaving the dock**: `FUN_0800f55c` (2 -> 3) waits up to 55 s for in-water (`S+0x2fd`), tries to drive off for
   5.5 s, and if the robot is still on the wall after 7 (or 3) tries it writes state 6 (power off). A scheduled start can
   end as a silent shutdown.

## 4. Writable settings DPs

All write paths are `FUN_0801d230` (store) then `FUN_08013a64` (side effects, `decomp2/dpcb.c`). "Persisted" means the
callback calls the storage object (main+0x5c) [C]. Defaults from `FUN_08019408`, load from `FUN_08018eac`.

| DP | Store | Len | Range / units | Effect | Persisted |
|---|---|---|---|---|---|
| 2 pool shape | S+0x1f9 | 1 | default 3 | DP2 == 0 enables heading re-capture on wall contact (`FUN_080170c8`, behaviours 6/7/0xC/0xD); also read by the planner `FUN_0800a510` | yes (vt+0x60) |
| 3 | S+0x1f1 | 4 (u16) | default 500 | **no reader found** outside load/report [I] | loaded at boot, no save callback [I] |
| 4 | S+0x1f3 | 4 (u16) | default 300 | **no reader found** [I] | as DP3 |
| 5 climb time | S+0x1f7 | 4 (u16) | x100 ms, + 5 s; default 200 = 25 s | climb timeout (`FUN_08017804`), wall script timing (`FUN_0800e808`) | no callback [I] |
| 6 material | S+0x1fc | 1 | 0 / 2-3 / other | wall script timings; at boot sets motor params S+0x264/0x268 (0: 950/950/750, 2-3: 1150/1050/950) | yes (vt+0x7c) |
| 7 floor shape | S+0x1fa | 1 | 0, 1, 2, other | posture thresholds (2.3) | yes (vt+0x74) |
| 8 floor slope | S+0x1fb | 4 (low byte) | degrees, default 30; use <= 40 | posture lo threshold when DP7=1 | no callback |
| 12 spot | S+0x7a4 | <= 2 | index 0-2 | in manual (state 0) runs spot spiral, loop count 7/11/15 | no |
| 14 calibrate | S+0x676 | <= 2 | 0 = IMU offset cal (robot level), 1 = pressure surface baseline (DP38 must be 8000-11500) | result in S+0x677 (1 fail, 2 ok); both results saved by the sensor objects | result yes |
| 19 cycle | S+0x6ae/0x6af/0x6b0 | 3 | [enable][interval hours, default 24][byte2, default 50] | if enabled, idle (1) arms an RTC alarm interval hours ahead, goes 6 -> 0xD off, wakes into 2. byte2 is only reported (also shows as DP15) | not via callback; reloaded? [G] |
| 20 program | S+0x2bc | 1 | 0-2, 10-13, 20, 21, 30, 31, 40, 60 | recomputed from DP1/DP73-76 when they change; a direct write only matters at the next start/resume [I] | no |
| 21 behaviour | S+0x2c3 | 1 | | live planner behaviour id; direct write changes the running planner (risky) | no |
| 22 variant | S+0x2c4 | 1 | | behaviour variant | no |
| 69 | S+0x6e1 | 2 | | passed to the LED object (main+0x70 vt+0x30): LED override/test [G] | no |
| 71 | S+0x1fd | 5 | | **read-only** nav event bitmap (built by `FUN_08019144`/`FUN_08019028`, bits latched 2 s); writes accepted and ignored. Useful live debug | no |
| 73-76 patterns | S+0x2bd..0x2c0 | 1 | 0-9 / 10-19 / 20-29 / 30-39, out of range silently ignored | feed DP20 via DP1 | yes (vt+0x50..0x5c) |
| 106 sensor override | S+0x216..0x221 | 12 | 6 x u16, 0 = no override | **overrides battery block fields** each cycle (`FUN_08010db0`): Vbat, three others, charger Vin ([8]), current ([7]). Latched until reboot. Test hook; never write it in normal use | no |
| 107 feature mask | S+0x81c | 2 | default 0x1FFF | enables the protective/escape behaviours: bit1 depth logic, bit2 wall range cue, bit3 slip, bit4 entanglement, bit5 pump stall, bit6 drive stall, bit7 trapped, bit8 climb timeout, bit9 current wall cue, bit11 `FUN_08007490` | no (resets to 0x1FFF on boot; firmware clears bit1 on pressure loss) |

Also relevant: DP0 (any value, see 1), DP1 (S+0x2bb, 0-6; persisted through the program change path `FUN_08013828`
vt+0x48), DP11 (1 or 2, see 3.1), DP15-18 (accepted, discarded), DP42/DP113 (host feed, see 2.3).

## 5. Improvement options, ranked by risk

### 5.1 Host-only (replacement C3 firmware writing DPs / commands), no flash change
1. **Do NOT feed DP42/DP113 (SUPERSEDED).** The stock C3 never writes DP42/DP113 from the host; `0x695 b2` is
   fed by the USART1 sub-board (robot-c3-host-duties.md 3.1), and host writes of DP42/DP113 land in the
   wall-range inputs and can mis-drive behaviour. If the (sub-board) wall-range cue is ever bad, clear DP107
   bit2 (write 0x1FFB) after each boot instead.
2. **Own the return decision.** Watch the acoustic battery % (dock DP50) and DP0; send return at 35-40 % instead of
   waiting for 24.0 V. Use DP11 = [02] (acoustic homing) rather than [01].
3. **Re-send return.** If DP0 drops to 1 while away from the dock with low battery, or the dock reports no acoustic link
   for > 20 s and the link comes back, re-send DP11/command 10. The firmware never retries by itself.
4. **Burst acoustic commands.** The robot needs 5 consecutive receptions: send return/start through the dock as a
   burst (about 1 Hz for >= 10 s) and check DP0 afterwards.
5. **Charging watchdog.** If DP0 is 1 (not 0xF) for a minute after a return, re-send return (the seat check gave up).
6. **Settings hygiene.** Keep DP8 <= 40; with the dead pressure sensor lower DP5 (for example 100 = 15 s climb) to
   reduce surface breaching; try DP2 = 0 for a rectangular pool so the heading is re-squared on walls [G]; write the
   pattern DPs with the robot ranges (floor on DP74, wall on DP75, waterline on DP76).
7. **Schedules on the host.** DP15/DP16 are ignored and DP19 depends on the faulty RTC: schedule starts from Home
   Assistant (DP0=3 through the dock) and enforce a clean-time limit by sending return.
8. **Diagnostics.** Log DP13/DP68 (0x697 latches), DP71, DP99, DP21/22, DP110/111, DP115-126 during runs; this is the
   data needed to tune everything below.

### 5.2 Small binary patches to the GD32 app
The app has no signature; integrity is the frame sum, offset echo and the MD5 of the whole `.bin`, which the sender
recomputes. The bootloader is unseen, so any patch needs an SWD fallback and a read-protection check first
(`re-bootloader-and-subboards.md` 1.3). File offset in the `.bin` = address - 0x08004000 + 4 (the 4-byte length
prefix). All current bytes below were re-read from `stripped/WYBOT_S2P_main_V1.7.22_new.img` [C].

| Rank | Address | Current bytes | Change | Why |
|---|---|---|---|---|
| 1 | 0x080128a8 | `44 f6 20 60` (movw r0,#20000) | `4e f6 60 20` (60000) | tolerate 60 s acoustic dropouts before abandoning a return |
| 2 | 0x08014d8e | `45 f6 bf 52` (movw r2,#23999) | e.g. `46 f6 6f 62` (25199) | earlier return when the link is up [G value] |
| 3 | 0x08014e72 | `45 f2 e3 70` (movw r0,#22499) | raise | earlier blind return without link |
| 4 | 0x08009288 | `4e f6 5f 23` (movw r3,#59999) | about 90000 | longer push before seat retry |
| 5 | 0x080092ca | `b3 f5 c8 7f` (cmp.w r3,#400) | about 250 mA (`b3 f5 7a 7f`) | accept weaker coupling as seated (also check 0x0800872a) |
| 6 | 0x0801549e | cmp.w #300 taper cut-off | lower | fewer 10-minute charge pauses |
| 7 | 0x080166a8 | `4f f0 32 02` (mov r2,#50) | make hi >= lo | remove the DP8 band inversion (host fix: DP8 <= 40) |
| 8 | 0x08017540 | literal `40 77 1b 00` (30 min) | e.g. `a0 bb 0d 00` (15 min) | shorter wall phases (less heading drift) |
| 9 | 0x0800a500 | literal `f0 49 02 00` (150 s) | smaller | cap lane length |
| 10 | 0x08006fd2 | `02 2b` (cmp r3,#2) | `04 2b` | 5 drive-stall cycles before fatal error |
| 11 | 0x080156a0 | `10 22` (movs r2,#0x10) | `01 22` | a Vin blip goes to idle instead of power-off (changes lift-off behaviour) |

Not patched here, but worth a follow-up: a state-4 low-battery or overall time exit, and an automatic retry of the
acoustic return after a dropout. Both need new code, so they are better done host-side (5.1 items 2-5).

## 6. Open questions for the bench
1. Real 0x73 frame rate while homing (settles 3.4 item 2).
2. What `S+0x646..0x64c` (DP42/DP113) really carry and what the stock C3 sends.
3. RTC device behind main+0x490 and why it fails.
4. Charge current seen at seat time on this dock (is 400 mA marginal?).
