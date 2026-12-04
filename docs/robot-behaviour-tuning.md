# Robot behaviour tuning: making it clean and dock more reliably

Host-side changes only (our replacement C3 firmware writing DPs the robot honours). No GD32 firmware
patching. Every item is grounded in docs/re-robot-behaviour.md with the function/address. Items are
tagged [SAFE] (understood, low risk), [TEST] (plausible, confirm live before trusting), or
[AVOID] (double-edged, do not auto-apply).

The robot decides almost everything by itself from hard-coded battery-VOLTAGE thresholds; it never
retries a failed dock. So the biggest wins are (a) taking over the return decision earlier and
(b) re-arming it when the robot gives up. All of this is manual or HA-driven until confirmed live.

## Commands we can issue (robot-direct DP writes over the host link)
| Intent | Write | Notes |
|---|---|---|
| Start cleaning | DP0 = 3 | refused below 21 % from the dock (0x0801d3ba) |
| Stop / idle | DP0 = 1 | |
| Cleaning mode | DP1 = 0..6 | Floor/Wall/Wall+Floor/Advanced/Water Line/Turbo/Eco |
| Return, acoustic homing | DP11 = 2 | immediate homing; better than the app's DP11=1 (wall-follow + wait) |
| Return, wall-follow | DP11 = 1 | what the app sends |
These are live in wybot-robot-bridge.yaml as the Start/Stop/Return buttons and the Cleaning Mode
select. A direct host-link write is not subject to the dock's 5-consecutive-acoustic-frame rule, so
single writes register (we send 3x for margin).

## Why docking and cleaning fail now (root causes)
- **Return is voltage-gated and late** (FUN_08014c50): homes only below 24.0 V and only if a dock
  frame was heard in the last 20 s; otherwise cleans to 22.5 V then parks at a wall and idles, no
  dock attempt.
- **Homing gives up silently** (0x080128a8): 20 s with no dock acoustic frame clears the homing
  state for good; nothing re-arms it.
- **Seated needs >= 400 mA for 3.1 s**, else 10 retries then idle near the dock.
- **Dead pressure sensor** cleared DP107 bit1, which removes waterline and top-of-wall detection;
  climbs now end only on a 25 s timeout (a large part of the erratic cleaning).
- **RTC/storage not currently faulted.** The 0x695 b5 storage/RTC fault bit is CLEAR in live data
  (DP13 = 0x80000000, i.e. only the 0x694 b7 "depth value stuck at 0" bit is set), so the RTC is not
  implicated; a non-firing DP19 vendor schedule is not evidence of an RTC fault.

## Recommended host policy (enable from HA after live command confirmation)
Watch the robot's own DP0 (state) and battery. On our C3 firmware the battery % is DP50 byte1 and
battery voltage is DP25 (mV).

1. [SAFE] **Own the return.** When cleaning (DP0=3) and battery <= 35-40 % (or DP25 <= ~24.5 V),
   press Return (DP11=2) yourself, before the robot's own 24.0 V trip. Earlier return = more reserve
   for the homing search, which has no low-battery exit.
2. [SAFE] **Re-arm on silent give-up.** If DP0 drops to 1 (idle) away from the charger with low
   battery, or charging has not started, press Return again. The robot never retries itself.
3. [SAFE] **Charging watchdog.** If DP0 is 1 (not 0xF charging) for ~1 min after a return, press
   Return again: the seat check gave up.
4. [SAFE] **Schedules from HA.** DP15/DP16 are discarded and DP19 depends on the RTC, so run
   start/stop and clean-time limits from HA (Start button, then Return after N minutes), not the
   vendor schedule.
5. [TEST] **Settings hygiene** (writes the robot honours, see section 4 of the RE doc):
   - DP8 <= 40 (floor slope; the >40 band is inverted by a firmware bug at 0x080166a8).
   - With the dead pressure sensor, lower DP5 (climb time; 100 = ~15 s) to reduce surface breaching.
   - DP2 = 0 for a rectangular pool re-squares heading on walls.
   - Pattern DPs use robot ranges: floor DP74, wall DP75, waterline DP76.

### Example HA automation (enable after confirming Return works live)
    # Pseudocode; wire to the wybot-robot entities once flashed.
    # trigger: Battery <= 38 and Robot State == "Cleaning"
    #   action: press button.wybot_robot_return_to_dock
    # trigger: Robot State == "Idle" for 60s AND Battery <= 40 AND Charge Current < 100mA
    #   action: press button.wybot_robot_return_to_dock   (re-arm / charging watchdog)

## The DP42 / DP107 question (SUPERSEDED: do NOT feed DP42/DP113) [AVOID]
DP42/DP113 are a >=1 Hz feed from the USART1 sub-board, NOT a host feed; the stock C3 never writes
them from the host (robot-c3-host-duties.md 3.1). The DP107 bit2 wall-range escape reads a wall-range
value at S+0x646..0x64c that the sub-board supplies, and host writes of DP42/DP113 land in those same
wall-range inputs. So:
- Feeding DP42/DP113 from the host would put GARBAGE into the wall-range cue and could trigger false
  wall escapes (worse cleaning) and otherwise mis-drive behaviour, so we do NOT feed them.
- `0x695 b2` is the sub-board DP42/DP113 feed watchdog, not a host keep-alive; host writes do not
  refresh it, and on the live robot b2 is clear (healthy sub-board). If the wall-range cue is ever
  bad, clear DP107 bit2 (and bit1) once after boot, e.g. write DP107 = 0x1FF9, so the stale/absent
  cue is ignored while every other escape (slip, entanglement, stalls, climb timeout) stays on.

## GD32 firmware patches (later, higher risk, needs SWD fallback)
If host-side tuning is not enough, docs/re-robot-behaviour.md section 5.2 lists exact byte patches to
extend the 20 s dropout timeout (0x080128a8), raise the return voltages (0x08014d8e / 0x08014e72),
lengthen the seat-retry window (0x08009288) and lower the 400 mA seat threshold (0x080092ca). These
are untested and the bootloader is unseen, so an SWD dump and read-protection check come first.
