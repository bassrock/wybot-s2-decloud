# WYBOT / Winny Go Android app: static RE

Static analysis only (2026-11-28). No server, MQTT, or device contact.

Confidence tags: **[C]** read directly from code/constants, **[I]** strong inference, **[G]** guess.

## 0. Method and evidence locations

- Input: `extracts/apk_extract/lib/arm64-v8a/libapp.so` (identical to `extracts/libapp_arm64.so`) + `libflutter.so`.
- Snapshot hash `d91c0e6f35f0eb2e44124e8f42aa44a7` = **Dart 3.7.2**, android arm64, compressed pointers, product, not obfuscated.
- **Blutter built and ran cleanly** (`~/tools/blutter`, venv in `~/tools/blutter/.venv`). Output: `~/tools/wybot_out/` (`asm/WYBOT/**` per-source-file annotated asm with real class/method names, `pp.txt` object pool, `objs.txt` constants).
  Helper filters + extracted tables: `~/tools/wybot_work/` (`en.tsv` = all 357 English l10n keys/strings, `fn.py`/`flt.py`/`frames.py`).
- The Java side (`WYBOT_decompiled`) is only the `flutter_ttc_ble` plugin (`com/ble/ble/BleService.java`); all logic is Dart.
- Reading Blutter asm: Smi immediates in stores are **tagged** (value x2), e.g. `r16 = 340` = `0xAA`. Durations are raw microseconds in `objs.txt`.
- Key source files (paths under `~/tools/wybot_out/asm/WYBOT/`):
  `ble/ble_impl.dart` (all BLE frame builders), `ble/ble_parse_data.dart` (BLE RX parser), `mqt/mqtt_client.dart` (MQTT DP parser `parseDataFromServer`), `ble/recv_data_view_model.dart` (state fields), `fwPages/bt_ota_*.dart` (BLE OTA), `model/kinds_key_value.dart` (lookup tables), `generated/intl/messages_en.dart` (strings).

BLE transport [C]: service `0x00EE` / char `0xEE01` (write, command channel) and service `0x00FF` / char `0xFF01` (notify). Frames are the same `AA 55 00 | cmd | len LE | payload | sum8` as the UART protocol (`protocol-confirmed.md`); the C3 is a transparent relay.

## 1. Fault / error codes

### 1.1 Robot fault bitmap (DP13 / DP68): the app has NO mapping [C]
- **MQTT parser** (`WYMqttClient::parseDataFromServer`, 0xb50b7c): the DP-id switch handles 0x0C then branches `cmp x2,#0xc; b.gt skip`, so **DP13 is dropped**. No 0x44 (DP68) case.
- **BLE parser** (`ParseBleData::parseDate`, 0xd01ea0): in the 56-byte status frame it only checks that byte 34 == `0x0D` (DP13 present) as a framing guard, then **never reads the 4 data bytes**. A standalone DP68 frame (`id 0x44, type 1, len 4`) is recognised and ignored (and would not even match the robot's raw/16 DP68).
- No l10n key, hard-coded string, or table anywhere maps fault bits to text (searched all 162 WYBOT asm files for error/fault/stuck/motor/jam/trapped/overheat).
- So: **the firmware fault table in `re-robot-mcu.md` 2.3 is the only source of truth.** Our bridge can do better than the stock app here.

### 1.2 Status/warning texts the app does show (not fault-bit driven)
| l10n key | English | Driven by | Used on |
|---|---|---|---|
| `communicationIsOff` | Underwater communication interrupted, please ensure the robot is submerged in the pool. | sonar link state | SP20 page [C], not DS20 |
| `dockerWorkingStateRed/Yellow/Blue` | Error / Standby / (blue) | dock working state ("DS20 charging pile and underwater pile working state" comment) | defined, **unused** [C] |
| `dirtCollectorDrawerNotInstalled`, `underwaterStandby`, `lowPowerOperationNotice1` (dock < 50%, self-clean can't start), `pickUpNotice` | | S3 page only | [C] |
| `lowPowerOperationNotice` | Battery too low to complete mapping | vision/mapping models | [C] |
| `upgradeNoDevice`, `checkDockUpdateFailed`, `beforeDeviceUpdateNotice2` | BLE device not found | OTA pages | [C] |

The DS20 page (`devicePages/deviceS2svPage.dart`, route `/deviceS2SvPage`, selected when the dock name is DS20/DS20V) shows only status texts: `chargingRobot`, `chargingOnStation`, `standbyOnStation`, `cleaningInProgress`, `returningToStation`, `checkingStatus`, chosen from `batteryState` (DP50 byte0), `dockState` (DP213), `deviceWorkState`/`backState` (DP0/DP11) [C fields, I exact logic].

### 1.3 BLE OTA error codes (app-internal) [C]
`BTOtaErrorInfo.errorMessage` (`model/kinds_key_value.dart`), stored in `ReceivedDataViewModel.otaErrorCode`, English only, not localised:
| code | message | set where |
|---|---|---|
| 0 | (ok) | |
| 10 | Downloading file from server failed | download `onError` |
| 15 | Downloading file from server ok, but MD5 verification failed | local md5 != server md5 |
| 20 | starting OTA cmd failed, can not enter into boot | `0x0A` reply status == 4 twice |
| 30 | sending file to device failed | a `0x0B` chunk got no reply after 5 retries |
| 40 | sending file finished, but device upgrading failed | `0x0D` reply status == 4 |
| 50 | it is over time for upgrading, please try again | 180 s page watchdog |

### 1.4 Device-side OTA errCodes (MQTT `/device/OTA/post_errcode/`, 0x71-0x78 and 1-8) [C]
`OtaUpgradeErrorCodeDataModel` = `{boardID, errCode}`. `parseOTAErrorCodeFromDevice` (0xb56bf8) just writes the raw `errCode` into the same `otaErrorCode` field. **There is no table for these codes**; any non-zero value only produces the generic `upgradeFailed` / `upgradeFailedDetail` ("Something went wrong...") UI. Meanings must come from the C3 RE (`re-c3-ota-relay.md` 4.4).

## 2. DP semantics (app view, reconciled)

### 2.1 What the app WRITES / QUERIES (`BleImpl`, frame headers decoded) [C]
MQTT `send_transparent_data` carries the identical frames.
| Method | Frame | DP / meaning |
|---|---|---|
| `setRunningMode` | `04` DP0 enum | start/stop/etc (3 = start, 1 = stop) |
| `setCleanMode` / `setDebugCleanMode` | `04` DP1 enum | cleaning mode |
| `setPoolShape` / `setPoolMaterial` / `setFloorShape` | `04` DP2 / DP6 / DP7 enum | pool shape / material / floor shape (`setPoolAll` writes all 3 in one frame) |
| `sendManualModeEvent` | `04` DP9 raw 2 | remote-control joystick (matches robot DP9 manual drive) |
| `sendManualModePumpEvent` | `04` DP10 raw 2 | remote-control pump |
| `setAutoBack` / `getBackState` | `04` DP11 raw 1 (=1) | return to dock |
| `setCleanArea` | `04` DP12 raw 2 | area cleaning |
| `setCalibSensor` / `getCalibSensorState` | `04` DP14 enum | gyro/attitude calibration ("place the robot horizontally"); state -> `calibrateState` |
| `setCleanTime` | `04` DP15 int 4 | clean duration |
| `setDelayTime` | `04` DP16 int 4 | delayed start |
| `setWeekReservationDay` | `04` DP17 bitmap 1 | (legacy) schedule day mask |
| `setWeekReservationTime` | `04` DP18 int 4 | (legacy) schedule time |
| `setIntervalTimeClean` | `04` DP19 raw 3 | cycle timer `[isSet][day][time]` |
| `setEnableVisionMode` | `04` DP72 bool | AI vision mode |
| `setFloorPathMode` / `setWallPathMode` | `04` DP73 / DP74 enum | path pattern; floor values 0x0A-0x0D, wall 0x14/0x15 (matches robot DP73-76 ranges) |
| `getAllCleanPathMode` | `09` [0x49 0x4A 0x4B 0x4C] | queries DP73-76 |
| `getWeekReservationDayAndTime` | `09` DP77 | weekly schedule |
| (`AA55000527004d0024...` / `...0512004d000f...`) | `04` DP77 raw 36 / raw 15 | weekly schedule write |
| `getRobotFunctionInfo` | `09` DP79 | capability info |
| `setWeeklyCleanMux` | `04` DP135 int 4 | weekly clean mode mux [I] |
| `setNavigation` | `04` DP141 raw 18 | vision test page only |
| `setPHSensor` / `setPHCalibrate` | `09`/`04` DP142 | F1 pH |
| `setHeavyDirtModeBT` | `04` DP145 bool | extra-dirty pool |
| `setRebuildMap` | `04` DP149 raw 6 | rebuild vision map |
| `setSelfClean4Dock` | `04` DP154 enum | dock self-clean (other docks) |
| `setAutoRunMode` | `04` DP207 raw 1 | F1 auto run |
| `setLowPowerMode` | `04` DP222 raw 1 = 1 | **sent on every app connect** (seen 2-6x per capture) [C] |
| `getProductInfo(dev)` | `01 [dev]` | version of board dev (captures query 1, 3, 4, 9) |
| `getDeviceList` | `13` (empty) | board list (robot MCU answers `02 01 03 01 01 01`) |
| `sendAutoBindDevice4DockOk` | `12 [01]` (`12 [10]` vision) | binding ack |
| `setLocalZoneTime` | `1C` 8 B | `[01][yy][mm][dd][hh][mi][ss][wday]` (capture: `01 1a 01 11 16 16 02 06`) [I] |
| `sendTimeStampToDevice` | `1D` 6 B | time |
| `sendPairStateToDevice` | `15` 2 B | pairing |
| Wi-Fi | `2A` ssid, `2B` pass, `03` apply/reset, `2C` state, `2D` scan | provisioning |
| `setDebugData` | raw ASCII `Hello` (not framed) | vision test page only |

**Never used by the app** [C]: cmd `0x20/0x21` (factory blob), `0x22` (test mode), `0x24`, `0x25/0x26` (dock self-test), `0x60`, any factory reset; DP 0x46 is only read as system time. No query or parse of the diagnostic DPs (DP23-40, 44-66, 81-130: IMU, battery mV DP59, currents DP60-62, motor PWM DP87-89, pressure DP38).

### 2.2 What the app READS (BLE `parseDate` + MQTT `parseDataFromServer`) [C unless marked]
| DP | App name (log string / field) | Encoding as parsed | vs pywybot / firmware |
|---|---|---|---|
| 0 | "running mode" -> `startCleaningState`, `deviceWorkState`, `check00State` | enum; 1 stopped, 3 cleaning (`isSelfClean` flag set when ==3), 4 -> `pickUpState`, 255 starting, 0x13/0x14 -> `mapStep` (mapping) | pywybot OK; 4 is "pick-up/returning", not just return |
| 1 | cleanMode | enum | OK |
| 2 / 6 / 7 | poolShape / pool material / floor shape | enum | robot DP2/6/7 "persisted settings" = these |
| 11 | `backState` | raw, value = last byte | OK |
| 12 | (bool via "0100" compare) | raw 2 | robot "config pair" = clean area |
| 14 | `calibrateState` ("sensor state") | enum | robot DP14 "[G] actuator" is really **sensor calibration** |
| 15 / 16 | `cleanTime` / `delayCleanTime` | int 4 | |
| 17-19 | week day / time / cycle `isSet, cycleDay, cycleTime` | | robot DP19 raw/3 OK |
| 41 | "DP_ID_TEMPERATURE_DATA" | int32 LE, only logged, no scaling | robot DP41 "second sensor + DP67 offset" = **water temperature** [I] |
| 50 | `batteryState` (byte0: 0 unplugged, 1 charging, 2 charged), `batteryLevel` (byte1 %) | raw 2 (F1: 3, byte "charging source") | OK |
| 70 | system time | int 4 | F1 |
| 72 | `enableVisionModeValue` | bool | |
| 73 / 74 | `cleanPathFloor` / `cleanPathWall` | enum | |
| 77 | **weekly schedule** (`parseWeekReservation`) | len 15: `[dayMask][7 x (hour, min)]`; len 36: `[dayMask][7 x 5 B]` with clean mode at +4 (`cleanMode4WeekClean0..6`) | pywybot calls this "unknown 36-byte" |
| 79 | **robot function / capability info** (`parseRobotFunctionData`) | raw 12: byte0-1 funcMode (`hasHeavyDirtFun`, `hasAutoRunFun`), byte4 floor-pattern bitmap (star/S/cross), byte5 wall-pattern bitmap (normal/H/N/V), byte11 `hasVisionModeFun` [I bit layout] | **pywybot "schedule" is wrong** |
| 131 | "working time" (MQTT) / "leave working time" (BLE status frame) | int32 LE | pywybot "working time s"; "leave" likely = remaining; units unproven (28315 while cleaning, 156288 docked) [G] |
| 140 | `devicePositon` x/y/z | 3 floats | vision |
| 142 | pH x100 / temp x10 | | F1 |
| 145 | heavy dirt | bool | |
| 147 / 148 / 149 | dockSelfCleanState / map progress+upload+error / mappingState | | vision/S3 |
| 207 | autoRunMode | | F1 |
| 209 | **`sonarState`** ("sona state") | enum (1/3 seen) | pywybot "device status" is really the acoustic link state |
| 212 | **"inWaterState"** | enum, only logged | pywybot "connected" |
| 213 | **`dockState`** ("docker state") | enum 0/1 | = docked, OK |
| 214 | **`cleanStep`** ("clean 0xD6 state", MQTT log says "delay value") | enum; 0 while cleaning, 5 when docked in captures | **pywybot "dock type, 5 = Solar" is almost certainly wrong** [I] |
| 221 | `dockBatteryState` (byte0), `dockBatteryLevel` (byte1 %), `dockBatterySource` (byte2) | raw 3 | pywybot byte1 OK; byte2 = charge source (0x07/0x0A seen) |
| 222 | **`dockLowPowerState`** | raw 1 | pywybot "solar charging" is wrong; app also writes it |
| 223 | (none) | bitmap 4, not parsed | |
| 224 | `isDockInner` | | |

The DS20 status frame (56 B) parsed by fixed offsets: `DP0, DP50, DP131, DP209, DP213, DP214, DP13, DP212, DP221, DP222, DP223` (capture `stopped.pklg`: `00 04 01 03 | 32 00 02 00 5a | 83 02 04 9b6e0000 | d1 04 01 01 | d5 04 01 00 | d6 04 01 00 | 0d 05 04 00000000 | d4 04 01 01 | dd 00 03 01 4f 07 | de 00 01 01 | df 05 04 00000000`).

Device model ids (`deviceNameMap`): **42 = "WYS2P"** (matches robot hw `42.13.2`), 37 WYS2PV, 33 WYS2V. Board ids (`deviceUpgradeInfo`): 0 power, 1 robot, 2 led, 4 sonar_station, 9 (dock upper), 16 vision, 127 iot.

## 3. BLE OTA from the app

### 3.1 Which device, which board [C]
- Entry `/btOta/home` (`_BtOtaPageState`): Step 1 "Docking station", Step 2 "Robot".
- **Dock**: stays on the DS20 BLE link. `_BtOtaDockerUpgradePageState` calls `BTOtaUtils.downLoadOTAFile(0)` then `(1)`: kind 0 -> **board 9** (upper), kind 1 -> **board 4** (lower/sonar_station), each only if the server lists a newer version.
- **Robot**: the app scans for a BLE name `WYS2P`/`WYS3` (else logs "it is not robot, it is ..."), logs "connect robot of DS20 Docker", disconnects the dock, **connects directly to the robot's own BLE** (`btOtaTempConnectedDeviceId`), waits 2 s, opens `/btOta/home/robotUpgrading`, which calls `downLoadOTAFile(2)` -> **board 1**.
- **Conclusion: yes, the app updates the ROBOT MAIN MCU over the robot's own BLE (robot C3 relays to the GD32), board byte 1.** Text: "Please remove the robot from the pool and power it on" (BLE does not reach underwater).
- A second, older path `devicePages/device_update.dart` (`*BT` methods, board hard-coded 1) serves BLE-only robots (S1/C2 class), not the DS20 flow.

### 3.2 Download [C]
Firmware info is fetched from the cloud by `{"borad": "<id>", "software", "hardware"}`; the .bin is saved as `<tmp>/t01.bin`; `md5(file)` is compared with the server md5 (error 15 on mismatch). The 4-byte LE prefix of the file is read as the package size.

### 3.3 Wire sequence and timing (`BTOtaUtils.downLoadOTAFile` + `BleImpl.sendFile`) [C unless marked]
| Step | App sends | Wait / check |
|---|---|---|
| 1 | `0C [dev]` | 300 ms |
| 2 | `0A [dev][u32 LE len]`, **len = file size - 4** | 300 ms; read status from the `0A`/`0C` reply byte 7 |
| 3 | if status == 4: resend `0A`, 300 ms; still 4 -> error 20 | |
| 4 | `0B [dev][u32 LE offset][<=128 B data]` per chunk, data = file after the 4-byte prefix [I] | first chunk waits **1.4 s**; later chunks wait **150 + 100 x retry ms** for any `0B` reply |
| 4b | no reply -> resend same chunk, max 5 retries -> error 30 | the reply's status and echoed offset are **ignored** (`parseOTAByBTInfo` just sets `deliverTimes = 1`) |
| 5 | `0D [dev]` (**1-byte payload, no MD5**) up to 5 times, 300 ms apart | wait for status **3** = verified; status 4 -> error 40 |
| 6 | `0E [dev]` | reply ignored; progress 100 %, `currentSoftVersion` updated |

- Chunk size 128 B [C] (`r4 = 256` tagged). No explicit zero-length final `0B` [I].
- The app **does not** do the C3's "wait 3 s then poll `0C` for 5 (bootloader ready)". It relies on the 1.4 s first-chunk delay plus retries.
- **Notable difference from the dock C3 relay**: the C3 sends `0D [01][16-byte MD5]` for the robot, the app sends `0D [01]` with no MD5. So either the robot bootloader accepts a bare `0D` and verifies by other means, or the robot's own C3 adds the MD5 [G]. Worth checking on the bench before trusting either form.
- Timeouts: 180 s page watchdog per board (error 50); 3 s UI refresh timer.
- **Preconditions are advisory text only** [C]: no battery or docked check exists in any OTA page or util (searched for battery/dock/inWater fields). Prompts: `dockingUpgradePrepare` ("put the robot onto the docking station... enough power"), `robotUpgradePrepare` ("remove the robot from the pool and power it on... enough power"), `upgradeFailedDetail4Docker`.

## 4. Hidden / diagnostic screens and commands
| Route | Reachable? | What it does |
|---|---|---|
| `/debug/device` (`DebugPage`) | **Yes: long-press** the header container above the notice row on the home page (`_HomePageState::build`, `onLongPress` closure 0x9e352c) [C] | BLE scan list (sp20/ds20/wy450/wy460/C2 names); per device queries `getProductInfo`, `getCleanMode`, `getWeekReservationDayAndTime`, `getDeviceList`, `getRobotFunctionInfo`, and shows decoded `Week: ...` and `Fun: \|id:\|cyc:\|cm:\|crc:` lines. Read-only. |
| `/test/function` (`MqttFunctionTestPage`) | registered, never navigated | stub |
| `/test/vision_page`, `/test/vision_tablet_page`, `/test/vision_tablet_setting_page` | registered; only the settings page is linked from the land page | 3D pool path visualiser for vision robots; sends DP141 navigation, DP1 debug clean mode, raw `Hello`; parses a debug position stream (`parseDebugBleDate`, "CRC Ok/Error") |
| `/expertMode` | S1 page only | |

No log export, no factory reset, no engineering commands (0x20/0x22/0x60) [C]. Logging is `print` only (`utils/log_utils.dart`).

## 5. Actionable corrections for pywybot / the ESPHome bridge
1. DP79 is capability info, **schedule is DP77** (15 or 36 B layout above).
2. DP214 = clean step (not dock type); DP222 = dock low-power state (not solar charging); DP209 = sonar link state; DP212 = in-water state.
3. DP221 byte2 = dock charge source.
4. DP41 is the water temperature candidate (int32, scale unknown; firmware adds DP67 offset).
5. DP13/DP68 fault decoding must come from `re-robot-mcu.md` 2.3; the app offers nothing.
6. A robot MCU update can be driven over the robot's BLE with the 6-step sequence above; validate the bare `0D` form (no MD5) on a bench unit with SWD fallback first.
