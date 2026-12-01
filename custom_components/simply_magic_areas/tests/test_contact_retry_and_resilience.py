"""Tests for door contact edge triggers, actuator sliding backoff retry, bathroom mmWave reliability, and broken device resilience."""

from datetime import UTC, datetime, timedelta

from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
)
from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
)
from homeassistant.components.fan import DOMAIN as FAN_DOMAIN
from homeassistant.components.light import ATTR_BRIGHTNESS
from homeassistant.components.light import DOMAIN as LIGHT_DOMAIN
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_ENTITY_ID,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)

from custom_components.simply_magic_areas.base.area_state_sensor import AreaStateSensor
from custom_components.simply_magic_areas.base.magic import StateConfigData
from custom_components.simply_magic_areas.climate import AreaClimateGroup
from custom_components.simply_magic_areas.config.area_state import (
    AreaState,
    LightingProfile,
)
from custom_components.simply_magic_areas.const import (
    ATTR_ARRIVAL_PREWARM_ACTIVE,
    ATTR_ARRIVAL_PREWARM_REASON,
    ATTR_MANUAL_CONTROL,
    ATTR_SLEEP_WAKEUP_BOOST,
    ATTR_STATE,
    CONF_CLEAR_TIMEOUT,
    CONF_EXTENDED_TIMEOUT,
    CONF_ON_STATES,
    DATA_AREA_OBJECT,
    MODULE_DATA,
)
from custom_components.simply_magic_areas.fan import AreaFanGroup
from custom_components.simply_magic_areas.light import AreaLightGroup
from custom_components.simply_magic_areas.media_player import AreaMediaPlayerGroup
from custom_components.simply_magic_areas.ml.mmwave_filter import MMWaveFanFilter


def _make_area_state_sensor(
    hass: HomeAssistant,
    area_slug: str = "bathroom",
    clear_timeout: int = 60,
    extended_timeout: int = 60,
) -> AreaStateSensor:
    """Create a lightweight AreaStateSensor instance for unit testing."""
    from unittest.mock import MagicMock

    area = MagicMock()
    area.hass = hass
    area.name = area_slug.capitalize()
    area.slug = area_slug
    area.id = area_slug
    area.state = AreaState.AREA_STATE_CLEAR
    area.is_meta.return_value = False
    area.is_control_enabled.return_value = True
    area.config = {
        CONF_CLEAR_TIMEOUT: clear_timeout,
        CONF_EXTENDED_TIMEOUT: extended_timeout,
    }
    area.feature_config.return_value = {
        CONF_ON_STATES: [STATE_ON],
    }
    area.entities = {}
    area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: f"{domain}.simply_magic_areas_{name}_{area_name or area_slug}"
    )

    sensor = AreaStateSensor(area)
    sensor.hass = hass
    sensor._attr_name = f"{area.name} State"
    sensor.entity_id = f"sensor.simply_magic_areas_state_{area_slug}"
    sensor.schedule_update_ha_state = MagicMock()
    return sensor


async def test_door_contact_sensor_edge_triggers_only(hass: HomeAssistant) -> None:
    """Test that door contact sensors only trigger occupancy on state transitions and never hold static occupancy."""
    sensor = _make_area_state_sensor(
        hass, area_slug="bathroom", clear_timeout=30, extended_timeout=30
    )
    door_id = "binary_sensor.bathroom_door"
    hass.states.async_set(
        door_id,
        STATE_ON,
        {ATTR_DEVICE_CLASS: BinarySensorDeviceClass.DOOR},
    )
    sensor.area.entities = {
        BINARY_SENSOR_DOMAIN: [
            {
                ATTR_ENTITY_ID: door_id,
                ATTR_DEVICE_CLASS: BinarySensorDeviceClass.DOOR,
            }
        ]
    }
    sensor._load_presence_sensors()
    assert door_id in sensor._sensors

    # 1. Static ON (door left wide open) must NOT hold the area occupied
    assert sensor._get_sensors_state() is False
    assert sensor.get_current_area_state() == AreaState.AREA_STATE_CLEAR

    await sensor._setup_listeners()

    # 2. Door closes (ON -> OFF): edge trigger transitions area to OCCUPIED and starts clear_timeout
    hass.states.async_set(
        door_id,
        STATE_OFF,
        {ATTR_DEVICE_CLASS: BinarySensorDeviceClass.DOOR},
    )
    await hass.async_block_till_done()
    assert sensor.area.state == AreaState.AREA_STATE_OCCUPIED
    assert sensor._is_on_clear_timeout() is True

    # 3. Door opens (OFF -> ON) while area is extended: edge trigger returns area to OCCUPIED
    sensor._last_off_time = datetime.now(UTC) - timedelta(seconds=35)
    sensor._update_state()
    assert sensor.area.state == AreaState.AREA_STATE_EXTENDED

    hass.states.async_set(
        door_id,
        STATE_ON,
        {ATTR_DEVICE_CLASS: BinarySensorDeviceClass.DOOR},
    )
    await hass.async_block_till_done()
    assert sensor.area.state == AreaState.AREA_STATE_OCCUPIED
    assert sensor._is_on_clear_timeout() is True

    # 4. Even while the door stays open (STATE_ON), after clear + extended timeout elapses,
    # the area transitions back to CLEAR because static door state never holds occupancy.
    sensor._last_off_time = datetime.now(UTC) - timedelta(seconds=70)
    sensor._update_state()
    assert sensor.area.state == AreaState.AREA_STATE_CLEAR

    # 5. Door sensor going unavailable or recovering from unavailable does NOT trigger occupancy
    hass.states.async_set(
        door_id,
        STATE_UNAVAILABLE,
        {ATTR_DEVICE_CLASS: BinarySensorDeviceClass.DOOR},
    )
    await hass.async_block_till_done()
    assert sensor.area.state == AreaState.AREA_STATE_CLEAR

    hass.states.async_set(
        door_id,
        STATE_ON,
        {ATTR_DEVICE_CLASS: BinarySensorDeviceClass.DOOR},
    )
    await hass.async_block_till_done()
    assert sensor.area.state == AreaState.AREA_STATE_CLEAR

    sensor._cleanup_timers()


async def test_broken_presence_sensor_does_not_stick_area_occupied(
    hass: HomeAssistant,
) -> None:
    """Test that an active presence sensor going unavailable updates _last_off_time and schedules clear timeout."""
    sensor = _make_area_state_sensor(
        hass, area_slug="bathroom", clear_timeout=30, extended_timeout=30
    )
    mmwave_id = "binary_sensor.bathroom_mmwave"
    hass.states.async_set(
        mmwave_id,
        STATE_ON,
        {ATTR_DEVICE_CLASS: BinarySensorDeviceClass.OCCUPANCY},
    )
    sensor.area.entities = {
        BINARY_SENSOR_DOMAIN: [
            {
                ATTR_ENTITY_ID: mmwave_id,
                ATTR_DEVICE_CLASS: BinarySensorDeviceClass.OCCUPANCY,
            }
        ]
    }
    sensor._load_presence_sensors()
    await sensor._setup_listeners()

    sensor._update_state()
    assert sensor.area.state == AreaState.AREA_STATE_OCCUPIED

    # Now the sensor crashes/disconnects (STATE_ON -> STATE_UNAVAILABLE)
    hass.states.async_set(
        mmwave_id,
        STATE_UNAVAILABLE,
        {ATTR_DEVICE_CLASS: BinarySensorDeviceClass.OCCUPANCY},
    )
    await hass.async_block_till_done()

    # Area should have scheduled a clear timeout rather than remaining stuck occupied forever
    assert sensor._is_on_clear_timeout() is True

    # Once clear + extended timeout elapses, area clears
    sensor._last_off_time = datetime.now(UTC) - timedelta(seconds=65)
    sensor._update_state()
    assert sensor.area.state == AreaState.AREA_STATE_CLEAR
    sensor._cleanup_timers()


async def test_mmwave_filter_single_sensor_and_fresh_entry_not_suppressed(
    hass: HomeAssistant,
) -> None:
    """Test that a bathroom with a single mmWave sensor (or broken companion) is not silenced when fan is running."""
    from unittest.mock import MagicMock

    area = MagicMock()
    area.hass = hass
    area.slug = "bathroom"
    area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: f"{domain}.simply_magic_areas_{name}_{area_name or 'bathroom'}"
    )

    fan_group_id = "fan.simply_magic_areas_fan_bathroom"
    hass.states.async_set(fan_group_id, STATE_ON)

    mmwave_id = "binary_sensor.bathroom_mmwave_presence"
    door_id = "binary_sensor.bathroom_door"
    broken_pir_id = "binary_sensor.bathroom_pir"

    hass.states.async_set(
        mmwave_id,
        STATE_ON,
        {ATTR_DEVICE_CLASS: BinarySensorDeviceClass.PRESENCE},
    )
    hass.states.async_set(
        door_id,
        STATE_OFF,
        {ATTR_DEVICE_CLASS: BinarySensorDeviceClass.DOOR},
    )
    hass.states.async_set(
        broken_pir_id,
        STATE_UNAVAILABLE,
        {ATTR_DEVICE_CLASS: BinarySensorDeviceClass.MOTION},
    )

    filt = MMWaveFanFilter(hass, area)
    # Simulate fan running for 60s
    filt._last_fan_on_ts = datetime.now(UTC).timestamp() - 60.0

    mmwave_state = hass.states.get(mmwave_id)
    assert mmwave_state is not None

    # 1. With only a door contact sensor and a broken PIR sensor alongside the mmWave sensor,
    # has_available_companion is False, so the mmWave sensor must NOT be suppressed!
    is_fan, _, _ = filt.evaluate_radar_signals(
        mmwave_id,
        mmwave_state,
        all_area_sensors=[mmwave_id, door_id, broken_pir_id],
    )
    assert is_fan is False

    # 2. Even if an available companion PIR sensor is OFF, if the mmWave sensor JUST turned ON
    # (< 30s ago, after the fan started), it is a fresh human entry and must NOT be suppressed!
    hass.states.async_set(
        broken_pir_id,
        STATE_OFF,
        {ATTR_DEVICE_CLASS: BinarySensorDeviceClass.MOTION},
    )
    fresh_mmwave_state = hass.states.get(mmwave_id)
    assert fresh_mmwave_state is not None
    is_fan_fresh, _, _ = filt.evaluate_radar_signals(
        mmwave_id,
        fresh_mmwave_state,
        all_area_sensors=[mmwave_id, broken_pir_id],
    )
    assert is_fan_fresh is False


async def test_light_zwave_delayed_report_and_extended_reentry_and_sliding_backoff(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    one_light,
    one_motion,
    _setup_integration,
) -> None:
    """Test Z-Wave delayed report immunity, extended->occupied re-entry, and sliding backoff retries."""
    _ = (one_light, one_motion, _setup_integration)
    area = hass.data[MODULE_DATA][config_entry.entry_id][DATA_AREA_OBJECT]
    light_group_id = "light.simply_magic_areas_light_kitchen"
    member_light_id = "light.test_5678"

    # Find AreaLightGroup entity instance
    entity_comp = hass.data.get("entity_components", {}).get(LIGHT_DOMAIN)
    light_group: AreaLightGroup | None = None
    if entity_comp:
        for ent in entity_comp.entities:
            if ent.entity_id == light_group_id:
                light_group = ent
                break
    assert light_group is not None

    # 1. Test that delayed Z-Wave turn-on + brightness report within grace window does NOT set manual_control
    hass.states.async_set(member_light_id, STATE_OFF)
    conf = StateConfigData(
        name="occupied",
        entity=None,
        entity_state_on=STATE_ON,
        dim_level=80,
        for_state=AreaState.AREA_STATE_OCCUPIED,
        icon="mdi:lightbulb",
        control_entity="switch.simply_magic_areas_light_control_kitchen",
        lights=[member_light_id],
    )
    light_group._turn_on_light(conf, force=True)
    await hass.async_block_till_done()

    # Simulate physical Z-Wave dimmer reporting ON with slightly rounded brightness 200ms later
    expected_br = int(80 * 255 / 100)
    hass.states.async_set(
        light_group_id,
        STATE_ON,
        {ATTR_BRIGHTNESS: expected_br - 1},
    )
    await hass.async_block_till_done()
    assert light_group._is_controlled_by_this_entity() is True
    assert light_group.extra_state_attributes.get(ATTR_MANUAL_CONTROL) is not True

    light_group._cancel_retry_timer()

    # 2. Test manual-off override clears immediately when entering EXTENDED (unoccupied) and turns back ON when OCCUPIED
    light_group._set_controlled_by_this_entity(False)
    light_group._attr_is_on = False
    state_sensor_id = "sensor.simply_magic_areas_state_kitchen"
    hass.states.async_set(state_sensor_id, AreaState.AREA_STATE_EXTENDED)
    await hass.async_block_till_done()
    assert light_group._is_controlled_by_this_entity() is True

    turn_on_calls = async_mock_service(hass, LIGHT_DOMAIN, SERVICE_TURN_ON)
    hass.states.async_set(state_sensor_id, AreaState.AREA_STATE_OCCUPIED)
    await hass.async_block_till_done()
    assert light_group._is_controlled_by_this_entity() is True
    assert len(turn_on_calls) >= 1
    light_group._cancel_retry_timer()

    # Also verify manual-off -> CLEAR -> OCCUPIED resets and turns light ON
    turn_on_calls.clear()
    light_group._set_controlled_by_this_entity(False)
    light_group._attr_is_on = False
    hass.states.async_set(state_sensor_id, AreaState.AREA_STATE_CLEAR)
    await hass.async_block_till_done()
    assert light_group._is_controlled_by_this_entity() is True
    hass.states.async_set(state_sensor_id, AreaState.AREA_STATE_OCCUPIED)
    await hass.async_block_till_done()

    assert light_group._is_controlled_by_this_entity() is True
    assert len(turn_on_calls) >= 1
    light_group._cancel_retry_timer()

    # 3. Test sliding backoff retry when Z-Wave drops initial turn_on packet
    turn_on_calls.clear()
    hass.states.async_set(member_light_id, STATE_OFF)
    light_group._attr_is_on = False
    light_group._turn_on_light(conf, force=True)
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 1

    # Underlying member_light_id is still STATE_OFF (dropped Z-Wave packet).
    # Fire retry #1 at +2s
    light_group._execute_actuator_retry()
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 2
    assert light_group._retry_attempt == 1

    # Still STATE_OFF -> Fire retry #2 at +5s
    light_group._execute_actuator_retry()
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 3
    assert light_group._retry_attempt == 2

    # Now Z-Wave light finally turns ON -> next retry check sees no unresponsive lights and stops
    hass.states.async_set(member_light_id, STATE_ON, {ATTR_BRIGHTNESS: expected_br})
    light_group._execute_actuator_retry()
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 3
    assert light_group._retry_attempt == 0
    light_group._cancel_retry_timer()
    _ = area


async def test_broken_light_and_broken_fan_resilience(hass: HomeAssistant) -> None:
    """Test that one broken (unavailable) light or fan does not block working devices or cause endless retries."""
    from unittest.mock import MagicMock

    area = MagicMock()
    area.hass = hass
    area.name = "Bathroom"
    area.slug = "bathroom"
    area.id = "bathroom"
    area.state = AreaState.AREA_STATE_OCCUPIED
    area.is_meta.return_value = False
    area.is_exterior.return_value = False
    area.is_control_enabled.return_value = True
    area.config = {}
    area.feature_config.return_value = {}
    area.get_effective_illuminance.return_value = 0.0
    area.entities = {
        LIGHT_DOMAIN: [
            {ATTR_ENTITY_ID: "light.bath_working"},
            {ATTR_ENTITY_ID: "light.bath_broken"},
        ],
        FAN_DOMAIN: [
            {ATTR_ENTITY_ID: "fan.bath_working"},
            {ATTR_ENTITY_ID: "fan.bath_broken"},
        ],
        SENSOR_DOMAIN: [
            {
                ATTR_ENTITY_ID: "sensor.bath_temp_working",
                ATTR_DEVICE_CLASS: SensorDeviceClass.TEMPERATURE,
            },
            {
                ATTR_ENTITY_ID: "sensor.bath_temp_broken",
                ATTR_DEVICE_CLASS: SensorDeviceClass.TEMPERATURE,
            },
            {
                ATTR_ENTITY_ID: "sensor.bath_hum_working",
                ATTR_DEVICE_CLASS: SensorDeviceClass.HUMIDITY,
            },
            {
                ATTR_ENTITY_ID: "sensor.bath_hum_broken",
                ATTR_DEVICE_CLASS: SensorDeviceClass.HUMIDITY,
            },
        ],
    }
    area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: f"{domain}.simply_magic_areas_{name}_{area_name or 'bathroom'}"
    )

    # Set one light & one fan working, one light & one fan unavailable
    hass.states.async_set("light.bath_working", STATE_OFF)
    hass.states.async_set("light.bath_broken", STATE_UNAVAILABLE)
    hass.states.async_set("fan.bath_working", STATE_OFF)
    hass.states.async_set("fan.bath_broken", STATE_UNAVAILABLE)
    hass.states.async_set("sensor.bath_temp_working", "22.5")
    hass.states.async_set("sensor.bath_temp_broken", STATE_UNAVAILABLE)
    hass.states.async_set("sensor.bath_hum_working", "65.0")
    hass.states.async_set("sensor.bath_hum_broken", STATE_UNAVAILABLE)

    light_group = AreaLightGroup(
        area, ["light.bath_working", "light.bath_broken"]
    )
    light_group.hass = hass
    light_group._attr_name = "Bathroom Lights"
    light_group.entity_id = "light.simply_magic_areas_light_bathroom"
    light_group.schedule_update_ha_state = MagicMock()
    light_group.async_update_group_state = MagicMock()

    # Working light is OFF, broken light is UNAVAILABLE -> _get_unresponsive_lights(STATE_ON) only lists working light
    assert light_group._get_unresponsive_lights(STATE_ON) == ["light.bath_working"]

    # Once working light turns ON, _get_unresponsive_lights(STATE_ON) is empty (broken light is ignored)
    hass.states.async_set("light.bath_working", STATE_ON)
    assert light_group._get_unresponsive_lights(STATE_ON) == []
    assert light_group._has_any_working_light_on() is True
    assert light_group._has_any_working_light_off() is False

    # Test FanGroup with one broken fan and fallback sensors
    fan_group = AreaFanGroup(area, ["fan.bath_working", "fan.bath_broken"])
    fan_group.hass = hass
    fan_group._attr_name = "Bathroom Fans"
    fan_group.entity_id = "fan.simply_magic_areas_fan_bathroom"
    fan_group.schedule_update_ha_state = MagicMock()

    fan_turn_on_calls = async_mock_service(hass, FAN_DOMAIN, SERVICE_TURN_ON)
    fan_group._turn_on_fan()
    await hass.async_block_till_done()
    assert len(fan_turn_on_calls) == 1

    # Working fan hasn't turned on yet -> retry #1 fires
    fan_group._execute_actuator_retry()
    await hass.async_block_till_done()
    assert len(fan_turn_on_calls) == 2

    # Working fan turns ON while broken fan stays UNAVAILABLE -> no more retries
    hass.states.async_set("fan.bath_working", STATE_ON)
    fan_group._execute_actuator_retry()
    await hass.async_block_till_done()
    assert len(fan_turn_on_calls) == 2
    assert fan_group._retry_attempt == 0

    # Verify fallback to working individual temperature & humidity sensors when aggregate sensor is missing
    assert fan_group._get_area_temperature() == 22.5
    assert fan_group._get_area_humidity() == 65.0

    light_group._cancel_retry_timer()
    fan_group._cancel_retry_timer()
    fan_group._stop_watchdog_timer()


async def test_sensorless_room_lighting_profiles_and_night_dimming(
    hass: HomeAssistant,
) -> None:
    """Test that a room with no presence sensors follows sleep/bright/standard profiles and dims when switched on at night."""
    from unittest.mock import MagicMock

    area = MagicMock()
    area.hass = hass
    area.name = "Guest Bedroom"
    area.slug = "guest_bedroom"
    area.id = "guest_bedroom"
    area.state = AreaState.AREA_STATE_CLEAR
    area.lighting_profile = LightingProfile.STANDARD
    area.is_meta.return_value = False
    area.is_exterior.return_value = False
    area.is_control_enabled.return_value = True
    area.has_configured_presence_sensors.return_value = False
    area.has_configured_state.side_effect = (
        lambda st: st == AreaState.AREA_STATE_OCCUPIED
    )
    area.state_config.side_effect = lambda st: (
        StateConfigData(
            name="occupied",
            entity=None,
            entity_state_on=STATE_ON,
            dim_level=100,
            for_state=AreaState.AREA_STATE_OCCUPIED,
            icon="mdi:lightbulb",
            control_entity="switch.simply_magic_areas_light_control_guest_bedroom",
            lights=["light.guest_bedroom_light"],
        )
        if st == AreaState.AREA_STATE_OCCUPIED
        else None
    )
    area.config = {}
    area.feature_config.return_value = {
        "sleep_state_dim": 25,
        "bright_state_dim": 0,
    }
    area.get_effective_illuminance.return_value = 0.0
    area.entities = {
        LIGHT_DOMAIN: [{ATTR_ENTITY_ID: "light.guest_bedroom_light"}],
    }
    area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: (
            f"{domain}.simply_magic_areas_{name}_{area_name or 'guest_bedroom'}"
        )
    )

    state_sensor_id = "sensor.simply_magic_areas_state_guest_bedroom"
    profile_sensor_id = "sensor.simply_magic_areas_lighting_profile_guest_bedroom"
    light_group_id = "light.simply_magic_areas_light_guest_bedroom"

    hass.states.async_set(
        state_sensor_id,
        AreaState.AREA_STATE_CLEAR,
        {"presence_sensors": []},
    )
    hass.states.async_set(profile_sensor_id, LightingProfile.STANDARD)
    hass.states.async_set("light.guest_bedroom_light", STATE_OFF)

    light_group = AreaLightGroup(area, ["light.guest_bedroom_light"])
    light_group.hass = hass
    light_group._attr_name = "Guest Bedroom Lights"
    light_group.entity_id = light_group_id
    light_group.schedule_update_ha_state = MagicMock()
    light_group.async_update_group_state = MagicMock()

    assert light_group._has_presence_sensors() is False

    turn_on_calls = async_mock_service(hass, LIGHT_DOMAIN, SERVICE_TURN_ON)
    turn_off_calls = async_mock_service(hass, LIGHT_DOMAIN, "turn_off")

    # 1. When lights are OFF in a sensorless room, profile change to SLEEP keeps lights OFF
    area.lighting_profile = LightingProfile.SLEEP
    light_group._profile_change(
        MagicMock(
            data={
                "old_state": MagicMock(state=LightingProfile.STANDARD),
                "new_state": MagicMock(state=LightingProfile.SLEEP),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 0

    # 2. When light is switched ON at the wall during SLEEP mode, it immediately dims to sleep_state_dim (25% -> 63)
    hass.states.async_set(
        "light.guest_bedroom_light", STATE_ON, {ATTR_BRIGHTNESS: 255}
    )
    light_group._update_group_state(
        MagicMock(
            data={
                "old_state": MagicMock(state=STATE_OFF, attributes={}),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 255}
                ),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == int(25 * 255 / 100)
    light_group._cancel_retry_timer()

    # 3. When light is already ON in a sensorless room and profile changes STANDARD -> SLEEP, it dims to 25%
    turn_on_calls.clear()
    area.lighting_profile = LightingProfile.STANDARD
    light_group._attr_is_on = True
    hass.states.async_set(
        "light.guest_bedroom_light", STATE_ON, {ATTR_BRIGHTNESS: 255}
    )
    area.lighting_profile = LightingProfile.SLEEP
    light_group._profile_change(
        MagicMock(
            data={
                "old_state": MagicMock(state=LightingProfile.STANDARD),
                "new_state": MagicMock(state=LightingProfile.SLEEP),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == int(25 * 255 / 100)
    light_group._cancel_retry_timer()

    # 4. When profile changes SLEEP -> BRIGHT while light is ON, on/off is manual so it NEVER turns off;
    #    instead it restores the dim level to 100% (255)
    turn_on_calls.clear()
    area.lighting_profile = LightingProfile.BRIGHT
    light_group._profile_change(
        MagicMock(
            data={
                "old_state": MagicMock(state=LightingProfile.SLEEP),
                "new_state": MagicMock(state=LightingProfile.BRIGHT),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(turn_off_calls) == 0
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == 255
    light_group._cancel_retry_timer()

    # 5. Manual brightness override while ON is respected for non-sleep profile changes (BRIGHT -> STANDARD),
    #    but entering SLEEP mode always auto-dims currently-ON lights to sleep_state_dim (25%)
    turn_on_calls.clear()
    light_group.last_update_from_entity = False
    light_group._command_in_flight_until = 0.0
    light_group._update_group_state(
        MagicMock(
            data={
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 255}
                ),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 180}
                ),
            }
        )
    )
    assert light_group._is_controlled_by_this_entity() is False

    # Profile change BRIGHT -> STANDARD while in manual brightness override is ignored
    area.lighting_profile = LightingProfile.STANDARD
    light_group._profile_change(
        MagicMock(
            data={
                "old_state": MagicMock(state=LightingProfile.BRIGHT),
                "new_state": MagicMock(state=LightingProfile.STANDARD),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 0
    assert len(turn_off_calls) == 0

    # Entering SLEEP mode (STANDARD -> SLEEP) while light is currently ON always auto-dims to 25%
    area.lighting_profile = LightingProfile.SLEEP
    light_group._profile_change(
        MagicMock(
            data={
                "old_state": MagicMock(state=LightingProfile.STANDARD),
                "new_state": MagicMock(state=LightingProfile.SLEEP),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == int(25 * 255 / 100)
    assert len(turn_off_calls) == 0
    light_group._cancel_retry_timer()

    # Even direct _turn_off_light(force=True) never turns off a sensorless room's light
    light_group._turn_off_light(force=True)
    await hass.async_block_till_done()
    assert len(turn_off_calls) == 0

    # 6. Turning light OFF externally in a sensorless room resets manual_control so future profile changes work
    light_group.last_update_from_entity = False
    light_group._command_in_flight_until = 0.0
    light_group._update_group_state(
        MagicMock(
            data={
                "old_state": MagicMock(state=STATE_ON, attributes={}),
                "new_state": MagicMock(state=STATE_OFF, attributes={}),
            }
        )
    )
    assert light_group._is_controlled_by_this_entity() is True
    light_group._cancel_retry_timer()


async def test_switch_default_dim_level_prestaging_all_rooms(
    hass: HomeAssistant,
) -> None:
    """Test pre-staging default turn-on dim levels on smart switches across rooms when entering/leaving sleep mode."""
    from unittest.mock import MagicMock

    area = MagicMock()
    area.hass = hass
    area.name = "Master Bathroom"
    area.slug = "master_bathroom"
    area.id = "master_bathroom"
    area.state = AreaState.AREA_STATE_CLEAR
    area.lighting_profile = LightingProfile.STANDARD
    area.is_meta.return_value = False
    area.is_exterior.return_value = False
    area.is_control_enabled.return_value = True
    area.has_configured_presence_sensors.return_value = True
    area.has_configured_state.side_effect = (
        lambda st: st == AreaState.AREA_STATE_OCCUPIED
    )
    area.state_config.side_effect = lambda st: (
        StateConfigData(
            name="occupied",
            entity=None,
            entity_state_on=STATE_ON,
            dim_level=100,
            for_state=AreaState.AREA_STATE_OCCUPIED,
            icon="mdi:lightbulb",
            control_entity="switch.simply_magic_areas_light_control_master_bathroom",
            lights=["light.master_bathroom_dimmer"],
        )
        if st == AreaState.AREA_STATE_OCCUPIED
        else None
    )
    area.config = {}
    area.feature_config.return_value = {"sleep_state_dim": 30}
    area.get_effective_illuminance.return_value = 0.0
    area.entities = {
        LIGHT_DOMAIN: [{ATTR_ENTITY_ID: "light.master_bathroom_dimmer"}],
    }
    area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: (
            f"{domain}.simply_magic_areas_{name}_{area_name or 'master_bathroom'}"
        )
    )

    # Register Z-Wave (0..99), standard (0..100), unavailable, and excluded (ramp rate / minimum) number entities
    zwave_default_id = "number.master_bathroom_dimmer_default_level_local"
    zigbee_default_id = "number.master_bathroom_dimmer_on_level"
    broken_default_id = "number.master_bathroom_dimmer_default_brightness"
    ramp_rate_id = "number.master_bathroom_dimmer_ramp_rate"
    min_level_id = "number.master_bathroom_dimmer_minimum_level"

    hass.states.async_set(
        zwave_default_id,
        "99",
        {"min": 0, "max": 99, "friendly_name": "Default Level (Local)"},
    )
    hass.states.async_set(
        zigbee_default_id,
        "100",
        {"min": 1, "max": 100, "friendly_name": "On Level"},
    )
    hass.states.async_set(
        broken_default_id,
        STATE_UNAVAILABLE,
        {"min": 0, "max": 100, "friendly_name": "Default Brightness"},
    )
    hass.states.async_set(
        ramp_rate_id,
        "3",
        {"min": 0, "max": 99, "friendly_name": "Dimming Ramp Rate"},
    )
    hass.states.async_set(
        min_level_id,
        "1",
        {"min": 1, "max": 45, "friendly_name": "Minimum Brightness Level"},
    )

    set_value_calls = async_mock_service(hass, "number", "set_value")

    light_group = AreaLightGroup(area, ["light.master_bathroom_dimmer"])
    light_group.hass = hass
    light_group._attr_name = "Master Bathroom Lights"
    light_group.entity_id = "light.simply_magic_areas_light_master_bathroom"
    light_group.schedule_update_ha_state = MagicMock()
    light_group.async_update_group_state = MagicMock()

    discovered = light_group._get_switch_default_dim_entities()
    assert zwave_default_id in discovered
    assert zigbee_default_id in discovered
    assert broken_default_id in discovered
    assert ramp_rate_id not in discovered
    assert min_level_id not in discovered

    # Transition to SLEEP profile -> sets working switches to 30% (30 on 0..99 and 30 on 1..100), skips broken
    area.lighting_profile = LightingProfile.SLEEP
    light_group._profile_change(
        MagicMock(
            data={
                "old_state": MagicMock(state=LightingProfile.STANDARD),
                "new_state": MagicMock(state=LightingProfile.SLEEP),
            }
        )
    )
    await hass.async_block_till_done()

    called_Map = {c.data[ATTR_ENTITY_ID]: c.data["value"] for c in set_value_calls}
    assert called_Map == {
        zwave_default_id: 30,
        zigbee_default_id: 30,
    }

    # Update states to reflect new values, then transition back to STANDARD -> restores 99 (Z-Wave) and 100
    hass.states.async_set(zwave_default_id, "30", {"min": 0, "max": 99})
    hass.states.async_set(zigbee_default_id, "30", {"min": 1, "max": 100})
    set_value_calls.clear()

    area.lighting_profile = LightingProfile.STANDARD
    light_group._profile_change(
        MagicMock(
            data={
                "old_state": MagicMock(state=LightingProfile.SLEEP),
                "new_state": MagicMock(state=LightingProfile.STANDARD),
            }
        )
    )
    await hass.async_block_till_done()

    called_restore_map = {
        c.data[ATTR_ENTITY_ID]: c.data["value"] for c in set_value_calls
    }
    assert called_restore_map == {
        zwave_default_id: 99,
        zigbee_default_id: 100,
    }
    light_group._cancel_retry_timer()


async def test_sensor_room_manual_switch_on_off_and_dim_level_control(
    hass: HomeAssistant,
) -> None:
    """Test that in a sensor-equipped room, manual switch ON/OFF sets manual override (held until room clears) while still adjusting dim level for sleep/bright modes without changing ON/OFF state."""
    from unittest.mock import MagicMock

    area = MagicMock()
    area.hass = hass
    area.name = "Bedroom"
    area.slug = "bedroom"
    area.id = "bedroom"
    area.state = AreaState.AREA_STATE_OCCUPIED
    area.lighting_profile = LightingProfile.STANDARD
    area.is_meta.return_value = False
    area.is_exterior.return_value = False
    area.is_control_enabled.return_value = True
    area.has_configured_presence_sensors.return_value = True
    area.has_configured_state.side_effect = (
        lambda st: st == AreaState.AREA_STATE_OCCUPIED
    )
    area.state_config.side_effect = lambda st: (
        StateConfigData(
            name="occupied",
            entity=None,
            entity_state_on=STATE_ON,
            dim_level=100,
            for_state=AreaState.AREA_STATE_OCCUPIED,
            icon="mdi:lightbulb",
            control_entity="switch.simply_magic_areas_light_control_bedroom",
            lights=["light.bedroom_light"],
        )
        if st == AreaState.AREA_STATE_OCCUPIED
        else None
    )
    area.config = {}
    area.feature_config.return_value = {
        "sleep_state_dim": 20,
        "bright_state_dim": 0,
    }
    area.get_effective_illuminance.return_value = 0.0
    area.entities = {
        LIGHT_DOMAIN: [{ATTR_ENTITY_ID: "light.bedroom_light"}],
    }
    area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: (
            f"{domain}.simply_magic_areas_{name}_{area_name or 'bedroom'}"
        )
    )

    state_sensor_id = "sensor.simply_magic_areas_state_bedroom"
    hass.states.async_set(
        state_sensor_id,
        AreaState.AREA_STATE_OCCUPIED,
        {"presence_sensors": ["binary_sensor.bedroom_motion"]},
    )
    hass.states.async_set("light.bedroom_light", STATE_OFF)

    light_group = AreaLightGroup(area, ["light.bedroom_light"])
    light_group.hass = hass
    light_group._attr_name = "Bedroom Lights"
    light_group.entity_id = "light.simply_magic_areas_light_bedroom"
    light_group.schedule_update_ha_state = MagicMock()
    light_group.async_update_group_state = MagicMock()

    assert light_group._has_presence_sensors() is True

    turn_on_calls = async_mock_service(hass, LIGHT_DOMAIN, SERVICE_TURN_ON)
    turn_off_calls = async_mock_service(hass, LIGHT_DOMAIN, "turn_off")

    # 1. User manually flips switch ON while room is in SLEEP mode -> sets manual_control=True AND adjusts dim level to 20%
    area.lighting_profile = LightingProfile.SLEEP
    hass.states.async_set(
        "light.bedroom_light", STATE_ON, {ATTR_BRIGHTNESS: 255}
    )
    light_group._update_group_state(
        MagicMock(
            data={
                "old_state": MagicMock(state=STATE_OFF, attributes={}),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 255}
                ),
            }
        )
    )
    await hass.async_block_till_done()
    assert light_group._is_controlled_by_this_entity() is False
    assert light_group.extra_state_attributes.get(ATTR_MANUAL_CONTROL) is True
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == int(20 * 255 / 100)
    light_group._cancel_retry_timer()

    # 2. While switch is manually ON, profile changes SLEEP -> BRIGHT (bright_state_dim=0):
    #    ON/OFF state is manual so it NEVER turns off; instead it adjusts dim level to 100% (255)
    turn_on_calls.clear()
    area.lighting_profile = LightingProfile.BRIGHT
    light_group._profile_change(
        MagicMock(
            data={
                "old_state": MagicMock(state=LightingProfile.SLEEP),
                "new_state": MagicMock(state=LightingProfile.BRIGHT),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(turn_off_calls) == 0
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == 255
    assert light_group.extra_state_attributes.get(ATTR_MANUAL_CONTROL) is True
    light_group._cancel_retry_timer()

    # 3. While switch is manually ON, profile changes BRIGHT -> SLEEP:
    #    Adjusts dim level back to 20% while keeping manual_control=True
    turn_on_calls.clear()
    area.lighting_profile = LightingProfile.SLEEP
    light_group._profile_change(
        MagicMock(
            data={
                "old_state": MagicMock(state=LightingProfile.BRIGHT),
                "new_state": MagicMock(state=LightingProfile.SLEEP),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == int(20 * 255 / 100)
    assert light_group.extra_state_attributes.get(ATTR_MANUAL_CONTROL) is True
    light_group._cancel_retry_timer()

    # 4. User manually turns switch OFF while room is occupied -> manual_control=True holds it OFF across profile changes
    turn_on_calls.clear()
    light_group.last_update_from_entity = False
    light_group._command_in_flight_until = 0.0
    hass.states.async_set("light.bedroom_light", STATE_OFF)
    light_group._update_group_state(
        MagicMock(
            data={
                "old_state": MagicMock(state=STATE_ON, attributes={}),
                "new_state": MagicMock(state=STATE_OFF, attributes={}),
            }
        )
    )
    assert light_group.extra_state_attributes.get(ATTR_MANUAL_CONTROL) is True

    area.lighting_profile = LightingProfile.STANDARD
    light_group._profile_change(
        MagicMock(
            data={
                "old_state": MagicMock(state=LightingProfile.SLEEP),
                "new_state": MagicMock(state=LightingProfile.STANDARD),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 0
    light_group._cancel_retry_timer()


async def test_front_room_arrival_prewarm_and_handoff(hass: HomeAssistant) -> None:
    """Test that front room / entry lights pre-warm when arriving home at night and hand off cleanly on occupancy."""
    from unittest.mock import MagicMock

    hass.states.async_set("sun.sun", "below_horizon", {"elevation": -10.0})
    hass.states.async_set("sensor.simply_magic_areas_state_interior", AreaState.AREA_STATE_CLEAR)

    area = MagicMock()
    area.hass = hass
    area.name = "Front Room"
    area.slug = "front_room"
    area.id = "front_room"
    area.state = AreaState.AREA_STATE_CLEAR
    area.lighting_profile = LightingProfile.STANDARD
    area.is_meta.return_value = False
    area.is_exterior.return_value = False
    area.is_control_enabled.return_value = True
    area.has_configured_presence_sensors.return_value = True
    area.has_configured_state.side_effect = (
        lambda st: st == AreaState.AREA_STATE_OCCUPIED
    )
    area.state_config.side_effect = lambda st: (
        StateConfigData(
            name="occupied",
            entity=None,
            entity_state_on=STATE_ON,
            dim_level=100,
            for_state=AreaState.AREA_STATE_OCCUPIED,
            icon="mdi:lightbulb",
            control_entity="switch.simply_magic_areas_light_control_front_room",
            lights=["light.front_room_light"],
        )
        if st == AreaState.AREA_STATE_OCCUPIED
        else None
    )
    area.config = {}
    area.feature_config.return_value = {}
    area.get_effective_illuminance.return_value = 0.0
    area.entities = {
        LIGHT_DOMAIN: [{ATTR_ENTITY_ID: "light.front_room_light"}],
    }
    area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: (
            f"{domain}.simply_magic_areas_{name}_{area_name or 'front_room'}"
        )
    )

    hass.states.async_set("light.front_room_light", STATE_OFF)
    light_group = AreaLightGroup(area, ["light.front_room_light"])
    light_group.hass = hass
    light_group._attr_name = "Front Room Lights"
    light_group.entity_id = "light.simply_magic_areas_light_front_room"
    light_group.schedule_update_ha_state = MagicMock()
    light_group.async_update_group_state = MagicMock()

    assert light_group._is_entry_area() is True

    turn_on_calls = async_mock_service(hass, LIGHT_DOMAIN, SERVICE_TURN_ON)
    turn_off_calls = async_mock_service(hass, LIGHT_DOMAIN, "turn_off")

    # 1. Proximity sensor reports resident approaching home (800m away, towards) -> pre-warms front room light!
    light_group._proximity_state_change(
        MagicMock(
            data={
                "entity_id": "proximity.home",
                "old_state": MagicMock(
                    state="2000", attributes={"dir_of_travel": "towards"}
                ),
                "new_state": MagicMock(
                    state="800", attributes={"dir_of_travel": "towards"}
                ),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == 255
    assert (
        light_group.extra_state_attributes.get(ATTR_ARRIVAL_PREWARM_ACTIVE)
        is True
    )
    assert (
        light_group.extra_state_attributes.get(ATTR_ARRIVAL_PREWARM_REASON)
        == "proximity_approaching"
    )
    light_group._cancel_retry_timer()

    # 2. While arrival pre-warm is active, clear state does NOT turn the front room light off
    hass.states.async_set(
        "light.front_room_light", STATE_ON, {ATTR_BRIGHTNESS: 255}
    )
    light_group._attr_is_on = True
    light_group._turn_off_light()
    await hass.async_block_till_done()
    assert len(turn_off_calls) == 0

    # 3. Resident walks into the front room (CLEAR -> OCCUPIED) -> pre-warm hands off to normal occupancy
    area.state = AreaState.AREA_STATE_OCCUPIED
    light_group._area_state_change(
        MagicMock(
            event_type="state_changed",
            data={
                "old_state": MagicMock(state=AreaState.AREA_STATE_CLEAR),
                "new_state": MagicMock(state=AreaState.AREA_STATE_OCCUPIED),
            },
        )
    )
    await hass.async_block_till_done()
    assert (
        light_group.extra_state_attributes.get(ATTR_ARRIVAL_PREWARM_ACTIVE)
        is None
    )
    light_group._cancel_retry_timer()


async def test_extended_mode_warning_dim_before_clear(
    hass: HomeAssistant,
) -> None:
    """Test that entering extended mode gently dims lights to 50% as a warning instead of plunging into darkness."""
    from unittest.mock import MagicMock

    area = MagicMock()
    area.hass = hass
    area.name = "Office"
    area.slug = "office"
    area.id = "office"
    area.state = AreaState.AREA_STATE_OCCUPIED
    area.lighting_profile = LightingProfile.STANDARD
    area.is_meta.return_value = False
    area.is_exterior.return_value = False
    area.is_control_enabled.return_value = True
    area.has_configured_presence_sensors.return_value = True
    area.has_configured_state.side_effect = lambda st: st in (
        AreaState.AREA_STATE_OCCUPIED,
        AreaState.AREA_STATE_EXTENDED,
    )
    area.state_config.side_effect = lambda st: (
        StateConfigData(
            name="occupied",
            entity=None,
            entity_state_on=STATE_ON,
            dim_level=100,
            for_state=AreaState.AREA_STATE_OCCUPIED,
            icon="mdi:lightbulb",
            control_entity="switch.simply_magic_areas_light_control_office",
            lights=["light.office_light"],
        )
        if st == AreaState.AREA_STATE_OCCUPIED
        else StateConfigData(
            name="extended",
            entity=None,
            entity_state_on=STATE_ON,
            dim_level=0,
            for_state=AreaState.AREA_STATE_EXTENDED,
            icon="mdi:lightbulb",
            control_entity="switch.simply_magic_areas_light_control_office",
            lights=["light.office_light"],
        )
    )
    area.config = {}
    area.feature_config.return_value = {}
    area.get_effective_illuminance.return_value = 0.0
    area.entities = {
        LIGHT_DOMAIN: [{ATTR_ENTITY_ID: "light.office_light"}],
    }
    area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: (
            f"{domain}.simply_magic_areas_{name}_{area_name or 'office'}"
        )
    )

    hass.states.async_set(
        "sensor.simply_magic_areas_state_office",
        AreaState.AREA_STATE_OCCUPIED,
        {"presence_sensors": ["binary_sensor.office_motion"]},
    )
    hass.states.async_set("light.office_light", STATE_ON, {ATTR_BRIGHTNESS: 255})

    light_group = AreaLightGroup(area, ["light.office_light"])
    light_group.hass = hass
    light_group._attr_name = "Office Lights"
    light_group.entity_id = "light.simply_magic_areas_light_office"
    light_group._attr_is_on = True
    light_group.schedule_update_ha_state = MagicMock()
    light_group.async_update_group_state = MagicMock()

    turn_on_calls = async_mock_service(hass, LIGHT_DOMAIN, SERVICE_TURN_ON)
    turn_off_calls = async_mock_service(hass, LIGHT_DOMAIN, "turn_off")

    # 1. Transition OCCUPIED -> EXTENDED: light dims to 50% (127) instead of turning off!
    area.state = AreaState.AREA_STATE_EXTENDED
    light_group._area_state_change(
        MagicMock(
            event_type="state_changed",
            data={
                "old_state": MagicMock(state=AreaState.AREA_STATE_OCCUPIED),
                "new_state": MagicMock(state=AreaState.AREA_STATE_EXTENDED),
            },
        )
    )
    await hass.async_block_till_done()
    assert len(turn_off_calls) == 0
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == int(50 * 255 / 100)
    light_group._cancel_retry_timer()

    # 2. Transition EXTENDED -> CLEAR: light now turns completely OFF
    area.state = AreaState.AREA_STATE_CLEAR
    light_group._area_state_change(
        MagicMock(
            event_type="state_changed",
            data={
                "old_state": MagicMock(state=AreaState.AREA_STATE_EXTENDED),
                "new_state": MagicMock(state=AreaState.AREA_STATE_CLEAR),
            },
        )
    )
    await hass.async_block_till_done()
    assert len(turn_off_calls) == 1
    light_group._cancel_retry_timer()


async def test_all_away_departure_sweep_and_living_area_sleep_wakeup(
    hass: HomeAssistant,
) -> None:
    """Test all-away departure sweep across sensorless/manual rooms and sustained sleep wake-up in living areas."""
    from unittest.mock import MagicMock

    hass.states.async_set("person.alice", "not_home")
    hass.states.async_set("person.bob", "not_home")

    area = MagicMock()
    area.hass = hass
    area.name = "Kitchen"
    area.slug = "kitchen"
    area.id = "kitchen"
    area.state = AreaState.AREA_STATE_OCCUPIED
    area.lighting_profile = LightingProfile.SLEEP
    area.is_meta.return_value = False
    area.is_exterior.return_value = False
    area.is_control_enabled.return_value = True
    area.has_configured_presence_sensors.return_value = False
    area.has_configured_state.side_effect = (
        lambda st: st == AreaState.AREA_STATE_OCCUPIED
    )
    area.state_config.side_effect = lambda st: (
        StateConfigData(
            name="occupied",
            entity=None,
            entity_state_on=STATE_ON,
            dim_level=100,
            for_state=AreaState.AREA_STATE_OCCUPIED,
            icon="mdi:lightbulb",
            control_entity="switch.simply_magic_areas_light_control_kitchen",
            lights=["light.kitchen_light"],
        )
        if st == AreaState.AREA_STATE_OCCUPIED
        else None
    )
    area.config = {}
    area.feature_config.return_value = {"sleep_state_dim": 30}
    area.get_effective_illuminance.return_value = 0.0
    area.entities = {
        LIGHT_DOMAIN: [{ATTR_ENTITY_ID: "light.kitchen_light"}],
    }
    area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: (
            f"{domain}.simply_magic_areas_{name}_{area_name or 'kitchen'}"
        )
    )

    hass.states.async_set("light.kitchen_light", STATE_ON, {ATTR_BRIGHTNESS: 76})

    light_group = AreaLightGroup(area, ["light.kitchen_light"])
    light_group.hass = hass
    light_group._attr_name = "Kitchen Lights"
    light_group.entity_id = "light.simply_magic_areas_light_kitchen"
    light_group._attr_is_on = True
    light_group.schedule_update_ha_state = MagicMock()
    light_group.async_update_group_state = MagicMock()

    turn_on_calls = async_mock_service(hass, LIGHT_DOMAIN, SERVICE_TURN_ON)
    turn_off_calls = async_mock_service(hass, LIGHT_DOMAIN, "turn_off")

    # 1. Sustained occupancy in Kitchen during SLEEP mode promotes brightness to 100% (255)
    assert light_group._is_living_area() is True
    light_group._sleep_wakeup_timer_expired()
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == 255
    assert (
        light_group.extra_state_attributes.get(ATTR_SLEEP_WAKEUP_BOOST) is True
    )
    light_group._cancel_retry_timer()

    # 2. All-away departure sweep: when last person transitions home -> not_home,
    #    even a sensorless room with manual_control=True is swept OFF!
    area.state = AreaState.AREA_STATE_CLEAR
    light_group._set_controlled_by_this_entity(False)
    assert light_group.extra_state_attributes.get(ATTR_MANUAL_CONTROL) is True

    light_group._person_state_change(
        MagicMock(
            data={
                "entity_id": "person.bob",
                "old_state": MagicMock(state="home"),
                "new_state": MagicMock(state="not_home"),
            }
        )
    )
    await hass.async_block_till_done()
    assert light_group.extra_state_attributes.get(ATTR_MANUAL_CONTROL) is None
    assert len(turn_off_calls) == 1
    light_group._cancel_retry_timer()


async def test_climate_and_media_player_ignore_attribute_updates_and_restore_hvac_mode(
    hass: HomeAssistant,
) -> None:
    """Test that AreaClimateGroup restores last active HVACMode and both climate and media player ignore attribute-only updates."""
    from unittest.mock import MagicMock

    from homeassistant.components.climate import (
        ATTR_HVAC_MODE,
        SERVICE_SET_HVAC_MODE,
        HVACAction,
        HVACMode,
    )
    from homeassistant.components.climate import (
        DOMAIN as CLIMATE_DOMAIN,
    )
    from homeassistant.components.media_player import (
        DOMAIN as MEDIA_PLAYER_DOMAIN,
    )

    area = MagicMock()
    area.hass = hass
    area.name = "Living Room"
    area.slug = "living_room"
    area.id = "living_room"
    area.is_meta.return_value = False
    area.is_control_enabled.return_value = True
    area.feature_config.return_value = {
        "turn_on_state": AreaState.AREA_STATE_OCCUPIED
    }
    area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: (
            f"{domain}.simply_magic_areas_{name}_{area_name or 'living_room'}"
        )
    )

    climate_group = AreaClimateGroup(area, ["climate.living_room_thermostat"])
    climate_group.hass = hass
    climate_group._attr_name = "Living Room Climate"
    climate_group.entity_id = "climate.simply_magic_areas_climate_living_room"
    climate_group._attr_hvac_modes = [
        HVACMode.OFF,
        HVACMode.HEAT_COOL,
        HVACMode.HEAT,
        HVACMode.COOL,
    ]
    climate_group._attr_hvac_mode = HVACMode.COOL
    climate_group._attr_hvac_action = HVACAction.COOLING

    hvac_calls = async_mock_service(hass, CLIMATE_DOMAIN, SERVICE_SET_HVAC_MODE)

    # 1. Attribute-only update on AreaStateSensor (same state "clear" with ATTR_STATE in attributes) is ignored
    climate_group._area_state_changed(
        MagicMock(
            data={
                "old_state": MagicMock(
                    state=AreaState.AREA_STATE_CLEAR,
                    attributes={ATTR_STATE: AreaState.AREA_STATE_CLEAR},
                ),
                "new_state": MagicMock(
                    state=AreaState.AREA_STATE_CLEAR,
                    attributes={ATTR_STATE: AreaState.AREA_STATE_CLEAR, "lux": 50},
                ),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(hvac_calls) == 0

    # 2. Transition OCCUPIED -> CLEAR saves HVACMode.COOL and turns off
    climate_group._area_state_changed(
        MagicMock(
            data={
                "old_state": MagicMock(
                    state=AreaState.AREA_STATE_OCCUPIED,
                    attributes={ATTR_STATE: AreaState.AREA_STATE_OCCUPIED},
                ),
                "new_state": MagicMock(
                    state=AreaState.AREA_STATE_CLEAR,
                    attributes={ATTR_STATE: AreaState.AREA_STATE_CLEAR},
                ),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(hvac_calls) == 1
    assert hvac_calls[-1].data[ATTR_HVAC_MODE] == HVACMode.OFF
    assert climate_group._last_active_hvac_mode == HVACMode.COOL

    # 3. Transition CLEAR -> OCCUPIED restores HVACMode.COOL (not HEAT_COOL!)
    hvac_calls.clear()
    climate_group._attr_hvac_mode = HVACMode.OFF
    climate_group._attr_hvac_action = HVACAction.OFF
    climate_group._area_state_changed(
        MagicMock(
            data={
                "old_state": MagicMock(
                    state=AreaState.AREA_STATE_CLEAR,
                    attributes={ATTR_STATE: AreaState.AREA_STATE_CLEAR},
                ),
                "new_state": MagicMock(
                    state=AreaState.AREA_STATE_OCCUPIED,
                    attributes={ATTR_STATE: AreaState.AREA_STATE_OCCUPIED},
                ),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(hvac_calls) == 1
    assert hvac_calls[-1].data[ATTR_HVAC_MODE] == HVACMode.COOL

    # 4. Media player group ignores attribute-only updates on AreaStateSensor
    mp_group = AreaMediaPlayerGroup(area, ["media_player.living_room_tv"])
    mp_group.hass = hass
    mp_group.entity_id = "media_player.simply_magic_areas_media_player_living_room"
    mp_off_calls = async_mock_service(hass, MEDIA_PLAYER_DOMAIN, "turn_off")

    mp_group._area_state_changed(
        MagicMock(
            data={
                "old_state": MagicMock(
                    state=AreaState.AREA_STATE_CLEAR,
                    attributes={ATTR_STATE: AreaState.AREA_STATE_CLEAR},
                ),
                "new_state": MagicMock(
                    state=AreaState.AREA_STATE_CLEAR,
                    attributes={ATTR_STATE: AreaState.AREA_STATE_CLEAR, "lux": 20},
                ),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(mp_off_calls) == 0


async def test_hvac_overhead_fan_slow_circulation_and_exhaust_exclusion(
    hass: HomeAssistant,
) -> None:
    """Verify overhead fans run at slow speed (25% default) when HVAC runs, while exhaust fans do not."""
    from unittest.mock import MagicMock

    from homeassistant.components.fan import ATTR_PERCENTAGE
    from homeassistant.const import SERVICE_TURN_OFF

    from custom_components.simply_magic_areas.const import (
        ATTR_HVAC_CIRCULATION_ON,
        ATTR_HVAC_CIRCULATION_SPEED,
        ATTR_LINKED_CLIMATE_ENTITIES,
        CONF_HVAC_OVERHEAD_FAN_SPEED,
        CONF_HVAC_RUN_OVERHEAD_FANS,
        CONF_LINKED_CLIMATE_ENTITY,
    )

    fan_on_calls = async_mock_service(hass, FAN_DOMAIN, SERVICE_TURN_ON)
    fan_off_calls = async_mock_service(hass, FAN_DOMAIN, SERVICE_TURN_OFF)

    # 1. Living Room with ceiling fan linked to climate.hallway_thermostat (defaults to ON at 25%)
    hass.states.async_set(
        "fan.living_room_ceiling_fan",
        STATE_OFF,
        {"friendly_name": "Living Room Ceiling Fan"},
    )
    hass.states.async_set(
        "climate.hallway_thermostat",
        "cool",
        {"hvac_action": "idle", "current_temperature": 72, "temperature": 72},
    )

    living_area = MagicMock()
    living_area.hass = hass
    living_area.name = "Living Room"
    living_area.slug = "living_room"
    living_area.id = "living_room"
    living_area.state = AreaState.AREA_STATE_OCCUPIED
    living_area.is_meta.return_value = False
    living_area.is_exterior.return_value = False
    living_area.is_interior.return_value = True
    living_area.is_control_enabled.return_value = True
    living_area.has_feature.return_value = False
    living_area.config = {}
    living_area.feature_config.return_value = {
        CONF_LINKED_CLIMATE_ENTITY: "climate.hallway_thermostat",
    }
    living_area.entities = {
        FAN_DOMAIN: [{"entity_id": "fan.living_room_ceiling_fan"}],
    }
    living_area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: f"{domain}.simply_magic_areas_{name}_{area_name or 'living_room'}"
    )

    living_fan_group = AreaFanGroup(living_area, ["fan.living_room_ceiling_fan"])
    living_fan_group.hass = hass
    living_fan_group._attr_name = "Living Room Fans"
    living_fan_group.entity_id = "fan.simply_magic_areas_fan_living_room"
    living_fan_group.schedule_update_ha_state = MagicMock()

    # Initially HVAC is idle -> overhead fan stays off
    assert living_fan_group._evaluate_hvac_fan_circulation() is False
    assert len(fan_on_calls) == 0

    # HVAC starts cooling -> overhead fan turns on at slow 25% speed
    hass.states.async_set(
        "climate.hallway_thermostat",
        "cool",
        {"hvac_action": "cooling", "current_temperature": 75, "temperature": 72},
    )
    assert living_fan_group._evaluate_hvac_fan_circulation() is True
    await hass.async_block_till_done()
    assert len(fan_on_calls) == 1
    assert fan_on_calls[-1].data[ATTR_ENTITY_ID] == "fan.simply_magic_areas_fan_living_room"
    assert fan_on_calls[-1].data[ATTR_PERCENTAGE] == 25
    assert living_fan_group._attr_extra_state_attributes[ATTR_HVAC_CIRCULATION_ON] is True
    assert living_fan_group._attr_extra_state_attributes[ATTR_HVAC_CIRCULATION_SPEED] == 25
    assert living_fan_group._attr_extra_state_attributes[ATTR_LINKED_CLIMATE_ENTITIES] == [
        "climate.hallway_thermostat"
    ]

    # When HVAC returns to idle -> overhead fan turns off and cleans up attributes
    hass.states.async_set("fan.living_room_ceiling_fan", STATE_ON)
    hass.states.async_set(
        "climate.hallway_thermostat",
        "cool",
        {"hvac_action": "idle", "current_temperature": 72, "temperature": 72},
    )
    assert living_fan_group._evaluate_hvac_fan_circulation() is False
    await hass.async_block_till_done()
    assert len(fan_off_calls) == 1
    assert ATTR_HVAC_CIRCULATION_ON not in living_fan_group._attr_extra_state_attributes

    # 2. Bathroom exhaust fan is excluded from HVAC circulation
    fan_on_calls.clear()
    hass.states.async_set(
        "fan.bathroom_exhaust_fan",
        STATE_OFF,
        {"friendly_name": "Bathroom Exhaust Fan"},
    )
    hass.states.async_set(
        "climate.hallway_thermostat",
        "heat",
        {"hvac_action": "heating", "current_temperature": 66, "temperature": 70},
    )
    bath_area = MagicMock()
    bath_area.hass = hass
    bath_area.name = "Bathroom"
    bath_area.slug = "bathroom"
    bath_area.id = "bathroom"
    bath_area.state = AreaState.AREA_STATE_CLEAR
    bath_area.is_meta.return_value = False
    bath_area.is_exterior.return_value = False
    bath_area.is_interior.return_value = True
    bath_area.is_control_enabled.return_value = True
    bath_area.has_feature.return_value = True
    bath_area.config = {}
    bath_area.feature_config.return_value = {}
    bath_area.entities = {
        FAN_DOMAIN: [{"entity_id": "fan.bathroom_exhaust_fan"}],
    }
    bath_area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: f"{domain}.simply_magic_areas_{name}_{area_name or 'bathroom'}"
    )
    bath_fan_group = AreaFanGroup(bath_area, ["fan.bathroom_exhaust_fan"])
    bath_fan_group.hass = hass
    bath_fan_group._attr_name = "Bathroom Fans"
    bath_fan_group.entity_id = "fan.simply_magic_areas_fan_bathroom"
    bath_fan_group.schedule_update_ha_state = MagicMock()

    assert bath_fan_group._evaluate_hvac_fan_circulation() is False
    await hass.async_block_till_done()
    assert len(fan_on_calls) == 0

    # 3. Custom speed (35%) and disabling via CONF_HVAC_RUN_OVERHEAD_FANS = False
    hass.states.async_set("fan.living_room_ceiling_fan", STATE_OFF)
    living_area.config = {CONF_HVAC_OVERHEAD_FAN_SPEED: 35}
    living_fan_group._cancel_retry_timer()
    assert living_fan_group._evaluate_hvac_fan_circulation() is True
    await hass.async_block_till_done()
    assert fan_on_calls[-1].data[ATTR_PERCENTAGE] == 35

    hass.states.async_set("fan.living_room_ceiling_fan", STATE_ON)
    living_area.config = {CONF_HVAC_RUN_OVERHEAD_FANS: False}
    fan_off_calls.clear()
    assert living_fan_group._evaluate_hvac_fan_circulation() is False
    await hass.async_block_till_done()
    assert len(fan_off_calls) == 1
    living_fan_group._cancel_retry_timer()


async def test_manual_light_changes_synchronize_all_room_lights_and_dim_level(
    hass: HomeAssistant,
) -> None:
    """Verify manual ON, dim, and OFF changes on one light synchronize all lights in the room."""
    from unittest.mock import MagicMock


    on_calls = async_mock_service(hass, LIGHT_DOMAIN, SERVICE_TURN_ON)
    off_calls = async_mock_service(hass, LIGHT_DOMAIN, "turn_off")

    hass.states.async_set("light.kitchen_main", STATE_OFF)
    hass.states.async_set("light.kitchen_island", STATE_OFF)

    area = MagicMock()
    area.hass = hass
    area.name = "Kitchen"
    area.slug = "kitchen"
    area.id = "kitchen"
    area.state = AreaState.AREA_STATE_OCCUPIED
    area.lighting_profile = LightingProfile.STANDARD
    area.is_meta.return_value = False
    area.is_exterior.return_value = False
    area.is_interior.return_value = True
    area.is_control_enabled.return_value = True
    area.config = {}
    area.feature_config.return_value = {}
    area.entities = {
        LIGHT_DOMAIN: [
            {"entity_id": "light.kitchen_main"},
            {"entity_id": "light.kitchen_island"},
        ],
        BINARY_SENSOR_DOMAIN: [
            {
                "entity_id": "binary_sensor.kitchen_motion",
                ATTR_DEVICE_CLASS: BinarySensorDeviceClass.MOTION,
            }
        ],
    }
    area.all_state_configs.return_value = {
        AreaState.AREA_STATE_OCCUPIED: StateConfigData(
            name="occupied",
            entity=None,
            entity_state_on=STATE_ON,
            dim_level=100.0,
            for_state=AreaState.AREA_STATE_OCCUPIED,
            icon="mdi:lightbulb",
            control_entity="switch.simply_magic_areas_light_control_kitchen",
            lights=["light.kitchen_main", "light.kitchen_island"],
        ),
        LightingProfile.STANDARD: StateConfigData(
            name="standard",
            entity=None,
            entity_state_on=STATE_ON,
            dim_level=100.0,
            for_state=LightingProfile.STANDARD,
            icon="mdi:lightbulb",
            control_entity="switch.simply_magic_areas_light_control_kitchen",
            lights=["light.kitchen_main", "light.kitchen_island"],
        ),
    }
    area.get_effective_illuminance.return_value = 0.0
    area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: f"{domain}.simply_magic_areas_{name}_{area_name or 'kitchen'}"
    )

    lg = AreaLightGroup(area, ["light.kitchen_main", "light.kitchen_island"])
    lg.hass = hass
    lg._attr_name = "Kitchen Lights"
    lg.entity_id = "light.simply_magic_areas_light_kitchen"
    lg.schedule_update_ha_state = MagicMock()
    lg.async_update_group_state = MagicMock()

    # 1. User manually turns ON light.kitchen_main at brightness 180 while light.kitchen_island is OFF
    hass.states.async_set("light.kitchen_main", STATE_ON, {ATTR_BRIGHTNESS: 180})
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.kitchen_main",
                "old_state": MagicMock(state=STATE_OFF, attributes={}),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 180}
                ),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(on_calls) == 1
    assert on_calls[-1].data[ATTR_ENTITY_ID] == "light.simply_magic_areas_light_kitchen"
    assert on_calls[-1].data[ATTR_BRIGHTNESS] == 180
    assert lg._attr_extra_state_attributes.get(ATTR_MANUAL_CONTROL) is True

    # Simulate both lights now ON at 180
    hass.states.async_set("light.kitchen_island", STATE_ON, {ATTR_BRIGHTNESS: 180})
    lg._command_in_flight_until = 0.0
    lg.last_update_from_entity = False
    on_calls.clear()

    # 2. User manually dims light.kitchen_main from 180 to 90 -> light.kitchen_island syncs to 90
    hass.states.async_set("light.kitchen_main", STATE_ON, {ATTR_BRIGHTNESS: 90})
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.kitchen_main",
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 180}
                ),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 90}
                ),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(on_calls) == 1
    assert on_calls[-1].data[ATTR_ENTITY_ID] == "light.simply_magic_areas_light_kitchen"
    assert on_calls[-1].data[ATTR_BRIGHTNESS] == 90
    assert lg._manual_brightness_override is True

    # 3. If light.kitchen_island missed the dim command (still at 180), _get_unresponsive_lights catches it
    assert lg._get_unresponsive_lights(STATE_ON) == ["light.kitchen_island"]
    on_calls.clear()
    lg._execute_actuator_retry()
    await hass.async_block_till_done()
    assert len(on_calls) == 1
    assert on_calls[-1].data[ATTR_BRIGHTNESS] == 90

    # Simulate both lights now synced at 90
    hass.states.async_set("light.kitchen_island", STATE_ON, {ATTR_BRIGHTNESS: 90})
    assert lg._get_unresponsive_lights(STATE_ON) == []
    lg._command_in_flight_until = 0.0
    lg.last_update_from_entity = False

    # 4. User manually turns OFF light.kitchen_main -> light.kitchen_island also turns OFF
    hass.states.async_set("light.kitchen_main", STATE_OFF)
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.kitchen_main",
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 90}
                ),
                "new_state": MagicMock(state=STATE_OFF, attributes={}),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(off_calls) == 1
    assert (
        off_calls[-1].data[ATTR_ENTITY_ID] == "light.simply_magic_areas_light_kitchen"
    )
    lg._cancel_retry_timer()

    # 5. Verify sync is strictly scoped to a single room (never across rooms, house groups, or meta-areas)
    hass.states.async_set(
        "light.all_house_lights",
        STATE_OFF,
        {ATTR_ENTITY_ID: ["light.kitchen_main", "light.bedroom_main"]},
    )
    hass.states.async_set("light.bedroom_main", STATE_OFF)
    lg._all_lights = [
        "light.kitchen_main",
        "light.kitchen_island",
        "light.all_house_lights",
        "light.simply_magic_areas_light_bedroom",
    ]
    assert lg._get_local_room_lights() == [
        "light.kitchen_main",
        "light.kitchen_island",
    ]

    # Meta-area never syncs across rooms
    area.is_meta.return_value = True
    assert lg._get_local_room_lights() == []


async def test_manual_light_turn_off_clears_quickly_on_unoccupied_and_turns_back_on_when_occupied(
    hass: HomeAssistant,
) -> None:
    """Test manual light turn-off shortens unoccupied clear timeout, clears manual_control on unoccupied, and turns back on when occupied."""
    from unittest.mock import MagicMock

    from ..base.area_state_sensor import AreaStateSensor
    from ..const import CONF_CLEAR_TIMEOUT, DEFAULT_MANUAL_OFF_CLEAR_TIMEOUT

    area = MagicMock()
    area.hass = hass
    area.name = "Kitchen"
    area.slug = "kitchen"
    area.id = "kitchen"
    area.state = AreaState.AREA_STATE_OCCUPIED
    area.lighting_profile = LightingProfile.STANDARD
    area.is_meta.return_value = False
    area.is_exterior.return_value = False
    area.is_interior.return_value = True
    area.is_control_enabled.return_value = True
    area.config = {CONF_CLEAR_TIMEOUT: 360}
    area.feature_config.return_value = {}
    area.entities = {
        LIGHT_DOMAIN: [{"entity_id": "light.kitchen_main"}],
        BINARY_SENSOR_DOMAIN: [],
    }
    area.all_state_configs.return_value = {}
    area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: f"{domain}.simply_magic_areas_{name}_{area_name or 'kitchen'}"
    )

    sensor = AreaStateSensor(area)
    sensor.hass = hass
    sensor.entity_id = "sensor.simply_magic_areas_state_kitchen"
    sensor.schedule_update_ha_state = MagicMock()

    # Normally clear_timeout is 360s
    assert sensor._get_effective_clear_timeout() == 360

    # When light is manually turned OFF, effective clear_timeout drops to DEFAULT_MANUAL_OFF_CLEAR_TIMEOUT (10s)
    hass.states.async_set(
        "light.simply_magic_areas_light_kitchen",
        STATE_OFF,
        {ATTR_MANUAL_CONTROL: True},
    )
    assert sensor._get_effective_clear_timeout() == DEFAULT_MANUAL_OFF_CLEAR_TIMEOUT

    # Also test AreaLightGroup manual-off clearing quickly when space is already unoccupied (EXTENDED/CLEAR)
    area.state = AreaState.AREA_STATE_EXTENDED
    hass.states.async_set("light.kitchen_main", STATE_OFF)
    lg = AreaLightGroup(area, ["light.kitchen_main"])
    lg.hass = hass
    lg._attr_name = "Kitchen Lights"
    lg.entity_id = "light.simply_magic_areas_light_kitchen"
    lg.schedule_update_ha_state = MagicMock()
    lg._set_controlled_by_this_entity(False)
    lg._attr_is_on = False

    lg._schedule_manual_off_unoccupied_clear_if_needed()
    assert lg._manual_off_unoccupied_timer_cb is not None
    lg._manual_off_unoccupied_timer_expired()
    assert lg._is_controlled_by_this_entity() is True
    assert lg.extra_state_attributes.get(ATTR_MANUAL_CONTROL) is None


async def test_house_occupancy_independent_of_bedrooms_and_ensuites(
    hass: HomeAssistant,
) -> None:
    """Test that house occupancy (Interior/Global) tracks main areas independently of bedrooms and ensuites."""
    from unittest.mock import MagicMock

    from ..base.area_state_sensor import AreaStateSensor
    from ..base.magic import MagicArea, MagicMetaArea
    from ..const import (
        AREA_TYPE_BEDROOM,
        AREA_TYPE_INTERIOR,
        AREA_TYPE_META,
        CONF_ID,
        CONF_NAME,
        CONF_TYPE,
        DATA_AREA_OBJECT,
        META_AREA_GLOBAL,
        META_AREA_INTERIOR,
        MODULE_DATA,
    )

    def _make_area_stub(
        name: str, slug: str, area_type: str, state: AreaState
    ) -> MagicArea:
        area = MagicArea.__new__(MagicArea)
        area.hass = hass
        area.name = name
        area.slug = slug
        area.id = slug
        area.state = state
        area.config = {CONF_NAME: name, CONF_ID: slug, CONF_TYPE: area_type}
        area.entities = {
            LIGHT_DOMAIN: [{ATTR_ENTITY_ID: f"light.{slug}"}],
        }
        area.initialized = True
        return area

    kitchen = _make_area_stub(
        "Kitchen", "kitchen", AREA_TYPE_INTERIOR, AreaState.AREA_STATE_CLEAR
    )
    living_room = _make_area_stub(
        "Living Room", "living_room", AREA_TYPE_INTERIOR, AreaState.AREA_STATE_CLEAR
    )
    master_bedroom = _make_area_stub(
        "Master Bedroom",
        "master_bedroom",
        AREA_TYPE_BEDROOM,
        AreaState.AREA_STATE_OCCUPIED,
    )
    ensuite = _make_area_stub(
        "Master Ensuite", "master_ensuite", AREA_TYPE_INTERIOR, AreaState.AREA_STATE_OCCUPIED
    )

    assert kitchen.is_main_house_area() is True
    assert living_room.is_main_house_area() is True
    assert master_bedroom.is_bedroom_or_ensuite() is True
    assert master_bedroom.is_main_house_area() is False
    assert ensuite.is_bedroom_or_ensuite() is True
    assert ensuite.is_main_house_area() is False

    hass.data[MODULE_DATA] = {
        "entry_kitchen": {DATA_AREA_OBJECT: kitchen},
        "entry_living": {DATA_AREA_OBJECT: living_room},
        "entry_bedroom": {DATA_AREA_OBJECT: master_bedroom},
        "entry_ensuite": {DATA_AREA_OBJECT: ensuite},
    }
    hass.states.async_set(
        "sensor.simply_magic_areas_state_kitchen", AreaState.AREA_STATE_CLEAR
    )
    hass.states.async_set(
        "sensor.simply_magic_areas_state_living_room", AreaState.AREA_STATE_CLEAR
    )
    hass.states.async_set(
        "sensor.simply_magic_areas_state_master_bedroom", AreaState.AREA_STATE_OCCUPIED
    )
    hass.states.async_set(
        "sensor.simply_magic_areas_state_master_ensuite", AreaState.AREA_STATE_OCCUPIED
    )
    hass.states.async_set("light.master_bedroom", STATE_ON)
    hass.states.async_set("light.master_ensuite", STATE_ON)

    interior_meta = MagicMetaArea.__new__(MagicMetaArea)
    interior_meta.hass = hass
    interior_meta.name = META_AREA_INTERIOR
    interior_meta.slug = "interior"
    interior_meta.id = "interior"
    interior_meta.state = AreaState.AREA_STATE_CLEAR
    interior_meta.config = {
        CONF_NAME: META_AREA_INTERIOR,
        CONF_ID: "interior",
        CONF_TYPE: AREA_TYPE_META,
    }
    interior_meta.entities = {}
    interior_meta.initialized = True

    global_meta = MagicMetaArea.__new__(MagicMetaArea)
    global_meta.hass = hass
    global_meta.name = META_AREA_GLOBAL
    global_meta.slug = "global"
    global_meta.id = "global"
    global_meta.state = AreaState.AREA_STATE_CLEAR
    global_meta.config = {
        CONF_NAME: META_AREA_GLOBAL,
        CONF_ID: "global",
        CONF_TYPE: AREA_TYPE_META,
    }
    global_meta.entities = {}
    global_meta.initialized = True

    # Interior and Global meta-areas only include main house areas (kitchen, living_room),
    # excluding master_bedroom and master_ensuite.
    assert set(interior_meta.get_child_areas()) == {"kitchen", "living_room"}
    assert set(global_meta.get_child_areas()) == {"kitchen", "living_room"}
    assert interior_meta.get_active_areas() == []
    assert global_meta.get_active_areas() == []

    # Even with movement/occupancy in master_bedroom and master_ensuite, house state sensor is CLEAR
    interior_sensor = AreaStateSensor(interior_meta)
    interior_sensor.hass = hass
    interior_sensor.entity_id = "sensor.simply_magic_areas_state_interior"
    interior_sensor.schedule_update_ha_state = MagicMock()
    interior_sensor._load_presence_sensors()
    assert interior_sensor.get_current_area_state() == AreaState.AREA_STATE_CLEAR

    # When movement occurs in the Kitchen (main area), the house becomes OCCUPIED
    kitchen.state = AreaState.AREA_STATE_OCCUPIED
    hass.states.async_set(
        "sensor.simply_magic_areas_state_kitchen", AreaState.AREA_STATE_OCCUPIED
    )
    assert interior_meta.get_active_areas() == ["kitchen"]
    assert interior_sensor.get_current_area_state() == AreaState.AREA_STATE_OCCUPIED


async def test_bedroom_meta_area_ties_multiple_rooms_and_unoccupied_when_lights_off(
    hass: HomeAssistant,
) -> None:
    """Test that a bedroom meta-area ties multiple rooms together and becomes unoccupied when all lights are off."""
    from unittest.mock import MagicMock

    from ..base.area_state_sensor import AreaStateSensor
    from ..base.magic import MagicArea, MagicMetaArea
    from ..const import (
        AREA_TYPE_BEDROOM,
        AREA_TYPE_INTERIOR,
        AREA_TYPE_META,
        CONF_CHILD_AREAS,
        CONF_ID,
        CONF_NAME,
        CONF_TYPE,
        DATA_AREA_OBJECT,
        META_AREA_BEDROOMS,
        MODULE_DATA,
    )

    master_bedroom = MagicArea.__new__(MagicArea)
    master_bedroom.hass = hass
    master_bedroom.name = "Master Bedroom"
    master_bedroom.slug = "master_bedroom"
    master_bedroom.id = "master_bedroom"
    master_bedroom.state = AreaState.AREA_STATE_OCCUPIED
    master_bedroom.config = {
        CONF_NAME: "Master Bedroom",
        CONF_ID: "master_bedroom",
        CONF_TYPE: AREA_TYPE_BEDROOM,
    }
    master_bedroom.entities = {
        LIGHT_DOMAIN: [{ATTR_ENTITY_ID: "light.master_bedroom_ceiling"}],
    }
    master_bedroom.initialized = True

    ensuite = MagicArea.__new__(MagicArea)
    ensuite.hass = hass
    ensuite.name = "Ensuite"
    ensuite.slug = "ensuite"
    ensuite.id = "ensuite"
    ensuite.state = AreaState.AREA_STATE_OCCUPIED
    ensuite.config = {
        CONF_NAME: "Ensuite",
        CONF_ID: "ensuite",
        CONF_TYPE: AREA_TYPE_INTERIOR,
    }
    ensuite.entities = {
        LIGHT_DOMAIN: [{ATTR_ENTITY_ID: "light.ensuite_vanity"}],
    }
    ensuite.initialized = True

    hass.data[MODULE_DATA] = {
        "entry_bedroom": {DATA_AREA_OBJECT: master_bedroom},
        "entry_ensuite": {DATA_AREA_OBJECT: ensuite},
    }

    bedrooms_meta = MagicMetaArea.__new__(MagicMetaArea)
    bedrooms_meta.hass = hass
    bedrooms_meta.name = META_AREA_BEDROOMS
    bedrooms_meta.slug = "bedrooms"
    bedrooms_meta.id = "bedrooms"
    bedrooms_meta.state = AreaState.AREA_STATE_OCCUPIED
    bedrooms_meta.config = {
        CONF_NAME: META_AREA_BEDROOMS,
        CONF_ID: "bedrooms",
        CONF_TYPE: AREA_TYPE_META,
        CONF_CHILD_AREAS: ["master_bedroom", "ensuite"],
    }
    bedrooms_meta.entities = {
        LIGHT_DOMAIN: [
            {ATTR_ENTITY_ID: "light.master_bedroom_ceiling"},
            {ATTR_ENTITY_ID: "light.ensuite_vanity"},
        ]
    }
    bedrooms_meta.initialized = True

    hass.states.async_set(
        "sensor.simply_magic_areas_state_master_bedroom", AreaState.AREA_STATE_OCCUPIED
    )
    hass.states.async_set(
        "sensor.simply_magic_areas_state_ensuite", AreaState.AREA_STATE_OCCUPIED
    )
    hass.states.async_set("light.master_bedroom_ceiling", STATE_ON)
    hass.states.async_set("light.ensuite_vanity", STATE_OFF)

    bedroom_sensor = AreaStateSensor(bedrooms_meta)
    bedroom_sensor.hass = hass
    bedroom_sensor.entity_id = "sensor.simply_magic_areas_state_bedrooms"
    bedroom_sensor.schedule_update_ha_state = MagicMock()
    bedroom_sensor._load_presence_sensors()

    # While at least one light in the tied bedroom rooms is ON, the bedroom meta-area is OCCUPIED
    assert set(bedrooms_meta.get_child_areas()) == {"master_bedroom", "ensuite"}
    assert set(bedrooms_meta.get_active_areas()) == {"master_bedroom", "ensuite"}
    assert bedroom_sensor.get_current_area_state() == AreaState.AREA_STATE_OCCUPIED

    # When all lights across the tied bedroom rooms turn OFF, the bedroom meta-area is immediately UNOCCUPIED (CLEAR)
    hass.states.async_set("light.master_bedroom_ceiling", STATE_OFF)
    hass.states.async_set("light.ensuite_vanity", STATE_OFF)
    assert bedrooms_meta.get_active_areas() == []
    assert bedroom_sensor.get_current_area_state() == AreaState.AREA_STATE_CLEAR


async def test_auto_sleep_mode_after_10pm_when_house_or_room_unoccupied(
    hass: HomeAssistant,
) -> None:
    """Test that Sleep mode triggers when the house or room is unoccupied at night after 10pm and dims lights on re-entry."""
    from unittest.mock import MagicMock

    from ..base.area_lighting_profile_sensor import AreaLightingProfileSensor

    hass.states.async_set(
        "sun.sun", "below_horizon", {"elevation": -15.0, "local_hour": 20}
    )
    hass.states.async_set(
        "sensor.simply_magic_areas_state_interior", AreaState.AREA_STATE_OCCUPIED
    )

    area = MagicMock()
    area.hass = hass
    area.name = "Hallway"
    area.slug = "hallway"
    area.id = "hallway"
    area.state = AreaState.AREA_STATE_OCCUPIED
    area.lighting_profile = LightingProfile.STANDARD
    area.is_meta.return_value = False
    area.is_exterior.return_value = False
    area.is_bedroom_or_ensuite.return_value = False
    area.is_bedroom_meta.return_value = False
    area.is_main_house_area.return_value = True
    area.is_control_enabled.return_value = True
    area.config = {}
    area.feature_config.return_value = {"sleep_state_dim": 25, "occupied_state_dim": 100}
    area.all_state_configs.return_value = {}
    area.get_parent_meta_areas.return_value = []
    area.get_effective_illuminance.return_value = 0.0
    area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: f"{domain}.simply_magic_areas_{name}_{area_name or 'hallway'}"
    )

    profile_sensor = AreaLightingProfileSensor(area)
    profile_sensor.hass = hass
    profile_sensor.entity_id = "sensor.simply_magic_areas_lighting_profile_hallway"
    profile_sensor.schedule_update_ha_state = MagicMock()

    # 1. At 8:00 PM (20:00), even if unoccupied, profile is STANDARD (not after 10pm yet)
    area.state = AreaState.AREA_STATE_CLEAR
    assert profile_sensor._calculate_lighting_profile() == LightingProfile.STANDARD

    # 2. At 10:00 PM (22:00) while room and house are OCCUPIED, profile remains STANDARD
    hass.states.async_set(
        "sun.sun", "below_horizon", {"elevation": -25.0, "local_hour": 22}
    )
    area.state = AreaState.AREA_STATE_OCCUPIED
    hass.states.async_set(
        "sensor.simply_magic_areas_state_hallway", AreaState.AREA_STATE_OCCUPIED
    )
    assert profile_sensor._calculate_lighting_profile() == LightingProfile.STANDARD

    # 3. At 10:00 PM (22:00) when the room or house becomes UNOCCUPIED (CLEAR), Sleep mode triggers!
    hass.states.async_set(
        "sensor.simply_magic_areas_state_interior", AreaState.AREA_STATE_CLEAR
    )
    assert profile_sensor._calculate_lighting_profile() == LightingProfile.SLEEP
    area.lighting_profile = LightingProfile.SLEEP

    # 4. When someone walks into the room at 11:00 PM (23:00), Sleep mode stays latched and resolves to sleep_state_dim (25%)
    hass.states.async_set(
        "sun.sun", "below_horizon", {"elevation": -30.0, "local_hour": 23}
    )
    area.state = AreaState.AREA_STATE_OCCUPIED
    hass.states.async_set(
        "sensor.simply_magic_areas_state_hallway", AreaState.AREA_STATE_OCCUPIED
    )
    hass.states.async_set(
        "sensor.simply_magic_areas_state_interior", AreaState.AREA_STATE_OCCUPIED
    )
    assert profile_sensor._calculate_lighting_profile() == LightingProfile.SLEEP

    area.has_configured_presence_sensors.return_value = True
    area.has_configured_state.side_effect = (
        lambda st: st == AreaState.AREA_STATE_OCCUPIED
    )
    area.state_config.side_effect = lambda st: (
        StateConfigData(
            name="occupied",
            entity=None,
            entity_state_on=STATE_ON,
            dim_level=100,
            for_state=AreaState.AREA_STATE_OCCUPIED,
            icon="mdi:lightbulb",
            control_entity="switch.simply_magic_areas_light_control_hallway",
            lights=["light.hallway_main"],
        )
        if st == AreaState.AREA_STATE_OCCUPIED
        else None
    )
    area.entities = {LIGHT_DOMAIN: [{ATTR_ENTITY_ID: "light.hallway_main"}]}
    lg = AreaLightGroup(area, ["light.hallway_main"])
    lg.hass = hass
    active_conf = lg._get_active_profile_config()
    assert active_conf is not None
    assert active_conf.dim_level == 25

    # 5. In the morning (08:00, above_horizon), Sleep mode resets back to STANDARD
    hass.states.async_set(
        "sun.sun", "above_horizon", {"elevation": 15.0, "local_hour": 8}
    )
    assert profile_sensor._calculate_lighting_profile() == LightingProfile.STANDARD

    # 6. In a BEDROOM, Sleep mode after 10pm is ONLY set after the bedroom light is turned ON and then OFF
    hass.states.async_set(
        "sun.sun", "below_horizon", {"elevation": -25.0, "local_hour": 22}
    )
    bed_area = MagicMock()
    bed_area.hass = hass
    bed_area.name = "Master Bedroom"
    bed_area.slug = "master_bedroom"
    bed_area.id = "master_bedroom"
    bed_area.state = AreaState.AREA_STATE_CLEAR
    bed_area.lighting_profile = LightingProfile.STANDARD
    bed_area.is_meta.return_value = False
    bed_area.is_exterior.return_value = False
    bed_area.is_bedroom_or_ensuite.return_value = True
    bed_area.is_bedroom_meta.return_value = False
    bed_area.is_main_house_area.return_value = False
    bed_area.is_control_enabled.return_value = True
    bed_area.config = {}
    bed_area.feature_config.return_value = {"sleep_state_dim": 20}
    bed_area.all_state_configs.return_value = {}
    bed_area.get_parent_meta_areas.return_value = []
    bed_area.get_effective_illuminance.return_value = 0.0
    bed_area.entities = {LIGHT_DOMAIN: [{ATTR_ENTITY_ID: "light.master_bedroom_main"}]}
    bed_area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: f"{domain}.simply_magic_areas_{name}_{area_name or 'master_bedroom'}"
    )

    hass.states.async_set("light.master_bedroom_main", STATE_OFF)
    hass.states.async_set(
        "light.simply_magic_areas_light_master_bedroom", STATE_OFF
    )

    bed_profile_sensor = AreaLightingProfileSensor(bed_area)
    bed_profile_sensor.hass = hass
    bed_profile_sensor.entity_id = (
        "sensor.simply_magic_areas_lighting_profile_master_bedroom"
    )
    bed_profile_sensor.schedule_update_ha_state = MagicMock()

    # At 10:00 PM when bedroom light has NOT been turned ON yet, bedroom remains STANDARD (not SLEEP)
    assert bed_profile_sensor._calculate_lighting_profile() == LightingProfile.STANDARD

    # Occupant enters bedroom and turns the light ON -> still STANDARD
    hass.states.async_set("light.master_bedroom_main", STATE_ON)
    hass.states.async_set(
        "light.simply_magic_areas_light_master_bedroom", STATE_ON
    )
    assert bed_profile_sensor._calculate_lighting_profile() == LightingProfile.STANDARD

    # Occupant gets in bed and turns the bedroom light OFF -> now SLEEP mode is set!
    hass.states.async_set("light.master_bedroom_main", STATE_OFF)
    hass.states.async_set(
        "light.simply_magic_areas_light_master_bedroom", STATE_OFF
    )
    assert bed_profile_sensor._calculate_lighting_profile() == LightingProfile.SLEEP

    # Morning routine disables sleep mode immediately even before 7am
    bed_profile_sensor.disable_morning_sleep()
    assert bed_profile_sensor._calculate_lighting_profile() == LightingProfile.STANDARD


async def test_manual_sleep_mode_switches_and_flags_for_house_and_bedrooms(
    hass: HomeAssistant,
) -> None:
    """Test manual sleep mode switches/flags for the house (Interior/Global) and bedrooms/bedroom areas independently."""
    from unittest.mock import MagicMock

    from ..base.area_lighting_profile_sensor import AreaLightingProfileSensor
    from ..base.magic import MagicArea, MagicMetaArea
    from ..const import (
        AREA_TYPE_BEDROOM,
        AREA_TYPE_INTERIOR,
        AREA_TYPE_META,
        CONF_CHILD_AREAS,
        CONF_ID,
        CONF_NAME,
        CONF_TYPE,
        DATA_AREA_OBJECT,
        META_AREA_BEDROOMS,
        META_AREA_INTERIOR,
        MODULE_DATA,
    )
    from ..switch import AreaSleepModeSwitch

    def _build_area(
        name: str,
        slug: str,
        area_type: str,
        is_meta: bool = False,
        extra_conf: dict | None = None,
    ) -> MagicArea:
        cls = MagicMetaArea if is_meta else MagicArea
        area = cls.__new__(cls)
        area.hass = hass
        area.name = name
        area.slug = slug
        area.id = slug
        area.icon = "mdi:room"
        area.state = AreaState.AREA_STATE_OCCUPIED
        area.lighting_profile = LightingProfile.STANDARD
        area.sleep_mode_enabled = False
        area.config = {
            CONF_NAME: name,
            CONF_ID: slug,
            CONF_TYPE: area_type,
            **(extra_conf or {}),
        }
        area.entities = {LIGHT_DOMAIN: [{ATTR_ENTITY_ID: f"light.{slug}"}]}
        area._state_config = {}
        area.initialized = True
        return area

    living_room = _build_area("Living Room", "living_room", AREA_TYPE_INTERIOR)
    kitchen = _build_area("Kitchen", "kitchen", AREA_TYPE_INTERIOR)
    master_bedroom = _build_area(
        "Master Bedroom",
        "master_bedroom",
        AREA_TYPE_BEDROOM,
        extra_conf={CONF_CHILD_AREAS: ["master_bedroom", "master_ensuite"]},
    )
    master_ensuite = _build_area(
        "Master Ensuite", "master_ensuite", AREA_TYPE_INTERIOR
    )
    guest_bedroom = _build_area(
        "Guest Bedroom", "guest_bedroom", AREA_TYPE_BEDROOM
    )
    interior_meta = _build_area(
        META_AREA_INTERIOR, "interior", AREA_TYPE_META, is_meta=True
    )
    bedrooms_meta = _build_area(
        META_AREA_BEDROOMS, "bedrooms", AREA_TYPE_META, is_meta=True
    )

    hass.data[MODULE_DATA] = {
        "entry_living": {DATA_AREA_OBJECT: living_room},
        "entry_kitchen": {DATA_AREA_OBJECT: kitchen},
        "entry_master": {DATA_AREA_OBJECT: master_bedroom},
        "entry_ensuite": {DATA_AREA_OBJECT: master_ensuite},
        "entry_guest": {DATA_AREA_OBJECT: guest_bedroom},
        "entry_interior": {DATA_AREA_OBJECT: interior_meta},
        "entry_bedrooms": {DATA_AREA_OBJECT: bedrooms_meta},
    }

    sensors: dict[str, AreaLightingProfileSensor] = {}
    switches: dict[str, AreaSleepModeSwitch] = {}
    for area_obj in (
        living_room,
        kitchen,
        master_bedroom,
        master_ensuite,
        guest_bedroom,
        interior_meta,
        bedrooms_meta,
    ):
        sw = AreaSleepModeSwitch(area_obj)
        sw.hass = hass
        sw.entity_id = f"switch.simply_magic_areas_sleep_mode_{area_obj.slug}"
        sw.schedule_update_ha_state = MagicMock(
            side_effect=lambda s=sw: hass.states.async_set(
                s.entity_id, STATE_ON if s.is_on else STATE_OFF
            )
        )
        area_obj._sleep_mode_switch = sw  # type: ignore[attr-defined]
        hass.states.async_set(sw.entity_id, STATE_OFF)
        switches[area_obj.slug] = sw

        ps = AreaLightingProfileSensor(area_obj)
        ps.hass = hass
        ps.entity_id = (
            f"sensor.simply_magic_areas_lighting_profile_{area_obj.slug}"
        )
        ps.schedule_update_ha_state = MagicMock(
            side_effect=lambda p=ps: hass.states.async_set(
                p.entity_id, p.native_value, p.extra_state_attributes
            )
        )
        area_obj._lighting_profile_sensor = ps  # type: ignore[attr-defined]
        await ps._setup_listeners()
        sensors[area_obj.slug] = ps

    # 1. Turn ON House Sleep Mode via switch.simply_magic_areas_sleep_mode_interior (e.g. from a remote button)
    await switches["interior"].async_turn_on()
    await hass.async_block_till_done()

    assert interior_meta.lighting_profile == LightingProfile.SLEEP
    assert living_room.lighting_profile == LightingProfile.SLEEP
    assert kitchen.lighting_profile == LightingProfile.SLEEP
    # Bedrooms remain independent (STANDARD) when house sleep mode is turned ON
    assert master_bedroom.lighting_profile == LightingProfile.STANDARD
    assert master_ensuite.lighting_profile == LightingProfile.STANDARD
    assert guest_bedroom.lighting_profile == LightingProfile.STANDARD

    # 2. Turn OFF House Sleep Mode -> Living Room and Kitchen return to STANDARD
    await switches["interior"].async_turn_off()
    await hass.async_block_till_done()

    assert interior_meta.lighting_profile == LightingProfile.STANDARD
    assert living_room.lighting_profile == LightingProfile.STANDARD
    assert kitchen.lighting_profile == LightingProfile.STANDARD

    # 3. Turn ON Master Bedroom Sleep Mode via switch.simply_magic_areas_sleep_mode_master_bedroom
    # Master Bedroom and its tied child room (Master Ensuite) enter SLEEP mode; Guest Bedroom & House stay STANDARD
    await switches["master_bedroom"].async_turn_on()
    await hass.async_block_till_done()

    assert master_bedroom.lighting_profile == LightingProfile.SLEEP
    assert master_ensuite.lighting_profile == LightingProfile.SLEEP
    assert guest_bedroom.lighting_profile == LightingProfile.STANDARD
    assert living_room.lighting_profile == LightingProfile.STANDARD

    # Turn OFF Master Bedroom Sleep Mode -> Master Bedroom and Master Ensuite return to STANDARD
    await switches["master_bedroom"].async_turn_off()
    await hass.async_block_till_done()

    assert master_bedroom.lighting_profile == LightingProfile.STANDARD
    assert master_ensuite.lighting_profile == LightingProfile.STANDARD

    # 4. Turn ON Bedrooms Meta-Area Sleep Mode via switch.simply_magic_areas_sleep_mode_bedrooms
    # All bedrooms & ensuites enter SLEEP mode while main house stays STANDARD
    await switches["bedrooms"].async_turn_on()
    await hass.async_block_till_done()

    assert bedrooms_meta.lighting_profile == LightingProfile.SLEEP
    assert master_bedroom.lighting_profile == LightingProfile.SLEEP
    assert master_ensuite.lighting_profile == LightingProfile.SLEEP
    assert guest_bedroom.lighting_profile == LightingProfile.SLEEP
    assert living_room.lighting_profile == LightingProfile.STANDARD
    assert kitchen.lighting_profile == LightingProfile.STANDARD

    # 5. Morning routine disables manual sleep mode and resets the sleep mode switches to OFF
    sensors["master_bedroom"].disable_morning_sleep()
    assert master_bedroom.lighting_profile == LightingProfile.STANDARD
    assert switches["master_bedroom"].is_on is False


async def test_no_light_flashing_or_flip_flop_on_sync_dimmer_ramp_and_lux_feedback(
    hass: HomeAssistant,
) -> None:
    """Verify lights commit to a single value and never flash/flip-flop across multi-light sync, dimmer ramps, manual-off extended transitions, or self-illuminated lux spikes."""
    from unittest.mock import MagicMock

    from ..base.area_lighting_profile_sensor import AreaLightingProfileSensor

    on_calls = async_mock_service(hass, LIGHT_DOMAIN, SERVICE_TURN_ON)
    off_calls = async_mock_service(hass, LIGHT_DOMAIN, "turn_off")

    hass.states.async_set("light.room_light_1", STATE_ON, {ATTR_BRIGHTNESS: 255})
    hass.states.async_set("light.room_light_2", STATE_ON, {ATTR_BRIGHTNESS: 255})

    area = MagicMock()
    area.hass = hass
    area.name = "Family Room"
    area.slug = "family_room"
    area.id = "family_room"
    area.state = AreaState.AREA_STATE_OCCUPIED
    area.lighting_profile = LightingProfile.STANDARD
    area.is_meta.return_value = False
    area.is_exterior.return_value = False
    area.is_interior.return_value = True
    area.is_bedroom_or_ensuite.return_value = False
    area.is_bedroom_meta.return_value = False
    area.is_main_house_area.return_value = True
    area.is_control_enabled.return_value = True
    area.has_configured_presence_sensors.return_value = True
    area.has_configured_state.return_value = True
    area.config = {}
    area.feature_config.return_value = {}
    area.entities = {
        LIGHT_DOMAIN: [
            {ATTR_ENTITY_ID: "light.room_light_1"},
            {ATTR_ENTITY_ID: "light.room_light_2"},
        ],
        BINARY_SENSOR_DOMAIN: [
            {
                ATTR_ENTITY_ID: "binary_sensor.family_room_motion",
                ATTR_DEVICE_CLASS: BinarySensorDeviceClass.MOTION,
            }
        ],
    }
    area.state_config.side_effect = lambda st: (
        StateConfigData(
            name="occupied",
            entity=None,
            entity_state_on=STATE_ON,
            dim_level=100,
            for_state=AreaState.AREA_STATE_OCCUPIED,
            icon="mdi:lightbulb",
            control_entity="switch.simply_magic_areas_light_control_family_room",
            lights=["light.room_light_1", "light.room_light_2"],
        )
        if st == AreaState.AREA_STATE_OCCUPIED
        else StateConfigData(
            name="extended",
            entity=None,
            entity_state_on=STATE_ON,
            dim_level=0,
            for_state=AreaState.AREA_STATE_EXTENDED,
            icon="mdi:lightbulb",
            control_entity="switch.simply_magic_areas_light_control_family_room",
            lights=["light.room_light_1", "light.room_light_2"],
        )
    )
    area.all_state_configs.return_value = {}
    area.get_parent_meta_areas.return_value = []
    area.get_effective_illuminance.return_value = 5.0
    area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: (
            f"{domain}.simply_magic_areas_{name}_{area_name or 'family_room'}"
        )
    )

    lg = AreaLightGroup(area, ["light.room_light_1", "light.room_light_2"])
    lg.hass = hass
    lg._attr_name = "Family Room Lights"
    lg.entity_id = "light.simply_magic_areas_light_family_room"
    lg._attr_is_on = True
    lg.schedule_update_ha_state = MagicMock()
    lg.async_update_group_state = MagicMock()

    # 1. Multi-light turn-off commitment: light 1 turns OFF while light 2 is still ON (ramping down).
    #    Even when LightGroup recomputes group state as ON (because light 2 hasn't finished turning off yet)
    #    and light 2 reports intermediate dimmer ramp values (180 -> 90 -> OFF), NO turn_on call is ever fired!
    hass.states.async_set("light.room_light_1", STATE_OFF)
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.room_light_1",
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 255}
                ),
                "new_state": MagicMock(state=STATE_OFF, attributes={}),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(off_calls) == 1
    assert len(on_calls) == 0

    # Simulate LightGroup transiently reporting STATE_ON (because light 2 is still ramping down at 180)
    lg._update_group_state(
        MagicMock(
            data={
                "old_state": MagicMock(state=STATE_OFF, attributes={}),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 180}
                ),
            }
        )
    )
    # Simulate light 2 reporting intermediate ramp-down brightness 180 -> 90 -> OFF
    hass.states.async_set("light.room_light_2", STATE_ON, {ATTR_BRIGHTNESS: 90})
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.room_light_2",
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 180}
                ),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 90}
                ),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(on_calls) == 0

    # 2. Manual-off followed by OCCUPIED -> EXTENDED transition while light 2 is still ramping down:
    #    Must NOT trigger the 50% extended warning dim to turn the lights back ON!
    area.state = AreaState.AREA_STATE_EXTENDED
    lg._area_state_change(
        MagicMock(
            event_type="state_changed",
            data={
                "old_state": MagicMock(state=AreaState.AREA_STATE_OCCUPIED),
                "new_state": MagicMock(state=AreaState.AREA_STATE_EXTENDED),
            },
        )
    )
    await hass.async_block_till_done()
    assert len(on_calls) == 0
    lg._cancel_retry_timer()

    # 3. Self-illuminated indoor lux sensor immunity:
    #    When room lights are ON and illuminate the room's lux sensor above learned daylight (e.g. 150 lx),
    #    AreaLightingProfileSensor must NOT flip from STANDARD to BRIGHT (which would turn the lights off).
    hass.states.async_set("light.room_light_1", STATE_ON, {ATTR_BRIGHTNESS: 255})
    hass.states.async_set("light.room_light_2", STATE_ON, {ATTR_BRIGHTNESS: 255})
    hass.states.async_set(
        "light.simply_magic_areas_light_family_room",
        STATE_ON,
        {ATTR_BRIGHTNESS: 255},
    )
    area.state = AreaState.AREA_STATE_OCCUPIED
    area.lighting_profile = LightingProfile.STANDARD
    area.historical_daylight_lux = 80.0
    area.get_effective_illuminance.return_value = 150.0  # Self-illuminated by room lights!

    profile_sensor = AreaLightingProfileSensor(area)
    profile_sensor.hass = hass
    profile_sensor.entity_id = (
        "sensor.simply_magic_areas_lighting_profile_family_room"
    )
    profile_sensor.schedule_update_ha_state = MagicMock()
    profile_sensor._historical_daylight_lux = 80.0

    assert profile_sensor._is_bright_condition_met() is False
    assert profile_sensor._calculate_lighting_profile() == LightingProfile.STANDARD

    # 4. Smart light bulb disambiguation from manual override:
    #    (a) In a multi-light room under automatic control (Sleep mode dim=76), LightGroup's virtual
    #        average-brightness recalculation on self.entity_id (even after command grace expires)
    #        must NEVER set manual_control = True or re-turn-on bulbs.
    lg._reset_control()
    lg._expected_state = STATE_ON
    lg._expected_brightness = 76
    lg._command_in_flight_until = 0.0
    lg._sync_settle_until = 0.0
    lg._last_member_manual_ts = 0.0
    on_calls.clear()
    off_calls.clear()

    lg._update_group_state(
        MagicMock(
            data={
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 76}
                ),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 165}
                ),
            }
        )
    )
    assert lg._is_controlled_by_this_entity() is True
    assert len(on_calls) == 0

    #    (b) Slow smart bulb finally reporting the expected state (STATE_ON) 4s after automation
    #        turn-on (after 2.5s command grace expires) must NEVER trigger manual_control = True.
    lg._last_turn_on_ts = datetime.now(UTC).timestamp() - 4.0
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.room_light_2",
                "old_state": MagicMock(state=STATE_OFF, attributes={}),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 76}
                ),
            }
        )
    )
    assert lg._is_controlled_by_this_entity() is True
    lg._last_turn_on_ts = 0.0

    #    (c) Smart bulb booting from unavailable -> STATE_ON at 100% (255) when switched power is
    #        restored in Sleep mode (_expected_brightness=76) must NOT trigger manual_control = True,
    #        and must schedule retry to dim the newly-booted bulb to 76.
    hass.states.async_set("light.room_light_2", STATE_ON, {ATTR_BRIGHTNESS: 255})
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.room_light_2",
                "old_state": MagicMock(state=STATE_UNAVAILABLE, attributes={}),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 255}
                ),
            }
        )
    )
    assert lg._is_controlled_by_this_entity() is True
    assert lg._retry_timer_cb is not None
    lg._cancel_retry_timer()

    # 5. Settling & smoothing of source dimmer ramps and hardware PWM brightness jitter:
    #    (a) Small hardware brightness jitter (<= 8 units, e.g. 76 -> 72) is smoothed/ignored
    lg._reset_control()
    lg._expected_state = STATE_ON
    lg._expected_brightness = 76
    lg._command_in_flight_until = 0.0
    lg._sync_settle_until = 0.0
    on_calls.clear()
    off_calls.clear()
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.room_light_1",
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 76}
                ),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 72}
                ),
            }
        )
    )
    assert lg._is_controlled_by_this_entity() is True
    assert len(on_calls) == 0

    #    (b) Source dimmer turning ON and ramping 30 -> 140 -> 255 coalesces intermediate steps
    #        into the settle timer and flushes the final settled brightness (255) once settled
    hass.states.async_set("light.room_light_1", STATE_ON, {ATTR_BRIGHTNESS: 30})
    hass.states.async_set("light.room_light_2", STATE_OFF)
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.room_light_1",
                "old_state": MagicMock(state=STATE_OFF, attributes={}),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 30}
                ),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(on_calls) == 1
    assert on_calls[-1].data[ATTR_BRIGHTNESS] == 30

    # Source dimmer continues ramping 30 -> 140 -> 255 within settle window:
    # coalesced without spamming service calls until settle timer flushes!
    on_calls.clear()
    hass.states.async_set("light.room_light_1", STATE_ON, {ATTR_BRIGHTNESS: 140})
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.room_light_1",
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 30}
                ),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 140}
                ),
            }
        )
    )
    hass.states.async_set("light.room_light_1", STATE_ON, {ATTR_BRIGHTNESS: 255})
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.room_light_1",
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 140}
                ),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 255}
                ),
            }
        )
    )
    assert len(on_calls) == 0
    assert lg._settle_timer_cb is not None
    assert lg._expected_brightness == 255

    # When the dimmer finishes settling, _flush_settled_room_lights sends a single sync to 255
    lg._cancel_settle_timer()
    lg._flush_settled_room_lights()
    await hass.async_block_till_done()
    assert len(on_calls) == 1
    assert on_calls[-1].data[ATTR_BRIGHTNESS] == 255

    #    (c) Source dimmer ramping down 255 -> 180 -> STATE_OFF immediately supersedes the
    #        initial 180 brightness report and turns the room OFF cleanly
    on_calls.clear()
    off_calls.clear()
    hass.states.async_set("light.room_light_2", STATE_ON, {ATTR_BRIGHTNESS: 255})
    hass.states.async_set("light.room_light_1", STATE_ON, {ATTR_BRIGHTNESS: 180})
    lg._command_in_flight_until = 0.0
    lg._sync_settle_until = 0.0
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.room_light_1",
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 255}
                ),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 180}
                ),
            }
        )
    )
    # Now light_1 finishes ramping down to OFF while in_sync_settle:
    hass.states.async_set("light.room_light_1", STATE_OFF)
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.room_light_1",
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 180}
                ),
                "new_state": MagicMock(state=STATE_OFF, attributes={}),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(off_calls) == 1
    assert lg._expected_state == STATE_OFF
    lg._cancel_retry_timer()

    # 6. Multi-light desired-state tracking & anti-feedback-loop over time:
    #    (a) Even after command grace and sync settle expire, a second bulb slowly ramping
    #        toward _expected_brightness (255 -> 180 -> 110 -> 76) NEVER triggers a manual
    #        override feedback loop or alters _expected_brightness.
    on_calls.clear()
    off_calls.clear()
    lg._expected_state = STATE_ON
    lg._expected_brightness = 76
    lg._command_in_flight_until = 0.0
    lg._sync_settle_until = 0.0
    lg._automation_transition_until = 0.0
    hass.states.async_set("light.room_light_1", STATE_ON, {ATTR_BRIGHTNESS: 76})
    hass.states.async_set("light.room_light_2", STATE_ON, {ATTR_BRIGHTNESS: 180})
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.room_light_2",
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 255}
                ),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 180}
                ),
            }
        )
    )
    hass.states.async_set("light.room_light_2", STATE_ON, {ATTR_BRIGHTNESS: 110})
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.room_light_2",
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 180}
                ),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 110}
                ),
            }
        )
    )
    assert len(on_calls) == 0
    assert lg._expected_brightness == 76

    #    (b) Out-of-phase command echo: turn_off at t-4s superseded by turn_on at t-3s.
    #        When a slow bulb reports STATE_OFF at t=0 (after 2.5s command grace), it is caught
    #        as a superseded echo, does NOT set manual_control, and schedules retry for STATE_ON.
    lg._reset_control()
    now_ts = datetime.now(UTC).timestamp()
    lg._expected_state = STATE_ON
    lg._expected_brightness = 255
    lg._last_turn_off_ts = now_ts - 4.0
    lg._last_turn_on_ts = now_ts - 3.0
    lg._command_in_flight_until = 0.0
    lg._sync_settle_until = 0.0
    hass.states.async_set("light.room_light_2", STATE_OFF)
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.room_light_2",
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 255}
                ),
                "new_state": MagicMock(state=STATE_OFF, attributes={}),
            }
        )
    )
    assert lg._is_controlled_by_this_entity() is True
    assert lg._expected_state == STATE_ON
    assert lg._retry_timer_cb is not None
    lg._cancel_retry_timer()


async def test_system_control_off_immediately_halts_all_light_changes_and_timers(
    hass: HomeAssistant,
) -> None:
    """Verify turning off system_control immediately cancels timers and blocks all light changes."""
    from unittest.mock import MagicMock

    from custom_components.simply_magic_areas.switch import AreaSystemControlSwitch

    area = MagicMock()
    area.hass = hass
    area.name = "Family Room"
    area.slug = "family_room"
    area.id = "family_room"
    area.state = AreaState.AREA_STATE_OCCUPIED
    area.lighting_profile = LightingProfile.STANDARD
    area.system_control_enabled = True
    area.is_meta.return_value = False
    area.is_exterior.return_value = False
    area.is_control_enabled.side_effect = (
        lambda ct: area.system_control_enabled
    )
    area.has_configured_state.return_value = True
    area.state_config.return_value = StateConfigData(
        name="occupied",
        entity=None,
        entity_state_on=STATE_ON,
        dim_level=100,
        for_state=AreaState.AREA_STATE_OCCUPIED,
        icon="mdi:lightbulb",
        control_entity="switch.simply_magic_areas_light_control_family_room",
        lights=["light.room_light_1", "light.room_light_2"],
    )
    area.config = {}
    area.feature_config.return_value = {"sleep_state_dim": 30}
    area.get_effective_illuminance.return_value = 0.0
    area.entities = {
        LIGHT_DOMAIN: [
            {ATTR_ENTITY_ID: "light.room_light_1"},
            {ATTR_ENTITY_ID: "light.room_light_2"},
        ],
    }
    area.simply_magic_entity_id.side_effect = (
        lambda domain, name, area_name=None: (
            f"{domain}.simply_magic_areas_{name}_{area_name or 'family_room'}"
        )
    )

    hass.states.async_set(
        "sensor.simply_magic_areas_state_family_room",
        AreaState.AREA_STATE_OCCUPIED,
        {"presence_sensors": ["binary_sensor.family_motion"]},
    )
    hass.states.async_set(
        "sensor.simply_magic_areas_lighting_profile_family_room",
        LightingProfile.STANDARD,
    )
    hass.states.async_set("light.room_light_1", STATE_ON, {ATTR_BRIGHTNESS: 255})
    hass.states.async_set("light.room_light_2", STATE_OFF)

    lg = AreaLightGroup(area, ["light.room_light_1", "light.room_light_2"])
    lg.hass = hass
    lg._attr_name = "Family Room Lights"
    lg.entity_id = "light.simply_magic_areas_light_family_room"
    lg.schedule_update_ha_state = MagicMock()
    lg.async_update_group_state = MagicMock()
    area._light_group = lg

    sys_sw = AreaSystemControlSwitch(area)
    sys_sw.hass = hass
    sys_sw.entity_id = "switch.simply_magic_areas_system_control_family_room"
    sys_sw.schedule_update_ha_state = MagicMock()
    area._system_control_switch = sys_sw

    def _set_sys_control(enabled: bool) -> None:
        area.system_control_enabled = enabled
        if not enabled:
            lg.stop_all_active_control()
            area.state = AreaState.AREA_STATE_MANUAL

    area.set_system_control.side_effect = _set_sys_control

    on_calls = async_mock_service(hass, LIGHT_DOMAIN, SERVICE_TURN_ON)
    off_calls = async_mock_service(hass, LIGHT_DOMAIN, "turn_off")

    # 1. Verify single-flight command coalescing & deduplication:
    #    Rapid back-to-back commands before the event loop flushes must cancel superseded
    #    tasks rather than stacking up a queue of changes.
    lg._dispatch_light_command(
        SERVICE_TURN_ON,
        {ATTR_ENTITY_ID: lg.entity_id, ATTR_BRIGHTNESS: 255},
    )
    first_task = lg._active_service_task
    assert first_task is not None and not first_task.done()

    # Duplicate command while in flight is ignored (same task stays active)
    lg._dispatch_light_command(
        SERVICE_TURN_ON,
        {ATTR_ENTITY_ID: lg.entity_id, ATTR_BRIGHTNESS: 255},
    )
    assert lg._active_service_task is first_task

    # Superseding command (dim to 76) cancels the first task before it can execute
    lg._dispatch_light_command(
        SERVICE_TURN_ON,
        {ATTR_ENTITY_ID: lg.entity_id, ATTR_BRIGHTNESS: 76},
    )
    second_task = lg._active_service_task
    assert second_task is not first_task
    await hass.async_block_till_done()
    assert first_task.cancelled()
    assert len(on_calls) == 1
    assert on_calls[-1].data[ATTR_BRIGHTNESS] == 76
    on_calls.clear()

    # 2. Queue a command and arm retry/settle timers, then immediately turn OFF system_control:
    #    The queued command task and all timers must be cancelled before executing!
    lg._dispatch_light_command(
        SERVICE_TURN_ON,
        {ATTR_ENTITY_ID: lg.entity_id, ATTR_BRIGHTNESS: 200},
    )
    queued_task = lg._active_service_task
    assert queued_task is not None and not queued_task.done()

    lg._schedule_actuator_retry(STATE_ON, 255)
    lg._schedule_light_settle("light.room_light_1")
    assert lg._retry_timer_cb is not None
    assert lg._settle_timer_cb is not None

    # Turn OFF system control switch
    await sys_sw.async_turn_off()
    await hass.async_block_till_done()

    # Queued task and timers must be immediately cancelled (0 service calls executed!)
    assert queued_task.cancelled()
    assert lg._active_service_task is None
    assert len(on_calls) == 0
    assert lg._retry_timer_cb is None
    assert lg._settle_timer_cb is None
    assert area.system_control_enabled is False
    assert area.state == AreaState.AREA_STATE_MANUAL

    # Member light state changes, group brightness changes, profile changes, and area state changes
    # must NOT issue any light commands while system control is OFF
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.room_light_1",
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 255}
                ),
                "new_state": MagicMock(state=STATE_OFF, attributes={}),
            }
        )
    )
    lg._update_group_state(
        MagicMock(
            data={
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 255}
                ),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 120}
                ),
            }
        )
    )
    lg._profile_change(
        MagicMock(
            data={
                "old_state": MagicMock(state=LightingProfile.STANDARD),
                "new_state": MagicMock(state=LightingProfile.SLEEP),
            }
        )
    )
    lg._execute_actuator_retry()
    lg._flush_settled_room_lights()
    await hass.async_block_till_done()

    assert len(on_calls) == 0
    assert len(off_calls) == 0

    # Verify AreaLightingProfileSensor and AreaFanGroup also do nothing automatically while system_control is OFF
    from custom_components.simply_magic_areas.base.area_lighting_profile_sensor import (
        AreaLightingProfileSensor,
    )
    from custom_components.simply_magic_areas.fan import AreaFanGroup

    ps = AreaLightingProfileSensor(area)
    ps.hass = hass
    ps.entity_id = "sensor.simply_magic_areas_lighting_profile_family_room"
    ps.schedule_update_ha_state = MagicMock()
    ps._attr_native_value = LightingProfile.STANDARD
    ps._context_state_change(
        MagicMock(
            data={
                "entity_id": "sun.sun",
                "old_state": MagicMock(state="above_horizon"),
                "new_state": MagicMock(
                    state="below_horizon", attributes={"local_hour": 23}
                ),
            }
        )
    )
    assert ps._attr_native_value == LightingProfile.STANDARD

    fan_on_calls = async_mock_service(hass, "fan", SERVICE_TURN_ON)
    fg = AreaFanGroup(area, ["fan.family_fan"])
    fg.hass = hass
    fg.entity_id = "fan.simply_magic_areas_fan_family_room"
    fg.schedule_update_ha_state = MagicMock()
    fg._start_watchdog_timer()
    assert fg._watchdog_unsub is not None
    fg._humidity_fan_control()
    assert fg._watchdog_unsub is None
    assert len(fan_on_calls) == 0


async def test_bedroom_meta_area_child_areas_config_flow_only_magic_area_devices(
    hass: HomeAssistant,
) -> None:
    """Test that Bedroom Meta-Area child_areas config flow only allows other Simply Magic Area devices."""
    import pytest
    from homeassistant.data_entry_flow import FlowResultType, InvalidData
    from homeassistant.helpers.area_registry import async_get as async_get_ar
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.simply_magic_areas.base.magic import MagicArea, MagicMetaArea
    from custom_components.simply_magic_areas.const import (
        AREA_TYPE_BEDROOM,
        AREA_TYPE_INTERIOR,
        AREA_TYPE_META,
        CONF_CHILD_AREAS,
        CONF_ID,
        CONF_NAME,
        CONF_TYPE,
        DATA_AREA_OBJECT,
        DOMAIN,
        META_AREA_BEDROOMS,
        META_AREA_INTERIOR,
        MODULE_DATA,
    )

    # Create raw Home Assistant areas including an unconfigured 'attic' area
    ar = async_get_ar(hass)
    ar.async_get_or_create("Master Bedroom")
    ar.async_get_or_create("Master Ensuite")
    ar.async_get_or_create("Kitchen")
    ar.async_get_or_create("Attic")  # NOT configured as a Simply Magic Area device

    def _make_magic_area(name: str, slug: str, area_type: str) -> MagicArea:
        a = MagicArea.__new__(MagicArea)
        a.hass = hass
        a.name = name
        a.slug = slug
        a.id = slug
        a.state = AreaState.AREA_STATE_CLEAR
        a.config = {CONF_NAME: name, CONF_ID: slug, CONF_TYPE: area_type}
        a.entities = {}
        a.initialized = True
        return a

    master_bedroom = _make_magic_area(
        "Master Bedroom", "master_bedroom", AREA_TYPE_BEDROOM
    )
    master_ensuite = _make_magic_area(
        "Master Ensuite", "master_ensuite", AREA_TYPE_INTERIOR
    )
    kitchen = _make_magic_area("Kitchen", "kitchen", AREA_TYPE_INTERIOR)

    interior_meta = MagicMetaArea.__new__(MagicMetaArea)
    interior_meta.hass = hass
    interior_meta.name = META_AREA_INTERIOR
    interior_meta.slug = "interior"
    interior_meta.id = "interior"
    interior_meta.state = AreaState.AREA_STATE_CLEAR
    interior_meta.config = {
        CONF_NAME: META_AREA_INTERIOR,
        CONF_ID: "interior",
        CONF_TYPE: AREA_TYPE_META,
    }
    interior_meta.entities = {}
    interior_meta.initialized = True

    bedrooms_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: META_AREA_BEDROOMS,
            CONF_ID: "bedrooms",
            CONF_TYPE: AREA_TYPE_META,
        },
        entry_id="entry_bedrooms_meta",
    )
    bedrooms_entry.add_to_hass(hass)

    bedrooms_meta = MagicMetaArea.__new__(MagicMetaArea)
    bedrooms_meta.hass = hass
    bedrooms_meta.name = META_AREA_BEDROOMS
    bedrooms_meta.slug = "bedrooms"
    bedrooms_meta.id = "bedrooms"
    bedrooms_meta.hass_config = bedrooms_entry
    bedrooms_meta.state = AreaState.AREA_STATE_CLEAR
    bedrooms_meta.config = {
        CONF_NAME: META_AREA_BEDROOMS,
        CONF_ID: "bedrooms",
        CONF_TYPE: AREA_TYPE_META,
    }
    bedrooms_meta.entities = {}
    bedrooms_meta.initialized = True

    hass.data[MODULE_DATA] = {
        "entry_master_bedroom": {DATA_AREA_OBJECT: master_bedroom},
        "entry_master_ensuite": {DATA_AREA_OBJECT: master_ensuite},
        "entry_kitchen": {DATA_AREA_OBJECT: kitchen},
        "entry_interior_meta": {DATA_AREA_OBJECT: interior_meta},
        bedrooms_entry.entry_id: {DATA_AREA_OBJECT: bedrooms_meta},
    }

    # 1. Verify get_other_magic_area_devices only returns other non-meta Simply Magic Area devices
    other_devices = bedrooms_meta.get_other_magic_area_devices()
    other_slugs = [d["slug"] for d in other_devices]
    assert set(other_slugs) == {"master_bedroom", "master_ensuite", "kitchen"}
    assert "attic" not in other_slugs
    assert "interior" not in other_slugs
    assert "bedrooms" not in other_slugs

    # 2. Open OptionsFlow on the Bedrooms Meta-Area
    result = await hass.config_entries.options.async_init(bedrooms_entry.entry_id)
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "area_config"

    # Rejects an area ('attic') that is not a Simply Magic Area device at schema validation
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={CONF_CHILD_AREAS: ["master_bedroom", "attic"]},
        )

    # Accepts valid Simply Magic Area devices ('master_bedroom', 'master_ensuite')
    good_result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={CONF_CHILD_AREAS: ["master_bedroom", "master_ensuite"]},
    )
    assert good_result["type"] == FlowResultType.FORM
    assert good_result["step_id"] == "select_features"

    final_result = await hass.config_entries.options.async_configure(
        good_result["flow_id"],
        user_input={},
    )
    assert final_result["type"] == FlowResultType.CREATE_ENTRY
    assert final_result["data"][CONF_CHILD_AREAS] == [
        "master_bedroom",
        "master_ensuite",
    ]

    # Verify get_child_areas strictly filters to configured Simply Magic Area devices
    bedrooms_meta.config[CONF_CHILD_AREAS] = [
        "master_bedroom",
        "master_ensuite",
        "attic",
    ]
    assert bedrooms_meta.get_child_areas() == ["master_bedroom", "master_ensuite"]


async def test_no_lux_sensor_full_or_sleep_dim_top_level_sleep_nested_meta_and_30s_lux_settle(
    hass: HomeAssistant,
) -> None:
    """Test no-lux-sensor full/sleep brightness, top-level sleep switch rules, nested meta-areas in Interior, multi-day daylight learning, and 30s settled lux gain recalculation."""
    from unittest.mock import MagicMock

    from custom_components.simply_magic_areas.base.area_lighting_profile_sensor import (
        AreaLightingProfileSensor,
    )
    from custom_components.simply_magic_areas.base.magic import (
        MagicArea,
        MagicMetaArea,
        StateConfigData,
    )
    from custom_components.simply_magic_areas.const import (
        AREA_TYPE_BEDROOM,
        AREA_TYPE_INTERIOR,
        AREA_TYPE_META,
        ATTR_LUX_PER_DIM_PCT,
        CONF_CHILD_AREAS,
        CONF_ID,
        CONF_LEARN_DAYLIGHT_LUX,
        CONF_NAME,
        CONF_TYPE,
        DATA_AREA_OBJECT,
        META_AREA_BEDROOMS,
        META_AREA_INTERIOR,
        MODULE_DATA,
        OPTIONS_AREA,
        OPTIONS_AREA_META,
    )
    from custom_components.simply_magic_areas.switch import (
        async_setup_entry as switch_setup_entry,
    )

    # 1. Verify sleep_entity is removed from OPTIONS_AREA and OPTIONS_AREA_META
    option_keys = [opt[0] for opt in OPTIONS_AREA] + [
        opt[0] for opt in OPTIONS_AREA_META
    ]
    assert "sleep_entity" not in option_keys

    # 2. Setup areas:
    # - Master Bedroom & Master Ensuite inside Bedrooms Meta-Area
    # - Kitchen inside Interior Meta-Area (and Bedrooms Meta-Area added inside Interior Meta-Area!)
    # - Standalone Shed NOT inside any Meta-Area collection
    def _make_area(
        name: str,
        slug: str,
        area_type: str,
        is_meta: bool = False,
        extra_conf: dict | None = None,
    ) -> MagicArea:
        cls = MagicMetaArea if is_meta else MagicArea
        a = cls.__new__(cls)
        a.hass = hass
        a.name = name
        a.slug = slug
        a.id = slug
        a.state = AreaState.AREA_STATE_OCCUPIED
        a.lighting_profile = LightingProfile.STANDARD
        a.sleep_mode_enabled = False
        a.system_control_enabled = True
        a.config = {
            CONF_NAME: name,
            CONF_ID: slug,
            CONF_TYPE: area_type,
            **(extra_conf or {}),
        }
        a.entities = {
            LIGHT_DOMAIN: [{ATTR_ENTITY_ID: f"light.{slug}_light"}],
        }
        a._state_config = {}
        a.initialized = True
        return a

    master_bedroom = _make_area(
        "Master Bedroom", "master_bedroom", AREA_TYPE_BEDROOM
    )
    master_ensuite = _make_area(
        "Master Ensuite", "master_ensuite", AREA_TYPE_INTERIOR
    )
    kitchen = _make_area(
        "Kitchen",
        "kitchen",
        AREA_TYPE_INTERIOR,
        extra_conf={CONF_LEARN_DAYLIGHT_LUX: True},
    )
    standalone_studio = _make_area(
        "Detached Studio", "detached_studio", AREA_TYPE_INTERIOR
    )
    bedrooms_meta = _make_area(
        META_AREA_BEDROOMS,
        "bedrooms",
        AREA_TYPE_META,
        is_meta=True,
        extra_conf={CONF_CHILD_AREAS: ["master_bedroom", "master_ensuite"]},
    )
    interior_meta = _make_area(
        META_AREA_INTERIOR,
        "interior",
        AREA_TYPE_META,
        is_meta=True,
        extra_conf={CONF_CHILD_AREAS: ["kitchen", "bedrooms"]},
    )

    hass.data[MODULE_DATA] = {
        "e_mb": {DATA_AREA_OBJECT: master_bedroom},
        "e_me": {DATA_AREA_OBJECT: master_ensuite},
        "e_kit": {DATA_AREA_OBJECT: kitchen},
        "e_studio": {DATA_AREA_OBJECT: standalone_studio},
        "e_bed_meta": {DATA_AREA_OBJECT: bedrooms_meta},
        "e_int_meta": {DATA_AREA_OBJECT: interior_meta},
    }

    # 3. Verify Interior Meta-Area allows Bedrooms Meta-Area in child_areas and expands all its elements!
    int_other_slugs = [d["slug"] for d in interior_meta.get_other_magic_area_devices()]
    assert "bedrooms" in int_other_slugs
    assert set(interior_meta.get_child_areas()) == {
        "kitchen",
        "master_bedroom",
        "master_ensuite",
    }
    await interior_meta._load_entities()
    loaded_lights = [
        e[ATTR_ENTITY_ID] for e in interior_meta.entities.get(LIGHT_DOMAIN, [])
    ]
    assert set(loaded_lights) == {
        "light.kitchen_light",
        "light.master_bedroom_light",
        "light.master_ensuite_light",
    }

    # 4. Verify top-level sleep switch rules:
    # - Meta-Areas (bedrooms_meta, interior_meta) have their own sleep control
    # - Rooms inside a meta collection (master_bedroom, master_ensuite, kitchen) do NOT have their own sleep switch
    # - Standalone rooms not in any meta collection (standalone_studio, since interior_meta has explicit child_areas=["kitchen", "bedrooms"]) DO have their own sleep switch
    assert bedrooms_meta.is_top_level_sleep_target() is True
    assert interior_meta.is_top_level_sleep_target() is True
    assert master_bedroom.is_top_level_sleep_target() is False
    assert master_bedroom.get_parent_sleep_meta_area() is bedrooms_meta
    assert master_ensuite.is_top_level_sleep_target() is False
    assert master_ensuite.get_parent_sleep_meta_area() is bedrooms_meta
    assert kitchen.is_top_level_sleep_target() is False
    assert kitchen.get_parent_sleep_meta_area() is interior_meta
    assert standalone_studio.is_top_level_sleep_target() is True
    assert standalone_studio.get_parent_sleep_meta_area() is None

    added_mb_switches: list = []
    await switch_setup_entry(
        hass,
        MagicMock(entry_id="e_mb"),
        lambda ents: added_mb_switches.extend(ents),
    )
    assert len(added_mb_switches) == 1  # Only SystemControlSwitch, no SleepModeSwitch!

    added_bed_meta_switches: list = []
    await switch_setup_entry(
        hass,
        MagicMock(entry_id="e_bed_meta"),
        lambda ents: added_bed_meta_switches.extend(ents),
    )
    assert len(added_bed_meta_switches) == 2  # Both SystemControlSwitch and SleepModeSwitch!

    added_studio_switches: list = []
    await switch_setup_entry(
        hass,
        MagicMock(entry_id="e_studio"),
        lambda ents: added_studio_switches.extend(ents),
    )
    assert len(added_studio_switches) == 2  # Standalone room gets its own SleepModeSwitch!

    # 5. Room with NO lux sensor (standalone_studio) turns lights on FULL (255) when awake, or DIMMED (30% -> 76) when in sleep mode
    turn_on_calls = async_mock_service(hass, LIGHT_DOMAIN, SERVICE_TURN_ON)
    hass.states.async_set("sun.sun", "above_horizon", {"elevation": 35.0})
    hass.states.async_set("light.detached_studio_light", STATE_OFF)

    occ_conf = StateConfigData(
        name="occupied",
        entity=None,
        entity_state_on=STATE_ON,
        dim_level=100,
        for_state=AreaState.AREA_STATE_OCCUPIED,
        icon="mdi:lightbulb",
        control_entity="switch.simply_magic_areas_light_control_detached_studio",
        lights=["light.detached_studio_light"],
    )
    sleep_conf = StateConfigData(
        name="sleep",
        entity=None,
        entity_state_on=STATE_ON,
        dim_level=30,
        for_state=AreaState.AREA_STATE_SLEEP,
        icon="mdi:sleep",
        control_entity="switch.simply_magic_areas_light_control_detached_studio",
        lights=["light.detached_studio_light"],
    )
    standalone_studio._state_config = {
        AreaState.AREA_STATE_OCCUPIED: occ_conf,
        LightingProfile.STANDARD: occ_conf,
        AreaState.AREA_STATE_SLEEP: sleep_conf,
        LightingProfile.SLEEP: sleep_conf,
    }

    studio_lg = AreaLightGroup(standalone_studio, ["light.detached_studio_light"])
    studio_lg.hass = hass
    studio_lg._attr_name = "Detached Studio Lights"
    studio_lg.entity_id = "light.simply_magic_areas_light_detached_studio"
    studio_lg.schedule_update_ha_state = MagicMock()
    studio_lg.async_update_group_state = MagicMock()
    # Even if ML learner had previously learned a low sample, no-lux room must turn on FULL (255)!
    studio_lg._lighting_learner._sample_count = 10
    studio_lg._lighting_learner._weights = [38.0, 0.0, 0.0, 0.0]

    studio_lg._turn_on_light(occ_conf, force=True)
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == 255

    turn_on_calls.clear()
    standalone_studio.lighting_profile = LightingProfile.SLEEP
    studio_lg._turn_on_light(sleep_conf, force=True)
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == int(30 * 255 / 100)
    studio_lg.stop_all_active_control()

    # 6. Multi-day historical daylight learning + 30-second settled lux-per-dim gain tracking & single-shot recalculation
    kitchen.entities[SENSOR_DOMAIN] = [
        {
            ATTR_ENTITY_ID: "sensor.kitchen_lux",
            "device_class": "illuminance",
            "unit_of_measurement": "lx",
        }
    ]
    ps_kit = AreaLightingProfileSensor(kitchen)
    ps_kit.hass = hass
    ps_kit.entity_id = "sensor.simply_magic_areas_lighting_profile_kitchen"
    ps_kit.schedule_update_ha_state = MagicMock()

    # Record multi-day history (10 days of ~300 lx sunny peaks, and 1 cloudy day of 90 lx)
    for d in range(1, 10):
        ps_kit.record_daily_daylight_sample(f"2026-11-{d:02d}", 300.0)
    ps_kit.record_daily_daylight_sample("2026-11-10", 90.0)
    # Multi-day target stays at 300.0 lx despite the single cloudy day!
    assert kitchen.historical_daylight_lux == 300.0

    # Now during the day, ambient lux in Kitchen is 100 lx (needs +200 lx to reach 300 lx full daylight)
    hass.states.async_set(
        "sensor.kitchen_lux",
        "100",
        {"device_class": "illuminance", "unit_of_measurement": "lx"},
    )
    hass.states.async_set("light.kitchen_light", STATE_OFF)
    kit_occ_conf = StateConfigData(
        name="occupied",
        entity=None,
        entity_state_on=STATE_ON,
        dim_level=100,
        for_state=AreaState.AREA_STATE_OCCUPIED,
        icon="mdi:lightbulb",
        control_entity="switch.simply_magic_areas_light_control_kitchen",
        lights=["light.kitchen_light"],
    )
    kitchen._state_config = {
        AreaState.AREA_STATE_OCCUPIED: kit_occ_conf,
        LightingProfile.STANDARD: kit_occ_conf,
    }

    kit_lg = AreaLightGroup(kitchen, ["light.kitchen_light"])
    kit_lg.hass = hass
    kit_lg._attr_name = "Kitchen Lights"
    kit_lg.entity_id = "light.simply_magic_areas_light_kitchen"
    kit_lg.schedule_update_ha_state = MagicMock()
    kit_lg.async_update_group_state = MagicMock()

    turn_on_calls.clear()
    kit_lg._turn_on_light(kit_occ_conf, force=True)
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 1
    initial_brightness = turn_on_calls[-1].data[ATTR_BRIGHTNESS]
    initial_dim_pct = round(initial_brightness * 100.0 / 255.0, 1)
    assert kit_lg._lux_settle_timer_cb is not None

    # Simulate light turning on at initial_brightness and after 30 seconds the lux sensor settles at 220 lx
    # (Suppose each 1% of dim adds 2.5 lx: +initial_dim_pct% added +120 lx, so settled_lux = 220 lx, still 80 lx short of 300 lx)
    hass.states.async_set(
        "light.kitchen_light", STATE_ON, {ATTR_BRIGHTNESS: initial_brightness}
    )
    settled_lux = 100.0 + initial_dim_pct * 2.5
    hass.states.async_set(
        "sensor.kitchen_lux",
        str(round(settled_lux, 1)),
        {"device_class": "illuminance", "unit_of_measurement": "lx"},
    )

    turn_on_calls.clear()
    kit_lg._lux_settle_timer_expired()
    await hass.async_block_till_done()

    # Learned gain should be 2.5 lx/%!
    assert kit_lg._lighting_learner.lux_per_dim_pct == 2.5
    assert kit_lg.extra_state_attributes[ATTR_LUX_PER_DIM_PCT] == 2.5
    # With initial_dim_pct = 69% and target = 80% (+11% needed, within 10%+3% snap window),
    # it steps smoothly to 80% (brightness 204) and saves the worked-out 80% dim level!
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == round(80 * 255 / 100)
    # Worked-out dim level is now saved and no further settle timer is scheduled!
    assert kit_lg._lux_settle_timer_cb is None
    assert kit_lg._lighting_learner.has_saved_dim_level_for_lux(100.0) is True
    assert (
        kit_lg._lighting_learner.get_saved_dim_level(
            ambient_lux=100.0, target_daylight_lux=300.0
        )
        == 80
    )

    # Next time the Kitchen light turns on at ~100 lx ambient, it immediately uses the saved 80% dim level
    # and does NOT schedule any settle/search timer!
    kit_lg.stop_all_active_control()
    kit_lg._attr_is_on = False
    hass.states.async_set("light.kitchen_light", STATE_OFF)
    hass.states.async_set(
        "sensor.kitchen_lux",
        "102",
        {"device_class": "illuminance", "unit_of_measurement": "lx"},
    )
    turn_on_calls.clear()
    kit_lg._turn_on_light(kit_occ_conf, force=True)
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == round(80 * 255 / 100)
    assert kit_lg._lux_settle_timer_cb is None

    # Next time the light turns on from OFF at a new ambient lux (150 lx, target = 300 lx):
    # Using learned gain 2.5 lx/%, it needs (300 - 150) / 2.5 = 60% dim (brightness 153) immediately on the first command!
    kit_lg.stop_all_active_control()
    kit_lg._attr_is_on = False
    hass.states.async_set("light.kitchen_light", STATE_OFF)
    hass.states.async_set(
        "sensor.kitchen_lux",
        "150",
        {"device_class": "illuminance", "unit_of_measurement": "lx"},
    )
    turn_on_calls.clear()
    kit_lg._turn_on_light(kit_occ_conf, force=True)
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == round(60 * 255 / 100)

    # Also test a large difference (e.g. light turns on at 30% in a room needing 75% to reach 300 lx):
    # It must step slowly at most 10% every 30s (30% -> 40% -> 50% -> 60% -> 70% -> 75%) and save 75%!
    kit_lg._schedule_lux_settle_check(
        pre_lux=75.0,
        pre_dim_pct=0.0,
        commanded_dim_pct=30.0,
        target_daylight_lux=300.0,
        ambient_lux=75.0,
        reset_steps=True,
    )
    for expected_pct in (40, 50, 60, 70, 75):
        cur_pct = kit_lg._lux_settle_commanded_dim_pct
        hass.states.async_set(
            "light.kitchen_light",
            STATE_ON,
            {ATTR_BRIGHTNESS: round(cur_pct * 255 / 100)},
        )
        hass.states.async_set(
            "sensor.kitchen_lux",
            str(round(75.0 + cur_pct * 3.0, 1)),
            {"device_class": "illuminance", "unit_of_measurement": "lx"},
        )
        turn_on_calls.clear()
        kit_lg._lux_settle_timer_expired()
        await hass.async_block_till_done()
        assert len(turn_on_calls) == 1
        assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == round(
            expected_pct * 255 / 100
        )
    assert kit_lg._lux_settle_timer_cb is None
    assert kit_lg._lighting_learner.has_saved_dim_level_for_lux(75.0) is True
    assert (
        kit_lg._lighting_learner.get_saved_dim_level(
            ambient_lux=75.0, target_daylight_lux=300.0
        )
        == 75
    )
    kit_lg.stop_all_active_control()


async def test_manual_dim_via_switch_or_ui_holds_until_sleep_wake_or_turn_off(
    hass: HomeAssistant,
) -> None:
    """Test that manually adjusting dim level via switch or UI holds until going into sleep mode, out of sleep mode, or turning off completely."""
    from unittest.mock import MagicMock

    from custom_components.simply_magic_areas.base.magic import (
        MagicArea,
        StateConfigData,
    )
    from custom_components.simply_magic_areas.const import (
        AREA_TYPE_INTERIOR,
        CONF_ID,
        CONF_NAME,
        CONF_TYPE,
    )

    turn_on_calls = async_mock_service(hass, LIGHT_DOMAIN, SERVICE_TURN_ON)
    turn_off_calls = async_mock_service(hass, LIGHT_DOMAIN, "turn_off")

    area = MagicArea.__new__(MagicArea)
    area.hass = hass
    area.name = "Study"
    area.slug = "study"
    area.id = "study"
    area.state = AreaState.AREA_STATE_OCCUPIED
    area.lighting_profile = LightingProfile.STANDARD
    area.sleep_mode_enabled = False
    area.system_control_enabled = True
    area.config = {
        CONF_NAME: "Study",
        CONF_ID: "study",
        CONF_TYPE: AREA_TYPE_INTERIOR,
    }
    area.entities = {
        LIGHT_DOMAIN: [
            {ATTR_ENTITY_ID: "light.study_1"},
            {ATTR_ENTITY_ID: "light.study_2"},
        ],
        BINARY_SENSOR_DOMAIN: [
            {ATTR_ENTITY_ID: "binary_sensor.study_motion", "device_class": "motion"}
        ],
    }
    occ_conf = StateConfigData(
        name="occupied",
        entity=None,
        entity_state_on=STATE_ON,
        dim_level=100,
        for_state=AreaState.AREA_STATE_OCCUPIED,
        icon="mdi:lightbulb",
        control_entity="switch.simply_magic_areas_light_control_study",
        lights=["light.study_1", "light.study_2"],
    )
    sleep_conf = StateConfigData(
        name="sleep",
        entity=None,
        entity_state_on=STATE_ON,
        dim_level=30,
        for_state=AreaState.AREA_STATE_SLEEP,
        icon="mdi:sleep",
        control_entity="switch.simply_magic_areas_light_control_study",
        lights=["light.study_1", "light.study_2"],
    )
    area._state_config = {
        AreaState.AREA_STATE_OCCUPIED: occ_conf,
        LightingProfile.STANDARD: occ_conf,
        AreaState.AREA_STATE_SLEEP: sleep_conf,
        LightingProfile.SLEEP: sleep_conf,
    }
    area.initialized = True

    hass.states.async_set("light.study_1", STATE_ON, {ATTR_BRIGHTNESS: 255})
    hass.states.async_set("light.study_2", STATE_ON, {ATTR_BRIGHTNESS: 255})

    lg = AreaLightGroup(area, ["light.study_1", "light.study_2"])
    lg.hass = hass
    lg._attr_name = "Study Lights"
    lg.entity_id = "light.simply_magic_areas_light_study"
    lg.schedule_update_ha_state = MagicMock()
    lg.async_update_group_state = MagicMock()
    lg._attr_is_on = True
    lg._expected_state = STATE_ON
    lg._expected_brightness = 255

    # 1. User adjusts dim level via UI control (async_turn_on with brightness=110)
    await lg.async_turn_on(brightness=110)
    await hass.async_block_till_done()
    assert lg._manual_brightness_override is True
    assert lg._is_controlled_by_this_entity() is False
    assert lg._expected_brightness == 110
    hass.states.async_set("light.study_1", STATE_ON, {ATTR_BRIGHTNESS: 110})
    hass.states.async_set("light.study_2", STATE_ON, {ATTR_BRIGHTNESS: 110})

    # 2. Area transitions OCCUPIED -> EXTENDED -> OCCUPIED while light is ON:
    #    Manual dim level (110) must be held!
    turn_on_calls.clear()
    area.state = AreaState.AREA_STATE_EXTENDED
    lg._area_state_change(
        MagicMock(
            event_type="state_changed",
            data={
                "old_state": MagicMock(state=AreaState.AREA_STATE_OCCUPIED),
                "new_state": MagicMock(state=AreaState.AREA_STATE_EXTENDED),
            },
        )
    )
    area.state = AreaState.AREA_STATE_OCCUPIED
    lg._area_state_change(
        MagicMock(
            event_type="state_changed",
            data={
                "old_state": MagicMock(state=AreaState.AREA_STATE_EXTENDED),
                "new_state": MagicMock(state=AreaState.AREA_STATE_OCCUPIED),
            },
        )
    )
    # Non-sleep profile change (STANDARD -> BRIGHT -> STANDARD) also holds manual dim level
    area.lighting_profile = LightingProfile.BRIGHT
    lg._profile_change(
        MagicMock(
            data={
                "old_state": MagicMock(state=LightingProfile.STANDARD),
                "new_state": MagicMock(state=LightingProfile.BRIGHT),
            }
        )
    )
    area.lighting_profile = LightingProfile.STANDARD
    lg._profile_change(
        MagicMock(
            data={
                "old_state": MagicMock(state=LightingProfile.BRIGHT),
                "new_state": MagicMock(state=LightingProfile.STANDARD),
            }
        )
    )
    await hass.async_block_till_done()
    assert len(turn_on_calls) == 0
    assert lg._manual_brightness_override is True
    assert lg._expected_brightness == 110

    # 3. Area goes INTO sleep mode -> manual dim hold ends and light dims to sleep level (30% -> 76)
    turn_on_calls.clear()
    area.lighting_profile = LightingProfile.SLEEP
    lg._profile_change(
        MagicMock(
            data={
                "old_state": MagicMock(state=LightingProfile.STANDARD),
                "new_state": MagicMock(state=LightingProfile.SLEEP),
            }
        )
    )
    await hass.async_block_till_done()
    assert lg._manual_brightness_override is False
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == int(30 * 255 / 100)
    hass.states.async_set("light.study_1", STATE_ON, {ATTR_BRIGHTNESS: 76})
    hass.states.async_set("light.study_2", STATE_ON, {ATTR_BRIGHTNESS: 76})

    # 4. User manually adjusts dim level via wall switch while in sleep mode (to 40) -> holds until leaving sleep mode!
    turn_on_calls.clear()
    hass.states.async_set("light.study_1", STATE_ON, {ATTR_BRIGHTNESS: 40})
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.study_1",
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 76}
                ),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 40}
                ),
            }
        )
    )
    await hass.async_block_till_done()
    assert lg._manual_brightness_override is True
    assert lg._expected_brightness == 40
    hass.states.async_set("light.study_2", STATE_ON, {ATTR_BRIGHTNESS: 40})

    # Area goes OUT OF sleep mode (SLEEP -> STANDARD) -> manual dim hold ends and light updates to standard (255)!
    turn_on_calls.clear()
    area.lighting_profile = LightingProfile.STANDARD
    lg._profile_change(
        MagicMock(
            data={
                "old_state": MagicMock(state=LightingProfile.SLEEP),
                "new_state": MagicMock(state=LightingProfile.STANDARD),
            }
        )
    )
    await hass.async_block_till_done()
    assert lg._manual_brightness_override is False
    assert len(turn_on_calls) == 1
    assert turn_on_calls[-1].data[ATTR_BRIGHTNESS] == 255
    hass.states.async_set("light.study_1", STATE_ON, {ATTR_BRIGHTNESS: 255})
    hass.states.async_set("light.study_2", STATE_ON, {ATTR_BRIGHTNESS: 255})

    # 5. User manually dims via switch to 130, then light turns OFF completely when area clears -> manual dim hold is cleared
    hass.states.async_set("light.study_1", STATE_ON, {ATTR_BRIGHTNESS: 130})
    lg._member_light_state_change(
        MagicMock(
            data={
                "entity_id": "light.study_1",
                "old_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 255}
                ),
                "new_state": MagicMock(
                    state=STATE_ON, attributes={ATTR_BRIGHTNESS: 130}
                ),
            }
        )
    )
    await hass.async_block_till_done()
    assert lg._manual_brightness_override is True

    area.state = AreaState.AREA_STATE_CLEAR
    lg._area_state_change(
        MagicMock(
            event_type="state_changed",
            data={
                "old_state": MagicMock(state=AreaState.AREA_STATE_OCCUPIED),
                "new_state": MagicMock(state=AreaState.AREA_STATE_CLEAR),
            },
        )
    )
    await hass.async_block_till_done()
    assert len(turn_off_calls) >= 1
    assert lg._manual_brightness_override is False
    assert lg._is_controlled_by_this_entity() is True
    lg.stop_all_active_control()


async def test_pool_room_without_lux_sensor_never_dims_and_returns_to_100_on_morning_turn_on(
    hass: HomeAssistant,
) -> None:
    """Test that a room without a light sensor (Pool Room) never goes 100% -> 30% -> 100% when turned on in the morning after overnight sleep."""
    from unittest.mock import MagicMock, patch

    from custom_components.simply_magic_areas.base.area_lighting_profile_sensor import (
        AreaLightingProfileSensor,
    )
    from custom_components.simply_magic_areas.base.magic import (
        MagicArea,
        StateConfigData,
    )
    from custom_components.simply_magic_areas.const import (
        AREA_TYPE_INTERIOR,
        CONF_ID,
        CONF_NAME,
        CONF_TYPE,
    )

    turn_on_calls = async_mock_service(hass, LIGHT_DOMAIN, SERVICE_TURN_ON)

    pool_room = MagicArea.__new__(MagicArea)
    pool_room.hass = hass
    pool_room.name = "Pool Room"
    pool_room.slug = "pool_room"
    pool_room.id = "pool_room"
    pool_room.state = AreaState.AREA_STATE_OCCUPIED
    # Simulate stale overnight sleep profile because no sensor in Pool Room fired since sunrise
    pool_room.lighting_profile = LightingProfile.SLEEP
    pool_room.sleep_mode_enabled = False
    pool_room.system_control_enabled = True
    pool_room.config = {
        CONF_NAME: "Pool Room",
        CONF_ID: "pool_room",
        CONF_TYPE: AREA_TYPE_INTERIOR,
    }
    pool_room.entities = {
        LIGHT_DOMAIN: [
            {ATTR_ENTITY_ID: "light.pool_room_1"},
            {ATTR_ENTITY_ID: "light.pool_room_2"},
        ],
    }
    occ_conf = StateConfigData(
        name="occupied",
        entity=None,
        entity_state_on=STATE_ON,
        dim_level=100,
        for_state=AreaState.AREA_STATE_OCCUPIED,
        icon="mdi:lightbulb",
        control_entity="switch.simply_magic_areas_light_control_pool_room",
        lights=["light.pool_room_1", "light.pool_room_2"],
    )
    sleep_conf = StateConfigData(
        name="sleep",
        entity=None,
        entity_state_on=STATE_ON,
        dim_level=30,
        for_state=AreaState.AREA_STATE_SLEEP,
        icon="mdi:sleep",
        control_entity="switch.simply_magic_areas_light_control_pool_room",
        lights=["light.pool_room_1", "light.pool_room_2"],
    )
    pool_room._state_config = {
        AreaState.AREA_STATE_OCCUPIED: occ_conf,
        LightingProfile.STANDARD: occ_conf,
        AreaState.AREA_STATE_SLEEP: sleep_conf,
        LightingProfile.SLEEP: sleep_conf,
    }
    pool_room.initialized = True

    ps = AreaLightingProfileSensor(pool_room)
    ps.hass = hass
    ps.entity_id = "sensor.simply_magic_areas_lighting_profile_pool_room"
    ps.schedule_update_ha_state = MagicMock()
    hass.states.async_set(
        "sensor.simply_magic_areas_lighting_profile_pool_room", LightingProfile.SLEEP
    )

    hass.states.async_set("light.pool_room_1", STATE_OFF)
    hass.states.async_set("light.pool_room_2", STATE_OFF)

    lg = AreaLightGroup(pool_room, ["light.pool_room_1", "light.pool_room_2"])
    lg.hass = hass
    lg._attr_name = "Pool Room Lights"
    lg.entity_id = "light.simply_magic_areas_light_pool_room"
    lg.schedule_update_ha_state = MagicMock()
    lg.async_update_group_state = MagicMock()

    # Simulate turning on light.pool_room_1 at 8:28 AM (not after 10pm nighttime, sleep switch OFF)
    with patch.object(ps, "_is_after_10pm_nighttime", return_value=False):
        hass.states.async_set(
            "light.pool_room_1", STATE_ON, {ATTR_BRIGHTNESS: 255}
        )
        lg._member_light_state_change(
            MagicMock(
                data={
                    "entity_id": "light.pool_room_1",
                    "old_state": MagicMock(state=STATE_OFF, attributes={}),
                    "new_state": MagicMock(
                        state=STATE_ON, attributes={ATTR_BRIGHTNESS: 255}
                    ),
                }
            )
        )
        await hass.async_block_till_done()

    # The stale SLEEP profile was refreshed synchronously to STANDARD before acting,
    # so Pool Room lights NEVER dim to 30% (76) and stays at 100% (255)!
    assert pool_room.lighting_profile == LightingProfile.STANDARD
    for call in turn_on_calls:
        assert call.data.get(ATTR_BRIGHTNESS, 255) == 255
    assert lg._expected_brightness == 255
    lg.stop_all_active_control()


async def test_sensorless_room_never_suddenly_dims_from_restored_or_orphaned_sleep_state(
    hass: HomeAssistant,
) -> None:
    """Test that a sensorless room does not enter sleep mode or dim lights during the daytime from restored sleep state, orphaned local switch, or stale parent meta-area sleep state."""
    from unittest.mock import AsyncMock, MagicMock, patch

    from custom_components.simply_magic_areas.base.area_lighting_profile_sensor import (
        AreaLightingProfileSensor,
    )
    from custom_components.simply_magic_areas.base.magic import (
        MagicArea,
        StateConfigData,
    )
    from custom_components.simply_magic_areas.const import (
        AREA_TYPE_INTERIOR,
        AREA_TYPE_META,
        CONF_ID,
        CONF_NAME,
        CONF_TYPE,
        DATA_AREA_OBJECT,
        MODULE_DATA,
    )

    turn_on_calls = async_mock_service(hass, LIGHT_DOMAIN, SERVICE_TURN_ON)

    # 1. Parent Interior Meta-Area had overnight SLEEP profile
    interior = MagicArea.__new__(MagicArea)
    interior.hass = hass
    interior.name = "Interior"
    interior.slug = "interior"
    interior.id = "interior"
    interior.state = AreaState.AREA_STATE_OCCUPIED
    interior.lighting_profile = LightingProfile.SLEEP
    interior.sleep_mode_enabled = False
    interior.system_control_enabled = True
    interior.config = {
        CONF_NAME: "Interior",
        CONF_ID: "interior",
        CONF_TYPE: AREA_TYPE_META,
    }
    interior.entities = {}
    interior._state_config = {}
    interior.initialized = True

    interior_ps = AreaLightingProfileSensor(interior)
    interior_ps.hass = hass
    interior_ps.entity_id = "sensor.simply_magic_areas_lighting_profile_interior"
    interior_ps.schedule_update_ha_state = MagicMock()
    hass.states.async_set(
        "sensor.simply_magic_areas_lighting_profile_interior", LightingProfile.SLEEP
    )

    # 2. Sensorless room (Pool Room) with lights already ON at 100% (255)
    pool_room = MagicArea.__new__(MagicArea)
    pool_room.hass = hass
    pool_room.name = "Pool Room"
    pool_room.slug = "pool_room"
    pool_room.id = "pool_room"
    pool_room.state = AreaState.AREA_STATE_CLEAR
    pool_room.lighting_profile = LightingProfile.STANDARD
    pool_room.sleep_mode_enabled = False
    pool_room.system_control_enabled = True
    pool_room.config = {
        CONF_NAME: "Pool Room",
        CONF_ID: "pool_room",
        CONF_TYPE: AREA_TYPE_INTERIOR,
    }
    pool_room.entities = {
        LIGHT_DOMAIN: [
            {ATTR_ENTITY_ID: "light.pool_room_1"},
        ],
    }
    occ_conf = StateConfigData(
        name="occupied",
        entity=None,
        entity_state_on=STATE_ON,
        dim_level=100,
        for_state=AreaState.AREA_STATE_OCCUPIED,
        icon="mdi:lightbulb",
        control_entity="switch.simply_magic_areas_light_control_pool_room",
        lights=["light.pool_room_1"],
    )
    sleep_conf = StateConfigData(
        name="sleep",
        entity=None,
        entity_state_on=STATE_ON,
        dim_level=30,
        for_state=AreaState.AREA_STATE_SLEEP,
        icon="mdi:sleep",
        control_entity="switch.simply_magic_areas_light_control_pool_room",
        lights=["light.pool_room_1"],
    )
    pool_room._state_config = {
        AreaState.AREA_STATE_OCCUPIED: occ_conf,
        LightingProfile.STANDARD: occ_conf,
        AreaState.AREA_STATE_SLEEP: sleep_conf,
        LightingProfile.SLEEP: sleep_conf,
    }
    pool_room.initialized = True

    hass.data[MODULE_DATA] = {
        "entry_interior": {DATA_AREA_OBJECT: interior},
        "entry_pool": {DATA_AREA_OBJECT: pool_room},
    }

    # Orphaned per-room sleep mode switch state lingering in hass.states
    hass.states.async_set(
        "switch.simply_magic_areas_sleep_mode_pool_room", STATE_ON
    )
    hass.states.async_set(
        "light.pool_room_1", STATE_ON, {ATTR_BRIGHTNESS: 255}
    )

    ps = AreaLightingProfileSensor(pool_room)
    ps.hass = hass
    ps.entity_id = "sensor.simply_magic_areas_lighting_profile_pool_room"
    ps.schedule_update_ha_state = MagicMock()
    ps.async_get_last_state = AsyncMock(
        return_value=MagicMock(state=LightingProfile.SLEEP, attributes={})
    )

    lg = AreaLightGroup(pool_room, ["light.pool_room_1"])
    lg.hass = hass
    lg._attr_name = "Pool Room Lights"
    lg.entity_id = "light.simply_magic_areas_light_pool_room"
    lg._attr_is_on = True
    lg.schedule_update_ha_state = MagicMock()
    lg.async_update_group_state = MagicMock()

    with (
        patch.object(ps, "_is_after_10pm_nighttime", return_value=False),
        patch.object(interior_ps, "_is_after_10pm_nighttime", return_value=False),
    ):
        await ps._restore_state()
        assert pool_room.lighting_profile == LightingProfile.STANDARD

        # Calculating lighting profile during daytime refreshes parent Interior from SLEEP -> STANDARD
        # and clears the orphaned local switch state
        profile = ps._calculate_lighting_profile()
        assert profile == LightingProfile.STANDARD
        assert interior.lighting_profile == LightingProfile.STANDARD
        assert (
            hass.states.get("switch.simply_magic_areas_sleep_mode_pool_room").state
            == STATE_OFF
        )

        # Even if a stale SLEEP profile event fires on the light group, it refreshes the sensor
        # and refuses to dim the lights during the day
        lg._profile_change(
            MagicMock(
                data={
                    "old_state": MagicMock(state=LightingProfile.STANDARD),
                    "new_state": MagicMock(state=LightingProfile.SLEEP),
                }
            )
        )
        await hass.async_block_till_done()
        for call in turn_on_calls:
            assert call.data.get(ATTR_BRIGHTNESS, 255) == 255

    # Also verify that even at nighttime (after 10 PM), a sensorless room whose lights are ON
    # does NOT auto-latch sleep mode until its lights are turned OFF
    with patch.object(ps, "_is_after_10pm_nighttime", return_value=True):
        night_profile_while_lights_on = ps._calculate_lighting_profile()
        assert night_profile_while_lights_on == LightingProfile.STANDARD

    lg.stop_all_active_control()


async def test_auto_night_sleep_always_leaves_sleep_in_morning_and_on_reload(
    hass: HomeAssistant,
) -> None:
    """Test that Interior with child_areas is not a bedroom meta-area and auto night sleep never gets stuck in sleep mode."""
    from unittest.mock import MagicMock, patch

    from ..base.area_lighting_profile_sensor import AreaLightingProfileSensor
    from ..base.magic import MagicArea, MagicMetaArea
    from ..const import (
        AREA_TYPE_INTERIOR,
        AREA_TYPE_META,
        CONF_CHILD_AREAS,
        CONF_ID,
        CONF_NAME,
        CONF_TYPE,
        DATA_AREA_OBJECT,
        META_AREA_INTERIOR,
        MODULE_DATA,
    )
    from ..switch import AreaSleepModeSwitch

    interior = MagicMetaArea.__new__(MagicMetaArea)
    interior.hass = hass
    interior.name = META_AREA_INTERIOR
    interior.slug = "interior"
    interior.id = "interior"
    interior.state = AreaState.AREA_STATE_CLEAR
    interior.lighting_profile = LightingProfile.STANDARD
    interior.sleep_mode_enabled = False
    interior.system_control_enabled = True
    interior.config = {
        CONF_NAME: META_AREA_INTERIOR,
        CONF_ID: "interior",
        CONF_TYPE: AREA_TYPE_META,
        CONF_CHILD_AREAS: ["pool_room"],
    }
    interior.entities = {}
    interior._state_config = {}
    interior.initialized = True

    # Interior with CONF_CHILD_AREAS must NEVER be misclassified as a bedroom meta-area
    assert interior.is_bedroom_meta() is False

    pool_room = MagicArea.__new__(MagicArea)
    pool_room.hass = hass
    pool_room.name = "Pool Room"
    pool_room.slug = "pool_room"
    pool_room.id = "pool_room"
    pool_room.state = AreaState.AREA_STATE_CLEAR
    pool_room.lighting_profile = LightingProfile.STANDARD
    pool_room.sleep_mode_enabled = False
    pool_room.system_control_enabled = True
    pool_room.config = {
        CONF_NAME: "Pool Room",
        CONF_ID: "pool_room",
        CONF_TYPE: AREA_TYPE_INTERIOR,
    }
    pool_room.entities = {}
    pool_room._state_config = {}
    pool_room.initialized = True

    hass.data[MODULE_DATA] = {
        "entry_interior": {DATA_AREA_OBJECT: interior},
        "entry_pool": {DATA_AREA_OBJECT: pool_room},
    }

    interior_sw = AreaSleepModeSwitch(interior)
    interior_sw.hass = hass
    interior_sw.entity_id = "switch.simply_magic_areas_sleep_mode_interior"
    interior_sw.schedule_update_ha_state = MagicMock(
        side_effect=lambda s=interior_sw: hass.states.async_set(
            s.entity_id, STATE_ON if s.is_on else STATE_OFF
        )
    )
    interior._sleep_mode_switch = interior_sw
    hass.states.async_set(interior_sw.entity_id, STATE_OFF)

    interior_ps = AreaLightingProfileSensor(interior)
    interior_ps.hass = hass
    interior_ps.entity_id = "sensor.simply_magic_areas_lighting_profile_interior"
    interior_ps.schedule_update_ha_state = MagicMock()
    await interior_ps._setup_listeners()

    assert interior_ps._is_bedroom_area() is False

    pool_ps = AreaLightingProfileSensor(pool_room)
    pool_ps.hass = hass
    pool_ps.entity_id = "sensor.simply_magic_areas_lighting_profile_pool_room"
    pool_ps.schedule_update_ha_state = MagicMock()
    await pool_ps._setup_listeners()

    # 1. At night (after 10 PM), Interior auto-latches sleep mode and syncs its sleep switch ON
    with (
        patch.object(interior_ps, "_is_after_10pm_nighttime", return_value=True),
        patch.object(pool_ps, "_is_after_10pm_nighttime", return_value=True),
    ):
        interior_ps.refresh_profile()
        await hass.async_block_till_done()
        assert interior.lighting_profile == LightingProfile.SLEEP
        assert hass.states.get(interior_sw.entity_id).state == STATE_ON
        # Child room must NOT have latched _manual_sleep_mode from parent's auto-sleep sync
        assert pool_ps._manual_sleep_mode is False
        assert pool_room.sleep_mode_enabled is False
        assert pool_room.lighting_profile == LightingProfile.SLEEP

    # 2. Morning arrives (even if _was_nighttime_when_sleep_active was lost due to a reload)
    interior_ps._was_nighttime_when_sleep_active = False
    pool_ps._was_nighttime_when_sleep_active = False

    with (
        patch.object(interior_ps, "_is_after_10pm_nighttime", return_value=False),
        patch.object(pool_ps, "_is_after_10pm_nighttime", return_value=False),
    ):
        pool_ps._periodic_profile_check()
        await hass.async_block_till_done()
        assert interior.lighting_profile == LightingProfile.STANDARD
        assert pool_room.lighting_profile == LightingProfile.STANDARD
        assert hass.states.get(interior_sw.entity_id).state == STATE_OFF

    # 3. Even if _manual_sleep_mode / sleep_mode_enabled were stuck True on the child room
    # (or if it is nighttime after 10 PM while Interior Meta-Area is NOT in sleep mode),
    # the child room must NOT be in sleep mode when its parent Interior Meta-Area is not in sleep mode!
    pool_ps._manual_sleep_mode = True
    pool_room.sleep_mode_enabled = True
    pool_room.config["sleep_mode"] = True
    with (
        patch.object(interior_ps, "_is_after_10pm_nighttime", return_value=True),
        patch.object(pool_ps, "_is_after_10pm_nighttime", return_value=True),
    ):
        assert interior.lighting_profile == LightingProfile.STANDARD
        assert pool_ps._calculate_lighting_profile() == LightingProfile.STANDARD
        assert pool_ps._manual_sleep_mode is False
        assert pool_room.sleep_mode_enabled is False

    # 4. Even if the child room still has a legacy `sleep_entity` (`input_boolean.house_sleeping`)
    # left over in its config/state_config from an older version while `input_boolean.house_sleeping`
    # is ON in Home Assistant, the child room must ignore that legacy `sleep_entity` when its
    # parent Meta-Area (`Interior`) is managed by `AreaSleepModeSwitch` (`standard` / not in sleep mode)!
    from ..base.magic import StateConfigData

    hass.states.async_set("input_boolean.house_sleeping", STATE_ON)
    pool_room.config["sleep_entity"] = "input_boolean.house_sleeping"
    pool_room._state_config[AreaState.AREA_STATE_SLEEP] = StateConfigData(
        name="sleep",
        entity="input_boolean.house_sleeping",
        entity_state_on=STATE_ON,
        dim_level=30,
        for_state=AreaState.AREA_STATE_SLEEP,
        icon="mdi:sleep",
        control_entity="switch.simply_magic_areas_light_control_pool_room",
        lights=[],
    )
    with (
        patch.object(interior_ps, "_is_after_10pm_nighttime", return_value=False),
        patch.object(pool_ps, "_is_after_10pm_nighttime", return_value=False),
    ):
        assert interior.lighting_profile == LightingProfile.STANDARD
        assert pool_ps._calculate_lighting_profile() == LightingProfile.STANDARD

    await interior_ps.async_will_remove_from_hass()
    await pool_ps.async_will_remove_from_hass()


async def test_bedroom_sleep_remains_active_until_house_wakes_up_or_11am_cutoff(
    hass: HomeAssistant,
) -> None:
    """Test that bedrooms remain in sleep mode past 7am/sunrise until the main house wakes up or the configurable bedroom cutoff hour (default 11am) is reached."""
    from unittest.mock import MagicMock

    from ..base.area_lighting_profile_sensor import AreaLightingProfileSensor
    from ..base.magic import MagicArea, MagicMetaArea
    from ..const import (
        AREA_TYPE_BEDROOM,
        AREA_TYPE_INTERIOR,
        AREA_TYPE_META,
        CONF_BEDROOM_SLEEP_END_HOUR,
        CONF_CHILD_AREAS,
        CONF_ID,
        CONF_NAME,
        CONF_TYPE,
        DATA_AREA_OBJECT,
        DEFAULT_BEDROOM_SLEEP_END_HOUR,
        META_AREA_BEDROOMS,
        META_AREA_INTERIOR,
        MODULE_DATA,
    )
    from ..switch import AreaSleepModeSwitch

    assert DEFAULT_BEDROOM_SLEEP_END_HOUR == 11

    interior = MagicMetaArea.__new__(MagicMetaArea)
    interior.hass = hass
    interior.name = META_AREA_INTERIOR
    interior.slug = "interior"
    interior.id = "interior"
    interior.state = AreaState.AREA_STATE_CLEAR
    interior.lighting_profile = LightingProfile.SLEEP
    interior.sleep_mode_enabled = False
    interior.system_control_enabled = True
    interior.config = {
        CONF_NAME: META_AREA_INTERIOR,
        CONF_ID: "interior",
        CONF_TYPE: AREA_TYPE_META,
        CONF_CHILD_AREAS: ["kitchen"],
    }
    interior.entities = {}
    interior._state_config = {}
    interior.initialized = True

    kitchen = MagicArea.__new__(MagicArea)
    kitchen.hass = hass
    kitchen.name = "Kitchen"
    kitchen.slug = "kitchen"
    kitchen.id = "kitchen"
    kitchen.state = AreaState.AREA_STATE_CLEAR
    kitchen.lighting_profile = LightingProfile.SLEEP
    kitchen.sleep_mode_enabled = False
    kitchen.system_control_enabled = True
    kitchen.config = {
        CONF_NAME: "Kitchen",
        CONF_ID: "kitchen",
        CONF_TYPE: AREA_TYPE_INTERIOR,
    }
    kitchen.entities = {}
    kitchen._state_config = {}
    kitchen.initialized = True

    bedrooms_meta = MagicMetaArea.__new__(MagicMetaArea)
    bedrooms_meta.hass = hass
    bedrooms_meta.name = META_AREA_BEDROOMS
    bedrooms_meta.slug = "bedrooms"
    bedrooms_meta.id = "bedrooms"
    bedrooms_meta.state = AreaState.AREA_STATE_CLEAR
    bedrooms_meta.lighting_profile = LightingProfile.SLEEP
    bedrooms_meta.sleep_mode_enabled = True
    bedrooms_meta.system_control_enabled = True
    bedrooms_meta.config = {
        CONF_NAME: META_AREA_BEDROOMS,
        CONF_ID: "bedrooms",
        CONF_TYPE: AREA_TYPE_META,
        CONF_CHILD_AREAS: ["main_bedroom", "main_bedroom_toilet"],
    }
    bedrooms_meta.entities = {}
    bedrooms_meta._state_config = {}
    bedrooms_meta.initialized = True

    main_bedroom = MagicArea.__new__(MagicArea)
    main_bedroom.hass = hass
    main_bedroom.name = "Main Bedroom"
    main_bedroom.slug = "main_bedroom"
    main_bedroom.id = "main_bedroom"
    main_bedroom.state = AreaState.AREA_STATE_CLEAR
    main_bedroom.lighting_profile = LightingProfile.SLEEP
    main_bedroom.sleep_mode_enabled = False
    main_bedroom.system_control_enabled = True
    main_bedroom.config = {
        CONF_NAME: "Main Bedroom",
        CONF_ID: "main_bedroom",
        CONF_TYPE: AREA_TYPE_BEDROOM,
    }
    main_bedroom.entities = {}
    main_bedroom._state_config = {}
    main_bedroom.initialized = True

    hass.data[MODULE_DATA] = {
        "entry_interior": {DATA_AREA_OBJECT: interior},
        "entry_kitchen": {DATA_AREA_OBJECT: kitchen},
        "entry_bedrooms": {DATA_AREA_OBJECT: bedrooms_meta},
        "entry_main_bedroom": {DATA_AREA_OBJECT: main_bedroom},
    }

    bedrooms_sw = AreaSleepModeSwitch(bedrooms_meta)
    bedrooms_sw.hass = hass
    bedrooms_sw.entity_id = "switch.simply_magic_areas_sleep_mode_bedrooms"
    bedrooms_sw.schedule_update_ha_state = MagicMock(
        side_effect=lambda s=bedrooms_sw: hass.states.async_set(
            s.entity_id, STATE_ON if s.is_on else STATE_OFF
        )
    )
    bedrooms_meta._sleep_mode_switch = bedrooms_sw
    hass.states.async_set(bedrooms_sw.entity_id, STATE_ON)

    interior_ps = AreaLightingProfileSensor(interior)
    interior_ps.hass = hass
    interior_ps.entity_id = "sensor.simply_magic_areas_lighting_profile_interior"
    interior_ps.schedule_update_ha_state = MagicMock()

    bedrooms_ps = AreaLightingProfileSensor(bedrooms_meta)
    bedrooms_ps.hass = hass
    bedrooms_ps.entity_id = "sensor.simply_magic_areas_lighting_profile_bedrooms"
    bedrooms_ps.schedule_update_ha_state = MagicMock()

    bed_ps = AreaLightingProfileSensor(main_bedroom)
    bed_ps.hass = hass
    bed_ps.entity_id = "sensor.simply_magic_areas_lighting_profile_main_bedroom"
    bed_ps.schedule_update_ha_state = MagicMock()

    # 1. Nighttime (11:00 PM): bedrooms are in SLEEP mode
    hass.states.async_set(
        "sun.sun", "below_horizon", {"elevation": -25.0, "local_hour": 23}
    )
    hass.states.async_set(
        "sensor.simply_magic_areas_state_interior", AreaState.AREA_STATE_CLEAR
    )
    bedrooms_ps.set_manual_sleep_mode(True)
    assert bedrooms_ps._calculate_lighting_profile() == LightingProfile.SLEEP
    assert bed_ps._calculate_lighting_profile() == LightingProfile.SLEEP

    # 2. 7:30 AM & Sun is ABOVE horizon, but the main house is STILL unoccupied (nobody has woken up in the house yet):
    #    - Main house (Interior) exits sleep at 7:00 AM / sunrise -> STANDARD
    #    - Bedrooms MUST STAY in SLEEP mode!
    hass.states.async_set(
        "sun.sun", "above_horizon", {"elevation": 12.0, "local_hour": 8}
    )
    interior_ps.refresh_profile()
    assert interior.lighting_profile == LightingProfile.STANDARD
    assert bedrooms_ps._is_after_10pm_nighttime() is True
    assert bedrooms_ps._calculate_lighting_profile() == LightingProfile.SLEEP
    assert bed_ps._calculate_lighting_profile() == LightingProfile.SLEEP

    # 3. At 8:30 AM, someone enters the Kitchen -> main house wakes up (occupied & not in sleep),
    #    HOWEVER there has been NO activity in the bedroom yet (no bedroom lights on and no bedroom movement):
    #    Bedrooms MUST STAY in SLEEP mode because bedroom sleep is not 100% tied to main house awakeness!
    kitchen.state = AreaState.AREA_STATE_OCCUPIED
    kitchen.lighting_profile = LightingProfile.STANDARD
    interior.state = AreaState.AREA_STATE_OCCUPIED
    hass.states.async_set(
        "sensor.simply_magic_areas_state_interior", AreaState.AREA_STATE_OCCUPIED
    )
    assert bedrooms_ps._is_main_house_awake_and_occupied() is True
    assert bedrooms_ps._has_bedroom_activity() is False
    assert bedrooms_ps._is_after_10pm_nighttime() is True
    bedrooms_ps.refresh_profile()
    bed_ps.refresh_profile()
    assert bedrooms_meta.lighting_profile == LightingProfile.SLEEP
    assert main_bedroom.lighting_profile == LightingProfile.SLEEP
    assert hass.states.get(bedrooms_sw.entity_id).state == STATE_ON

    # 3b. Now someone in the bedroom moves or turns on a bedroom light while the main house is awake:
    #     Bedrooms now exit SLEEP mode -> STANDARD!
    main_bedroom.state = AreaState.AREA_STATE_OCCUPIED
    hass.states.async_set(
        "sensor.simply_magic_areas_state_main_bedroom", AreaState.AREA_STATE_OCCUPIED
    )
    assert bedrooms_ps._has_bedroom_activity() is True
    assert bed_ps._has_bedroom_activity() is True
    assert bedrooms_ps._is_after_10pm_nighttime() is False
    bedrooms_ps.refresh_profile()
    bed_ps.refresh_profile()
    assert bedrooms_meta.lighting_profile == LightingProfile.STANDARD
    assert main_bedroom.lighting_profile == LightingProfile.STANDARD
    assert hass.states.get(bedrooms_sw.entity_id).state == STATE_OFF

    # 4. Also verify configurable bedroom cutoff time (default 11:00 AM, or custom e.g. 10:00 AM)
    #    even if the main house and bedroom remain completely unoccupied all morning:
    main_bedroom.state = AreaState.AREA_STATE_CLEAR
    hass.states.async_set(
        "sensor.simply_magic_areas_state_main_bedroom", AreaState.AREA_STATE_CLEAR
    )
    kitchen.state = AreaState.AREA_STATE_CLEAR
    interior.state = AreaState.AREA_STATE_CLEAR
    hass.states.async_set(
        "sensor.simply_magic_areas_state_interior", AreaState.AREA_STATE_CLEAR
    )
    hass.states.async_set(
        "sun.sun", "below_horizon", {"elevation": -20.0, "local_hour": 23}
    )
    bedrooms_ps.set_manual_sleep_mode(True)
    assert bedrooms_ps._calculate_lighting_profile() == LightingProfile.SLEEP

    # At 10:00 AM with default 11:00 AM cutoff and empty house -> still SLEEP
    hass.states.async_set(
        "sun.sun", "above_horizon", {"elevation": 35.0, "local_hour": 10}
    )
    assert bedrooms_ps._calculate_lighting_profile() == LightingProfile.SLEEP

    # At 11:00 AM (default cutoff) -> exits SLEEP even with empty house
    hass.states.async_set(
        "sun.sun", "above_horizon", {"elevation": 45.0, "local_hour": 11}
    )
    assert bedrooms_ps._calculate_lighting_profile() == LightingProfile.STANDARD

    # With custom bedroom_sleep_end_hour = 10 -> exits at 10:00 AM
    bedrooms_meta.config[CONF_BEDROOM_SLEEP_END_HOUR] = 10
    hass.states.async_set(
        "sun.sun", "below_horizon", {"elevation": -20.0, "local_hour": 23}
    )
    bedrooms_ps.set_manual_sleep_mode(True)
    assert bedrooms_ps._calculate_lighting_profile() == LightingProfile.SLEEP
    hass.states.async_set(
        "sun.sun", "above_horizon", {"elevation": 35.0, "local_hour": 10}
    )
    assert bedrooms_ps._calculate_lighting_profile() == LightingProfile.STANDARD


async def test_bedroom_sleep_does_not_flip_off_after_midnight_and_ignores_stuck_pir_motion_sensors(
    hass: HomeAssistant,
) -> None:
    """Verify bedroom sleep mode never flips off between midnight and 7am (00:00-06:59) and stuck Z-Wave PIR motion sensors do not block house sleep or trigger morning wakeup."""
    from datetime import UTC, datetime, timedelta
    from unittest.mock import MagicMock

    from homeassistant.components.binary_sensor import (
        DOMAIN as BINARY_SENSOR_DOMAIN,
    )
    from homeassistant.components.binary_sensor import (
        BinarySensorDeviceClass,
    )
    from homeassistant.core import State

    from ..base.area_lighting_profile_sensor import AreaLightingProfileSensor
    from ..base.area_state_sensor import AreaStateSensor
    from ..base.magic import MagicArea, MagicMetaArea
    from ..const import (
        AREA_TYPE_BEDROOM,
        AREA_TYPE_INTERIOR,
        AREA_TYPE_META,
        CONF_CHILD_AREAS,
        CONF_ID,
        CONF_NAME,
        CONF_TYPE,
        DATA_AREA_OBJECT,
        META_AREA_BEDROOMS,
        META_AREA_INTERIOR,
        MODULE_DATA,
    )
    from ..switch import AreaSleepModeSwitch

    # 1. Setup Pool Room with a Z-Wave PIR motion sensor stuck ON for 8 hours while lights are OFF
    pool_room = MagicArea.__new__(MagicArea)
    pool_room.hass = hass
    pool_room.name = "Pool Room"
    pool_room.slug = "pool_room"
    pool_room.id = "pool_room"
    pool_room.state = AreaState.AREA_STATE_OCCUPIED
    pool_room.lighting_profile = LightingProfile.STANDARD
    pool_room.sleep_mode_enabled = False
    pool_room.system_control_enabled = True
    pool_room.config = {
        CONF_NAME: "Pool Room",
        CONF_ID: "pool_room",
        CONF_TYPE: AREA_TYPE_INTERIOR,
    }
    pool_room.entities = {
        BINARY_SENSOR_DOMAIN: [
            {
                "entity_id": "binary_sensor.z_wave_plus_motion_sensor_motion_detection",
                "device_class": BinarySensorDeviceClass.MOTION,
            }
        ],
        LIGHT_DOMAIN: [{"entity_id": "light.pool_room_light"}],
    }
    pool_room._state_config = {}
    pool_room.initialized = True

    hass.states.async_set("light.pool_room_light", STATE_OFF)
    hass.states.async_set(
        "light.simply_magic_areas_light_pool_room", STATE_OFF
    )

    stuck_state = State(
        "binary_sensor.z_wave_plus_motion_sensor_motion_detection",
        STATE_ON,
        {"device_class": BinarySensorDeviceClass.MOTION},
        last_changed=datetime.now(UTC) - timedelta(hours=8),
    )
    hass.states._states[
        "binary_sensor.z_wave_plus_motion_sensor_motion_detection"
    ] = stuck_state

    pool_state_sensor = AreaStateSensor(pool_room)
    pool_state_sensor.hass = hass
    pool_state_sensor.entity_id = "sensor.simply_magic_areas_state_pool_room"
    pool_state_sensor._sensors = [
        "binary_sensor.z_wave_plus_motion_sensor_motion_detection"
    ]
    pool_room._state_sensor = pool_state_sensor

    # Stuck PIR motion sensor (> 1h with room lights OFF) must be ignored by AreaStateSensor
    assert pool_state_sensor._get_sensors_state() is False

    # 2. Setup Interior and Bedrooms to test midnight (12:25 AM / 2:26 AM) sleep mode stability
    interior = MagicMetaArea.__new__(MagicMetaArea)
    interior.hass = hass
    interior.name = META_AREA_INTERIOR
    interior.slug = "interior"
    interior.id = "interior"
    interior.state = AreaState.AREA_STATE_OCCUPIED
    interior.lighting_profile = LightingProfile.STANDARD
    interior.sleep_mode_enabled = False
    interior.system_control_enabled = True
    interior.config = {
        CONF_NAME: META_AREA_INTERIOR,
        CONF_ID: "interior",
        CONF_TYPE: AREA_TYPE_META,
        CONF_CHILD_AREAS: ["pool_room"],
    }
    interior.entities = {}
    interior._state_config = {}
    interior.initialized = True

    bedrooms_meta = MagicMetaArea.__new__(MagicMetaArea)
    bedrooms_meta.hass = hass
    bedrooms_meta.name = META_AREA_BEDROOMS
    bedrooms_meta.slug = "bedrooms"
    bedrooms_meta.id = "bedrooms"
    bedrooms_meta.state = AreaState.AREA_STATE_OCCUPIED
    bedrooms_meta.lighting_profile = LightingProfile.STANDARD
    bedrooms_meta.sleep_mode_enabled = False
    bedrooms_meta.system_control_enabled = True
    bedrooms_meta.config = {
        CONF_NAME: META_AREA_BEDROOMS,
        CONF_ID: "bedrooms",
        CONF_TYPE: AREA_TYPE_META,
        CONF_CHILD_AREAS: ["main_bedroom"],
    }
    bedrooms_meta.entities = {}
    bedrooms_meta._state_config = {}
    bedrooms_meta.initialized = True

    main_bedroom = MagicArea.__new__(MagicArea)
    main_bedroom.hass = hass
    main_bedroom.name = "Main Bedroom"
    main_bedroom.slug = "main_bedroom"
    main_bedroom.id = "main_bedroom"
    main_bedroom.state = AreaState.AREA_STATE_OCCUPIED
    main_bedroom.lighting_profile = LightingProfile.STANDARD
    main_bedroom.sleep_mode_enabled = False
    main_bedroom.system_control_enabled = True
    main_bedroom.config = {
        CONF_NAME: "Main Bedroom",
        CONF_ID: "main_bedroom",
        CONF_TYPE: AREA_TYPE_BEDROOM,
    }
    main_bedroom.entities = {
        LIGHT_DOMAIN: [{"entity_id": "light.main_bedroom_light"}]
    }
    main_bedroom._state_config = {}
    main_bedroom.initialized = True
    hass.states.async_set("light.main_bedroom_light", STATE_OFF)

    hass.data[MODULE_DATA] = {
        "entry_interior": {DATA_AREA_OBJECT: interior},
        "entry_pool_room": {DATA_AREA_OBJECT: pool_room},
        "entry_bedrooms": {DATA_AREA_OBJECT: bedrooms_meta},
        "entry_main_bedroom": {DATA_AREA_OBJECT: main_bedroom},
    }

    bedrooms_sw = AreaSleepModeSwitch(bedrooms_meta)
    bedrooms_sw.hass = hass
    bedrooms_sw.entity_id = "switch.simply_magic_areas_sleep_mode_bedrooms"
    bedrooms_sw.schedule_update_ha_state = MagicMock(
        side_effect=lambda s=bedrooms_sw: hass.states.async_set(
            s.entity_id, STATE_ON if s.is_on else STATE_OFF
        )
    )
    bedrooms_meta._sleep_mode_switch = bedrooms_sw
    hass.states.async_set(bedrooms_sw.entity_id, STATE_OFF)

    interior_ps = AreaLightingProfileSensor(interior)
    interior_ps.hass = hass
    interior_ps.entity_id = "sensor.simply_magic_areas_lighting_profile_interior"
    interior_ps.schedule_update_ha_state = MagicMock()

    bedrooms_ps = AreaLightingProfileSensor(bedrooms_meta)
    bedrooms_ps.hass = hass
    bedrooms_ps.entity_id = "sensor.simply_magic_areas_lighting_profile_bedrooms"
    bedrooms_ps.schedule_update_ha_state = MagicMock()

    bed_ps = AreaLightingProfileSensor(main_bedroom)
    bed_ps.hass = hass
    bed_ps.entity_id = "sensor.simply_magic_areas_lighting_profile_main_bedroom"
    bed_ps.schedule_update_ha_state = MagicMock()

    # 3. At 2:00 AM (middle of the night, local_hour = 2), even if main house is occupied
    #    AND bedroom has activity (occupied), _is_after_10pm_nighttime() MUST return True
    #    and manual or automatic bedroom sleep MUST NEVER flip back off in the middle of the night!
    hass.states.async_set(
        "sun.sun", "below_horizon", {"elevation": -45.0, "local_hour": 2}
    )
    hass.states.async_set(
        "sensor.simply_magic_areas_state_interior", AreaState.AREA_STATE_OCCUPIED
    )
    hass.states.async_set(
        "sensor.simply_magic_areas_state_main_bedroom",
        AreaState.AREA_STATE_OCCUPIED,
    )

    assert bedrooms_ps._is_after_10pm_nighttime() is True
    assert bed_ps._is_after_10pm_nighttime() is True

    # User switches bedroom sleep ON at 2:00 AM while moving in the bedroom:
    bedrooms_ps.set_manual_sleep_mode(True)
    bed_ps.refresh_profile()
    assert bedrooms_meta.lighting_profile == LightingProfile.SLEEP
    assert main_bedroom.lighting_profile == LightingProfile.SLEEP
    assert hass.states.get(bedrooms_sw.entity_id).state == STATE_ON

    # Periodic profile check and activity in the middle of the night (12:00 AM - 6:59 AM)
    # must keep the bedroom in SLEEP mode without flipping back to STANDARD!
    for night_hour in (0, 1, 2, 3, 4, 5, 6):
        hass.states.async_set(
            "sun.sun",
            "below_horizon",
            {"elevation": -30.0, "local_hour": night_hour},
        )
        bedrooms_ps.refresh_profile()
        bed_ps.refresh_profile()
        assert bedrooms_meta.lighting_profile == LightingProfile.SLEEP
        assert main_bedroom.lighting_profile == LightingProfile.SLEEP
        assert hass.states.get(bedrooms_sw.entity_id).state == STATE_ON

    # 4. Also verify Interior enters automatic night sleep when the only "occupied" room
    #    has a stuck PIR motion sensor (> 1h) with all lights off, and that at 7:30 AM
    #    a stuck PIR motion sensor does not falsely count as the main house waking up!
    assert interior_ps._is_room_or_house_unoccupied() is True
    assert interior_ps._calculate_lighting_profile() == LightingProfile.SLEEP

    hass.states.async_set(
        "sun.sun", "above_horizon", {"elevation": 10.0, "local_hour": 8}
    )
    interior_ps.refresh_profile()
    assert interior.lighting_profile == LightingProfile.STANDARD
    # Because pool_room's only active sensor is the 8-hour stuck PIR motion sensor with lights OFF,
    # _is_main_house_awake_and_occupied() returns False so bedrooms stay in SLEEP at 8:00 AM!
    assert bedrooms_ps._is_main_house_awake_and_occupied() is False
    bedrooms_ps.refresh_profile()
    assert bedrooms_meta.lighting_profile == LightingProfile.SLEEP

    # 5. Also verify immediate exclusion when a PIR motion sensor's sibling battery level is 0.0%
    #    (or last_seen is > 24h old), AND that the sibling Z-Wave JS
    #    button.*_idle_home_security_motion_sensor_status* entity is automatically pressed!
    from homeassistant.components.button import (
        DOMAIN as BUTTON_DOMAIN,
    )
    from homeassistant.components.button import (
        SERVICE_PRESS,
    )

    button_press_calls = async_mock_service(hass, BUTTON_DOMAIN, SERVICE_PRESS)

    # Freshly "changed" motion sensor (just restored 10 seconds ago on HA restart),
    # so age_seconds < 3600s, BUT its sibling battery_level is 0.0% and it has an idle reset button:
    fresh_restored_motion = State(
        "binary_sensor.z_wave_plus_motion_sensor_motion_detection",
        STATE_ON,
        {"device_class": BinarySensorDeviceClass.MOTION},
        last_changed=datetime.now(UTC) - timedelta(seconds=10),
    )
    hass.states._states[
        "binary_sensor.z_wave_plus_motion_sensor_motion_detection"
    ] = fresh_restored_motion
    hass.states.async_set(
        "sensor.z_wave_plus_motion_sensor_battery_level",
        "0.0",
        {"device_class": "battery", "unit_of_measurement": "%"},
    )
    hass.states.async_set(
        "button.z_wave_plus_motion_sensor_idle_home_security_motion_sensor_status",
        "unknown",
    )

    assert (
        pool_state_sensor._is_sensor_device_battery_dead_or_offline(
            "binary_sensor.z_wave_plus_motion_sensor_motion_detection",
            fresh_restored_motion,
        )
        is True
    )
    assert pool_state_sensor._get_sensors_state() is False
    await hass.async_block_till_done()
    assert len(button_press_calls) == 1
    assert (
        button_press_calls[-1].data[ATTR_ENTITY_ID]
        == "button.z_wave_plus_motion_sensor_idle_home_security_motion_sensor_status"
    )

    # 6. Also verify stale last_seen (> 24h old, e.g. Node 86 last seen 3 months ago while reporting 95% battery)
    #    - On a FRESH off->on trigger (e.g. 2 seconds ago, before Z-Wave JS updates last_seen), NEVER ignore it!
    #    - Once stuck ON for > 10 minutes while last_seen is > 24h old, DO ignore it!
    hass.states.async_set(
        "sensor.z_wave_plus_motion_sensor_battery_level_5",
        "95.0",
        {"device_class": "battery", "unit_of_measurement": "%"},
    )
    hass.states.async_set(
        "sensor.z_wave_plus_motion_sensor_last_seen_5",
        (datetime.now(UTC) - timedelta(days=90)).isoformat(),
    )
    fresh_trigger_motion = State(
        "binary_sensor.z_wave_plus_motion_sensor_motion_detection_5",
        STATE_ON,
        {"device_class": BinarySensorDeviceClass.MOTION},
        last_changed=datetime.now(UTC) - timedelta(seconds=2),
    )
    hass.states._states[
        "binary_sensor.z_wave_plus_motion_sensor_motion_detection_5"
    ] = fresh_trigger_motion
    assert (
        pool_state_sensor._is_sensor_device_battery_dead_or_offline(
            "binary_sensor.z_wave_plus_motion_sensor_motion_detection_5",
            fresh_trigger_motion,
        )
        is False
    )

    stale_node_motion = State(
        "binary_sensor.z_wave_plus_motion_sensor_motion_detection_5",
        STATE_ON,
        {"device_class": BinarySensorDeviceClass.MOTION},
        last_changed=datetime.now(UTC) - timedelta(minutes=15),
    )
    hass.states._states[
        "binary_sensor.z_wave_plus_motion_sensor_motion_detection_5"
    ] = stale_node_motion
    assert (
        pool_state_sensor._is_sensor_device_battery_dead_or_offline(
            "binary_sensor.z_wave_plus_motion_sensor_motion_detection_5",
            stale_node_motion,
        )
        is True
    )

    # 7. CRITICAL REGRESSION: An unrelated dead/offline device in the SAME room (e.g. a wall switch
    #    or spare sensor with 0% battery or old last_seen) MUST NEVER cause a healthy motion sensor
    #    in that room to be ignored!
    hass.states.async_set(
        "sensor.unrelated_kitchen_remote_battery",
        "0.0",
        {"device_class": "battery", "unit_of_measurement": "%"},
    )
    hass.states.async_set(
        "sensor.unrelated_kitchen_switch_last_seen",
        (datetime.now(UTC) - timedelta(days=30)).isoformat(),
    )
    pool_room.entities["sensor"] = [
        {"entity_id": "sensor.unrelated_kitchen_remote_battery"},
        {"entity_id": "sensor.unrelated_kitchen_switch_last_seen"},
    ]
    healthy_motion = State(
        "binary_sensor.healthy_room_motion",
        STATE_ON,
        {"device_class": BinarySensorDeviceClass.MOTION},
        last_changed=datetime.now(UTC) - timedelta(seconds=1),
    )
    hass.states._states["binary_sensor.healthy_room_motion"] = healthy_motion
    pool_state_sensor._sensors = ["binary_sensor.healthy_room_motion"]
    assert (
        pool_state_sensor._is_sensor_device_battery_dead_or_offline(
            "binary_sensor.healthy_room_motion", healthy_motion
        )
        is False
    )
    assert pool_state_sensor._get_sensors_state() is True


async def test_area_state_sensor_registers_listeners_during_ha_startup_when_not_yet_running(
    hass: HomeAssistant,
) -> None:
    """Verify AreaStateSensor registers presence listeners even when hass.state is CoreState.starting (hass.is_running == False)."""
    from unittest.mock import MagicMock

    from homeassistant.components.binary_sensor import (
        DOMAIN as BINARY_SENSOR_DOMAIN,
    )
    from homeassistant.components.binary_sensor import (
        BinarySensorDeviceClass,
    )
    from homeassistant.core import CoreState

    from ..base.area_state_sensor import AreaStateSensor
    from ..base.magic import MagicArea
    from ..const import AREA_TYPE_INTERIOR, CONF_ID, CONF_NAME, CONF_TYPE

    kitchen = MagicArea.__new__(MagicArea)
    kitchen.hass = hass
    kitchen.name = "Kitchen"
    kitchen.slug = "kitchen"
    kitchen.id = "kitchen"
    kitchen.state = AreaState.AREA_STATE_CLEAR
    kitchen.lighting_profile = LightingProfile.STANDARD
    kitchen.sleep_mode_enabled = False
    kitchen.system_control_enabled = True
    kitchen.config = {
        CONF_NAME: "Kitchen",
        CONF_ID: "kitchen",
        CONF_TYPE: AREA_TYPE_INTERIOR,
    }
    kitchen.entities = {
        BINARY_SENSOR_DOMAIN: [
            {
                "entity_id": "binary_sensor.kitchen_mmwave_presence",
                "device_class": BinarySensorDeviceClass.OCCUPANCY,
            }
        ]
    }
    kitchen._state_config = {}
    kitchen.initialized = True

    hass.states.async_set(
        "binary_sensor.kitchen_mmwave_presence",
        STATE_OFF,
        {"device_class": BinarySensorDeviceClass.OCCUPANCY},
    )

    state_sensor = AreaStateSensor(kitchen)
    state_sensor.hass = hass
    state_sensor._attr_name = "Kitchen State"
    state_sensor.entity_id = "sensor.simply_magic_areas_state_kitchen"
    state_sensor.schedule_update_ha_state = MagicMock()
    state_sensor._sensors = ["binary_sensor.kitchen_mmwave_presence"]

    prev_core_state = hass.state
    try:
        # Simulate Home Assistant bootstrap phase where hass.is_running is False
        hass.state = CoreState.not_running
        assert hass.is_running is False
        await state_sensor._setup_listeners()
    finally:
        hass.state = prev_core_state

    # Now motion/presence turns ON -> listener MUST fire and transition Kitchen to OCCUPIED!
    hass.states.async_set(
        "binary_sensor.kitchen_mmwave_presence",
        STATE_ON,
        {"device_class": BinarySensorDeviceClass.OCCUPANCY},
    )
    await hass.async_block_till_done()
    assert kitchen.state == AreaState.AREA_STATE_OCCUPIED

    # Clean up registered listeners/timers
    for unsub in state_sensor._on_remove:
        unsub()
    state_sensor._cleanup_timers()


async def test_multi_sensor_disagreement_human_switch_pulse_media_player_and_wasp_in_box(
    hass: HomeAssistant,
) -> None:
    """Verify the 6 occupancy accuracy checks: last_seen wake-up check, PIR vs mmWave/sibling disagreement, human switch pulse, non-playing/stale media player filtering, Wasp-in-a-Box bathroom door latch, and ignored_stuck_sensors attribute."""
    from datetime import UTC, datetime, timedelta
    from unittest.mock import MagicMock

    from homeassistant.components.binary_sensor import (
        DOMAIN as BINARY_SENSOR_DOMAIN,
    )
    from homeassistant.components.binary_sensor import (
        BinarySensorDeviceClass,
    )
    from homeassistant.components.media_player import (
        DOMAIN as MEDIA_PLAYER_DOMAIN,
    )
    from homeassistant.const import STATE_IDLE, STATE_PAUSED, STATE_PLAYING
    from homeassistant.core import State

    from ..base.area_state_sensor import AreaStateSensor
    from ..base.magic import MagicArea
    from ..const import (
        AREA_TYPE_INTERIOR,
        ATTR_IGNORED_STUCK_SENSORS,
        ATTR_WASP_IN_BOX_ACTIVE,
        CONF_ID,
        CONF_NAME,
        CONF_TYPE,
    )

    now = datetime.now(UTC)

    # 1. Check #1 & #2 & #6: PIR vs mmWave disagreement (PIR stuck ON 12 min while mmWave OFF 6 min)
    #    and ignored_stuck_sensors diagnostic attribute
    bath_area = MagicArea.__new__(MagicArea)
    bath_area.hass = hass
    bath_area.name = "Main Bathroom"
    bath_area.slug = "main_bathroom"
    bath_area.id = "main_bathroom"
    bath_area.state = AreaState.AREA_STATE_OCCUPIED
    bath_area.lighting_profile = LightingProfile.STANDARD
    bath_area.sleep_mode_enabled = False
    bath_area.system_control_enabled = True
    bath_area.config = {
        CONF_NAME: "Main Bathroom",
        CONF_ID: "main_bathroom",
        CONF_TYPE: AREA_TYPE_INTERIOR,
    }
    bath_area.entities = {
        BINARY_SENSOR_DOMAIN: [
            {
                "entity_id": "binary_sensor.bathroom_pir_motion",
                "device_class": BinarySensorDeviceClass.MOTION,
            },
            {
                "entity_id": "binary_sensor.bathroom_mmwave_occupancy",
                "device_class": BinarySensorDeviceClass.OCCUPANCY,
            },
            {
                "entity_id": "binary_sensor.bathroom_door",
                "device_class": BinarySensorDeviceClass.DOOR,
            },
        ],
        LIGHT_DOMAIN: [{"entity_id": "light.bathroom_light"}],
    }
    bath_area._state_config = {}
    bath_area.initialized = True

    hass.states.async_set("light.bathroom_light", STATE_OFF)
    hass.states.async_set("light.simply_magic_areas_light_main_bathroom", STATE_OFF)

    # Door is open (STATE_ON), mmWave has been OFF for 6 minutes, PIR stuck ON for 12 minutes
    hass.states._states["binary_sensor.bathroom_door"] = State(
        "binary_sensor.bathroom_door",
        STATE_ON,
        {"device_class": BinarySensorDeviceClass.DOOR},
        last_changed=now - timedelta(minutes=10),
    )
    hass.states._states["binary_sensor.bathroom_mmwave_occupancy"] = State(
        "binary_sensor.bathroom_mmwave_occupancy",
        STATE_OFF,
        {"device_class": BinarySensorDeviceClass.OCCUPANCY},
        last_changed=now - timedelta(minutes=6),
    )
    hass.states._states["binary_sensor.bathroom_pir_motion"] = State(
        "binary_sensor.bathroom_pir_motion",
        STATE_ON,
        {"device_class": BinarySensorDeviceClass.MOTION},
        last_changed=now - timedelta(minutes=12),
    )

    bath_sensor = AreaStateSensor(bath_area)
    bath_sensor.hass = hass
    bath_sensor._attr_name = "Main Bathroom State"
    bath_sensor.entity_id = "sensor.simply_magic_areas_state_main_bathroom"
    bath_sensor.schedule_update_ha_state = MagicMock()
    bath_sensor._sensors = [
        "binary_sensor.bathroom_pir_motion",
        "binary_sensor.bathroom_mmwave_occupancy",
        "binary_sensor.bathroom_door",
    ]
    bath_area._state_sensor = bath_sensor

    assert bath_sensor._get_sensors_state() is False
    assert bath_sensor._attr_extra_state_attributes[ATTR_IGNORED_STUCK_SENSORS] == [
        "binary_sensor.bathroom_pir_motion (mmwave_disagreement)"
    ]

    # 2. Check #5: Wasp-in-a-Box closed-door latch in Bathroom/Toilet
    #    When mmWave detects occupancy while the bathroom door is closed (STATE_OFF),
    #    and then mmWave briefly drops to OFF while the door remains closed, occupancy stays latched!
    hass.states._states["binary_sensor.bathroom_pir_motion"] = State(
        "binary_sensor.bathroom_pir_motion",
        STATE_OFF,
        {"device_class": BinarySensorDeviceClass.MOTION},
        last_changed=now - timedelta(minutes=2),
    )
    hass.states._states["binary_sensor.bathroom_door"] = State(
        "binary_sensor.bathroom_door",
        STATE_OFF,  # Door closed
        {"device_class": BinarySensorDeviceClass.DOOR},
        last_changed=now - timedelta(minutes=1),
    )
    hass.states._states["binary_sensor.bathroom_mmwave_occupancy"] = State(
        "binary_sensor.bathroom_mmwave_occupancy",
        STATE_ON,
        {"device_class": BinarySensorDeviceClass.OCCUPANCY},
        last_changed=now - timedelta(seconds=30),
    )
    assert bath_sensor._get_sensors_state() is True
    assert bath_sensor._wasp_in_box_latched is True
    assert bath_sensor._attr_extra_state_attributes[ATTR_WASP_IN_BOX_ACTIVE] is True

    # Now mmWave temporarily drops to OFF while person is still and door remains closed:
    hass.states._states["binary_sensor.bathroom_mmwave_occupancy"] = State(
        "binary_sensor.bathroom_mmwave_occupancy",
        STATE_OFF,
        {"device_class": BinarySensorDeviceClass.OCCUPANCY},
        last_changed=now,
    )
    assert bath_sensor._get_sensors_state() is True
    assert "binary_sensor.bathroom_door" in bath_sensor._attr_extra_state_attributes["active_sensors"]

    # When the bathroom door opens (STATE_OFF -> STATE_ON), Wasp-in-a-Box latch releases!
    open_door_state = State(
        "binary_sensor.bathroom_door",
        STATE_ON,
        {"device_class": BinarySensorDeviceClass.DOOR},
        last_changed=now,
    )
    hass.states._states["binary_sensor.bathroom_door"] = open_door_state
    bath_sensor._sensor_state_change(
        MagicMock(
            data={
                "entity_id": "binary_sensor.bathroom_door",
                "old_state": State("binary_sensor.bathroom_door", STATE_OFF),
                "new_state": open_door_state,
            }
        )
    )
    assert bath_sensor._wasp_in_box_latched is False

    # 3. Check #3: Human wall switch / dimmer interaction in a room with a dead-battery PIR sensor
    #    (or closed bathroom door) triggers an occupancy pulse
    bath_area.state = AreaState.AREA_STATE_CLEAR
    bath_sensor._contact_triggered = False
    hass.states._states["binary_sensor.bathroom_door"] = State(
        "binary_sensor.bathroom_door",
        STATE_OFF,
        {"device_class": BinarySensorDeviceClass.DOOR},
        last_changed=now,
    )
    new_light_st = State(
        "light.bathroom_light",
        STATE_ON,
        {"brightness": 200},
    )
    hass.states._states["light.bathroom_light"] = new_light_st
    bath_sensor._light_group_state_change(
        MagicMock(
            data={
                "entity_id": "light.bathroom_light",
                "old_state": State("light.bathroom_light", STATE_OFF),
                "new_state": new_light_st,
            }
        )
    )
    assert bath_area.state == AreaState.AREA_STATE_OCCUPIED
    bath_sensor._cleanup_timers()

    # 4. Check #4: Media player only counts when 'playing', and stale (>2h) playing media player
    #    in dark room with no active physical sensors is ignored and reported in ignored_stuck_sensors
    living_area = MagicArea.__new__(MagicArea)
    living_area.hass = hass
    living_area.name = "Living Room"
    living_area.slug = "living_room"
    living_area.id = "living_room"
    living_area.state = AreaState.AREA_STATE_CLEAR
    living_area.lighting_profile = LightingProfile.STANDARD
    living_area.sleep_mode_enabled = False
    living_area.system_control_enabled = True
    living_area.config = {
        CONF_NAME: "Living Room",
        CONF_ID: "living_room",
        CONF_TYPE: AREA_TYPE_INTERIOR,
    }
    living_area.entities = {
        BINARY_SENSOR_DOMAIN: [
            {
                "entity_id": "binary_sensor.living_room_motion",
                "device_class": BinarySensorDeviceClass.MOTION,
            }
        ],
        MEDIA_PLAYER_DOMAIN: [{"entity_id": "media_player.living_room_speaker"}],
        LIGHT_DOMAIN: [{"entity_id": "light.living_room_lamp"}],
    }
    living_area._state_config = {}
    living_area.initialized = True

    hass.states.async_set("light.living_room_lamp", STATE_OFF)
    hass.states.async_set("light.simply_magic_areas_light_living_room", STATE_OFF)
    hass.states.async_set("binary_sensor.living_room_motion", STATE_OFF)

    living_sensor = AreaStateSensor(living_area)
    living_sensor.hass = hass
    living_sensor._attr_name = "Living Room State"
    living_sensor.entity_id = "sensor.simply_magic_areas_state_living_room"
    living_sensor.schedule_update_ha_state = MagicMock()
    living_sensor._sensors = [
        "binary_sensor.living_room_motion",
        "media_player.living_room_speaker",
    ]

    # Paused / idle / on media player never holds occupancy
    for non_playing_state in (STATE_ON, STATE_IDLE, STATE_PAUSED):
        hass.states.async_set("media_player.living_room_speaker", non_playing_state)
        assert living_sensor._get_sensors_state() is False

    # Freshly playing media player holds occupancy
    hass.states._states["media_player.living_room_speaker"] = State(
        "media_player.living_room_speaker",
        STATE_PLAYING,
        {},
        last_changed=now - timedelta(minutes=20),
    )
    assert living_sensor._get_sensors_state() is True

    # Media player left playing for 3 hours in a dark room with motion OFF is ignored as stale
    hass.states._states["media_player.living_room_speaker"] = State(
        "media_player.living_room_speaker",
        STATE_PLAYING,
        {},
        last_changed=now - timedelta(hours=3),
    )
    assert living_sensor._get_sensors_state() is False
    assert living_sensor._attr_extra_state_attributes[ATTR_IGNORED_STUCK_SENSORS] == [
        "media_player.living_room_speaker (stale_background_media_player)"
    ]











