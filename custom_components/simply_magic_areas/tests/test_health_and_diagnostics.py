"""Tests for device health auditing, Home Assistant Repairs, diagnostics, and repair services."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
)
from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
)
from homeassistant.components.button import (
    DOMAIN as BUTTON_DOMAIN,
)
from homeassistant.components.button import (
    SERVICE_PRESS,
)
from homeassistant.components.light import DOMAIN as LIGHT_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import (
    device_registry as dr,
)
from homeassistant.helpers import (
    entity_registry as er,
)
from homeassistant.helpers import (
    issue_registry as ir,
)
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)

from ..base.area_lighting_profile_sensor import AreaLightingProfileSensor
from ..base.area_state_sensor import AreaStateSensor
from ..base.magic import MagicArea
from ..config.area_state import AreaState, LightingProfile
from ..const import (
    AREA_TYPE_INTERIOR,
    ATTR_UNHEALTHY_DEVICES,
    CONF_ID,
    CONF_NAME,
    CONF_TYPE,
    DATA_AREA_OBJECT,
    DOMAIN,
    MODULE_DATA,
)
from ..diagnostics import async_get_config_entry_diagnostics
from ..health import (
    ISSUE_DEAD_OR_OFFLINE_DEVICE,
    ISSUE_LOW_OR_DEAD_BATTERY,
    audit_all_areas_health,
    heal_stuck_sensors_and_dead_nodes,
    reset_area_overrides,
)


async def test_health_audit_repairs_diagnostics_and_heal_actions(
    hass: HomeAssistant,
) -> None:
    """Verify health audit detects dead Z-Wave battery/offline nodes, creates & clears HA Repairs, exports diagnostics, and heals/resets areas."""
    now = datetime.now(UTC)

    # Register a Z-Wave JS device (Node 88) in DeviceRegistry + EntityRegistry
    zwave_entry = MockConfigEntry(domain="zwave_js", title="Z-Wave JS")
    zwave_entry.add_to_hass(hass)
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)

    zwave_device = dev_reg.async_get_or_create(
        config_entry_id=zwave_entry.entry_id,
        identifiers={("zwave_js", "3223375944-88")},
        name="Pool Room by Door",
        manufacturer="HomeSeer Technologies",
        model="HS-MS100+",
    )
    ent_reg.async_get_or_create(
        BINARY_SENSOR_DOMAIN,
        "zwave_js",
        "node_88_motion",
        suggested_object_id="z_wave_plus_motion_sensor_motion_detection",
        device_id=zwave_device.id,
    )
    ent_reg.async_get_or_create(
        "sensor",
        "zwave_js",
        "node_88_battery",
        suggested_object_id="z_wave_plus_motion_sensor_battery_level",
        device_id=zwave_device.id,
    )
    ent_reg.async_get_or_create(
        "sensor",
        "zwave_js",
        "node_88_node_status",
        suggested_object_id="node_88_node_status",
        device_id=zwave_device.id,
    )
    ent_reg.async_get_or_create(
        "sensor",
        "zwave_js",
        "node_88_last_seen",
        suggested_object_id="node_88_last_seen",
        device_id=zwave_device.id,
    )
    ent_reg.async_get_or_create(
        BUTTON_DOMAIN,
        "zwave_js",
        "node_88_ping",
        suggested_object_id="node_88_ping",
        device_id=zwave_device.id,
    )
    ent_reg.async_get_or_create(
        BUTTON_DOMAIN,
        "zwave_js",
        "node_88_idle",
        suggested_object_id="z_wave_plus_motion_sensor_idle_home_security_motion_sensor_status",
        device_id=zwave_device.id,
    )

    # Set dead battery (0%), dead node_status, and 4-day old last_seen
    hass.states._states[
        "binary_sensor.z_wave_plus_motion_sensor_motion_detection"
    ] = State(
        "binary_sensor.z_wave_plus_motion_sensor_motion_detection",
        STATE_ON,
        {"device_class": BinarySensorDeviceClass.MOTION},
        last_changed=now - timedelta(hours=2),
    )
    hass.states.async_set(
        "sensor.z_wave_plus_motion_sensor_battery_level",
        "0.0",
        {"device_class": "battery", "unit_of_measurement": "%"},
    )
    hass.states.async_set("sensor.node_88_node_status", "dead")
    hass.states.async_set(
        "sensor.node_88_last_seen",
        (now - timedelta(days=4)).isoformat(),
    )
    hass.states.async_set("button.node_88_ping", "unknown")
    hass.states.async_set(
        "button.z_wave_plus_motion_sensor_idle_home_security_motion_sensor_status",
        "unknown",
    )
    hass.states._states["light.pool_room_light"] = State(
        "light.pool_room_light",
        STATE_UNAVAILABLE,
        {},
        last_changed=now - timedelta(hours=3),
    )

    area_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Pool Room",
        data={CONF_ID: "pool_room", CONF_NAME: "Pool Room", CONF_TYPE: AREA_TYPE_INTERIOR},
    )
    area_entry.add_to_hass(hass)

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

    state_sensor = AreaStateSensor(pool_room)
    state_sensor.hass = hass
    state_sensor._attr_name = "Pool Room State"
    state_sensor.entity_id = "sensor.simply_magic_areas_state_pool_room"
    state_sensor.schedule_update_ha_state = MagicMock()
    state_sensor._sensors = [
        "binary_sensor.z_wave_plus_motion_sensor_motion_detection"
    ]
    pool_room._state_sensor = state_sensor

    profile_sensor = AreaLightingProfileSensor(pool_room)
    profile_sensor.hass = hass
    profile_sensor.entity_id = "sensor.simply_magic_areas_lighting_profile_pool_room"
    profile_sensor.schedule_update_ha_state = MagicMock()

    mock_lg = MagicMock()
    mock_lg._manual_control = True
    mock_lg._manual_brightness_override = True
    mock_lg._attr_extra_state_attributes = {"manual_control": True}
    pool_room._light_group = mock_lg

    hass.data[MODULE_DATA] = {
        area_entry.entry_id: {DATA_AREA_OBJECT: pool_room},
    }

    # 1. Run health audit -> detects Z-Wave Node 88 dead battery + dead node + unavailable light
    report = audit_all_areas_health(hass, sync_repairs=True)
    assert report["areas_with_issues"] == 1
    pool_issues = report["issues_by_area"]["pool_room"]
    issue_types = {i["issue_type"] for i in pool_issues}
    assert ISSUE_LOW_OR_DEAD_BATTERY in issue_types
    assert ISSUE_DEAD_OR_OFFLINE_DEVICE in issue_types
    node_88_issues = [i for i in pool_issues if i.get("zwave_node_id") == 88]
    assert len(node_88_issues) >= 1
    assert state_sensor._attr_extra_state_attributes.get(ATTR_UNHEALTHY_DEVICES)

    # Verify Home Assistant Repairs issues were created in issue_registry
    issue_reg = ir.async_get(hass)
    sma_repairs = [
        iss for (dom, _), iss in issue_reg.issues.items() if dom == DOMAIN
    ]
    assert len(sma_repairs) >= 2

    # 2. Verify diagnostics.py returns full structured JSON snapshot
    diag = await async_get_config_entry_diagnostics(hass, area_entry)
    assert diag["area"]["slug"] == "pool_room"
    assert len(diag["health_issues"]) >= 2
    assert "lighting_profile_sensor" in diag
    assert "state_sensor" in diag

    # 3. Verify heal_stuck_sensors_and_dead_nodes presses ping button for dead Node 88
    press_calls = async_mock_service(hass, BUTTON_DOMAIN, SERVICE_PRESS)
    heal_res = heal_stuck_sensors_and_dead_nodes(hass, area_slug="pool_room")
    await hass.async_block_till_done()
    assert "button.node_88_ping" in heal_res["pressed_ping_buttons"]
    assert any(
        c.data[ATTR_ENTITY_ID] == "button.node_88_ping" for c in press_calls
    )

    # 4. Verify reset_area_overrides clears manual_control & manual_brightness_override
    reset_res = reset_area_overrides(hass, area_slug="pool_room")
    assert reset_res["reset_areas"] == ["pool_room"]
    assert mock_lg._manual_control is False
    assert mock_lg._manual_brightness_override is False

    # 5. Once battery is replaced and devices recover, re-auditing clears all Repairs issues!
    hass.states.async_set(
        "sensor.z_wave_plus_motion_sensor_battery_level",
        "100.0",
        {"device_class": "battery", "unit_of_measurement": "%"},
    )
    hass.states.async_set("sensor.node_88_node_status", "asleep")
    hass.states.async_set("sensor.node_88_last_seen", now.isoformat())
    hass.states.async_set(
        "binary_sensor.z_wave_plus_motion_sensor_motion_detection",
        STATE_OFF,
        {"device_class": BinarySensorDeviceClass.MOTION},
    )
    hass.states.async_set("light.pool_room_light", STATE_OFF)
    state_sensor._ignored_stuck_sensors = []

    clean_report = audit_all_areas_health(hass, sync_repairs=True)
    assert clean_report["total_issues"] == 0
    remaining_repairs = [
        iss for (dom, _), iss in issue_reg.issues.items() if dom == DOMAIN
    ]
    assert remaining_repairs == []


async def test_meta_area_health_rollup_and_auto_ping_dead_mains_node(
    hass: HomeAssistant,
) -> None:
    """Verify unhealthy devices roll up onto parent Meta-Areas and dead mains-powered Z-Wave nodes are auto-pinged."""
    from ..base.magic import MagicMetaArea
    from ..const import AREA_TYPE_META, CONF_CHILD_AREAS, META_AREA_INTERIOR

    zwave_entry = MockConfigEntry(domain="zwave_js", title="Z-Wave JS")
    zwave_entry.add_to_hass(hass)
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)

    # Mains-powered Z-Wave switch (no battery_level sensor) marked dead
    switch_device = dev_reg.async_get_or_create(
        config_entry_id=zwave_entry.entry_id,
        identifiers={("zwave_js", "3223375944-42")},
        name="Dining Room Dimmer",
        manufacturer="Zooz",
        model="ZEN72",
    )
    ent_reg.async_get_or_create(
        LIGHT_DOMAIN,
        "zwave_js",
        "node_42_light",
        suggested_object_id="dining_room_dimmer",
        device_id=switch_device.id,
    )
    ent_reg.async_get_or_create(
        "sensor",
        "zwave_js",
        "node_42_status",
        suggested_object_id="node_42_node_status",
        device_id=switch_device.id,
    )
    ent_reg.async_get_or_create(
        BUTTON_DOMAIN,
        "zwave_js",
        "node_42_ping",
        suggested_object_id="node_42_ping",
        device_id=switch_device.id,
    )

    hass.states.async_set("light.dining_room_dimmer", STATE_UNAVAILABLE)
    hass.states.async_set("sensor.node_42_node_status", "dead")
    hass.states.async_set("button.node_42_ping", "unknown")

    dining = MagicArea.__new__(MagicArea)
    dining.hass = hass
    dining.name = "Dining Room"
    dining.slug = "dining_room"
    dining.id = "dining_room"
    dining.state = AreaState.AREA_STATE_CLEAR
    dining.lighting_profile = LightingProfile.STANDARD
    dining.sleep_mode_enabled = False
    dining.system_control_enabled = True
    dining.config = {
        CONF_NAME: "Dining Room",
        CONF_ID: "dining_room",
        CONF_TYPE: AREA_TYPE_INTERIOR,
    }
    dining.entities = {LIGHT_DOMAIN: [{"entity_id": "light.dining_room_dimmer"}]}
    dining._state_config = {}
    dining.initialized = True

    dining_sensor = AreaStateSensor(dining)
    dining_sensor.hass = hass
    dining_sensor._attr_name = "Dining Room State"
    dining_sensor.entity_id = "sensor.simply_magic_areas_state_dining_room"
    dining_sensor.schedule_update_ha_state = MagicMock()
    dining._state_sensor = dining_sensor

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
        CONF_CHILD_AREAS: ["dining_room"],
    }
    interior.entities = {}
    interior._state_config = {}
    interior.initialized = True

    interior_sensor = AreaStateSensor(interior)
    interior_sensor.hass = hass
    interior_sensor._attr_name = "Interior State"
    interior_sensor.entity_id = "sensor.simply_magic_areas_state_interior"
    interior_sensor.schedule_update_ha_state = MagicMock()
    interior._state_sensor = interior_sensor

    hass.data[MODULE_DATA] = {
        "entry_dining": {DATA_AREA_OBJECT: dining},
        "entry_interior": {DATA_AREA_OBJECT: interior},
    }

    press_calls = async_mock_service(hass, BUTTON_DOMAIN, SERVICE_PRESS)
    res = audit_all_areas_health(
        hass, sync_repairs=True, auto_ping_dead_mains=True, refresh_stuck_rooms=True
    )
    await hass.async_block_till_done()

    # 1. Dead mains-powered Node 42 was auto-pinged
    assert "button.node_42_ping" in res.get("auto_pinged_buttons", [])
    assert len(press_calls) == 1

    # 2. Parent Interior Meta-Area rolled up Dining Room's unhealthy device
    rolled = interior_sensor._attr_extra_state_attributes.get(ATTR_UNHEALTHY_DEVICES)
    assert rolled
    assert any("[Dining Room]" in item and "Node 42" in item for item in rolled)


async def test_esphome_mmwave_reload_and_safe_restart_recovery(
    hass: HomeAssistant,
) -> None:
    """Verify unavailable ESPHome mmWave devices trigger ConfigEntry reload and stuck-ON mmWave devices press safe restart (never factory_reset)."""
    from unittest.mock import AsyncMock, patch

    now = datetime.now(UTC)

    esphome_entry_unavail = MockConfigEntry(domain="esphome", title="Mmwave Toilet")
    esphome_entry_unavail.add_to_hass(hass)
    esphome_entry_stuck = MockConfigEntry(domain="esphome", title="Mmwave Kitchen")
    esphome_entry_stuck.add_to_hass(hass)

    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)

    # Device 1: Unavailable ESPHome mmWave sensor after HA recovery
    dev_unavail = dev_reg.async_get_or_create(
        config_entry_id=esphome_entry_unavail.entry_id,
        identifiers={("esphome", "mmwave_toilet_mac")},
        name="Mmwave toilet",
        manufacturer="ESPHome",
        model="LD2410",
    )
    ent_reg.async_get_or_create(
        BINARY_SENSOR_DOMAIN,
        "esphome",
        "mmwave_toilet_presence",
        suggested_object_id="mmwave_toilet_presence",
        device_id=dev_unavail.id,
    )
    hass.states.async_set(
        "binary_sensor.mmwave_toilet_presence",
        STATE_UNAVAILABLE,
        {"device_class": BinarySensorDeviceClass.OCCUPANCY},
    )

    # Device 2: Online ESPHome mmWave sensor stuck ON for 3 hours with lights OFF,
    # exposing BOTH a dangerous factory_reset button and a safe restart_ld2410 button
    dev_stuck = dev_reg.async_get_or_create(
        config_entry_id=esphome_entry_stuck.entry_id,
        identifiers={("esphome", "mmwave_kitchen_mac")},
        name="Mmwave kitchen",
        manufacturer="ESPHome",
        model="LD2410",
    )
    ent_reg.async_get_or_create(
        BINARY_SENSOR_DOMAIN,
        "esphome",
        "mmwave_kitchen_presence",
        suggested_object_id="mmwave_kitchen_presence",
        device_id=dev_stuck.id,
    )
    ent_reg.async_get_or_create(
        BUTTON_DOMAIN,
        "esphome",
        "mmwave_kitchen_factory_reset",
        suggested_object_id="mmwave_kitchen_factory_reset",
        device_id=dev_stuck.id,
    )
    ent_reg.async_get_or_create(
        BUTTON_DOMAIN,
        "esphome",
        "mmwave_kitchen_restart_ld2410",
        suggested_object_id="mmwave_kitchen_restart_ld2410",
        device_id=dev_stuck.id,
    )

    hass.states._states["binary_sensor.mmwave_kitchen_presence"] = State(
        "binary_sensor.mmwave_kitchen_presence",
        STATE_ON,
        {"device_class": BinarySensorDeviceClass.OCCUPANCY},
        last_changed=now - timedelta(hours=3),
    )
    hass.states.async_set("button.mmwave_kitchen_factory_reset", "unknown")
    hass.states.async_set("button.mmwave_kitchen_restart_ld2410", "unknown")
    hass.states.async_set("light.kitchen_light", STATE_OFF)
    hass.states.async_set("light.simply_magic_areas_light_kitchen", STATE_OFF)

    toilet = MagicArea.__new__(MagicArea)
    toilet.hass = hass
    toilet.name = "Toilet"
    toilet.slug = "toilet"
    toilet.id = "toilet"
    toilet.state = AreaState.AREA_STATE_CLEAR
    toilet.lighting_profile = LightingProfile.STANDARD
    toilet.sleep_mode_enabled = False
    toilet.system_control_enabled = True
    toilet.config = {CONF_NAME: "Toilet", CONF_ID: "toilet", CONF_TYPE: AREA_TYPE_INTERIOR}
    toilet.entities = {
        BINARY_SENSOR_DOMAIN: [{"entity_id": "binary_sensor.mmwave_toilet_presence"}]
    }
    toilet._state_config = {}
    toilet.initialized = True
    toilet_sensor = AreaStateSensor(toilet)
    toilet_sensor.hass = hass
    toilet_sensor._attr_name = "Toilet State"
    toilet_sensor.entity_id = "sensor.simply_magic_areas_state_toilet"
    toilet_sensor.schedule_update_ha_state = MagicMock()
    toilet_sensor._sensors = ["binary_sensor.mmwave_toilet_presence"]
    toilet._state_sensor = toilet_sensor

    kitchen = MagicArea.__new__(MagicArea)
    kitchen.hass = hass
    kitchen.name = "Kitchen"
    kitchen.slug = "kitchen"
    kitchen.id = "kitchen"
    kitchen.state = AreaState.AREA_STATE_OCCUPIED
    kitchen.lighting_profile = LightingProfile.STANDARD
    kitchen.sleep_mode_enabled = False
    kitchen.system_control_enabled = True
    kitchen.config = {CONF_NAME: "Kitchen", CONF_ID: "kitchen", CONF_TYPE: AREA_TYPE_INTERIOR}
    kitchen.entities = {
        BINARY_SENSOR_DOMAIN: [{"entity_id": "binary_sensor.mmwave_kitchen_presence"}],
        LIGHT_DOMAIN: [{"entity_id": "light.kitchen_light"}],
    }
    kitchen._state_config = {}
    kitchen.initialized = True
    kitchen_sensor = AreaStateSensor(kitchen)
    kitchen_sensor.hass = hass
    kitchen_sensor._attr_name = "Kitchen State"
    kitchen_sensor.entity_id = "sensor.simply_magic_areas_state_kitchen"
    kitchen_sensor.schedule_update_ha_state = MagicMock()
    kitchen_sensor._sensors = ["binary_sensor.mmwave_kitchen_presence"]
    kitchen._state_sensor = kitchen_sensor

    hass.data[MODULE_DATA] = {
        "entry_toilet": {DATA_AREA_OBJECT: toilet},
        "entry_kitchen": {DATA_AREA_OBJECT: kitchen},
    }

    press_calls = async_mock_service(hass, BUTTON_DOMAIN, SERVICE_PRESS)
    with patch.object(
        hass.config_entries, "async_reload", new_callable=AsyncMock
    ) as mock_reload:
        res = audit_all_areas_health(
            hass,
            sync_repairs=True,
            auto_ping_dead_mains=True,
            refresh_stuck_rooms=False,
        )
        await hass.async_block_till_done()

        # 1. Unavailable ESPHome mmWave device triggered ConfigEntry reload
        assert esphome_entry_unavail.entry_id in res.get("reloaded_esphome_entries", [])
        mock_reload.assert_awaited_once_with(esphome_entry_unavail.entry_id)

        # 2. Frozen ESPHome mmWave device pressed ONLY the safe restart_ld2410 button (never factory_reset)
        assert "button.mmwave_kitchen_restart_ld2410" in res.get(
            "restarted_esphome_buttons", []
        )
        pressed_ids = [c.data[ATTR_ENTITY_ID] for c in press_calls]
        assert "button.mmwave_kitchen_restart_ld2410" in pressed_ids
        assert "button.mmwave_kitchen_factory_reset" not in pressed_ids


