# Home Assistant config for the de-clouded WyBot S2

HA-side pieces that complement the ESPHome firmware in `esphome/`.

## packages/wybot.yaml

A modern `template:` vacuum (`vacuum.wybot_pool_robot`, unique_id `wybot_pool_robot`) fronting the
robot + dock. It prefers the robot's OWN decoded state and cleaning mode (authoritative, but live only
while the robot is surfaced on the dock, since WiFi cannot penetrate water) and falls back to the
dock's acoustically-relayed signals when the robot is submerged:

- start / stop / return_to_base map to the DOCK buttons, which relay to the robot over the acoustic
  link, so they work mid-clean
- fan_speed shows the robot's own cleaning mode (the dock's mode is the fallback); set_fan_speed sets
  the robot's own select. The modern vacuum uses the `fan_speeds:` key (not `fan_speed_list:`)
- state is derived from the robot's own Charging / Cleaning / Returning / Error states, falling back
  to the dock's cleaning / charging / docked signals when the robot is offline
- `availability` keeps the entity from rendering a misleading `idle` when every source is offline

There must be ONLY this one file. A second `wybot_vacuum.yaml` with a different `unique_id` creates a
shadow `vacuum.wybot_pool_robot_2`, and the two fight over the same name (this bit us once).

Install: this HA uses `homeassistant: packages: !include_dir_named packages`, so the file lives at
`/config/packages/wybot.yaml`. It is written over SSH to the HA host (`hassio@homeassistant.local`,
key auth + passwordless sudo, since `/config` is root-owned), then applied with the `template.reload`
action (no restart needed).

NOTE: the legacy `vacuum: - platform: template` form was REMOVED in HA 2026.x; it must live under the
modern `template:` key. Battery is no longer carried on the vacuum entity (HA deprecated it); use
`sensor.wybot_robot_battery` (robot's own, surfaced) or `sensor.wybot_dock_robot_battery` (acoustic
relay) instead.
