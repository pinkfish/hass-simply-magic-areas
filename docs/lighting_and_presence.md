# Lighting, Presence & Exterior Automation Guide

This guide details the advanced lighting, presence sensing, machine learning, and exterior automation capabilities in **Simply Magic Areas**.

---

## 📍 Accessing Advanced Lighting Settings

1. In Home Assistant, navigate to **Settings** > **Devices & Services** > **Simply Magic Areas**.
2. Click **Configure** on your area.
3. In the feature selection menu, enable **Advanced Light Groups**.
4. The options flow will display the settings detailed below.

---

## 🔍 Presence Detection & Entity Filtering

By default, Simply Magic Areas automatically aggregates all motion and presence sensors assigned to an area. The Advanced Light Groups feature allows you to customize and fine-tune this behavior:

| Setting | Parameter Key | Default | Description |
| :--- | :--- | :--- | :--- |
| **Include Entities** | `include_entities` | `[]` | Explicit list of entity IDs to include in this area's presence logic, even if they reside in other areas or lack area assignments. Ideal for door contacts or cross-boundary hallway sensors. |
| **Exclude Entities** | `exclude_entities` | `[]` | Explicit list of entity IDs to ignore. Useful for suppressing noisy, flickering, or battery-dying sensors without removing them from Home Assistant. |
| **Update Interval** | `update_interval` | `1800s` (30m) | Heartbeat interval for re-evaluating area state and catching any missed entity events. |
| **Presence Platforms** | `presence_device_platforms` | `["binary_sensor", "media_player"]` | Integration domains that trigger occupancy. Options include `binary_sensor`, `media_player`, `remote`, and `camera`. |
| **Device Classes** | `presence_sensor_device_class`| `["motion", "occupancy", "presence"]` | Specific continuous binary sensor classes evaluated for presence. Door/window contact sensors (`door`, `garage_door`, `opening`, `window`) are automatically ingested as **edge triggers only** (triggering an occupancy pulse on `on -> off` or `off -> on` transitions without their static open/closed state holding the room occupied). |
| **Active On States** | `on_states` | `["on", "home", "playing", "open"]` | States evaluated as active presence for continuous sensors. Adding `playing` ensures smart TVs or media speakers hold the room occupied while watching movies. |

### 🛡️ Z-Wave Sliding Backoff Retry & Broken Device Resilience
- **Sliding Backoff Retries (`3.5s`, `7s`, `15s`)**: When turning area lights or fans ON or OFF, Simply Magic Areas verifies that available underlying physical entities reach the target state and automatically retries with a sliding backoff (`3.5s`, `7.0s`, `15.0s`) if a Z-Wave or wireless command is dropped.
- **Delayed Z-Wave Report Immunity**: Delayed hardware status and dimmer reports matching an in-flight automation command are recognized within a grace window so slow Z-Wave dimmers never falsely trigger `manual_control`.
- **Single-Device Fault Isolation**: If one light, fan, or sensor in an area is broken (`unavailable` or `unknown`), the remaining working devices and sensors continue operating normally without getting stuck or causing infinite retries.

### 🛏️ Rooms Without Presence Sensors & Smart Switch Night Dim Pre-Staging
- **Manual Switch ON/OFF with Automatic Dim-Level Control (All Rooms)**: In both sensor-equipped and sensorless rooms, turning a switch ON or OFF manually sets `manual_control: true` on the ON/OFF state (held until the room clears in sensor rooms, or permanently manual in sensorless rooms). While the light is ON, automation only controls the **dim level** across `sleep` (night), `bright` (daytime), and `standard` lighting profiles without ever turning an ON light OFF or an OFF light ON. Turning a switch ON during `sleep` mode immediately adjusts its dim level to the night dim level while keeping `manual_control: true`. Manually adjusting the dimmer brightness while the light is ON locks the custom brightness across profile transitions until the light is turned OFF or the room clears.
- **Smart Switch Default Turn-On Dim Level (All Rooms)**: In all rooms (both with and without presence sensors), Simply Magic Areas detects `number.*` configuration entities on smart dimmers/switches that control the hardware default turn-on brightness (such as Z-Wave JS Inovelli/Zooz/GE `default_level_local`, `custom_brightness`, `default_brightness`, and Zigbee/Matter `on_level`). When entering `sleep` mode, the switch's default turn-on level is pre-staged to the night dim level (scaled to `1..99` for Z-Wave or `1..100` for percentage entities) and restored to the standard `occupied` dim level when leaving `sleep` mode.
- **Sleep Mode Switch for Remotes & Light Switches (`switch.simply_magic_areas_sleep_mode_<area>`)**: Every room and meta-area provides a dedicated Sleep Mode switch (`switch.simply_magic_areas_sleep_mode_<area>`) and `sleep_mode` flag that can be automated with button presses on remotes or multi-tap light switches (`switch.turn_on`, `switch.turn_off`, `switch.toggle`):
  - **Main House Sleep Mode**: `switch.simply_magic_areas_sleep_mode_interior` (or `global`) puts the main house into `sleep` mode independently of bedrooms.
  - **All Bedrooms Sleep Mode**: `switch.simply_magic_areas_sleep_mode_bedrooms` puts all bedrooms and en-suites into `sleep` mode independently of the main house.
  - **Single Bedroom / Suite Sleep Mode**: `switch.simply_magic_areas_sleep_mode_<bedroom_slug>` puts that specific bedroom (and any tied `child_areas` en-suite) into `sleep` mode, immediately dimming any lights that are currently ON to `sleep_state_dim` (`30%` default) and ensuring any lights turned ON while in sleep mode always turn on dimmed.
- **Whole-System Control Cutoff & Single-Flight Command Coalescing (`switch.simply_magic_areas_system_control_<area_slug>`)**:
  - Every area and meta-area exposes a master **System Control** switch (`switch.simply_magic_areas_system_control_<area_slug>`). Turning it **OFF** on a room (or on `interior`/`global` for the whole house) immediately cancels any queued or in-flight light/fan service tasks (`_cancel_active_service_task`), stops all active retry, dimmer-settle, wakeup, and watchdog timers (`stop_all_active_control()`), transitions the area to `manual`, and halts all automatic lighting, profile, fan, climate, and media control.
  - All light and fan commands use **single-flight ("latest-wins") coalescing and deduplication**: if a new command is issued while an earlier command is still executing or waiting on Z-Wave/Zigbee hardware, the superseded task is immediately cancelled rather than stacking up in a queue.

---

## 🧠 Local Bayesian Lighting Preference Learner

Simply Magic Areas features a built-in, 100% local machine learning engine that eliminates static lux-to-brightness heuristic curves:

| Setting | Parameter Key | Default | Description |
| :--- | :--- | :--- | :--- |
| **Learn Lighting Preferences** | `learn_lighting_preferences` | `true` | Enables the online Bayesian preference learner. The integration continuously monitors manual brightness slider adjustments to learn the household's exact lighting preferences across varying natural daylight conditions. |

### Architectural Highlights
- **100% Local & Lightweight**: Uses pure Python Recursive Least Squares (RLS) matrix math ($\mathcal{O}(d^2)$ execution $< 1\mu\text{s}$). Requires zero cloud connection, zero remote APIs, and zero external packages.
- **Dynamic Blending**: As you make adjustments, the algorithm blends prior baseline heuristics with learned weights. After 5 samples, personalized preferences take full precedence.
- **Non-Volatile Persistence**: Learned weights and covariance matrices are saved locally in `.storage/simply_magic_areas_lighting_ml_<area>` and survive Home Assistant restarts.

### Diagnostic Attributes
Exposed on `light.simply_magic_areas_light_<area>`:
- `ml_adaptive_lighting_active`: Boolean confirming learner status.
- `ml_preference_samples`: Number of manual user overrides recorded.
- `ml_predicted_brightness`: The exact brightness predicted by the regression model for the current ambient lux.

---

## 📡 mmWave Radar vs. Fan False-Presence Filter

Ceiling fans, oscillating floor fans, and exhaust ventilation blades reflect radio-frequency signals that cause mmWave micro-radar sensors (e.g. Aqara FP2, Everything Presence One, Tuya mmWave) to falsely detect human presence, keeping lights on indefinitely in empty rooms.

Simply Magic Areas includes an autonomous **Actuator-Coupled mmWave Fan Discriminator**:

| Setting | Parameter Key | Default | Description |
| :--- | :--- | :--- | :--- |
| **mmWave Fan Filter** | `mmwave_fan_filter` | `true` | Actuator-coupled sensor filter. When area exhaust or ceiling fans are running, mmWave radar signals are dynamically evaluated to prevent spinning blades from falsely holding the room occupied. |

### How It Works
1. **Actuator State Coupling**: When fans are OFF, radar operates at full native sensitivity.
2. **Spatial & Variance Masking**: When fans are ON, the discriminator checks if radar reflections originate in the fan zone ($1.8\text{m} \le \text{distance} \le 3.5\text{m}$) with low-variance characteristic blade rotations ($\sigma^2 < 0.02$).
3. **Secondary Signal Evaluation**: If the mmWave sensor exposes multi-target tracking, macro-motion energy, or range gate telemetry:
   - Targets outside the fan zone or macro-motion energy $\ge 20$ confirm actual human presence $\to$ room remains `occupied`.
   - Reflections confined to the fan zone without human movement are silenced $\to$ room safely clears.
4. **Universal Binary Dwell Fallback**: For basic binary radar sensors without distance attributes, persistent occupancy is filtered out when all companion motion sensors (PIR) have been clear for $\ge 30\text{s}$ while a fan is active.

### Diagnostic Attributes
Exposed on `sensor.simply_magic_areas_state_<area>`:
- `filtered_fan_sensors`: List of sensors currently silenced due to fan interference.
- `radar_fan_override_sensors`: List of radar sensors confirmed detecting human occupants despite running fans.

---

## 🌙 Exterior Nighttime Lighting Automation

For areas classified as `type: exterior` (Driveways, Patios, Porches, Gardens, and the Exterior Meta-Area), Simply Magic Areas implements an autonomous outdoor lighting automation cycle:

| Setting | Parameter Key | Default | Description |
| :--- | :--- | :--- | :--- |
| **Automatic Outside Lights** | `exterior_auto_lights` | `true` | Automatically control outside lights on sunset, motion, door sensors, and arrival (`false` for manual-only outside lights that still turn off when the house goes to sleep). |
| **Exterior Lighting Timeout** | `exterior_lighting_timeout` | `7200s` (2 hours) | Duration after sunset (or after motion/arrival) that outside lights stay illuminated before turning off most/all lights. |
| **Pre-Sunset Offset** | `exterior_sunset_offset` | `3600s` (1 hour) | How long before sunset (`next_setting`) exterior areas begin allowing and triggering outdoor lights. |
| **Sunset Dusk Trigger** | `exterior_sunset_trigger` | `true` | Automatically turns exterior lights ON 1 hour before sunset (or at sunset / when outdoor light level drops to or below `dark_lux_floor`). |
| **Resident Arrival Trigger** | `exterior_arrival_trigger` | `true` | Automatically illuminates exterior lights when any household member returns home (`person.*` / `device_tracker.*` transitions to `home` or `proximity.*` approaches) within 1 hour before sunset, at night, or when outdoor light level is very low. |
| **Override Until House Sleep** | `exterior_override_until_sleep` | `false` | Keeps outside lights ON past the 2-hour post-sunset cutoff until the house goes to sleep (also exposed via `switch.simply_magic_areas_exterior_sleep_override_<area>` and automatically triggered whenever someone manually turns on outside lights). |
| **Late-Night Stay-On Lights** | `exterior_late_night_lights` | `[]` | Optional subset of outside lights to keep ON after the 2-hour post-sunset cutoff turns off most of the lights, until the house goes to sleep. |
| **Manual-Only Outside Lights** | `exterior_manual_only_lights` | `[]` | Specific outside lights excluded from automatic turn-on (only turned on manually, and automatically turned off when the house goes to sleep). |

### Exterior Lifecycle Invariants
- **1-Hour Pre-Sunset & Very Low Outdoor Lux Activation**: Outside areas track sunset and default to turning lights ON starting 1 hour before sunset (`3600s`), or whenever the outdoor illuminance sensor reports a very low light level ($\le \text{dark\_lux\_floor}$, default `10 lx`).
- **2 Hours After Sunset Shutoff (Most or All Lights) & Sleep Shutoff**: At 2 hours after sunset (`7200s` post-sunset), most or all outside lights turn OFF (keeping only `exterior_late_night_lights` / `clear_lights` if configured). If the house enters `sleep` mode before (or after) the 2-hour cutoff, **all** outside lights immediately turn OFF.
- **Movement, Door Sensors, Presence & Arrival Re-Triggering (Always Full `255`)**: Any movement, occupancy/presence sensor, door/garage/gate/window contact sensor opening or closing, camera motion/person detection, or person coming home trips outside presence and turns automatic outside lights back ON to full brightness (`255`).
- **Override Until Sleep (Switch & Manual Turn-On)**: Toggling `switch.simply_magic_areas_exterior_sleep_override_<area>` ON or manually turning on any outside light sets `exterior_override_until_sleep: true`, holding the outside lights ON until the house enters `sleep` mode (or sunrise).
- **Motion & Camera Reactivity**: Movement detected by outdoor PIR sensors, gates, or vision cameras (`camera.*`) restarts the 2-hour stay-on clock from the moment motion clears.
- **Sunrise Clearance Guarantee**: At sunrise (`sun.sun` transitions to `above_horizon`), any running exterior timer is cancelled and lights are unconditionally extinguished (`force=True`).
- **Decoupled Clearance Invariant**: Physical area clearance does not extinguish exterior lights while the 2-hour stay-on timer is running, ensuring outdoor spaces remain safely illuminated without misrepresenting empty yards as occupied on Home Assistant dashboards.
- **Restart Rehydration**: Exterior timers persist across Home Assistant restarts; remaining countdowns resume seamlessly.
- **Interior Front-Room / Entry Arrival Pre-Warming ("Welcome Home")**: When a resident arrives home (`person.*` transitions to `home`), approaches home (`proximity.*` with `dir_of_travel: towards` within `1500m` while the house interior is `clear`), or triggers an exterior arrival/motion sensor while the house interior is vacant at night, interior entry rooms (`front_room`, `foyer`, `entry`, `mudroom`, or rooms with a front/entry/garage door sensor) automatically turn on their lights for a 10-minute welcome window (`arrival_prewarm_timeout: 600s`) and hand off seamlessly once the resident steps inside.
- **Gentle 50% Warning Dim in Extended Mode (`extended_warning_dim: 50`)**: When an occupied room enters `extended` mode, active lights gently dim to 50% of their active profile brightness as a visual warning before turning completely OFF at `clear`.
- **All-Away Departure Sweep (`all_away_sweep: true`)**: When all tracked `person.*` entities leave home, any forgotten lights or lingering `manual_control` overrides in unoccupied or sensorless interior rooms are automatically turned OFF.
- **Sustained Activity Wake-Up in Living Areas (`sleep_wakeup_delay: 300s`)**: If a living area (`kitchen`, `office`, `living_room`, `study`, `dining_room`, `family_room`) remains continuously occupied for 5 minutes while `sleep` mode is active, its lights automatically promote from `sleep` dim (`30%`) to `standard` (`100%`) and exit sleep mode in the main house without disturbing bedrooms that have no bedroom activity yet.
- **Multi-Light Room Manual Synchronization, Settling/Smoothing, Smart Bulb Disambiguation & Immediate System Control Cutoff**: In rooms with multiple lights, manually turning any individual switch ON, OFF, or dimming it (on a wall switch or via the Home Assistant UI control) automatically synchronizes all other lights in that single room to the exact same ON/OFF state and dim level, verified by sliding backoff retries. Manually adjusting the dim level holds that chosen dim level until the next major state change (going into `sleep` mode, going out of `sleep` mode, or the light turning off completely). Turning OFF the area's `System Control` switch (`switch.simply_magic_areas_system_control_<area>` or a parent Meta-Area's `System Control` switch) immediately cancels all pending retry, settle, pre-warm, and wake-up timers and halts all automated or synchronized light changes. A settling/smoothing debounce layer (`DEFAULT_LIGHT_SETTLE_TIME = 0.25s`, `DEFAULT_BRIGHTNESS_SMOOTHING_DEADBAND = 8`) coalesces rapid intermediate Z-Wave/Zigbee dimmer ramp steps into a single settled state/brightness update, allows a dimmer ramping down to `off` to cleanly supersede intermediate brightness reports, filters out hardware PWM brightness jitter ($\le 8$ units), ignores virtual `LightGroup` mean-brightness recalculations on multi-bulb groups, aligns smart bulbs booting from `unavailable -> on` without setting `manual_control`, and suppresses self-illuminated indoor lux sensor spikes so lights commit to a single chosen state and brightness without flipping back and forth.
- **Fast Manual-Off Unoccupied Reset**: When a light is manually turned OFF, the space's unoccupied `clear_timeout` is shortened to at most `10s` once presence sensors clear, `manual_control` clears immediately as soon as the space is marked unoccupied (`extended` or `clear`), and the lights automatically turn back ON the moment the space switches back to `occupied`.
- **Independent House & Bedroom Occupancy + Nested Meta-Areas**: Main-house occupancy (`Interior` and `Global` meta-areas) tracks movement in the main living areas independently of bedrooms and en-suites, so movement in bedrooms or en-suites never keeps the main house occupied. Bedrooms have their own independent occupancy and can be grouped via the `Bedrooms` meta-area (`child_areas` in the Meta-Area configuration UI, which lists **only other configured Simply Magic Area devices**, e.g. `["master_bedroom", "master_ensuite"]`) to tie multiple rooms into a single bedroom zone that automatically becomes unoccupied (`clear`) whenever all lights across those rooms are `off` (`unoccupied_when_lights_off: true`). The `Interior` meta-area also allows other meta-areas (such as `Bedrooms`) to be added to its `child_areas`, which automatically expands and adds all elements inside that meta-area.
- **Top-Level Sleep Mode Switches & Automatic Night Sleep Mode After 10:00 PM (with Bedroom Sleep Exit on House Wake-Up + Bedroom Activity or 11:00 AM Cutoff)**: Sleep mode is controlled directly on the top-level meta-area (`switch.simply_magic_areas_sleep_mode_bedrooms`, `switch.simply_magic_areas_sleep_mode_interior`, `switch.simply_magic_areas_sleep_mode_exterior`) or on any standalone room that is not part of a meta-area collection (external `sleep_entity` configuration is no longer needed, and any legacy `sleep_entity` values left over in `config_entry.data` or on non-top-level child rooms managed by a parent Meta-Area sleep switch are automatically ignored). Sleep mode (`LightingProfile.SLEEP`) also triggers automatically at night after 10:00 PM (`auto_sleep_after_hour: 22`, `auto_night_sleep: true`): in main-house areas via the parent `Interior` / `Global` Meta-Area (or on the room itself if standalone) as soon as the main house is unoccupied (automatically ignoring any PIR motion sensor whose sibling device battery is `0%`, `replace_battery_now` is `on`, `node_status` is `dead`, `last_seen` is >24h stale, or that has been stuck `on` for over 1 hour with room lights `off`, while automatically pressing any sibling Z-Wave JS `button.*_idle_home_security_motion_sensor_status*` reset button), and in bedrooms **only after the bedroom light is turned ON and then turned OFF** (`ON -> OFF` bedtime cycle). Child rooms inside `Interior` never enter or stay in `sleep` mode when `Interior` itself is not in `sleep` mode. During deep nighttime (`22:00` through `06:59`, including after midnight `00:00–06:59`), bedrooms never exit `sleep` mode due to middle-of-the-night movement or bathroom trips. In the morning (`07:00` to `11:00`), main-house areas exit `sleep` mode at `auto_sleep_end_hour: 7` (7:00 AM) or sunrise (or earlier after 5 minutes of sustained morning activity in a living area). **Bedrooms and en-suites**, however, are not 100% tied to main-house awakeness and do **not** terminate sleep mode at 7:00 AM or sunrise (or solely because someone else is up in the main house); instead, bedrooms exit `sleep` mode during the morning window (`07:00–11:00`) when **both the main house has woken up AND there is activity in the bedroom** (bedroom lights turned on or movement/presence sensed in the bedroom/suite), **or** when it is at or after the configurable bedroom morning cutoff time (`bedroom_sleep_end_hour`, default **`11` for 11:00 AM**). Once a location is in `sleep` mode, any lights that are currently `on` automatically dim to `sleep_state_dim` (`30%`), and any lights turned `on` (automatically or manually) always turn on dimmed until sleep mode ends.
- **No-Lux-Sensor Full/Sleep Guarantee & Multi-Day Daylight Targeting with Slow Small Dim Steps & Saved Daylight Dim Levels**: If a room has no local illuminance sensor (such as a Pool Room), its lights always turn on **full (`100%`)** when awake or **dimmed (`sleep_state_dim`)** when in `sleep` mode, any stale overnight or restored `sleep` profile (on the room or its parent `Interior`/`Global` Meta-Area) is refreshed and cleared synchronously during the daytime so lights never suddenly dim to `30%`, and a sensorless room whose lights are ON will not auto-latch 10:00 PM night sleep mode on its own until its lights are turned OFF. For interior rooms with light sensors (such as a Kitchen), the system analyzes multi-day historical data (up to 14 days of daily peak daytime lux, not just the last day) to determine the room's full daylight lux target. When lights are turned on during the day, the system waits **30 seconds** (`DEFAULT_LUX_SETTLE_DELAY = 30.0s`) for the light and sensor to settle, tracks how much the lux changed per 1% of dim level (`lux_per_dim_pct`), and steps gently toward the target daylight lux using **slow, small dim changes** (`<= 10%` per 30-second interval, never oscillating up and down). Once the dim level has been worked out, it is saved to persistent storage (`saved_daylight_dim_levels`) so future turn-ons apply the saved dim level immediately without searching again.

---

## 💡 Granular Per-Light Entity Assignment

For complex rooms with multiple fixtures, you can assign individual light entities to specific lighting profiles:

| Profile | Light Entity Selector | Dim Percentage | Description |
| :--- | :--- | :--- | :--- |
| **Occupied** | `occupied_lights` | `occupied_state_dim` | Main ambient fixtures when occupants are present. |
| **Clear** | `clear_lights` | `clear_state_dim` | Nightlight or orientation glow after clearance. |
| **Extended** | `extended_lights` | `extended_state_dim` | Transitional fixtures before turning off. |
| **Sleep** | `sleep_lights` | `sleep_lights_state_dim` | Gentle floor lights or dim baseboard illumination during sleep hours. |
| **Bright** | `bright_lights` | `bright_lights_state_dim` | Daylight-boosted task lighting. |
| **Accented** | `accented_lights` | `accented_lights_state_dim` | Decorative LED strips, artwork spots, or cove lights. |
