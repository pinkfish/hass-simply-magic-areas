# Simply Magic Areas — Technical System Specification

## 1. Executive Summary

**Simply Magic Areas** is a Home Assistant custom integration that transforms static physical areas into dynamic, reactive, stateful environments. By grouping devices, synthesizing occupancy presence from disparate sensors, tracking ambient environmental trends, and coordinating automations across platforms (lighting, climate, ventilation, covers, media players, and distress monitoring), it turns areas into autonomous smart rooms.

All development and implementation within Simply Magic Areas is strictly governed by the engineering principles and architectural invariants codified in the [Project Constitution](constitution.md).

### 1.1 Foundational Design Philosophy: Zero-Configuration "It Just Works"

A guiding invariant of Simply Magic Areas is **Convention Over Configuration**: the system is architected to minimize configuration burden and work automatically, intuitively, and safely straight out of the box.

- **Zero-Touch Ingestion from Home Assistant Registries**: By simply assigning devices to an Area in Home Assistant's native Area Registry, Simply Magic Areas automatically discovers, aggregates, and coordinates all lights, exhaust fans, media players, climate units, and presence sensors. No manual entity mapping or YAML editing is required.
- **Intelligent Autonomous Heuristics & Dynamic Fallbacks**:
  - *Automatic Daylight / Illuminance Detection*: Rooms automatically derive their daytime/bright state using local illuminance sensors; if none exist, they dynamically borrow illuminance from an adjacent referenced room, the parent meta-area average, or solar sun elevation (`sun.sun`) without requiring manual daylight helper configuration.
  - *Automatic Differential Humidity Baselines*: En-suite and bathroom ventilation automatically pairs local humidity against interior baseline averages or climate sensors if an explicit reference entity is omitted.
  - *Automated Presence Sensor Fusion*: Native motion, occupancy, and presence sensors assigned to an area are fused into a unified presence tracker with zero manual mapping.
- **Sensible Human-Centric Defaults & Radical Simplicity**:
  - **Adaptive by Default**: Complex calibration is eliminated from the user journey. Both **Adaptive Lighting** (`learn_daylight_lux`) and **Adaptive Ventilation** (`learn_shower_humidity`) are **always enabled by default** (`default: True`). The system autonomously learns room-specific lux baselines and shower humidity signatures from sensor history without any setup.
  - **Simple Setup with Advanced Overrides Only**: The basic area configuration form contains only essential high-level intent (e.g. Area Type, Timeouts, Light Control, Fan Control). Detailed numerical calibrations, threshold overrides, and options to disable adaptive learning (`learn_daylight_lux`, `learn_shower_humidity`, `dark_lux_floor`, `daylight_lux_level`, and humidity rate cutoffs) are strictly encapsulated within dedicated **Advanced Settings** (`advanced_light_groups` and `humidity` feature configs). Everyday users never have to configure numerical thresholds.

### 1.2 Continuous Documentation & Specification Invariant

A strict engineering invariant of Simply Magic Areas is that **documentation, system specifications, and implementation code are maintained in absolute synchrony**:

- **No Undocumented Changes**: Any change to integration code—including features, configuration options flows, default parameters, state attributes, entity platforms, or algorithmic heuristics—**must** be accompanied by immediate updates to both this System Specification (`SYSTEM_SPEC.md`) and user-facing documentation (`README.md`, `info.md`, and relevant design blueprints in `designs/`).
- **Zero Drift Principle**: Code, specification, and documentation must never drift out of sync. PRs or commits that introduce, alter, or remove functionality without synchronously updating user documentation and technical specifications are non-conformant.
- **Accuracy of User Guides**: Configuration options, default timeout values, HACS installation workflows, and night-time fan suppression setups documented in `README.md` and `info.md` must accurately reflect the active codebase at all times.

---

## 2. System Architecture & Topology

### 2.1 Area Hierarchy & Meta-Areas

Simply Magic Areas categorizes spaces into two primary constructs:

1. **Concrete Areas**: Directly mapped to Home Assistant Area Registry entries.
   - **Interior (`interior`)**: Standard indoor main-house rooms (living room, kitchen, dining room, hallway, bathrooms).
   - **Bedroom (`bedroom`)**: Bedrooms and en-suite spaces (`bedroom`, `master_bedroom`, `primary_bedroom`, `guest_bedroom`, `nursery`, `ensuite`, `master_bath`), tracked independently of main house occupancy.
   - **Exterior (`exterior`)**: Outdoor spaces (patio, backyard, driveway).
2. **Meta-Areas**: Synthetic aggregations created at higher spatial levels.
   - **Global (`Global`)**: Aggregates all main-house areas (excluding bedrooms and en-suites for occupancy). Hosts global capabilities such as the Area-Aware Media Player (AAMP) and root configuration inheritance defaults.
   - **Interior Meta-Area (`Interior`)**: Aggregates all main-house interior spaces (`is_main_house_area()`, excluding bedrooms and en-suites) so the house is considered occupied only when there is movement in the main areas, and movement in bedrooms/en-suites does not keep the main house occupied.
   - **Bedrooms Meta-Area (`Bedrooms`)**: Aggregates bedroom and en-suite spaces (`is_bedroom_or_ensuite()`, or an explicit `child_areas` list tying multiple rooms such as a bedroom and its en-suite into a unified bedroom area) independently of the main house. When `unoccupied_when_lights_off` is enabled (default `True`), the bedroom meta-area immediately resolves to unoccupied (`clear`) whenever all lights across its tied rooms are `off`.
   - **Exterior Meta-Area (`Exterior`)**: Aggregates all exterior spaces and provides outdoor configuration defaults.
   - **Active Area Resolution (`get_active_areas()`)**: Meta-areas dynamically evaluate the states of all subordinate child areas and expose active non-clear child slugs in `get_active_areas()` and the state sensor's `active_areas` attribute (`ATTR_ACTIVE_AREAS`).
   - **Automatic Night Sleep Mode (`auto_night_sleep: true`, `auto_sleep_after_hour: 22`)**: When it is at night after 10:00 PM local time (`hour >= 22` or `< 7` while `sun.sun` is `below_horizon`):
     - In **main-house areas**, `AreaLightingProfileSensor` automatically triggers and latches `LightingProfile.SLEEP` once the room or main house (`Interior` / `Global`) is unoccupied.
     - In **bedrooms and bedroom meta-areas**, `LightingProfile.SLEEP` is **only** triggered after the bedroom light has been turned **ON** and then turned **OFF** (`ON -> OFF` bedtime cycle), so walking into a bedroom to get ready for bed still uses `standard` lighting until the lights are turned off for sleep.
     - **Sleep Mode Dimming Guarantee**: Once a location is in `LightingProfile.SLEEP`, any lights that are currently `ON` automatically dim to `sleep_state_dim` (`30%` default) immediately upon entering `sleep` mode (regardless of prior manual brightness overrides or whether the area state is `occupied`, `extended`, or `clear`), and any lights subsequently turned `ON` (either automatically via occupancy or manually via wall switches) are always turned on at the `sleep` dim level.
     - **Morning Routine Disables Sleep Mode**: Sleep mode automatically unlatches and disables at `auto_sleep_end_hour` (default `07:00 AM`) / sunrise (`_periodic_profile_check` every 5 minutes plus event-driven solar/state updates, clearing `_was_nighttime_when_sleep_active`, `_auto_sleep_latched`, and any synced sleep switches even across reloads), or earlier when the morning routine (`_sleep_wakeup_timer_expired` after `sleep_wakeup_delay = 300s` of sustained morning activity in a living area) calls `disable_morning_sleep()`. When a main-house room belongs to a configured parent Meta-Area (`Interior` or `Global`), automatic night sleep and manual sleep switches are governed by the parent Meta-Area so a child room can never auto-latch or stay stuck in `sleep` mode while its parent `Interior` Meta-Area is not in sleep mode. Automatic night sleep switch synchronization on a parent Meta-Area (`Interior`, `Global`, `Bedrooms`) never latches `_manual_sleep_mode` on child rooms, and configuring `child_areas` on `Interior`, `Exterior`, or `Global` never misclassifies those Meta-Areas as bedroom Meta-Areas (`is_bedroom_meta()`).
     - **Manual & Button-Driven Sleep Mode Switch (`switch.simply_magic_areas_sleep_mode_<area_slug>`) & Flag (`sleep_mode`)**: Every concrete area and meta-area exposes a dedicated `AreaSleepModeSwitch` (`switch.simply_magic_areas_sleep_mode_<area_slug>`) and `CONF_SLEEP_MODE` (`sleep_mode`) setting (plus `area.set_sleep_mode()`, `area.set_house_sleep_mode()`, and `area.set_bedrooms_sleep_mode()`) so remote buttons and wall switch double-taps/holds can manually toggle (`switch.turn_on`, `switch.turn_off`, `switch.toggle`) sleep mode for the main house (`switch.simply_magic_areas_sleep_mode_interior` / `global`), all bedrooms (`switch.simply_magic_areas_sleep_mode_bedrooms`), or an individual bedroom/suite (`switch.simply_magic_areas_sleep_mode_<bedroom_slug>`) at any time of day or night. Turning a sleep switch ON immediately activates `LightingProfile.SLEEP` and dims any currently ON lights to `sleep_state_dim`; turning it OFF (or triggering the morning routine) unlatches both manual and automatic sleep mode.
   - **Hierarchical Configuration Inheritance (`InheritedConfig`)**: Meta-areas serve as the central source of truth for shared spatial policies (notably `sleep_entity`, `sleep_state_dim`, `accented_entity`, `accented_state_dim`, `clear_timeout`, `extended_timeout`, `dark_lux_floor`, `fan_suppress_in_sleep`). Subordinate rooms automatically inherit these settings when left empty (`""` or unset). A room can define a local override (e.g. Master Bedroom sleep switch) or explicitly opt out (`"none"` / `"disabled"`). Modifying a meta-area's options dynamically reloads child rooms to immediately propagate policy changes without requiring a Home Assistant restart. See [designs/meta_area_config_inheritance_design.md](designs/meta_area_config_inheritance_design.md).

```mermaid
graph TD
    subgraph Meta-Areas
        Global["Global Meta-Area (global)"]
        InteriorMeta["Interior Meta-Area (interior)"]
        ExteriorMeta["Exterior Meta-Area (exterior)"]
    end

    subgraph Concrete Interior Areas
        Kitchen["Kitchen"]
        LivingRoom["Living Room"]
        Bathroom["Bathroom"]
        Bedroom["Bedroom"]
    end

    subgraph Concrete Exterior Areas
        Patio["Patio"]
        Backyard["Backyard"]
    end

    Global --> InteriorMeta
    Global --> ExteriorMeta
    InteriorMeta --> Kitchen
    InteriorMeta --> LivingRoom
    InteriorMeta --> Bathroom
    InteriorMeta --> Bedroom
    ExteriorMeta --> Patio
    ExteriorMeta --> Backyard
```

### 2.2 Lifecycle & Initialization Workflow

```mermaid
sequenceDiagram
    autonumber
    participant HA as Home Assistant Core
    participant SMA as Simply Magic Areas Init
    participant Concrete as Concrete MagicArea
    participant Platforms as Platform Handlers
    participant Meta as Meta MagicArea

    HA->>SMA: async_setup_entry(config_entry)
    alt Concrete Area
        SMA->>Concrete: MagicArea.initialize()
        Concrete->>Concrete: _load_entities()
        Concrete->>Concrete: _load_state_config()
        Concrete-->>HA: Fire EVENT_MAGICAREAS_AREA_READY
        SMA->>Platforms: async_forward_entry_setups()
        Platforms-->>HA: Register Entities (Sensor, Light, Fan, etc.)
    else Meta Area
        SMA->>Meta: MagicMetaArea.initialize()
        Meta->>Meta: Aggregate Child Area Entities & States
        SMA->>Platforms: async_forward_entry_setups() (Meta platforms)
    end
    Note over SMA,HA: When all areas initialized: Fire EVENT_MAGICAREAS_READY
```

- **Dynamic Device Registry Tracking (`EVENT_DEVICE_REGISTRY_UPDATED`)**: Simply Magic Areas listens for device area reassignments in Home Assistant's Device Registry. When a physical device is moved between areas, affected area config entries reload automatically without requiring a Home Assistant restart.
- **Fast Non-Blocking Startup, Coalesced Meta-Area Reloads, Selective Platform Forwarding & Background Recorder History**:
  - `async_setup_entry()` initializes areas immediately during Home Assistant's parallel Stage 2 config-entry setup rather than waiting for `EVENT_HOMEASSISTANT_STARTED` (falling back to `EntityRegistry` metadata when entity states are not yet populated).
  - Meta-Area reloads triggered as child rooms initialize are coalesced into a single end-of-batch async reload pass (`_schedule_coalesced_meta_reload`), eliminating the $O(N)$ cascading reload storm across 20+ rooms.
  - `MagicArea.available_platforms()` selectively forwards only the platforms actually used or enabled for each area (skipping unused `cover`, `climate`, `media_player`, `binary_sensor`, `fan`, and `light` platform setups when an area has no corresponding entities or enabled features).
  - `AreaLightingProfileSensor` evaluates and publishes its initial lighting profile immediately from restored state attributes and loads 14-day recorder SQL history asynchronously in the background (`hass.async_create_task`) only when `_daily_daylight_peaks` was not already restored.

---

## 3. Dual-Sensor Orthogonal State Architecture

To eliminate ambiguity between physical occupancy and contextual lighting scenes, Simply Magic Areas decouples environmental awareness into two distinct, orthogonal sensors for each area:

1. **Primary Area Presence Sensor (`sensor.simply_magic_areas_state_<area_slug>`)**:
   - **Device Class**: `SensorDeviceClass.ENUM`
   - **States**: `clear`, `occupied`, `extended`, `manual`
   - **Responsibility**: Pure presence and automation lifecycle. Answers the fundamental question: *"Is a human present in this area?"*
   - **Attributes**: In addition to presence attributes, exposes `lighting_profile` as an attribute for seamless backward compatibility.

2. **Secondary Lighting Profile Sensor (`sensor.simply_magic_areas_lighting_profile_<area_slug>`)**:
   - **Device Class**: `SensorDeviceClass.ENUM`
   - **States**: `standard`, `sleep`, `bright`, `accented`
   - **Responsibility**: Environmental and contextual scene profile. Answers the question: *"When illuminated, how should this room look?"*
   - **Continuous Operation**: Evaluates continuously regardless of occupancy. A bedroom maintains the `sleep` profile all night long, whether empty (`clear`), active (`occupied`), or transitioning (`extended`).

```mermaid
flowchart LR
    subgraph Sensors["Sensory Inputs"]
        Motion["Motion / Presence / Media / Micro-Climate"]
        Env["Lux / Solar / Sleep Entities / Accent Scenes"]
    end

    subgraph StateMachine["Dual-Sensor Engine"]
        State["Presence Sensor<br/>(sensor.simply_magic_areas_state_<area>)<br/>[clear | occupied | extended | manual]"]
        Profile["Lighting Profile Sensor<br/>(sensor.simply_magic_areas_lighting_profile_<area>)<br/>[standard | sleep | bright | accented]"]
    end

    subgraph Actuators["Actuators"]
        Lights["Area Light Group<br/>(Power from State; Levels from Profile)"]
        Fans["Area Fan Group<br/>(Ventilation from State; Sleep Suppression from Profile)"]
    end

    Motion --> State
    Env --> Profile
    State --> Actuators
    Profile --> Actuators
```

### 3.1 Primary Presence States (`sensor.simply_magic_areas_state_<area>`)

The presence state defines whether the room is occupied, clearing, or manually bypassed:

| State | Identifier | Description |
| :--- | :--- | :--- |
| **Clear** | `clear` | Idle base state. No presence detected by presence sensors and all timeout buffers have expired. Automated lights turn off or dim to clear level. |
| **Occupied** | `occupied` | Primary presence state. **Based entirely on active detection from presence sensors** (motion sensors, occupancy sensors, media playback, or room presence sensors). |
| **Extended** | `extended` | Transitionary timeout grace period after presence sensors cease detecting presence before reverting to `clear`. Keeps area ready or dimly lit for quick re-entry. |
| **Manual** | `manual` | Override state entered when the area system control switch is turned OFF (`switch.simply_magic_areas_system_control_<area>`). Suspends all automated state transitions and device controls across the area. *(Note: Individual light and fan manual overrides hold their manual state until an occupied state change occurs; see Section 4.1 and 4.2).* |

- **Self-Healing State Consistency Guard**: During startup or reload, `AreaStateSensor._validate_state_consistency()` confirms that if all presence sensors are off and no clear/extended timeout is active, any stale or orphaned occupied state is automatically corrected back to `clear`. When restoring previous state attributes in `AreaStateSensor._restore_state()`, reserved entity properties (`options`, `friendly_name`, `device_class`, `icon`) are stripped from `_attr_extra_state_attributes` so legacy enum option lists never override the 4-state `AreaState` options (`[clear, occupied, extended, manual]`). Also, when a room belongs to a configured top-level Meta-Area with a sleep mode switch (e.g. `Interior` or `Bedrooms`), any legacy per-room `sleep_entity` stored in `config_entry.data` or `config_entry.options` from earlier versions is ignored so child rooms always follow their parent Meta-Area's sleep mode state.

### 3.2 Secondary Lighting Profiles (`sensor.simply_magic_areas_lighting_profile_<area>`)

Lighting profiles dictate which fixtures activate and what dimming levels or color temperatures to apply when the area is illuminated:

| Profile | Identifier | Context & Lighting Behavior |
| :--- | :--- | :--- |
| **Standard** | `standard` | Default active profile when no secondary context overrides apply. Activates standard task and ambient lighting at configured daytime/occupied brightness. |
| **Sleep** | `sleep` | Bedtime/nighttime mode is active (e.g., bed presence or night mode helper). Configures low-level pathway lighting or night-lights at minimal brightness. |
| **Bright** | `bright` | High ambient lux / daylight threshold is active. Keeps lights off or dialed down to avoid redundant daytime illumination. |
| **Accented** | `accented` | Accent entity is active (e.g. party mode, dinner scene, decorative lighting). Prioritizes accent and architectural lighting fixtures. |

### 3.3 Orthogonal Interaction Matrix

The presence state and lighting profile operate concurrently. The matrix below defines actuator responses to their combinatorial states:

| Presence State | Lighting Profile | Resulting Light Group State | Action & Actuator Behavior |
| :--- | :--- | :--- | :--- |
| **`clear`** | Any (`standard`, `sleep`, `bright`, `accented`) | OFF (or Clear Dim Level) | Lights remain off. Profile changes in empty rooms do NOT turn lights on. |
| **`extended`** | Any | OFF (or Extended Dim Level) | Extended countdown proceeds. Exhaust fans ventilate (unless sleep suppressed). |
| **`manual`** | Any | Unchanged | Automation completely suspended. Human switch controls respected. |
| **`occupied`** | `standard` | ON | Standard task/ambient fixtures illuminated at default daytime dim level. |
| **`occupied`** | `sleep` | ON | Low-level pathway/night-light fixtures illuminated at sleep dim level (e.g. 10–30%). |
| **`occupied`** | `bright` | OFF (or Daylight Dim Level) | Ambient daylight suffices; lights kept off or dialed to zero to save energy. |
| **`occupied`** | `accented` | ON | Architectural accent fixtures illuminated at configured accent dim level. |
| **`occupied`** | Dynamic change (e.g. `standard` ➔ `sleep` at bedtime) | ON (Immediately Updated) | If lights are ON, transitioning profile **immediately cross-fades** to new fixtures and brightness. |

### 3.4 State & Profile Lifecycle Diagrams

```mermaid
stateDiagram-v2
    direction TB

    state "Presence Lifecycle (sensor.state)" as PresenceMachine {
        [*] --> Clear
        Clear --> Occupied: Presence Detected
        Occupied --> Extended: Sensors Clear (clear_timeout elapsed)
        Extended --> Clear: extended_timeout elapsed
        Extended --> Occupied: Motion Re-detected (Immediate Reactivity)
        
        Clear --> Manual: System Switch OFF
        Occupied --> Manual: System Switch OFF
        Extended --> Manual: System Switch OFF
        Manual --> Clear: System Switch ON
    }

    state "Lighting Profile Evaluation (sensor.lighting_profile)" as ProfileMachine {
        [*] --> Standard
        Standard --> Bright: Ambient Lux >= Threshold (or bright_entity ON)
        Bright --> Standard: Ambient Lux < (Threshold - Hysteresis)
        
        Standard --> Sleep: Sleep Entity ON
        Bright --> Sleep: Sleep Entity ON
        Sleep --> Standard: Sleep Entity OFF
        
        Standard --> Accented: Accent Entity ON
        Sleep --> Accented: Accent Entity ON
        Accented --> Standard: Accent Entity OFF
    }
```

### 3.5 Safe & Reliable Occupancy Derivation ("Fail-Safe" Occupancy Engineering)

> [!IMPORTANT]
> **The Asymmetry of Safety Principle (Zero Sudden Darkness):**
> In residential automation, false negatives (erroneously deciding a room is empty and plunging an occupant into darkness) are disruptive, frustrating, and unsafe—particularly in showers, on staircases, or in kitchens. Conversely, a brief false positive (leaving lights on for an extra minute or two after departure) carries trivial energy cost.
>
> Therefore, Simply Magic Areas enforces **Fail-Safe Asymmetric Confidence**: the system activates presence instantly upon any affirmative signal and requires strict, multi-stage confirmation before vacating.

#### 3.5.1 Multi-Modal Sensor Fusion
To derive occupancy in the safest and most reliable manner, Simply Magic Areas evaluates presence across multiple distinct sensory modalities:

```mermaid
flowchart TD
    subgraph Fast-Response Detection
        PIR["PIR / Motion Sensors"]
        mmWave["mmWave Stillness Sensors"]
    end

    subgraph Sustained Engagement
        Media["Media Players: state == playing"]
        BLE["Room Presence / RSSI Trackers"]
    end

    subgraph Micro-Climate Dynamics
        HumRise["Fast Humidity Derivative: > 0.03 %/s"]
    end

    subgraph Architectural Interlocks
        DoorContact["Door / Window Contact Edge-Triggers (on <-> off)"]
    end

    PIR -->|Any Active| FUSED["Fused Presence Active"]
    mmWave -->|Any Active| FUSED
    Media -->|Any Active| FUSED
    BLE -->|Any Active| FUSED
    HumRise -->|Any Active| FUSED
    DoorContact -->|State Transition Pulse| FUSED

    FUSED --> OCCUPIED["Main State: OCCUPIED"]
```

1. **Fast-Response Indicators (PIR Motion)**: Detects initial entry with millisecond responsiveness, instantly waking the room.
2. **Sustained Stillness Detection (mmWave Presence)**: Detects micro-movements (breathing, typing, reading) to maintain occupancy when occupants remain stationary.
3. **Active Engagement Latch (Media Players)**: When media players in the area are actively `playing` (e.g. TV, music streamer), the room is automatically maintained in `occupied` to prevent lights or displays extinguishing during passive viewing or listening. Media players in non-playing states (`on`, `idle`, `paused`, `standby`, `buffering`) never hold occupancy, and a media player left continuously `playing` for longer than `DEFAULT_STALE_MEDIA_PLAYER_NIGHT_TIMEOUT = 7200s` (2 hours) in a room where all lights are `off` and all physical motion/mmWave sensors are `off` is automatically ignored (`stale_background_media_player` in `ignored_stuck_sensors`).
4. **Micro-Climate Derivative Indicators (Humidity Rate-of-Rise)**: A rapid spike in humidity (`change_second > 0.03 %/s`) indicates an active shower, bath, or cooking session, immediately engaging or preserving presence even before optical sensors register through fogged glass or closed shower curtains.
5. **Door / Opening Contact Edge-Triggers (`BinarySensorDeviceClass.DOOR`, `GARAGE_DOOR`, `OPENING`, `WINDOW`) & Closed-Door Bathroom/Toilet "Wasp-in-a-Box" Latch (`wasp_in_box_active`)**: Contact sensors are evaluated as **edge triggers** when transitioning between valid states (`on -> off` or `off -> on`). Opening or closing a door triggers an occupancy pulse and initiates the `clear_timeout` countdown, whereas a door left statically open (`on`) or closed (`off`) in a regular room never continuously holds the area occupied. In enclosed bathrooms, toilets, powder rooms, and en-suites (`_is_enclosed_bathroom_or_toilet_area()`), if active motion/mmWave presence or manual switch activity is detected while all door contact sensors in the room are closed (`STATE_OFF`), `AreaStateSensor` engages a **Wasp-in-a-Box latch** (`wasp_in_box_active: true`, up to `DEFAULT_WASP_IN_BOX_MAX_HOLD_TIMEOUT = 2700s` / 45 minutes) that preserves occupancy while the door remains continuously closed and releases immediately as soon as the door opens (`off -> on`) or the user manually turns the light off.
6. **Human Wall Switch / Dimmer Interaction Occupancy Pulse**: In sensor-equipped areas, manually turning on a room light or adjusting a wall switch/dimmer (`_light_group_state_change`) triggers an immediate occupancy pulse on `AreaStateSensor`, ensuring the room transitions to `occupied` even if the occupant entered outside a PIR sensor's field of view or while a battery sensor was offline.
7. **Room Proximity & BLE (MQTT Room Presence)**: Proximity RSSI sensors track individual device locations to reinforce presence.
8. **Broken, Dead-Battery, Multi-Sensor Disagreement & Stuck Sensor Resilience (`ignored_stuck_sensors`)**: If an active presence sensor disconnects or transitions to `unavailable`/`unknown` while an area is `occupied`, `AreaStateSensor` immediately updates `_last_off_time` and schedules the `clear_timeout` countdown so a dead sensor never traps the room in permanent occupancy. In addition, `AreaStateSensor` inspects each PIR motion sensor (`BinarySensorDeviceClass.MOTION`, excluding mmWave `occupancy`/`presence` sensors) and its sibling device entities in Home Assistant's `EntityRegistry` / state machine, exposing any excluded sensors and their diagnostic reasons in the `ignored_stuck_sensors` state attribute on `sensor.simply_magic_areas_state_<area>`:
   - **Dead Battery, Offline Z-Wave Node & Periodic Wake-Up Check (`_is_sensor_device_battery_dead_or_offline()`)**: Strictly inspects sibling entities belonging to the **same physical device** (`EntityRegistry.device_id`, or exact same-device regex fallback when unregistered — never unrelated devices in the same area). If a motion sensor's own device battery reports $\le 0\%$, or `replace_battery_now` is `on`, or `node_status` is `dead`, it is ignored. Stale `last_seen` checks (>24h old or periodic wake-up >30m after `last_changed`) are **only** evaluated after the motion sensor has been continuously `on` for $> 10\text{ minutes}$ (`state_age_seconds > 600`) so a fresh `off -> on` motion event (before Z-Wave JS updates `last_seen`) is never falsely rejected.
   - **Multi-Sensor Room Disagreement (`_is_pir_disagreeing_with_companion_sensors()`)**: If a room has both a PIR motion sensor and an mmWave/continuous occupancy sensor (`occupancy`/`presence`), and the mmWave sensor has been `off` for $\ge 5$ minutes while the PIR sensor claims continuous `on` for $> 10$ minutes (`DEFAULT_PIR_MMWAVE_DISAGREEMENT_TIMEOUT = 600s`), the PIR sensor is ignored (`mmwave_disagreement`). Similarly, if a room has multiple PIR sensors and all companion PIR/mmWave sensors have been `off` for $\ge 5$ minutes with all room lights `off` while one PIR sensor remains stuck `on` for $> 15$ minutes (`DEFAULT_PIR_SIBLING_DISAGREEMENT_TIMEOUT = 900s`), that PIR sensor is ignored (`sibling_pir_disagreement`).
   - **Stuck-On PIR Timeout & Automatic Z-Wave Idle Reset (`_is_stuck_pir_motion_sensor()` & `_try_press_zwave_idle_motion_button()`)**: If a PIR motion sensor has remained continuously `on` with zero state changes for longer than `DEFAULT_STUCK_MOTION_SENSOR_TIMEOUT = 3600s` (1 hour) while all lights in the room are `off` (`stuck_on_timeout`), or is flagged by any of the checks above, `AreaStateSensor` ignores that stuck PIR motion sensor and automatically presses its sibling Z-Wave JS `button.*_idle_home_security_motion_sensor_status*` entity (rate-limited to once per 5 minutes) to clear the latched Z-Wave motion notification back to `off`. During startup, `MagicArea._load_entity_list` falls back to Home Assistant's `EntityRegistry` for `device_class` and `unit_of_measurement` metadata when an entity's state is not yet available.
9. **Observability, Native Home Assistant Repairs, Diagnostics & Repair Services (`health.py`, `diagnostics.py`, `services.yaml`)**:
   - **Home Assistant Repairs (`issue_registry`), Startup Audit, Meta-Area Roll-Up, Dead Mains-Node Auto-Ping & ESPHome mmWave Recovery**: Automatically runs 2 minutes after startup (`DATA_STARTUP_HEALTH_AUDIT_UNSUB`) and every 30 minutes thereafter (and on demand via `simply_magic_areas.audit_health`), scanning all configured areas for missing/dead Z-Wave or Zigbee nodes (`node_status == "dead"`, `unavailable` for $\ge 1\text{h}$, or `last_seen` $\ge 48\text{h}$ old), unavailable or frozen (`> 2h` `on` with room lights `off`) ESPHome mmWave radar sensors, dead/critically low batteries (`battery_level <= 10%` or `replace_battery_now == on`), and stuck PIR motion sensors. Issues are raised in **Settings → System → Repairs** with the Area name, Device name, Z-Wave Node ID (`extract_zwave_node_id`), Manufacturer/Model, and recommended fix, and are automatically deleted once the device recovers. Child room `unhealthy_devices` are rolled up onto their parent Meta-Areas (`Interior`, `Bedrooms`, `Exterior`, `Global`), dead mains-powered Z-Wave nodes are automatically pinged via `button.*_ping*` (rate-limited to once per 30 minutes), unavailable ESPHome mmWave devices automatically reload their ESPHome `ConfigEntry` (rate-limited to once per 15 minutes), frozen ESPHome mmWave devices press their safe sibling `button.*_restart*` / `button.*_reboot*` entity (strictly excluding `factory_reset` / `safe_mode`, rate-limited to once per 30 minutes), and rooms with stuck sensors are re-evaluated immediately after the audit.
   - **Decision Reasons, Cameras & Unhealthy Device Summary**: `sensor.simply_magic_areas_state_<area>` exposes `state_reason`, `unhealthy_devices`, and `cameras` (via `MagicArea.get_camera_entities()`, including area-assigned Nest/IP cameras and auto-matched online BlueIris cameras/groups), and `sensor.simply_magic_areas_lighting_profile_<area>` exposes `profile_reason`. Exterior camera motion detection in `AreaLightGroup._camera_state_change()` excludes continuous `"streaming"` state (preventing 24/7 Google Nest `access_token` refreshes from faking motion) and detects BlueIris `Triggers #` / `Alerts #` counter increments on `idle` BlueIris cameras.
   - **Download Diagnostics (`diagnostics.py`)**: Implements `async_get_config_entry_diagnostics` and `async_get_device_diagnostics` exporting a complete JSON snapshot of area state, lighting profile flags, presence sensor ages, light/fan group states, and detected health issues.
   - **Repair & Audit Services (`services.yaml`)**: Exposes `simply_magic_areas.audit_health` (returns structured JSON report), `simply_magic_areas.heal_stuck_sensors` (presses Z-Wave idle motion reset buttons and dead-node ping buttons, then re-evaluates areas), and `simply_magic_areas.reset_area_overrides` (clears manual light/fan overrides and closed-door latches).

#### 3.5.2 Instantaneous Preemption & State Assertion (`force=True`)
- The moment any presence sensor fires, `AreaStateSensor` transitions immediately to `occupied`.
- All pending clear or extended timeouts are synchronously canceled.
- Commands to turn on lights and systems enforce execution (`force=True`), immediately aborting any in-flight turn-off service calls or racing states to ensure zero latency between entry and illumination.

#### 3.5.3 Tiered Graceful Degradation & Early Warning
Rooms never abruptly drop from `occupied` to `clear`. Departure follows a multi-tiered safety protocol:
1. **Clear Timeout Buffer (`clear_timeout`, default: 60s)**: When physical sensors stop detecting motion, a buffer timer begins, filtering out temporary stillness or sensor blind spots.
2. **Extended Grace & Warning Period (`extended_timeout`, default: 120s)**: The room transitions to `extended`. In advanced lighting setups, lights dim to the extended level (e.g. 50%), providing a clear visual cue to occupants that departure is pending while keeping the room safely illuminated.
3. **Instantaneous Reactivity During Extended**: If *any* sensor detects presence during the extended state, the system instantly snaps back to `occupied`, cancels the extended timer, resets the clear buffer, and restores full task lighting without delay.

#### 3.5.4 Self-Healing State Consistency & Fault Recovery
- **Startup & Restart Validation (`_validate_state_consistency()`)**: When Home Assistant restarts or the integration reloads, the state machine cross-references current sensor states. If all presence sensors are off and no timers were persisted, stale or orphaned `occupied` states are safely cleared to prevent rooms becoming stuck indefinitely.
- **Anti-Fighting Wall Switch Resilience**: If an external command or physical switch turns off lights while human presence remains affirmatively verified (and no manual override was set), the system automatically re-asserts lighting to protect occupants from accidental deactivation.
- **Context Isolation**: Substates (`sleep`, `bright`, `accented`) modulate *how* the room is illuminated, but never influence *whether* human presence exists. Presence detection is completely decoupled from contextual scene profiles.
- **Sensorless & Sensor-Equipped Manual Switch ON/OFF + Automatic Dim Level + Multi-Light Room Synchronization + Fast Unoccupied Manual-Off Reset + Anti-Oscillation, Settling & Smart Bulb Disambiguation + Single-Flight Command Coalescing & Whole-System Control Cutoff**: In both sensor-equipped and sensorless rooms, flipping a switch ON or OFF externally sets manual ON/OFF override (`manual_control = True`). Service calls dispatched by `AreaLightGroup._dispatch_light_command` and `AreaFanGroup._dispatch_fan_command` use single-flight command coalescing and task cancellation (`_active_service_task`, `_active_group_forward_task`, `_cancel_active_service_task` via `call_service_non_blocking` / `_async_call_service_coalesced`): any superseded in-flight service call or group member forwarding task is immediately `.cancel()`ed when a newer command arrives (while duplicate in-flight commands with the same signature `_last_dispatched_sig` are deduplicated), preventing commands from ever stacking up in Home Assistant's task queue or Z-Wave/Zigbee radio queues. Turning OFF `AreaSystemControlSwitch` (`switch.simply_magic_areas_system_control_<area>` or a parent Meta-Area's `system_control` switch) immediately calls `MagicArea.set_system_control(False)` (propagating to and syncing child areas when toggled on a Meta-Area), `AreaLightGroup.stop_all_active_control()`, and `AreaFanGroup.stop_all_active_control()`, synchronously cancelling all in-flight service tasks (`_active_service_task`, `_active_group_forward_task`, `_active_number_tasks`), actuator retry, dimmer-ramp settle, arrival pre-warm, sleep wake-up, manual-off, fan watchdog, and exterior timers, transitioning `AreaStateSensor` to `manual`, and halting all automatic behavior across `AreaLightGroup`, `AreaFanGroup` (humidity, extended, and HVAC circulation), `AreaLightingProfileSensor` (automatic sleep/bright/daylight learning), `AreaClimateGroup`, `AreaMediaPlayerGroup`, and `AreaAwareMediaPlayer` until system control is turned back ON. When a user manually turns the lights OFF in a sensor-equipped room, `AreaStateSensor` records `_last_manual_off_time` and shortens the unoccupied `clear_timeout` to `min(clear_timeout, DEFAULT_MANUAL_OFF_CLEAR_TIMEOUT = 10s)` once all presence sensors in the space turn off (`_get_effective_clear_timeout()`), and `AreaLightGroup` immediately clears `manual_control` as soon as the space is marked unoccupied (`extended` or `clear`, or after `DEFAULT_MANUAL_OFF_UNOCCUPIED_DELAY = 2.0s` if turned off while already unoccupied) without triggering the `extended` 50% warning dim during turn-off, so that the moment the space switches back to `occupied`, the lights automatically turn right back ON. When a room has multiple lights (`len(self._get_local_room_lights()) > 1`), manually turning any individual light ON, OFF, or adjusting its brightness immediately synchronizes all other lights in that single room (`_member_light_state_change` and `_sync_room_lights`) to the exact same ON/OFF state and dim level (with sliding backoff retry verification in `_get_unresponsive_lights` for both ON/OFF state and expected brightness), while `_update_group_state` ignores `LightGroup`'s virtual OR-state and mean-brightness recalculations on `self.entity_id` so one bulb turning off/on or going `unavailable` never fakes a manual slider move. An anti-oscillation commitment, desired-state tracking, and settling/smoothing layer (`_expected_state`, `_expected_brightness`, `_automation_transition_until`, `_sync_settle_until`, `_last_sync_source_entity`, `_last_sync_target_state`, `_last_sync_target_brightness`, `_schedule_light_settle` / `_flush_settled_room_lights` with `DEFAULT_LIGHT_SETTLE_TIME = 0.25s`, `DEFAULT_BRIGHTNESS_SMOOTHING_DEADBAND = 8`, `async_update_group_state` mid-transition lock, and `in_command_grace` dimmer-ramp suppression) continuously tracks what state and brightness the controller expects the lights to be in across both automated and manual transitions, coalesces rapid intermediate dimmer/bulb ramp steps from the source switch into a single settled state/brightness update, allows a source dimmer ramping down (`255 -> 180 -> OFF`) to cleanly supersede intermediate brightness reports with `STATE_OFF`, smooths out hardware PWM/quantization brightness jitter ($\le 8$ brightness units), recognizes any bulb moving closer to `_expected_brightness` or reaching `_expected_state` (or reporting an out-of-phase superseded command echo within `8s`) as convergence rather than a manual override, aligns smart bulbs booting from `unavailable`/`unknown -> on` via `_schedule_actuator_retry` without triggering `manual_control`, and prevents transient `LightGroup` recalculations from triggering ON/OFF feedback loops. Furthermore, `AreaLightingProfileSensor._is_bright_condition_met` and `AreaLightGroup._turn_on_light` / `_get_illuminance` suppress numeric lux transitions to `BRIGHT` (and `0%` daylight shutoff) at nighttime (`sun.sun == "below_horizon"`) or when a room's own artificial lights are already ON and self-illuminating its local lux sensor. While a switch is manually ON, `AreaLightGroup` still automatically adjusts the **dim level** across `sleep` (night), `bright` (daytime), and `standard` profiles (and immediately dims to `sleep_state_dim` if switched ON during `sleep` mode) without ever changing the manual ON/OFF state (`dim_only=True`). Manual dimmer/brightness adjustments while the light is ON (via physical wall switch or UI brightness control in `AreaLightGroup.async_turn_on`, setting `_manual_brightness_override = True`) hold the chosen dim level across all lights in the room (ignoring `occupied <-> extended` transitions, 30s lux settle timers, and non-sleep `standard <-> bright` lux transitions) until the room goes **into sleep mode**, goes **out of sleep mode**, or the **light turns off completely**.
- **Smart Switch Default Turn-On Dim Level Pre-Staging (All Rooms)**: Across all rooms (both sensor-equipped and sensorless), `AreaLightGroup._sync_switch_default_dim_level` automatically discovers `number.*` entities on the room's light switches/dimmers that configure hardware default turn-on brightness (e.g. Z-Wave JS `default_level_local`, `custom_brightness_level_on`, `default_brightness`, `preset_light_level`, `forced_brightness_level`, and Zigbee/Matter `on_level`, while excluding ramp-rate, min/max bound, and timer entities). When entering `sleep` mode, the integration sets each switch's default turn-on level to the `sleep` dim percentage (scaled to the entity's `[min, max]` range, such as `1..99` for Z-Wave multilevel dimmers or `1..100` for standard dimmers), and restores the `occupied` dim level when leaving `sleep` mode.
- **Interior Entry / Front Room Arrival Pre-Warming ("Welcome Home")**: Entryway and front rooms (`front_room`, `foyer`, `entry`, `mudroom`, or interior rooms with a front/entry/garage door contact sensor) automatically pre-warm their lights at night when a resident arrives home (`person.*` transitioning to `home`), approaches home (`proximity.*` with `dir_of_travel == "towards"` and distance $\le 1500$ while the house interior is `clear`), or triggers an exterior arrival/motion zone while the house interior is vacant. Pre-warmed lights are held ON for `arrival_prewarm_timeout` (default `600s` / 10 minutes) until the resident enters the room and normal room occupancy takes over.
- **Default Extended Warning Dim (`CONF_EXTENDED_WARNING_DIM`, Default: `50%`)**: When an occupied room with active lights transitions to `extended` and no explicit `extended_state_dim` is configured, `AreaLightGroup` gently dims the lights to 50% of the active profile brightness as a visual warning rather than plunging the occupant into immediate darkness, turning them completely OFF only when the room transitions to `clear`.
- **All-Away Departure Sweep (`CONF_ALL_AWAY_SWEEP`, Default: `True`)**: When the last tracked `person.*` entity transitions from `home` to away (leaving zero residents at home), all interior rooms in `clear` state (including sensorless rooms and rooms with active `manual_control`) reset their manual overrides and sweep forgotten lights OFF.
- **Sustained Activity Morning Wake-Up in Living Areas (`CONF_SLEEP_WAKEUP_DELAY`, Default: `300s`) & Bedroom Sleep Retention Until House Wake-Up + Bedroom Activity or 11:00 AM Cutoff (`CONF_BEDROOM_SLEEP_END_HOUR`, Default: `11`)**: When a living/daytime area (`kitchen`, `office`, `living_room`, `study`, `dining_room`, `family_room`) remains continuously `occupied` for 5 minutes during `sleep` mode, `AreaLightGroup` promotes that room's brightness from `sleep` dim (`30%`) to `standard` (`100%`) and calls `disable_morning_sleep()` across the main house without waking quiet bedrooms. During deep nighttime (`CONF_AUTO_SLEEP_AFTER_HOUR`, default `22` / 10:00 PM, through `CONF_AUTO_SLEEP_END_HOUR`, default `7` / 7:00 AM, including `00:00–06:59`), `_is_after_10pm_nighttime()` unconditionally treats bedrooms as nighttime so middle-of-the-night movement or bathroom trips never exit bedroom sleep mode. In the morning (`house_end_hour <= current_hour < bedroom_sleep_end_hour`, e.g., 7:00 AM to 11:00 AM), main-house areas exit nighttime sleep mode at `CONF_AUTO_SLEEP_END_HOUR` (default `7` for 7:00 AM) or sunrise (`sun.sun == "above_horizon"`), whereas bedrooms and en-suites (`_is_bedroom_area() == True`) are not 100% tied to main-house awakeness and do **not** terminate sleep mode at 7:00 AM, sunrise, or solely because someone else is awake in the main house; instead, bedrooms stay in `sleep` mode until **both the main house has woken up with non-stuck active presence/lights** (`_is_main_house_awake_and_occupied() == True`) **and there has been activity in the bedroom** (`_has_bedroom_activity() == True`, i.e., lights turned on or movement/presence sensed in the bedroom or its child suite rooms), **or** until the configurable bedroom cutoff hour (`CONF_BEDROOM_SLEEP_END_HOUR` / `bedroom_sleep_end_hour`, default **`11`** for 11:00 AM, configurable on Meta-Areas and in Advanced Light Groups) is reached.
- **Climate & Media Player Group State-Transition Hygiene**: `AreaClimateGroup` and `AreaMediaPlayerGroup` ignore internal attribute-only updates on `sensor.simply_magic_areas_state_<area>`, respect `AreaState.AREA_STATE_MANUAL` and `ControlType.System`, and `AreaClimateGroup` remembers and restores the user's last active `HVACMode` (`COOL`, `HEAT`, or `HEAT_COOL`) when returning from `clear`.
- **HVAC Linked Climate & Overhead Fan Slow-Speed Air Circulation (`CONF_HVAC_RUN_OVERHEAD_FANS`, Default: `True`)**: Areas can link to a local, reference, or central `climate.*` entity (`CONF_LINKED_CLIMATE_ENTITY`). When the linked or house-wide HVAC is actively running (`hvac_action` in `("heating", "cooling", "drying", "fan", "preheating")` or active heating/cooling temperature differential), `AreaFanGroup` automatically turns on overhead/circulation fans (while excluding bathroom/toilet/kitchen exhaust fans) at a gentle speed (`CONF_HVAC_OVERHEAD_FAN_SPEED`, default `25%`) to distribute conditioned air evenly, turning them off when the HVAC cycle returns to `idle`.

### 3.6 Adaptive Lux, In-Situ Daylight Learning & Dark Floor Architecture

To evaluate the `bright` daytime profile and modulate illumination levels without requiring tedious manual calibration across inconsistent hardware sensors, Simply Magic Areas combines historical daylight learning, a guaranteed dark lux floor, and a three-tier brightness resolution hierarchy:

```mermaid
flowchart TD
    A[Evaluate Area Bright State] --> B{Explicit bright_entity configured?}
    B -- Yes --> C{Entity state == on?}
    C -- Yes --> Bright[Profile: BRIGHT]
    C -- No --> FloorCheck
    B -- No --> FloorCheck{Local Lux <= Dark Lux Floor OR is_windowless?}

    FloorCheck -- Yes --> ForceDark[Enforce Standard Profile<br/>is_bright = False<br/>darkness_ratio = 1.0]
    FloorCheck -- No --> D{Local Illuminance Sensor exists?}

    D -- Yes --> E{Local Lux >= Effective Bright Threshold?}
    E -- Yes --> Bright
    E -- No --> NotBright[Profile: STANDARD / Accented]

    D -- No --> F{Reference Area or Sensor configured?}
    F -- Reference Sensor --> G{Reference Lux >= Bright Threshold?}
    G -- Yes --> Bright
    G -- No --> NotBright

    F -- Reference Area --> H{Reference Area is BRIGHT?}
    H -- Yes --> Bright
    H -- No --> NotBright

    F -- None / Auto-Parent --> I{Parent Meta-Area is BRIGHT?}
    I -- Yes --> Bright
    I -- No --> NotBright
```

#### 3.6.1 The Dark Lux Floor (`CONF_DARK_LUX_FLOOR`, Default: `10` lx) & Windowless Spaces
- **Asymmetric Safety Invariant**: A room whose illuminance is at or below the dark lux floor ($L \le L_{floor}$) or identified as windowless (`is_windowless = True`) is **strictly prohibited from entering the `bright` profile**, regardless of solar elevation, daytime binary helpers, or bright states in parent meta-areas.
- **Windowless Space Detection**: Rooms that consistently read at or below $L_{floor}$ during solar midday when artificial lights are off are automatically categorized as windowless (`ATTR_IS_WINDOWLESS: true`). Entering occupants are guaranteed 100% illumination without false suppression from exterior daytime conditions.

#### 3.6.2 Autonomous Historical Daylight Baseline Learning (`CONF_LEARN_DAYLIGHT_LUX`)
- Detailed photometric, empirical, and mathematical models are codified in the [Adaptive Lux & Historical Daylight Learning Design Document](designs/adaptive_lux_lighting_design.md).
- **Hardware Sensor Variance Mitigation**: Real-world residential lux sensors exhibit massive variances (300%–500% hardware skew, differing window orientations, tinted glass). Hardcoded static thresholds cause north-facing rooms to never register daylight and south-facing rooms to extinguish lights prematurely.
- **Uncontaminated Ambient Sampling**: During daytime hours (`sun.sun == above_horizon`), whenever artificial lights in the area are completely **OFF**, `AreaLightingProfileSensor` samples natural ambient daylight without fixture back-scatter.
- **Asymmetric Peak & Seasonal Filter**:
  $$\Delta L = L_{sample} - L_{day}$$
  $$L_{day}^{(t+1)} = \begin{cases} L_{day}^{(t)} + \alpha_{up} \cdot \Delta L & \text{if } \Delta L > 0 \quad (\alpha_{up} = 0.25) \\ L_{day}^{(t)} + \alpha_{down} \cdot \Delta L & \text{if } \Delta L < 0 \quad (\alpha_{down} = 0.05) \end{cases}$$
  Tracks bright clear sky peaks rapidly while drifting down smoothly with seasonal cloud cover and winter solar angles.
- **Zero-Configuration Operation**: If `bright_lux_threshold` is left at default `0`, the integration automatically adopts the learned `historical_daylight_lux` as its bright cutoff threshold.

#### 3.6.3 Three-Tier Brightness Resolution Hierarchy
1. **Tier 1 — Local Illuminance Sensor (`sensor.simply_magic_areas_illuminance_<area>`)**:
   - Rooms with their own illuminance sensor evaluate directly against configured or learned bright threshold.
   - A configurable hysteresis band (`CONF_BRIGHT_LUX_HYSTERESIS`, default: `25` lx) prevents flickering during twilight or passing cloud cover (turn on at `threshold`, turn off at `threshold - hysteresis`).
2. **Tier 2 — Referenced Illuminance or Sibling Area**:
   - For rooms without an illuminance sensor (hallways, closets, interior bathrooms):
     - **Reference Area (`CONF_REFERENCE_BRIGHT_AREA`)**: Mirrors the `bright` state of an adjacent room with windows (e.g. `living_room`).
     - **Reference Illuminance Sensor (`CONF_REFERENCE_ILLUMINANCE_SENSOR`)**: Borrows a lux reading from another room or outdoor weather station.
     - **Automatic Meta-Area Fallback**: If no specific reference is configured, interior rooms inherit brightness from parent `interior` or `global` meta-area (unless protected by windowless dark floor).
3. **Tier 3 — Explicit Binary Entity (`bright_entity`) Fallback**:
   - Configured binary entities (`sun.sun`, `input_boolean.daytime`, or threshold helpers) are evaluated for full backward compatibility.

---

## 4. Platform Controllers & Capabilities

### 4.1 Lighting (`light.py`)
- **Entity**: `AreaLightGroup` (`light.simply_magic_areas_light_<area>`).
- **State-Driven Lighting Profiles**:
  - Each Main State (`clear`, `extended`) and Occupied Substate (`occupied`, `sleep`, `bright`, `accented`) has dedicated configuration:
    - Target dim level percentage (0–100%).
    - Explicit list of active lighting entities assigned to that substate.
- **Substate Transition Rules**:
  - **State Invariance**: When the contextual substate changes (such as from `bright` to `sleep`), the state of the lights stays as `occupied`, `clear`, `extended`, or `manual` and does not change.
  - **Lights ON (`occupied`)**: If the lights are on (`occupied`) and the contextual substate changes between `sleep`, `bright`, and `accented`, the lights **immediately update to the new values** (brightness level, color temperature, and active entity subset).
  - **Lights OFF (`clear`, `manual`, or `bright` at 0%)**: If the lights are off, substate changes (e.g. `bright` to `sleep` at night) do **not** trigger any light command. The lights remain off and the state remains `clear` or `manual` without change.
  - **New Presence Detected**: When the area transitions from `clear` or `extended` into `occupied`, the lights turn ON using the active substate's configured settings.
- **Proportional Darkness Compensation (Adaptive Turn-On Brightness)**:
  - When lights turn on, the controller inspects local illuminance $L$, learned daylight baseline $L_{day}$, and the dark lux floor $L_{floor}$.
  - Computes the darkness ratio:
    $$\text{darkness\_ratio} = \min\left(1.0, \max\left(0.0, \frac{L_{day} - L}{L_{day} - L_{floor}}\right)\right)$$
  - Applies perceptual Stevens' power-law curve ($\gamma = 0.65$) matching human visual perception:
    $$\text{target\_brightness} = \text{round}\left(\text{base\_brightness} \times (\text{darkness\_ratio})^{0.65}\right)$$
  - **Threshold Boundary Guarantees**:
    - If $L \le L_{floor}$ or `is_windowless`: $\text{darkness\_ratio} = 1.0 \implies 100\%$ target profile brightness.
    - If $L \ge L_{day}$: $\text{darkness\_ratio} = 0.0 \implies$ lights remain off or turn off (`force=True`).
    - Between $L_{floor}$ and $L_{day}$: Delivers smooth, natural twilight compensation without over-illuminating partially lit rooms.
  - Exposes `darkness_ratio` as a live state attribute on `AreaLightGroup`.
- **Manual Light State & Override (Occupancy-Hold)**:
  - **Transition to Manual State**: If someone manually adjusts a light (turns a light on or off, adjusts brightness, or changes color via a physical wall switch, smart dimmer, external integration, or Home Assistant UI), the light entity automatically transitions into a **Manual State** (exposing `manual_control: true` in its extra state attributes).
  - **Override Automatic State**: While in this manual state, the automatic lighting control is completely overridden and suspended. Contextual lighting profile shifts (e.g. `standard` to `sleep` or `bright`) or ambient illuminance fluctuations will **not** modify, extinguish, or alter the light fixtures. This guarantees that automated routines never fight human manual preferences.
  - **Occupancy-Hold Duration**: The manual state persists and is held steadily until an **occupied state change** occurs:
    - **Clear / Extended $\to$ Occupied**: When presence is detected in a previously clear area or re-detected during the `extended` grace period, manual override resets and normal profile-based automated lighting engages.
    - **Occupied / Extended $\to$ Clear**: When an occupied or extended room completely clears, manual override resets and lights extinguish in accordance with clear state automation.
    - **Occupied $\to$ Extended**: Transitioning from `occupied` into the `extended` grace buffer does not reset manual override if the user manually turned the lights off while in the room; however, re-entering (`extended -> occupied`) resets manual override and restores lighting.
    - **Master Switch Reset**: Toggling the Area System Control Switch (`switch.simply_magic_areas_system_control_<area>`) back ON immediately clears any manual holds.
- **Z-Wave / Wireless Actuator Sliding Backoff Retry & Broken Device Resilience**:
  - **Sliding Backoff Verification (`DEFAULT_ACTUATOR_RETRY_DELAYS = (3.5, 7.0, 15.0)`)**: When `AreaLightGroup` or `AreaFanGroup` dispatches a `turn_on` or `turn_off` command, a sliding backoff timer verifies that all available (`state not in ("unavailable", "unknown")`) member entities actually transitioned to the target state. If a Z-Wave or wireless packet is dropped and a working light or fan fails to respond, the command is automatically re-sent at `3.5s`, `7.0s`, and `15.0s` intervals until confirmed or superseded.
  - **Delayed Report Grace Window**: A 2.5-second directional command-in-flight grace window prevents delayed Z-Wave dimmer state and brightness reports (including ±3 step hardware rounding) from being falsely misclassified as human manual overrides.
  - **Broken Device Isolation**: Unavailable or broken member lights, fans, or sensors (`unavailable` / `unknown`) are excluded from readiness and retry checks so a single failed bulb, fan, or sensor never blocks working devices in the area or triggers endless retries.
- **Rapid Transition & Race Condition Resilience**:
  - **Forced Turn-On on Occupancy**: When transitioning into an occupied state from non-occupied (`clear` or `extended`), `_turn_on_light` enforces execution (`force=True`). It bypasses cached state checks (`is_on` / matching brightness) so that a pending in-flight turn-off never prevents the lights from being commanded on.
  - **Turn-Off Occupancy Guard**: `_turn_off_light` verifies that the area is not currently in an occupied state before issuing any off command. If the area has transitioned back to occupied, the turn-off is aborted immediately.
  - **Respect for Manual Turn-Off**: External manual turn-off actions are recognized immediately without re-assertion or extinguishment fighting.
  - **Presence Timer Preemption**: When a presence sensor reports `on`, all running clear and extended timers in `AreaStateSensor` are cancelled synchronously, preventing background timer callbacks from clearing the area.
  - **Unoccupied State Preservation**: In `AreaStateSensor`, when the area is `clear` or `extended`, non-occupied sensor state updates do not reset off-time counters or cause premature occupancy fall-throughs.
  - **Extended State Sensor Reactivity**: If the area is in the `extended` state, any state change in the sensors (presence sensors or room tracking sensors) immediately moves the area state back to `occupied`, cancels running extended timeouts, restarts the clear countdown buffer, and re-engages lighting automations (turning off exhaust ventilation unless prolonged by high humidity).
- **Asynchronous Non-Blocking Execution**: In accordance with the Project Constitution, light command dispatches (`turn_on`, `turn_off`) utilize non-blocking async task dispatching (`call_service_non_blocking`), preventing event loop latency or blocking deadlocks across both loop callbacks and worker threads.

#### 4.1.1 Exterior Nighttime Lighting & Presence Control
For exterior spaces of the home (both concrete areas classified as `type: exterior` such as Porches, Patios, Driveways, and Yards, as well as the composite `Exterior` Meta-Area), Simply Magic Areas implements an autonomous outdoor lighting automation cycle:
- **1-Hour Pre-Sunset Dusk Trigger & Low Outdoor Lux Trigger**: Exterior areas track `sun.sun` (`next_setting` and horizon state) and default to turning lights ON **1 hour before sunset** (`exterior_sunset_offset`: default `3600s` before `next_setting`, or when `sun.sun` transitions to `below_horizon`), **or whenever the outdoor light level is very low** (effective illuminance $\le \text{dark\_lux\_floor}$, default `10 lx`). When triggered 1 hour before sunset, the stay-on timer is scheduled for $\text{seconds\_to\_sunset} + 7200\text{s}$ so that it expires **2 hours after sunset** ($T = 7200\text{s}$ post-sunset).
- **2-Hour Post-Sunset Shutoff (Most or All Lights) & House Sleep Shutoff**:
  - **2 Hours After Sunset**: When the 2-hour post-sunset timer expires (before the house goes to sleep), if `exterior_late_night_lights` (or `clear_lights`) is configured with a subset of lights, the controller turns OFF **most of the lights** (all other lights in the area) and keeps only the configured late-night lights ON (`exterior_post_timer_active: true`) until the house goes to sleep; if no late-night subset is configured, all outside lights turn OFF.
  - **House Sleep Mode Shutoff (Before or After 2 Hours)**: Whenever the house transitions into `sleep` mode (even if less than 2 hours after sunset), **all** outside lights immediately turn OFF and any active stay-on timer or override-until-sleep is cleared.
- **Movement, Door Sensors, Presence & Arrival Re-Activation (Always Full `255`)**: After the 2-hour post-sunset shutoff or during house `sleep` mode, if **any** movement, occupancy/presence sensor, door/garage_door/window/opening contact sensor transition (`open` or `closed`), camera motion/person detection, or resident arrival (`person.*`, `device_tracker.*`, or approaching `proximity.*`) trips outside presence while dark, automatic outside lights turn back ON to **full brightness (`255` / `100%`)**.
- **Override Until House Goes to Sleep (`AreaExteriorSleepOverrideSwitch` & Manual Turn-On)**:
  - Each exterior area and the `Exterior` Meta-Area expose `switch.simply_magic_areas_exterior_sleep_override_<area>` (and attribute `exterior_override_until_sleep` on `light.simply_magic_areas_light_<area>`).
  - Turning ON this switch—**or manually turning ON any outside light** (via physical wall switch or Home Assistant UI)—activates `exterior_override_until_sleep: true`.
  - While `exterior_override_until_sleep` is active, outside lights remain ON past the 2-hour post-sunset timer and across occupancy clearance until **the house goes to sleep** (or sunrise, or manual turn-off), at which point the override resets to `false` and the outside lights turn OFF.
- **Non-Automatic Outside Light Configuration (`exterior_auto_lights` & `exterior_manual_only_lights`)**:
  - Whole exterior areas can be configured not to be automatic (`exterior_auto_lights: false` or `light_control: false`), or specific lights in an exterior area can be excluded from automatic turn-on (`exterior_manual_only_lights`). Manual-only lights do not turn on automatically on sunset, motion, door sensors, or arrival, but when manually turned on they engage `exterior_override_until_sleep` and automatically turn off when the house goes to sleep.
- **Sunrise Unconditional Clearance**: At sunrise (`sun.sun` transitions to `above_horizon` outside the pre-sunset window and without very low outdoor lux), any running exterior timer or override-until-sleep is cancelled and exterior lights are unconditionally extinguished (`force=True`).
- **Decoupled Clearance Invariant**: Physical area clearance (`AreaState.AREA_STATE_CLEAR`) does not extinguish exterior lights while `exterior_lighting_active` or `exterior_override_until_sleep` is true.
- **Restart & State Rehydration**: Recovers `exterior_timer_ts` across Home Assistant restarts; if nighttime and time remains, re-arms `async_call_later` for the remaining duration.
- **Exposed Extra State Attributes**:
  - `exterior_lighting_active`: Boolean indicating active outdoor stay-on control.
  - `exterior_timer_ts`: Unix timestamp when the 2-hour stay-on clock expires.
  - `exterior_trigger_reason`: Latest trigger event (`"sunset"`, `"motion"`, `"arrival"`).
- **Zero-Config Defaults & Advanced Settings**: Enabled by default out of the box (`CONF_EXTERIOR_LIGHTING_TIMEOUT`: 7200s, `CONF_EXTERIOR_SUNSET_TRIGGER`: True, `CONF_EXTERIOR_ARRIVAL_TRIGGER`: True) and customizable only under Advanced Settings.

### 4.2 Ventilation & Fans (`fan.py`)
- **Entity**: `AreaFanGroup` (`fan.simply_magic_areas_fan_<area>`).
- **Post-Occupancy Ventilation (`extended` state) & Room Differentiation**:
  - **Toilet / Powder Room (No Shower / No Humidity Feature)**: When occupants leave the room and the area transitions from `occupied` to `extended`, the lighting turns off (or dims to clear level) and the exhaust fan **automatically turns ON** for the configured `extended_timeout` duration (e.g. 180s–360s) to exhaust air and odors, turning OFF upon transition to `clear`.
  - **Bathroom (With Shower / Active Humidity Feature)**: Routine visits (e.g. washing hands, brushing teeth, using the mirror) do **not** engage the fan; it **remains OFF** during the `extended` phase. In bathrooms, the exhaust fan turns ON when a shower or moisture change is detected (`humidity_on: true`), and runs continuously through extended and clear until moisture has evacuated back to baseline.
  - **Explicit Override (`CONF_FAN_RUN_IN_EXTENDED`)**: Defaults to `auto` (toilets without humidity tracking = `true`, bathrooms with shower tracking = `false`). Can be explicitly configured (`true`/`false`) on the area or humidity feature options to override the default.
- **Acoustic Fan Suppression in Sleep Mode (`CONF_FAN_SUPPRESS_IN_SLEEP`)**:
  - **En-Suite & Bedroom Quiet Hours**: When enabled (`fan_suppress_in_sleep: true`), exhaust fans are prevented from turning on during `extended` mode if sleep mode is active.
  - **Sleep Source Detection**: Evaluates whether the current area is in `sleep` substate, whether the area's configured `sleep_entity` is active, or whether a referenced adjacent area (e.g. Master Bedroom for an Ensuite via `CONF_REFERENCE_BRIGHT_AREA`) is in `sleep` state.
  - **Dynamic State Reactivity**: If sleep activates while the fan is actively running in `extended` mode or during non-emergency moisture, the fan is immediately turned OFF. Conversely, if sleep mode ends while the room remains in `extended` mode, the fan automatically turns ON for the remaining extended timeout (in rooms configured to run in extended).
  - **Critical Emergency Moisture Failsafe**: Extreme moisture ($\ge 80\%$ RH) unconditionally bypasses sleep suppression to protect against condensation, mold growth, or running water leaks. Moderate humidity levels honor sleep suppression to protect household sleep.
  - **15-Minute Motor Safety Lockout**: If maximum fan runtime (`CONF_HUMIDITY_MAX_FAN_TIME`, default: 3600s) is exceeded, the fan shuts off and engages a 15-minute motor safety lockout to prevent immediate restarts while preserving hardware.
  - **Active 60-Second Watchdog Timer**: A periodic watchdog timer runs continuously while the fan or humidity mode is active, guaranteeing that maximum runtimes and deadband timeouts trigger reliably even if derivative/statistics sensors flatline and stop emitting state change events.
- **Enhanced Humidity & Climate Differential Ventilation**:
  - Detailed physical and empirical calculations, rate-of-change models, and shower dynamics are codified in the [Bathroom Humidity Dynamics & Adaptive Shower Fan Control Design Document](designs/bathroom_humidity_fan_design.md).
  - **Autonomous Multi-Tier Reference Resolution (Zero-Config)**:
    - To eliminate mandatory configuration while guaranteeing differential accuracy, Simply Magic Areas resolves baseline indoor humidity automatically:
      1. Configured `reference_humidity_sensor` (if explicitly provided).
      2. Parent `Interior` Meta-Area humidity sensor (automatic average of indoor rooms).
      3. Any neighboring interior area humidity sensor (e.g. hallway, living room).
      4. Area climate entity `current_humidity` attribute.
  - **Dual-Trigger Shower Activation**:
    - **Trigger A (Dynamic Rapid Rise)**: Rate-of-change from `MagicStatisticsSensor` (`change_second`) exceeds `CONF_HUMIDITY_TREND_UP_CUT_OFF` (default: `0.03 %/s` ≈ 1.8%/min) with humidity above baseline, turning the fan on within the first 30–60 seconds of a shower to prevent mirror fogging and wall condensation.
    - **Trigger B (Sustained Differential Delta)**: If room humidity exceeds baseline by `CONF_HUMIDITY_DELTA_THRESHOLD` (default: `10.0%`), the fan activates regardless of whether the derivative is spiking (protecting against soaking baths, gradual warm moisture build-up, or delayed wireless sensor intervals).
  - **Drying Slope Sustain Invariant (Negative Trend Protection)**:
    - While moisture extraction is active (`humidity_on: true`), a falling derivative ($dRH/dt < 0$) indicates successful moisture exhaustion and **does NOT shut off the fan** while `humidity_delta > delta_shutoff`.
    - The fan runs continuously throughout the negative drying slope until the moisture is actually cleared.
  - **Shut-off Criteria & Safety Boundaries**:
    - **Baseline Normalization**: The fan shuts off once room humidity returns to `humidity_delta <= delta_shutoff` (default: `3.0%` above reference), verifying that dry ambient conditions have been restored.
    - **Deadband Flatline Deactivation**: Replaces brittle `0.0` checks with a configurable deadband `CONF_HUMIDITY_DEADBAND` (default: `0.001 %/s` ≈ 3.6 %/hr). When the derivative hovers within `[-0.001, +0.001] %/s` continuously for `CONF_HUMIDITY_ZERO_WAIT_TIME` (default: `900s` / 15 minutes), the plateau is confirmed stabilized and the fan turns off.
    - **Standalone Fallback**: If no baseline reference entity exists in the home, falling trend (`trend_val < trend_down_cutoff`) or deadband flatline terminates extraction.
    - **Safety Maximum Runtime (`CONF_HUMIDITY_MAX_FAN_TIME`, default: `3600s` / 60 minutes)**: Hard safety cutoff capping continuous humidity-driven fan runtime to protect fan motors and prevent excessive conditioned air exhaustion.
  - **Presence Gating (`CONF_HUMIDITY_PRESENCE_GATE_TIME`, default: `0s` / disabled)**:
    - Optional gating window ensuring humidity spikes only activate fans if the area is currently occupied or was occupied within the gate window, filtering out weather infiltration in vacant homes.
  - **State Precedence & Area State Synchronization**:
    - While the room is actively in `extended` state, the fan will not be turned off prematurely by humidity normalization. Similarly, humidity-driven ventilation stays active across `extended` -> `clear` transitions until all shutoff criteria or timeouts are met.
    - `AreaStateSensor` synchronizes its occupancy derivation and attributes (`humidity_on`, `humidity_delta`, `humidity_zero_ts`) with the differential threshold, deadband, and presence gating so climate humidity drift does not falsely force areas into `occupied`.
  - **Autonomous Historical Humidity & Adaptive Shower Signature Learning (`CONF_LEARN_SHOWER_HUMIDITY`)**:
    - Detailed physical, thermodynamic, and mathematical models are codified in the [Adaptive Humidity & Historical Shower Signature Learning Design Document](designs/adaptive_humidity_shower_design.md).
    - **Problem Solved**: Sensor placement variations (ceiling vs. vanity vs. wall outlet) and bathroom volumes cause empirical peak rates of rise ($(dRH/dt)_{peak}$) to vary by over an order of magnitude ($0.03\text{--}0.35\ \%/\text{s}$) and peak humidity deltas ($\Delta H_{peak}$) to range from $8\%$ to $45\%$. Static hardcoded thresholds cause false triggers in small half-baths or failure to detect showers in large master ensuites.
    - **Autonomous Ambient Baseline Tracking ($H_{base}$)**:
      - Whenever the room is idle ($|dRH/dt| < \text{trend\_up\_cutoff}$ and $RH_{room} \le H_{base} + 5.0\%$), the controller samples the ambient background humidity and updates $H_{base}$ via Exponential Moving Average:
        $$H_{base}^{(t+1)} = (1 - \alpha_{base}) \cdot H_{base}^{(t)} + \alpha_{base} \cdot RH_{sample} \quad (\alpha_{base} = 0.05)$$
      - Eliminates requirement for an external reference humidity sensor. If no external sensor is configured, $\Delta H = RH_{room} - H_{base}$.
    - **Empirical Shower Signature Learning**:
      - During active shower extraction sessions, the controller continuously tracks the peak derivative reached ($(dRH/dt)_{peak, event}$) and peak delta reached ($\Delta H_{peak, event}$).
      - Upon session conclusion, historical peak metrics are adapted via EMA ($\alpha_{shower} = 0.30$):
        $$\Delta H_{peak} \leftarrow (1 - \alpha_{shower}) \cdot \Delta H_{peak} + \alpha_{shower} \cdot \Delta H_{peak, event}$$
        $$(dRH/dt)_{peak} \leftarrow (1 - \alpha_{shower}) \cdot (dRH/dt)_{peak} + \alpha_{shower} \cdot (dRH/dt)_{peak, event}$$
    - **Dynamic Threshold Adaptation**:
      - If historical learning is enabled (`learn_shower_humidity: true`), thresholds automatically scale to match the room's empirical signature:
        $$\Delta H_{trigger} = \max\left(5.0\%, 0.50 \cdot \Delta H_{peak}\right)$$
        $$Trend_{trigger} = \max\left(0.015\ \%/\text{s}, 0.50 \cdot (dRH/dt)_{peak}\right)$$
        $$\Delta H_{shutoff} = \max\left(2.0\%, 0.25 \cdot \Delta H_{trigger}\right)$$
    - **Failsafe Boundaries & Noise Floor Guard**:
      - **Noise Floor Rejection**: Trigger A (rapid derivative rise) requires $\Delta H > \Delta H_{shutoff}$ before activating, rejecting sensor jitter or minor ambient perturbations when the absolute delta is tiny.
      - **Absolute Ceiling Guard**: If $RH_{room} \ge 80\%$, the fan unconditionally activates regardless of trend rate or baseline differential, guaranteeing anti-mold protection during extreme condensation.
  - **Exposed Fan State Attributes**:
    - `humidity_on`: Boolean indicating whether humidity ventilation is active.
    - `humidity_delta`: Floating-point difference between room humidity and baseline.
    - `reference_humidity`: Current value of the reference or learned baseline sensor.
    - `historical_humidity_baseline`: Idle ambient baseline humidity ($H_{base}$).
    - `historical_shower_count`: Cumulative number of showers observed and adapted.
    - `historical_shower_delta_peak`: Learned typical peak humidity rise ($\Delta H_{peak}$).
    - `historical_shower_rate_peak`: Learned typical peak rate of rise ($(dRH/dt)_{peak}$).
    - `learned_humidity_delta_threshold`: Dynamically scaled activation delta threshold.
    - `learned_humidity_trend_up_cutoff`: Dynamically scaled activation derivative threshold.
    - `learned_humidity_delta_shutoff`: Dynamically scaled normalization recovery shutoff delta.
    - `humidity_start_ts`: Epoch timestamp when current humidity ventilation session began.
    - `humidity_zero_ts`: Epoch timestamp when humidity derivative entered the stationary deadband.
    - `max_runtime_exceeded`: Safety flag set when the fan is stopped due to exceeding `humidity_max_fan_time`.
- **Manual Fan Override (Occupancy-Hold)**:
  - Manual adjustments (wall switches, UI) transition the fan group into manual override mode (`manual_control: true`), holding the commanded state until an **occupied state change** occurs (e.g. `occupied/extended -> clear` or `clear -> occupied`).
  - While in manual override, autonomous humidity ventilation and sleep suppression adjustments are suspended to respect user preferences.

### 4.3 Climate (`climate.py`)
- **Entity**: `AreaClimateGroup` (`climate.simply_magic_areas_climate_<area>`).
- **Consolidated Thermostat Control**:
  - Unifies multiple HVAC devices in an area.
  - Averages ambient temperature readings (`mean` reduction).
  - Synchronizes target temperatures, HVAC modes (`heat`, `cool`, `auto`, `off`), fan modes, swing modes, and presets across child units.
- **Occupancy Setbacks**:
  - Automatically adjusts climate to comfort setpoints upon occupancy.
  - Applies eco/setback temperatures during `clear` or `sleep` states.

### 4.4 Media Players & Global Notification (`media_player.py`)
- **Area Group**: `AreaMediaPlayerGroup` (`media_player.simply_magic_areas_media_player_<area>`).
  - Aggregates speakers/smart TVs per area; syncs playback state and volume.
- **Area-Aware Media Player (AAMP)**: `AreaAwareMediaPlayer` (Global Meta-Area).
  - **Dynamic Routing**: Dispatches `play_media` calls and TTS announcements dynamically to whichever room currently has active occupancy.
  - If no area is actively occupied, falls back to pre-configured fallback audio sinks or the entire house group.

### 4.5 Binary Sensors & Health Distress Monitor (`binary_sensor.py`)
- **Aggregate Device Classes**:
  - Groups binary sensors having `CONF_AGGREGATES_MIN_ENTITIES` (e.g. `door`, `window`, `motion`).
  - Aggregates using `any` (default) or `all` mode depending on `AGGREGATE_MODE_ALL`.
- **Distress / Area Health Sensor**:
  - Creates `binary_sensor.simply_magic_areas_problem_<area>`.
  - Monitors `smoke`, `gas`, `moisture`, `safety`, and `problem` classes.
  - Fires immediate alerts if any life-safety or environmental hazard sensor is tripped.

### 4.6 Environmental & Statistical Sensors (`sensor.py`)
- **Group Aggregators**:
  - Calculates `mean` (temperature, illuminance) or `sum` (energy, power) for numeric sensors in the area.
  - **Unitless Sensor Aggregation**: Safely aggregates unitless sensor device classes (e.g., `SensorDeviceClass.AQI`, `SensorDeviceClass.PH`) without entity rejection, properly handling `unit_of_measurement=None`.
  - **Long-Term Statistics for Energy & Utilities**: Automatically assigns `SensorStateClass.TOTAL_INCREASING` to cumulative `gas` and `water` meter aggregates (and `TOTAL` to `energy`), providing native long-term statistical integration with the Home Assistant Energy Dashboard.
- **Statistical Derivatives**:
  - Generates moving statistical analysis (percentiles, rolling averages) via Home Assistant's `StatisticsSensor`.
  - Powers humidity rate-of-rise trend tracking.

### 4.7 Automation & Sleep Mode Switches (`switch.py`)
- **System Control Switch**: `AreaSystemControlSwitch` (`switch.simply_magic_areas_system_control_<area>`).
  - Master kill switch for all automated behaviors within the given area.
  - When switched `off`, sets area state to `manual`. When switched `on`, immediately resumes automatic state evaluation.
- **Sleep Mode Switch**: `AreaSleepModeSwitch` (`switch.simply_magic_areas_sleep_mode_<area>`).
  - Created **only on top-level sleep targets** (`MagicArea.is_top_level_sleep_target()`): Meta-Areas (`Bedrooms`, `Interior`, `Exterior`, `Global`) and standalone rooms that are **not** inside any configured Meta-Area collection. Rooms that belong to a Meta-Area collection do not expose a duplicate per-room sleep switch and inherit their sleep state from their controlling Meta-Area (`MagicArea.get_parent_sleep_meta_area()`). When `cleanup_magic_entities` removes an old per-room sleep switch from `EntityRegistry`, it also clears any lingering state in `hass.states`, and `AreaLightingProfileSensor._is_manual_sleep_mode_active()` ignores (and resets to `STATE_OFF`) any orphaned local switch state on non-top-level child rooms.
  - External `sleep_entity` configuration is removed from the UI config flow (`OPTIONS_AREA` and `OPTIONS_AREA_META`); sleep state originates directly from the room itself (when standalone) or from the Meta-Area it is attached to.
  - **Main House Sleep Mode**: Toggling `switch.simply_magic_areas_sleep_mode_interior` (or `global`) puts all main-house living areas into `sleep` mode without affecting bedrooms.
  - **Bedrooms Meta-Area Sleep Mode**: Toggling `switch.simply_magic_areas_sleep_mode_bedrooms` puts all bedrooms and en-suites into `sleep` mode without affecting the main house.
  - Bidirectional sync & daytime reload safety: Automatically reflects `STATE_ON` whenever automatic 10:00 PM night sleep mode activates, and resets to `STATE_OFF` when the morning routine (`disable_morning_sleep()`), sunrise, or a daytime integration reload/restart (`AreaLightingProfileSensor._restore_state()`) ends sleep mode.

### 4.8 Machine Learning & Multi-Sensor Signal Processing (`ml/`)

#### 4.8.1 Local Online Bayesian Lighting Preference Learner & 30-Second Closed-Loop Daylight Lux Gain Tracker (`lighting_learner.py`)
- **100% Local / Zero-Cloud**: Operates completely on the local Home Assistant instance with pure Python matrix math ($\mathcal{O}(d^2)$ complexity $< 1\mu\text{s}$) with zero cloud dependencies or external pip packages.
- **No-Lux-Sensor Full/Sleep Guarantee & Stale Overnight Sleep Profile Refresh**: In rooms without a local illuminance sensor (`not area.has_local_illuminance_sensor()` and no `reference_illuminance_sensor`), lights always turn on **full (`100%` / `255`)** when awake or **dimmed (`sleep_state_dim`, e.g., `30%`)** when in `sleep` mode, never scaling down via lux or ML predictions and never running 30-second daylight lux calibration timers. Furthermore, whenever `AreaLightGroup._get_current_lighting_profile()` or `AreaLightGroup._profile_change()` sees a `SLEEP` profile (or when a child room checks a parent Meta-Area's `SLEEP` profile during daytime in `AreaLightingProfileSensor._calculate_lighting_profile()`), it synchronously invokes `AreaLightingProfileSensor.refresh_profile()` before acting so a sensorless room (such as a Pool Room) never enters sleep mode during the day after a reload/restart and never momentarily dims to `30%` when turned on in the morning. In addition, a sensorless room (`not area.has_configured_presence_sensors()`) whose lights are currently ON will not auto-latch 10:00 PM night sleep mode on its own until its lights are turned OFF (or top-level sleep mode is activated).
- **Multi-Day Historical Daylight Baseline (`DEFAULT_DAYLIGHT_HISTORY_DAYS = 14`)**: `AreaLightingProfileSensor` queries up to 14 days of recorder history (`_async_load_multiday_daylight_history`) and persists rolling daily peak daytime lux readings (`daily_daylight_peaks`) to compute the 90th-percentile multi-day full daylight target (`historical_daylight_lux`), ensuring a single overcast day never lowers the room's full daylight target.
- **30-Second Settled Lux-Per-Dim Gain Tracking, Slow Small Dim Steps & Persistent Worked-Out Dim Levels (`DEFAULT_LUX_SETTLE_DELAY = 30.0s`, `DEFAULT_LUX_MAX_STEP_DIM_PCT = 10`, `DEFAULT_LUX_MAX_SETTLE_STEPS = 6`)**: When lights are turned on with a specific dim level in an interior room with a light sensor (and no saved dim level exists yet for the current ambient lux bucket), `AreaLightGroup` schedules a 30-second settle timer (`_schedule_lux_settle_check` / `_lux_settle_timer_expired`). After 30 seconds, it measures the settled lux change $\Delta \text{lux}$ for the dim percentage change $\Delta \text{dim\_pct}$, updates the learned gain `lux_per_dim_pct` ($G = \Delta \text{lux} / \Delta \text{dim\_pct}$, smoothed via EMA and persisted in `.storage`), and steps toward `target_daylight_lux` using **slow, small dim adjustments** capped at `10%` per 30-second interval (`DEFAULT_LUX_MAX_STEP_DIM_PCT = 10`, snapping directly when within $+3\%$ of target, and stopping immediately if the required step direction ever reverses so lights never oscillate or flash up and down like a binary search). In multi-light rooms, `AreaLightGroup.async_turn_on` also excludes the ramping `_last_sync_source_entity` when forwarding group brightness updates during `_sync_settle_until`, preventing `LightGroup` from echoing stale intermediate brightness commands back to a physical dimmer while it ramps. Once the target daylight lux is reached (or the step sequence completes), the worked-out dim percentage is saved into a persistent per-ambient-lux lookup table (`saved_daylight_dim_levels`, bucketed in `25 lx` intervals in `.storage/simply_magic_areas_lighting_ml_<area>`) so future turn-ons apply the saved dim level immediately on the first command without re-searching.
- **Recursive Least Squares (RLS)**: Intercepts manual user brightness adjustments on `AreaLightGroup` to continuously learn the household's actual lux-to-brightness preference curve:
  $$\mathbf{x} = [1.0, \text{normalized\_lux}, \sin(\theta_{\text{solar}}), \text{profile\_factor}], \quad y = \text{commanded\_brightness}$$
- **Dynamic Blending**: Smoothly blends prior heuristics with learned weights based on sample count ($C = \min(1.0, N / 5.0)$), preserving daylight cutoffs while tailoring room brightness to occupant preference.
- **Local Persistence**: Saves state locally across restarts via Home Assistant's `Store` helper in `.storage/simply_magic_areas_lighting_ml_<area>`.
- **Diagnostic Attributes**: Exposes `ml_adaptive_lighting_active`, `ml_preference_samples`, `ml_confidence`, `ml_predicted_brightness`, `lux_per_dim_pct`, `lux_gain_samples`, `saved_daylight_dim_levels`, `target_daylight_lux`, and `daily_daylight_peaks`.

#### 4.8.2 mmWave Radar Fan vs. Human False-Presence Discriminator (`mmwave_filter.py`)
- **Causal Actuator Coupling**: Directly correlates with the operational state of `AreaFanGroup` and physical fans in the area. When fans are OFF, radar presence operates with standard high sensitivity.
- **Distance Gate & Spatial Masking**: Detects radar targets reporting distance in the fan zone ($1.8\text{m} \le \text{dist} \le 3.5\text{m}$) and low-variance reflections characteristic of constant-RPM fan blades ($\sigma^2 < 0.02$).
- **Multi-Signal & Secondary Sensor Element Evaluation**: When it is clear the mmWave sensor is detecting a fan, the primary `occupancy` state is bypassed. If the sensor exposes secondary signals (macro-motion energy $\ge 20$, multi-target tracking outside the fan zone $[1.8\text{m}, 3.5\text{m}]$, unmasked range gates 0, 1, 5–8 energy $\ge 20$, or companion motion binary sensors), those other elements are evaluated to determine whether an occupant is actually present in the room:
  - If other elements confirm human presence, the room remains `occupied` and the sensor is added to `radar_fan_override_sensors`.
  - If other elements show no human presence, the sensor is silenced as fan interference and added to `filtered_fan_sensors`.
  - If the sensor does not expose secondary signals to work this out, it falls back to standard universal dwell filtering.
- **Universal Binary Radar Dwell Filter**: If only a binary presence radar is available without secondary signals or distance attributes, filters out persistent radar occupancy when all other area presence sensors have cleared for $\ge 30\text{s}$ while a fan is running.
- **Diagnostic Entity Attributes**: Exposes `filtered_fan_sensors` (`ATTR_FILTERED_FAN_SENSORS`) and `radar_fan_override_sensors` (`ATTR_RADAR_FAN_OVERRIDE_SENSORS`) on `AreaStateSensor` for full user transparency.

---

## 5. Entity ID & Unique ID Specifications

| Domain | Entity Translation Key | Entity ID Format | Unique ID Format |
| :--- | :--- | :--- | :--- |
| `sensor` | `state` | `sensor.simply_magic_areas_state_<area_slug>` | `simply_magic_areas_state_<area_slug>` |
| `sensor` | `lighting_profile` | `sensor.simply_magic_areas_lighting_profile_<area_slug>` | `simply_magic_areas_lighting_profile_<area_slug>` |
| `switch` | `system_control` | `switch.simply_magic_areas_system_control_<area_slug>` | `simply_magic_areas_system_control_<area_slug>` |
| `switch` | `sleep_mode` | `switch.simply_magic_areas_sleep_mode_<area_slug>` | `simply_magic_areas_sleep_mode_<area_slug>` |
| `light` | `light` | `light.simply_magic_areas_light_<area_slug>` | `simply_magic_areas_light_<area_slug>` |
| `fan` | `fan` | `fan.simply_magic_areas_fan_<area_slug>` | `simply_magic_areas_fan_<area_slug>` |
| `climate` | `climate` | `climate.simply_magic_areas_climate_<area_slug>` | `simply_magic_areas_climate_<area_slug>` |
| `media_player`| `media_player` | `media_player.simply_magic_areas_media_player_<area_slug>` | `simply_magic_areas_media_player_<area_slug>` |
| `media_player`| `area_aware_media_player` | `media_player.simply_magic_areas_area_aware_media_player_<slug>`| `simply_magic_areas_area_aware_media_player_<slug>` |
| `cover` | `cover_<class>` | `cover.simply_magic_areas_cover_<class>_<area_slug>` | `simply_magic_areas_cover_<class>_<area_slug>` |
| `binary_sensor`| `<device_class>` | `binary_sensor.simply_magic_areas_<class>_<area_slug>` | `simply_magic_areas_<class>_<area_slug>` |
| `binary_sensor`| `problem` | `binary_sensor.simply_magic_areas_problem_<area_slug>` | `simply_magic_areas_problem_<area_slug>` |

---

## 6. Configuration & Feature Schema

### 6.1 Basic Area Configuration (`area_config` / `OPTIONS_AREA`)
> [!TIP]
> **Radical Simplicity:** The basic setup presents only 6–7 essential options for primary spatial control. Secondary and niche options are cleanly moved to Advanced Light Groups. Area icons are automatically managed via Home Assistant's native Area Registry.

- `type`: Area classification (`interior`, `exterior`, `bedroom`, `meta`).
- `child_areas` (`OPTIONS_AREA_META`): Multi-select list of child areas for Meta-Areas (`Bedrooms`, `Interior`, `Exterior`), populated **strictly from other configured Simply Magic Area devices** (`MagicArea.get_other_magic_area_devices()` / `MagicArea.resolve_child_magic_area_slugs()`). On `Interior` (and `Global`/`Exterior`), other Meta-Areas (such as `Bedrooms`) can also be added to `child_areas`, which recursively expands and adds all elements inside that Meta-Area.
- `clear_timeout`: Seconds of sensor inactivity before transitioning `occupied` -> `extended` (default: `360s` / 6 min).
- `extended_timeout`: Seconds of sensor inactivity before transitioning `extended` -> `clear` (default: `360s` / 6 min).
- `light_control`: Master switch for automatic lighting automation for this area (default: `True`).
- `fan_control`: Master switch for automatic exhaust fan automation for this area (default: `True`).
- `fan_suppress_in_sleep`: Suppress post-occupancy exhaust fan operation during `extended` state when sleep mode is active (default: `False`).
- `fan_run_in_extended`: Configure whether the fan automatically runs in `extended` state (default: `auto` — `True` for toilets without humidity feature, `False` for bathrooms with shower humidity feature).

### 6.2 Advanced Options & Feature Overrides

Advanced calibration and overrides are strictly encapsulated in dedicated advanced feature menus:

#### 6.2.1 Advanced Light Groups (`CONF_FEATURE_ADVANCED_LIGHT_GROUPS`)
- `bright_lights_entity`: Entity indicating daytime or high ambient lux (e.g. illuminance threshold sensor).
- `bright_state_dim`: Target dim percentage during bright/daylight state.
- `occupied_state_dim`: Target dim percentage during normal occupancy (default: `100%`).
- `mqqt_room`: Enable MQTT room presence tracking (e.g., ESPresense, Room-Assistant) (default: `False`).
- `learn_lighting_preferences`: Enable 100% local Bayesian online preference learning from manual brightness overrides (default: `True`).
- `mmwave_fan_filter`: Enable mmWave radar fan vs. human discrimination (default: `True`).
- `learn_daylight_lux`: Autonomously learn the daylight lux baseline from room sensor history (default: `True`). Toggle to `False` to turn off adaptive lighting.
- `dark_lux_floor`: Ambient lux at or below which room is dark and lights always turn on (default: `10` lx).
- `daylight_lux_level`: Manual daylight baseline override in lux (default: `0` = auto-learn from sensor history).
- `bedroom_sleep_end_hour`: Bedroom morning sleep mode cutoff hour (0–23, default: `11` for 11:00 AM; also configurable on Meta-Areas in `OPTIONS_AREA_META` and inherited by child bedrooms).
- `include_entities` / `exclude_entities`: Explicit entity inclusion or exclusion lists.
- `update_interval`: Heartbeat re-evaluation interval (default: `60s`).
- `on_states`, `presence_device_platforms`, `presence_sensor_device_class`: Custom presence sensor definitions.
- Light scenes: Custom dim levels and entity assignments for `occupied`, `sleep`, `bright`, `accented`, `clear`, and `extended` states.

#### 6.2.2 Advanced Ventilation & Humidity (`CONF_FEATURE_HUMIDITY`)
- `learn_shower_humidity`: Autonomously learn shower humidity signatures, baseline resting humidity, and dynamic exponential evacuation curves from room history (default: `True`). Combines:
  1. **Dual-Stage Multi-Sensor Shower Classifier**: Logistic differential model combining humidity derivative ($dRH/dt$), acceleration ($d^2RH/dt^2$), thermal flux ($dT/dt$), localized meta differential ($\Delta H_{meta}$), and door contact state to differentiate showers from weather/storm fronts and cooking steam. Exposes `shower_probability`.
  2. **Dynamic Exponential Drying Trajectory Fitting**: Uses closed-form log-linear least squares regression ($\ln(H(t) - H_{base}) = \ln(\Delta H_{peak}) - kt$) during downward drying slopes to compute the exact air exchange rate $k$ and project the optimal shutoff timestamp ($t_{dry}$), eliminating stationary derivative deadband flatlining. Exposes `drying_rate_k` and `estimated_dry_ts`.
- `reference_humidity_sensor`: Entity ID of baseline humidity (climate entity, outdoor weather, hallway, or interior average).
- `humidity_delta_threshold`: Minimum humidity % above reference to trigger ventilation (default: `10.0%`).
- `humidity_delta_shutoff`: Delta % above reference below which the fan turns off (default: `3.0%`).
- `humidity_deadband`: Rate-of-change deadband (%/s) considered stationary/flatlined (default: `0.001 %/s` ≈ 3.6 %/hr).
- `humidity_zero_wait_time`: Duration (seconds) the rate must remain within deadband before fan shuts off (default: `900s` / 15 min).
- `humidity_max_fan_time`: Absolute safety cutoff (seconds) for continuous humidity fan operation (default: `3600s` / 60 min).
- `humidity_presence_gate_time`: Maximum seconds since last occupied state to allow humidity activation (default: `0s` / disabled).
- `humidity_trend_up_cut_off`: Minimum rising rate-of-change (%/s) required to trigger ventilation (default: `0.03 %/s`).
- `humidity_trend_down_cut_off`: Falling rate-of-change (%/s) that triggers fan shutoff (default: `-0.003 %/s`).

---

## 7. Continuous Documentation & Architectural Governance

To prevent technical debt, knowledge drift, and user confusion, Simply Magic Areas establishes continuous documentation synchronization as a non-negotiable architectural invariant:

### 7.1 Multi-Tier Documentation Hierarchy
The documentation corpus of Simply Magic Areas is structured into three tightly synchronized tiers:
1. **User Documentation (`README.md`, `info.md`, `docs/`)**:
   - Primary entry point for end users and community administrators.
   - Core index in `README.md` and `info.md` links directly to dedicated domain-specific configuration guides:
     - `docs/basic_area_configuration.md`: Basic setup, timeouts, actuator toggles, dim levels, and Meta-Area inheritance.
     - `docs/lighting_and_presence.md`: Presence sensor filtering, Bayesian ML brightness preference learner, mmWave radar fan filter, and exterior nighttime lighting.
     - `docs/ventilation_and_humidity.md`: Acoustic sleep fan suppression, zero-config baseline resolution, differential shower humidity triggers, and adaptive historical shower signature learning.
     - `docs/advanced_features.md`: Climate groups, Area-Aware Media Player (AAMP), group creation, sensor aggregates, health monitors, and master system control switch.
   - Must comprehensively and accurately describe installation via HACS, quick start guides, high-level features, basic configuration, advanced options flows, and entity attributes.
   - Must remain 100% free of dead links, outdated repository URLs, or unconfigured community channels.
   - `info.md` must mirror essential installation instructions, feature highlights, and configuration guides for HACS in-app rendering.
2. **Technical System Specification (`SYSTEM_SPEC.md`)**:
   - The authoritative single source of truth for all architectural invariants, state machines, entity definitions, naming schemas, configuration options dictionaries, and mathematical algorithms.
   - Any modification to integration capabilities, heuristics, or schemas must be codified here before or concurrent with code implementation.
3. **Deep-Dive Algorithmic Design Documents (`designs/*.md`)**:
   - In-depth mathematical formulations, statistical proofs, physics models (thermodynamic moisture evacuation, Bayesian preference regression, mmWave spatial radar filtering), and verification protocols.
   - Maintained continuously whenever internal algorithmic models or formulas are calibrated or enhanced.

### 7.2 Zero-Drift Mandate & Commit Invariant
- **Synchronous Updates**: A feature, fix, or refactor is strictly incomplete until its corresponding documentation across all three tiers is updated. No code change that impacts configuration options, default values, entity attributes, or behavioral state transitions may be committed without updating both user documentation (`README.md`, `info.md`) and technical specifications (`SYSTEM_SPEC.md`, `designs/`).
- **Audit Requirement**: Every Pull Request and release review must verify documentation completeness against code diffs as an obligatory quality gate.

---

## 8. Roadmap & Project Tasks

Active development, architectural roadmap items, open feature proposals, and completed implementation tasks are tracked in [tasks.md](tasks.md).


