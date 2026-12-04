# C3 self-update path (board 0x7f, class 10) — function-level, BASIC image

Source: Ghidra RISC-V decompile of IOT_BASIC_C3MINI_H0_2025_05_28_V2.2.20.bin
(decomp/iot_basic_c3.c). The robot runs 2.2.19 (uncataloged); BASIC 2.2.20 is the closest
image we have and the dock 2.2.20 behaves identically live. Confidence [H] unless noted.

## Context struct `_DAT_ram_3fc9c880` (0x28 bytes), allocated at 0x0a
- +0x14 = esp_partition handle of the inactive app slot
- +0x18 = flash base = slot_index*0x180000 + 0x10000
- +0x1c = 0x180000 (slot size limit = 1.5 MB) [H]
- +0x20 = declared total image length (from the 0x0a payload)

## Handlers (BLE EE01 write -> mapper -> these)
| cmd | fn | behaviour | reply (FF01 notify payload) |
|---|---|---|---|
| 0x0a OTA_START | 42008afe -> 42008a20 | find inactive slot via esp_ota_get_next_update_partition (420721b6); require declared_len < 0x180000; erase/open slot | `7f 00 <status>` status 0 = ok |
| 0x0c GET_STATUS | 42008956 | **hardcoded** | `7f 05` (always ready) |
| 0x0b WRITE | 42008c30 -> 42008b86 | offset=payload[1..4] LE, data=payload[5..], require offset+len < 0x180001, esp_partition_write (42071be2) with on-demand sector erase | `7f 00 <status>` status 0 = ok |
| 0x0d UPDATE_OVER | 42008992 | **hardcoded, no MD5** | `7f 03` (always) |
| 0x0e RESET/FINALIZE | 42008ca4 -> 42008c7c -> 420720e6 | **esp_ota_set_boot_partition**: 420720e6 runs esp_image_verify (42071ef4) then writes otadata; free ctx; 2 s delay; reboot | `7f 00` then reboot into new slot |

## Safety gates (what can and cannot brick the sealed robot) [H]
- **esp_image_verify at 0x0e is the only gate.** 420720e6 returns 0x1503 (ESP_ERR_OTA_VALIDATE_FAILED)
  if the image is invalid (bad magic 0xE9, bad segment/SHA256, wrong chip id, or chip-rev out of the
  header's min/max range). On failure it does NOT write otadata, so the device keeps booting the
  current stock slot. A corrupt or truncated upload therefore cannot brick it.
- **No MD5** anywhere in the self path (0x0d is a constant 0x03). The MD5 in docs applies only to the
  robot-MCU *relay* path, not self-OTA.
- **No secure boot, no flash encryption, no anti-rollback.** otadata writer 42071f88 writes only
  {ota_seq(4B), label(20B), crc32(4B)} = 0x20 bytes; no secure_version field, no efuse check.
  grep for anti_rollback/secure_version/rollback = none in this binary.
- **The real compatibility risk is chip revision**, enforced inside esp_image_verify. Our image's
  header min_rev/max_rev must include the robot C3's actual silicon revision, or 0x0e rejects it and
  (worse for us, not bricking) it silently refuses to switch. Build must set the rev range wide.

## Upload protocol our client implements (board 0x7f)
1. 0x0a `[7f][len u32 LE]`  (len = full app .bin size, raw, NO 4-byte prefix) -> wait `[7f][00]` (<=10 s, slot erase)
2. 0x0c `[7f]` -> `[7f][05]`
3. for off in 0..len step N (= MTU minus 15, 497 at MTU 512): 0x0b `[7f][off u32 LE][bin[off:off+N]]` -> `[7f][00]`, resend on NAK/timeout
4. 0x0d `[7f]` -> `[7f][03]`
5. 0x0e `[7f]` -> `[7f][00]`, device verifies + reboots

Frame: `AA 55 00 cmd len(LE16) payload sum8`. EE01 reassembles up to 0x410 B/frame; our client clamps
each data chunk to the BLE MTU minus 15 bytes (497 bytes at MTU 512), well within that. Chunks carry
absolute offset, so order/retry is trivial.
