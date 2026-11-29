# Home Assistant config for the de-clouded WyBot S2

HA-side pieces that complement the ESPHome firmware in `esphome/`.

## packages/wybot_vacuum.yaml

A modern `template:` vacuum (`vacuum.wybot_pool_robot`) fronting the robot + dock. It is driven off
the DOCK entities (which relay the robot acoustically, so they work while the robot is submerged):

- start / stop / pause / return_to_base map to the dock's buttons
- set_fan_speed maps to the dock's cleaning-mode select; fan_speed reflects it
- state is derived from the dock's cleaning / charging / docked signals, and the robot's own state
  when its WiFi is up

Install: this HA uses `homeassistant: packages: !include_dir_named packages`, so the file lives at
`/config/packages/wybot_vacuum.yaml`. It was written via the Advanced SSH app using `sudo` (the ssh
user needs sudo for `/config`, which is root-owned), then applied with the `template.reload` action
(no restart needed).

NOTE: the legacy `vacuum: - platform: template` form was REMOVED in HA 2026.x. It must live under the
modern `template:` key, as here. Battery is no longer carried on the vacuum entity (HA deprecated it);
use `sensor.wybot_robot_battery` (robot's own, when docked/surfaced) or `sensor.wybot_dock_robot_battery`
(acoustic relay) instead.
