"""Select control for magic areas, tracks the state as an enum."""

import logging
import re
import threading
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta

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
from homeassistant.components.media_player import DOMAIN as MEDIA_PLAYER_DOMAIN
from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
)
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_ENTITY_ID,
    STATE_OFF,
    STATE_ON,
    STATE_PLAYING,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import Event, EventStateChangedData, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from ..config.area_state import AreaState, LightingProfile
from ..config.entity_names import EntityNames
from ..const import (
    ATTR_ACTIVE_AREAS,
    ATTR_ACTIVE_SENSORS,
    ATTR_AREAS,
    ATTR_CLEAR_TIMEOUT,
    ATTR_CLEAR_TIMEOUT_TS,
    ATTR_EXTENDED_TIMEOUT,
    ATTR_EXTENDED_TIMEOUT_TS,
    ATTR_FILTERED_FAN_SENSORS,
    ATTR_HUMIDITY_ON,
    ATTR_IGNORED_STUCK_SENSORS,
    ATTR_LAST_ACTIVE_SENSORS,
    ATTR_LAST_OFF_TIME,
    ATTR_LIGHTING_PROFILE,
    ATTR_MANUAL_CONTROL,
    ATTR_PRESENCE_SENSORS,
    ATTR_RADAR_FAN_OVERRIDE_SENSORS,
    ATTR_STATE,
    ATTR_STATE_REASON,
    ATTR_TYPE,
    ATTR_UNHEALTHY_DEVICES,
    ATTR_WASP_IN_BOX_ACTIVE,
    CONF_CHILD_AREAS,
    CONF_CLEAR_TIMEOUT,
    CONF_EXTENDED_TIMEOUT,
    CONF_FEATURE_ADVANCED_LIGHT_GROUPS,
    CONF_FEATURE_HUMIDITY,
    CONF_HUMIDITY_DEADBAND,
    CONF_HUMIDITY_DELTA_SHUTOFF,
    CONF_HUMIDITY_DELTA_THRESHOLD,
    CONF_HUMIDITY_PRESENCE_GATE_TIME,
    CONF_HUMIDITY_TREND_DOWN_CUT_OFF,
    CONF_HUMIDITY_TREND_UP_CUT_OFF,
    CONF_HUMIDITY_ZERO_WAIT_TIME,
    CONF_INCLUDE_ENTITIES,
    CONF_MMWAVE_FAN_FILTER,
    CONF_MQTT_ROOM_PRESENCE,
    CONF_ON_STATES,
    CONF_PRESENCE_DEVICE_PLATFORMS,
    CONF_PRESENCE_SENSOR_DEVICE_CLASS,
    CONF_REFERENCE_HUMIDITY_SENSOR,
    CONF_TYPE,
    CONF_UNOCCUPIED_WHEN_LIGHTS_OFF,
    CONF_UPDATE_INTERVAL,
    CONTACT_SENSOR_DEVICE_CLASSES,
    DATA_AREA_OBJECT,
    DEFAULT_HUMIDITY_DEADBAND,
    DEFAULT_HUMIDITY_DELTA_SHUTOFF,
    DEFAULT_HUMIDITY_DELTA_THRESHOLD,
    DEFAULT_HUMIDITY_PRESENCE_GATE_TIME,
    DEFAULT_HUMIDITY_TREND_DOWN_CUT_OFF,
    DEFAULT_HUMIDITY_TREND_UP_CUT_OFF,
    DEFAULT_HUMIDITY_ZERO_WAIT_TIME,
    DEFAULT_MANUAL_OFF_CLEAR_TIMEOUT,
    DEFAULT_MMWAVE_FAN_FILTER,
    DEFAULT_MQTT_ROOM_PRESENCE,
    DEFAULT_ON_STATES,
    DEFAULT_PIR_MMWAVE_DISAGREEMENT_TIMEOUT,
    DEFAULT_PIR_SIBLING_DISAGREEMENT_TIMEOUT,
    DEFAULT_PRESENCE_DEVICE_PLATFORMS,
    DEFAULT_PRESENCE_DEVICE_SENSOR_CLASS,
    DEFAULT_STALE_MEDIA_PLAYER_NIGHT_TIMEOUT,
    DEFAULT_STUCK_MOTION_SENSOR_TIMEOUT,
    DEFAULT_UNOCCUPIED_WHEN_LIGHTS_OFF,
    DEFAULT_UPDATE_INTERVAL,
    DEFAULT_WASP_IN_BOX_MAX_HOLD_TIMEOUT,
    EXHAUST_AREA_KEYWORDS,
    INVALID_STATES,
    MODULE_DATA,
)
from ..ml.mmwave_filter import MMWaveFanFilter
from ..util import call_service_non_blocking
from .entities import MagicEntity
from .magic import ControlType, MagicArea

_LOGGER = logging.getLogger(__name__)

ATTR_HUMIDITY_ZERO_TS = "humidity_zero_ts"


class AreaStateSensor(MagicEntity, SensorEntity):
    """Create an area presence select entity that tracks the current occupied state."""

    def __init__(self, area: MagicArea) -> None:
        """Initialize the area presence select."""

        SensorEntity.__init__(self)
        MagicEntity.__init__(
            self, area=area, domain=SENSOR_DOMAIN, translation_key="state"
        )

        self._attr_options = [
            AreaState.AREA_STATE_CLEAR,
            AreaState.AREA_STATE_OCCUPIED,
            AreaState.AREA_STATE_EXTENDED,
            AreaState.AREA_STATE_MANUAL,
        ]
        self._attr_native_value = AreaState.AREA_STATE_CLEAR
        self._attr_extra_state_attributes = {}
        self._attr_device_class = SensorDeviceClass.ENUM

        self._last_off_time: datetime = datetime.now(UTC) - timedelta(days=2)  # type: ignore
        self._last_manual_off_time: datetime | None = None
        self._clear_timeout_callback: Callable[[], None] | None = None
        self._extended_timeout_callback: Callable[[], None] | None = None
        self._sensors: list[str] = []
        self._mqqt_room_sensors: list[str] = []
        self._mode: str = "one"
        self._sensor_changed_in_extended: bool = False
        self._contact_triggered: bool = False
        self._filtered_fan_sensors: list[str] = []
        self._ignored_stuck_sensors: list[str] = []
        self._last_state_reason: str | None = None
        self._wasp_in_box_latched: bool = False
        self._wasp_in_box_since: datetime | None = None
        self._mmwave_filter: MMWaveFanFilter = MMWaveFanFilter(area.hass, area)

    async def async_added_to_hass(self) -> None:
        """Call to add the system to hass."""
        _LOGGER.info("%s: added to hass", self.area.name)
        self.area._state_sensor = self
        await super().async_added_to_hass()
        await self._restore_state()
        await self._load_attributes()
        self._load_presence_sensors()

        # Setup the listeners
        await self._setup_listeners()

        _LOGGER.debug(  # type: ignore
            "%s: Select initialized %s %s %s",
            self.unique_id,
            self.entity_id,
            self.name,
            self.translation_key,
        )  # type: ignore
        self.async_on_remove(self._cleanup_timers)

    async def _restore_state(self) -> None:
        """Restore the state of the select entity on initialize."""
        last_state = await self.async_get_last_state()

        self.schedule_update_ha_state()
        if last_state is None:
            _LOGGER.debug("%s: New select created", self.name)  # type: ignore
            self._attr_native_value = AreaState.AREA_STATE_CLEAR
            self.area.state = AreaState.AREA_STATE_CLEAR
        else:
            _LOGGER.debug(  # type: ignore
                "%s: Select restored [state=%s]",
                self.name,
                last_state.state,
            )  # type: ignore
            if last_state.state in ("bright", "sleep", "accented"):
                restored_state = AreaState.AREA_STATE_OCCUPIED
            elif last_state.state in self._attr_options:
                restored_state = AreaState(last_state.state)
            else:
                restored_state = AreaState.AREA_STATE_CLEAR

            self.area.state = restored_state
            self._attr_native_value = restored_state
            self._attr_extra_state_attributes = dict(last_state.attributes)  # type: ignore
            for reserved_attr in ("options", "friendly_name", "device_class", "icon"):
                self._attr_extra_state_attributes.pop(reserved_attr, None)

            # Persistent timer restoration
            if (
                ATTR_LAST_OFF_TIME in last_state.attributes
                and last_state.attributes[ATTR_LAST_OFF_TIME] is not None
            ):
                try:
                    self._last_off_time = datetime.fromtimestamp(
                        float(last_state.attributes[ATTR_LAST_OFF_TIME]), UTC
                    )
                except (ValueError, TypeError):
                    pass

            now_ts = datetime.now(UTC).timestamp()

            # Restore persistent extended timeout
            if self.area.state == AreaState.AREA_STATE_EXTENDED:
                target_ts = last_state.attributes.get(ATTR_EXTENDED_TIMEOUT_TS)
                if target_ts is not None:
                    try:
                        remaining = int(float(target_ts) - now_ts)
                        if remaining > 0:
                            self._set_extended_timeout(remaining)
                        else:
                            self._remove_extended_timeout()
                    except (ValueError, TypeError):
                        pass

            # Restore persistent clear timeout
            elif last_state.attributes.get("clear"):
                target_ts = last_state.attributes.get(ATTR_CLEAR_TIMEOUT_TS)
                if target_ts is not None:
                    try:
                        remaining = int(float(target_ts) - now_ts)
                        if remaining > 0:
                            self._set_clear_timeout(remaining)
                        else:
                            self._remove_clear_timeout()
                    except (ValueError, TypeError):
                        pass

        self._trigger_update_state()

    async def _setup_listeners(self) -> None:
        _LOGGER.debug("%s: Called '_setup_listeners'", self.name)  # type: ignore
        if not self.hass.is_running:
            _LOGGER.debug("%s: Cancelled '_setup_listeners'", self.name)  # type: ignore
            return

        # Track presence sensor
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, self._sensors, self._sensor_state_change
            )
        )

        # Track room presence.
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, self._mqqt_room_sensors, self._group_entity_state_change
            )
        )

        # Track humidity trend sensor
        humidity_trend = self.area.simply_magic_entity_id(
            SENSOR_DOMAIN, EntityNames.HUMIDITY_STATISTICS
        )
        if self.hass.states.get(humidity_trend) is not None:
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, [humidity_trend], self._humidity_sensor_change
                )
            )

        # Track system control switch
        sys_control_ids: list[str] = [
            self.area.simply_magic_entity_id(
                SWITCH_DOMAIN, EntityNames.SYSTEM_CONTROL
            )
        ]
        if getattr(self.area, "slug", None):
            slug_sw_id = self.area.simply_magic_entity_id(
                SWITCH_DOMAIN,
                EntityNames.SYSTEM_CONTROL,
                area_name=self.area.slug,
            )
            if slug_sw_id not in sys_control_ids:
                sys_control_ids.append(slug_sw_id)
        sw_obj = getattr(self.area, "_system_control_switch", None)
        if (
            sw_obj is not None
            and getattr(sw_obj, "entity_id", None)
            and sw_obj.entity_id not in sys_control_ids
        ):
            sys_control_ids.append(sw_obj.entity_id)
        self.async_on_remove(
            async_track_state_change_event(
                self.hass,
                sys_control_ids,
                self._group_entity_state_change,
            )
        )

        # Track lighting profile changes to update attribute
        self.async_on_remove(
            async_track_state_change_event(
                self.hass,
                [
                    self.area.simply_magic_entity_id(
                        SENSOR_DOMAIN, EntityNames.LIGHTING_PROFILE
                    )
                ],
                self._lighting_profile_changed,
            )
        )

        # Track area light group and child lights for manual turn-off or bedroom lights-off unoccupied detection
        tracked_lights = self._get_area_and_child_light_entities()
        if not self.area.is_meta():
            area_light_group = self.area.simply_magic_entity_id(
                LIGHT_DOMAIN, EntityNames.LIGHT
            )
            if area_light_group not in tracked_lights:
                tracked_lights.append(area_light_group)
        if tracked_lights:
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass,
                    tracked_lights,
                    self._light_group_state_change,
                )
            )

        # Timed self update
        delta = timedelta(
            seconds=self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS).get(
                CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL
            )
        )
        self.async_on_remove(
            async_track_time_interval(self.hass, self._update_state, delta)
        )

    def _is_lights_off_unoccupied_enabled(self) -> bool:
        """Return True if this area should be marked unoccupied whenever all its lights are off."""
        if CONF_UNOCCUPIED_WHEN_LIGHTS_OFF in self.area.config:
            return bool(self.area.config.get(CONF_UNOCCUPIED_WHEN_LIGHTS_OFF))
        if self.area.is_bedroom_meta() or (
            not self.area.is_meta() and bool(self.area.config.get(CONF_CHILD_AREAS))
        ):
            return DEFAULT_UNOCCUPIED_WHEN_LIGHTS_OFF
        return False

    def _get_area_and_child_light_entities(self) -> list[str]:
        """Collect light entities across this area and any tied child areas."""
        cached = getattr(self, "_cached_area_and_child_lights", None)
        if cached is not None:
            return list(cached)
        light_ids: list[str] = []
        for ent in self.area.entities.get(LIGHT_DOMAIN, []):
            ent_id = ent.get(ATTR_ENTITY_ID) if isinstance(ent, dict) else None
            if ent_id and ent_id not in light_ids:
                light_ids.append(ent_id)

        child_slugs: list[str] = []
        if self.area.is_meta():
            child_slugs.extend(self.area.get_child_areas())
        else:
            configured_children = self.area.config.get(CONF_CHILD_AREAS, [])
            if isinstance(configured_children, list):
                child_slugs.extend(str(c) for c in configured_children if c)

        for child_slug in child_slugs:
            child_light_group = self.area.simply_magic_entity_id(
                LIGHT_DOMAIN, EntityNames.LIGHT, area_name=child_slug
            )
            if child_light_group not in light_ids:
                light_ids.append(child_light_group)
            for entry_data in self.hass.data.get(MODULE_DATA, {}).values():
                if not isinstance(entry_data, dict):
                    continue
                child_area = entry_data.get(DATA_AREA_OBJECT)
                if child_area is not None and (
                    child_area.slug == child_slug
                    or child_area.id == child_slug
                    or child_area.name.lower() == child_slug.lower()
                ):
                    for ent in child_area.entities.get(LIGHT_DOMAIN, []):
                        ent_id = (
                            ent.get(ATTR_ENTITY_ID) if isinstance(ent, dict) else None
                        )
                        if ent_id and ent_id not in light_ids:
                            light_ids.append(ent_id)
        if light_ids:
            self._cached_area_and_child_lights = list(light_ids)
        return light_ids

    def _are_all_area_lights_off(self) -> bool:
        """Return True if at least one light state is tracked and all tracked lights are OFF."""
        light_ids = self._get_area_and_child_light_entities()
        if not self.area.is_meta():
            area_light_group = self.area.simply_magic_entity_id(
                LIGHT_DOMAIN, EntityNames.LIGHT
            )
            if area_light_group not in light_ids:
                light_ids.append(area_light_group)

        valid_states = [
            self.hass.states.get(eid)
            for eid in light_ids
            if self.hass.states.get(eid) is not None
            and self.hass.states.get(eid).state not in INVALID_STATES  # type: ignore[union-attr]
        ]
        if not valid_states:
            return False
        return all(st.state == STATE_OFF for st in valid_states if st is not None)

    def _is_contact_sensor(
        self, sensor_id: str, entity_state: State | None = None
    ) -> bool:
        """Return True if the sensor is a door/window/opening contact sensor."""
        if not sensor_id.startswith(f"{BINARY_SENSOR_DOMAIN}."):
            return False
        state = entity_state or self.hass.states.get(sensor_id)
        if state is not None:
            dev_class = state.attributes.get(ATTR_DEVICE_CLASS)
            if dev_class in CONTACT_SENSOR_DEVICE_CLASSES:
                return True
        for entity_meta in self.area.entities.get(BINARY_SENSOR_DOMAIN, []):
            if (
                entity_meta.get(ATTR_ENTITY_ID) == sensor_id
                and entity_meta.get(ATTR_DEVICE_CLASS) in CONTACT_SENSOR_DEVICE_CLASSES
            ):
                return True
        return False

    def _is_mmwave_or_occupancy_sensor(
        self, sensor_id: str, entity_state: State | None = None
    ) -> bool:
        """Return True if the sensor is an mmWave / radar / continuous occupancy or presence binary sensor."""
        if not sensor_id.startswith(f"{BINARY_SENSOR_DOMAIN}."):
            return False
        if self._is_contact_sensor(sensor_id, entity_state):
            return False
        state = entity_state or self.hass.states.get(sensor_id)
        if state is not None:
            dev_class = state.attributes.get(ATTR_DEVICE_CLASS)
            if dev_class in (
                BinarySensorDeviceClass.OCCUPANCY,
                BinarySensorDeviceClass.PRESENCE,
                "occupancy",
                "presence",
            ):
                return True
        if isinstance(getattr(self.area, "entities", None), dict):
            for entity_meta in self.area.entities.get(BINARY_SENSOR_DOMAIN, []):
                if (
                    isinstance(entity_meta, dict)
                    and entity_meta.get(ATTR_ENTITY_ID) == sensor_id
                ):
                    dev_class = entity_meta.get(ATTR_DEVICE_CLASS)
                    if dev_class in (
                        BinarySensorDeviceClass.OCCUPANCY,
                        BinarySensorDeviceClass.PRESENCE,
                        "occupancy",
                        "presence",
                    ):
                        return True
        sensor_lower = sensor_id.lower()
        return any(
            kw in sensor_lower
            for kw in ("mmwave", "radar", "occupancy", "presence")
        )

    def _is_enclosed_bathroom_or_toilet_area(self) -> bool:
        """Return True if this area is a bathroom, toilet, powder room, WC, or en-suite."""
        if self.area.is_meta() or self.area.is_exterior():
            return False
        tokens = " ".join(
            [
                str(getattr(self.area, "slug", "") or "").lower(),
                str(getattr(self.area, "id", "") or "").lower(),
                str(getattr(self.area, "name", "") or "").lower(),
            ]
        )
        return any(kw in tokens for kw in EXHAUST_AREA_KEYWORDS)

    def _get_area_door_contact_sensors(self) -> list[str]:
        """Return door/opening contact binary sensors in this area."""
        doors: list[str] = []
        for sid in self._sensors:
            if self._is_contact_sensor(sid):
                doors.append(sid)
        if isinstance(getattr(self.area, "entities", None), dict):
            for ent_meta in self.area.entities.get(BINARY_SENSOR_DOMAIN, []):
                if not isinstance(ent_meta, dict):
                    continue
                eid = ent_meta.get(ATTR_ENTITY_ID)
                if eid and eid not in doors and self._is_contact_sensor(eid):
                    doors.append(eid)
        return doors

    def _are_all_area_doors_closed(self) -> bool:
        """Return True if the area has at least one door contact sensor and all of them are currently closed (STATE_OFF)."""
        doors = self._get_area_door_contact_sensors()
        if not doors:
            return False
        valid_doors = []
        for did in doors:
            st = self.hass.states.get(did)
            if st is not None and st.state not in INVALID_STATES:
                valid_doors.append(st)
        if not valid_doors:
            return False
        return all(st.state == STATE_OFF for st in valid_doors)

    def _is_pir_motion_sensor(
        self, sensor_id: str, entity_state: State | None = None
    ) -> bool:
        """Return True if the sensor is a PIR motion binary sensor (not mmWave occupancy/presence)."""
        if not sensor_id.startswith(f"{BINARY_SENSOR_DOMAIN}."):
            return False
        state = entity_state or self.hass.states.get(sensor_id)
        if state is not None:
            dev_class = state.attributes.get(ATTR_DEVICE_CLASS)
            if dev_class in (
                BinarySensorDeviceClass.OCCUPANCY,
                BinarySensorDeviceClass.PRESENCE,
                "occupancy",
                "presence",
            ):
                return False
            if dev_class in (BinarySensorDeviceClass.MOTION, "motion"):
                return True
        if isinstance(getattr(self.area, "entities", None), dict):
            for entity_meta in self.area.entities.get(BINARY_SENSOR_DOMAIN, []):
                if isinstance(entity_meta, dict) and entity_meta.get(ATTR_ENTITY_ID) == sensor_id:
                    dev_class = entity_meta.get(ATTR_DEVICE_CLASS)
                    if dev_class in (
                        BinarySensorDeviceClass.OCCUPANCY,
                        BinarySensorDeviceClass.PRESENCE,
                        "occupancy",
                        "presence",
                    ):
                        return False
                    if dev_class in (BinarySensorDeviceClass.MOTION, "motion"):
                        return True
        sensor_lower = sensor_id.lower()
        return (
            "motion" in sensor_lower
            and "mmwave" not in sensor_lower
            and "radar" not in sensor_lower
        )

    def _is_any_area_light_on(self) -> bool:
        """Return True if any tracked light in this area or its child areas is currently ON."""
        light_ids = self._get_area_and_child_light_entities()
        if not self.area.is_meta():
            area_light_group = self.area.simply_magic_entity_id(
                LIGHT_DOMAIN, EntityNames.LIGHT
            )
            if area_light_group not in light_ids:
                light_ids.append(area_light_group)
        for eid in light_ids:
            st = self.hass.states.get(eid)
            if st is not None and st.state == STATE_ON:
                return True
        return False

    def _get_sibling_entity_ids_for_sensor(self, sensor_id: str) -> list[str]:
        """Return all sibling entity IDs on the same Home Assistant device or matching prefix/suffix."""
        siblings: list[str] = []
        if self.hass is None:
            return siblings

        with suppress(Exception):
            ent_reg = er.async_get(self.hass)
            entry = ent_reg.async_get(sensor_id)
            if entry is not None and entry.device_id:
                for dev_entry in er.async_entries_for_device(
                    ent_reg, entry.device_id, include_disabled_entities=False
                ):
                    if dev_entry.entity_id != sensor_id and dev_entry.entity_id not in siblings:
                        siblings.append(dev_entry.entity_id)

        if isinstance(getattr(self.area, "entities", None), dict):
            for domain_ents in self.area.entities.values():
                if not isinstance(domain_ents, list):
                    continue
                for ent_meta in domain_ents:
                    eid = ent_meta.get(ATTR_ENTITY_ID) if isinstance(ent_meta, dict) else None
                    if eid and eid != sensor_id and eid not in siblings:
                        siblings.append(eid)

        # Also match common Z-Wave / Zigbee entity naming patterns in hass.states
        # e.g. binary_sensor.z_wave_plus_motion_sensor_motion_detection_5 ->
        #      sensor.z_wave_plus_motion_sensor_battery_level_5
        #      button.z_wave_plus_motion_sensor_idle_home_security_motion_sensor_status_5
        obj_id = sensor_id.split(".", 1)[-1]
        m = re.match(
            r"^(?P<base>.+?)_(?:motion_detection|sensor_state_motion|motion|occupancy|presence)(?P<suffix>_\d+)?$",
            obj_id,
        )
        if m:
            base = m.group("base")
            suffix = m.group("suffix") or ""
            candidate_ids = [
                f"{SENSOR_DOMAIN}.{base}_battery_level{suffix}",
                f"{SENSOR_DOMAIN}.{base}_battery{suffix}",
                f"{BINARY_SENSOR_DOMAIN}.{base}_replace_battery_now{suffix}",
                f"{BINARY_SENSOR_DOMAIN}.{base}_low_battery_level{suffix}",
                f"{BINARY_SENSOR_DOMAIN}.{base}_low_battery{suffix}",
                f"{SENSOR_DOMAIN}.{base}_node_status{suffix}",
                f"{SENSOR_DOMAIN}.{base}_last_seen{suffix}",
                f"{BUTTON_DOMAIN}.{base}_idle_home_security_motion_sensor_status{suffix}",
            ]
            for cid in candidate_ids:
                if cid not in siblings and self.hass.states.get(cid) is not None:
                    siblings.append(cid)

        return siblings

    def _is_sensor_device_battery_dead_or_offline(
        self, sensor_id: str, entity_state: State | None = None
    ) -> bool:
        """Return True if the sensor's parent device has a dead battery (0%), replace_battery_now=on, node_status=dead, or stale last_seen (>24h old while stuck ON)."""
        if self.hass is None or self.area.is_meta():
            return False
        state = entity_state or self.hass.states.get(sensor_id)
        if state is None:
            return False

        # 1. Check direct battery attributes on the sensor itself
        for batt_attr in ("battery_level", "battery"):
            raw_batt = state.attributes.get(batt_attr)
            if raw_batt is not None:
                with suppress(ValueError, TypeError):
                    if float(raw_batt) <= 0.0:
                        return True

        siblings = self._get_sibling_entity_ids_for_sensor(sensor_id)
        now = datetime.now(UTC)
        sensor_last_changed = getattr(state, "last_changed", None)

        for sib_id in siblings:
            sib_state = self.hass.states.get(sib_id)
            if sib_state is None or sib_state.state in INVALID_STATES:
                continue
            sib_lower = sib_id.lower()
            sib_dev_class = sib_state.attributes.get(ATTR_DEVICE_CLASS)

            # Check numeric battery level sensor (0% = depleted battery)
            if sib_id.startswith(f"{SENSOR_DOMAIN}.") and (
                sib_dev_class == SensorDeviceClass.BATTERY
                or "_battery_level" in sib_lower
                or sib_lower.endswith("_battery")
            ):
                with suppress(ValueError, TypeError):
                    if float(sib_state.state) <= 0.0:
                        return True

            # Check binary_sensor.*_replace_battery_now
            if (
                sib_id.startswith(f"{BINARY_SENSOR_DOMAIN}.")
                and "replace_battery" in sib_lower
                and sib_state.state == STATE_ON
            ):
                return True

            # Check Z-Wave node_status == dead
            if (
                sib_id.startswith(f"{SENSOR_DOMAIN}.")
                and "node_status" in sib_lower
                and sib_state.state.lower() == "dead"
            ):
                return True

            # Check Z-Wave / device last_seen timestamp:
            # 1) If the device hasn't been seen for > 24 hours (and last_seen is older than
            #    the motion sensor's restored last_changed timestamp), its ON state is a stale
            #    cached state from an offline/dead battery node.
            # 2) If the Z-Wave node woke up for its periodic check-in (last_seen updated >= 30 min
            #    AFTER motion_sensor.last_changed) while motion_sensor.last_changed has been stuck
            #    ON for > 30 min without re-triggering, the node missed its "Idle" packet.
            if sib_id.startswith(f"{SENSOR_DOMAIN}.") and "last_seen" in sib_lower:
                last_seen_dt = dt_util.parse_datetime(str(sib_state.state))
                if last_seen_dt is not None:
                    last_seen_utc = dt_util.as_utc(last_seen_dt)
                    if (now - last_seen_utc).total_seconds() > 86400 and (
                        not isinstance(sensor_last_changed, datetime)
                        or last_seen_utc < (sensor_last_changed - timedelta(minutes=5))
                    ):
                        return True
                    if (
                        isinstance(sensor_last_changed, datetime)
                        and (now - sensor_last_changed).total_seconds() > 1800
                        and (last_seen_utc - sensor_last_changed).total_seconds() > 1800
                        and not self._is_any_area_light_on()
                    ):
                        return True

        return False

    def _try_press_zwave_idle_motion_button(self, sensor_id: str) -> None:
        """If a Z-Wave PIR motion sensor is stuck ON, press its sibling Z-Wave JS idle_home_security_motion_sensor_status button (rate-limited)."""
        if self.hass is None:
            return
        now_ts = datetime.now(UTC).timestamp()
        last_press_map: dict[str, float] = getattr(
            self, "_last_zwave_idle_press_ts", {}
        )
        if now_ts - last_press_map.get(sensor_id, 0.0) < 300.0:
            return

        for sib_id in self._get_sibling_entity_ids_for_sensor(sensor_id):
            if (
                sib_id.startswith(f"{BUTTON_DOMAIN}.")
                and "idle_home_security_motion_sensor_status" in sib_id.lower()
            ):
                last_press_map[sensor_id] = now_ts
                self._last_zwave_idle_press_ts = last_press_map
                _LOGGER.info(
                    "[Area: %s] Pressing Z-Wave idle motion reset button %s for stuck sensor %s",
                    self.area.slug,
                    sib_id,
                    sensor_id,
                )
                call_service_non_blocking(
                    self.hass,
                    BUTTON_DOMAIN,
                    SERVICE_PRESS,
                    {ATTR_ENTITY_ID: sib_id},
                )
                break

    def _get_effective_sensor_age_seconds(
        self, sensor_id: str, state: State
    ) -> float | None:
        """Return effective age in seconds of a sensor's current state, accounting for HA restart timestamps via sibling last_seen."""
        now = datetime.now(UTC)
        last_changed = getattr(state, "last_changed", None)
        age_seconds: float | None = (
            (now - last_changed).total_seconds()
            if isinstance(last_changed, datetime)
            else None
        )
        for sib_id in self._get_sibling_entity_ids_for_sensor(sensor_id):
            if sib_id.startswith(f"{SENSOR_DOMAIN}.") and "last_seen" in sib_id.lower():
                sib_state = self.hass.states.get(sib_id)
                if sib_state is not None and sib_state.state not in INVALID_STATES:
                    last_seen_dt = dt_util.parse_datetime(str(sib_state.state))
                    if last_seen_dt is not None:
                        last_seen_age = (
                            now - dt_util.as_utc(last_seen_dt)
                        ).total_seconds()
                        if age_seconds is None or last_seen_age > age_seconds:
                            age_seconds = last_seen_age
        return age_seconds

    def _is_pir_disagreeing_with_companion_sensors(
        self, sensor_id: str, age_seconds: float
    ) -> str | None:
        """Return a reason string if a PIR sensor is stuck ON while companion mmWave or sibling PIR sensors in the same room confirm the room is clear."""
        now = datetime.now(UTC)
        companion_mmwave_off = False
        companion_mmwave_active = False
        companion_pir_off = False
        companion_pir_active = False

        for other_id in self._sensors:
            if other_id == sensor_id:
                continue
            other_st = self.hass.states.get(other_id)
            if other_st is None or other_st.state in INVALID_STATES:
                continue
            if self._is_contact_sensor(other_id, other_st):
                continue

            other_last_changed = getattr(other_st, "last_changed", None)
            other_off_age = (
                (now - other_last_changed).total_seconds()
                if isinstance(other_last_changed, datetime)
                else 0.0
            )

            if self._is_mmwave_or_occupancy_sensor(other_id, other_st):
                if other_st.state == STATE_OFF:
                    if other_off_age >= 300.0:
                        companion_mmwave_off = True
                else:
                    companion_mmwave_active = True
            elif self._is_pir_motion_sensor(other_id, other_st):
                if other_st.state == STATE_OFF:
                    if other_off_age >= 300.0:
                        companion_pir_off = True
                elif not self._is_sensor_device_battery_dead_or_offline(
                    other_id, other_st
                ):
                    other_age = self._get_effective_sensor_age_seconds(
                        other_id, other_st
                    )
                    if (
                        other_age is not None
                        and other_age < DEFAULT_PIR_SIBLING_DISAGREEMENT_TIMEOUT
                    ):
                        companion_pir_active = True

        # 1. Room also has an mmWave / continuous occupancy sensor that has been OFF for >= 5 minutes
        #    while this PIR sensor has been continuously ON for > 10 minutes:
        if (
            companion_mmwave_off
            and not companion_mmwave_active
            and age_seconds > DEFAULT_PIR_MMWAVE_DISAGREEMENT_TIMEOUT
        ):
            return "mmwave_disagreement"

        # 2. Room has another PIR sensor that has been OFF for >= 5 minutes and all lights are OFF
        #    while this PIR sensor has been continuously ON for > 15 minutes:
        if (
            companion_pir_off
            and not companion_pir_active
            and not companion_mmwave_active
            and not self._is_any_area_light_on()
            and age_seconds > DEFAULT_PIR_SIBLING_DISAGREEMENT_TIMEOUT
        ):
            return "sibling_pir_disagreement"

        return None

    def _get_stuck_pir_reason(
        self, sensor_id: str, entity_state: State | None = None
    ) -> str | None:
        """Return the reason string if a PIR motion sensor is dead-battery, offline, disagreeing with companion sensors, or stuck ON > 1h with lights OFF."""
        if self.area.is_meta():
            return None
        state = entity_state or self.hass.states.get(sensor_id)
        if state is None or not self._is_pir_motion_sensor(sensor_id, state):
            return None
        if self._is_sensor_device_battery_dead_or_offline(sensor_id, state):
            self._try_press_zwave_idle_motion_button(sensor_id)
            return "battery_dead_or_offline"

        age_seconds = self._get_effective_sensor_age_seconds(sensor_id, state)
        if age_seconds is None:
            return None

        disagree_reason = self._is_pir_disagreeing_with_companion_sensors(
            sensor_id, age_seconds
        )
        if disagree_reason is not None:
            self._try_press_zwave_idle_motion_button(sensor_id)
            return disagree_reason

        if (
            age_seconds > DEFAULT_STUCK_MOTION_SENSOR_TIMEOUT
            and not self._is_any_area_light_on()
        ):
            self._try_press_zwave_idle_motion_button(sensor_id)
            return "stuck_on_timeout"

        return None

    def _is_stuck_pir_motion_sensor(
        self, sensor_id: str, entity_state: State | None = None
    ) -> bool:
        """Return True if a PIR motion sensor is dead-battery/offline, disagreeing with companion sensors, or stuck ON > 1h with lights OFF."""
        return self._get_stuck_pir_reason(sensor_id, entity_state) is not None

    def _is_stale_or_non_playing_media_player(
        self, sensor_id: str, entity_state: State | None = None
    ) -> str | None:
        """Return a reason if a media_player presence entity is not actively playing or has been left playing overnight in an unlit room with no physical presence."""
        if not sensor_id.startswith(f"{MEDIA_PLAYER_DOMAIN}."):
            return None
        state = entity_state or self.hass.states.get(sensor_id)
        if state is None:
            return "unavailable"
        # Media players only indicate active occupancy when actually 'playing' (never 'on', 'idle', 'paused', 'standby')
        if state.state.lower() != STATE_PLAYING:
            return "not_playing"

        last_changed = getattr(state, "last_changed", None)
        if not isinstance(last_changed, datetime):
            return None
        playing_age = (datetime.now(UTC) - last_changed).total_seconds()
        if (
            playing_age > DEFAULT_STALE_MEDIA_PLAYER_NIGHT_TIMEOUT
            and not self._is_any_area_light_on()
        ):
            # Check if any physical binary presence sensor in the room is currently ON
            has_physical_sensor = False
            has_active_physical_sensor = False
            for other_id in self._sensors:
                if not other_id.startswith(f"{BINARY_SENSOR_DOMAIN}."):
                    continue
                if self._is_contact_sensor(other_id):
                    continue
                has_physical_sensor = True
                other_st = self.hass.states.get(other_id)
                if (
                    other_st is not None
                    and other_st.state == STATE_ON
                    and not self._is_stuck_pir_motion_sensor(other_id, other_st)
                ):
                    has_active_physical_sensor = True
                    break
            if not has_physical_sensor or not has_active_physical_sensor:
                return "stale_background_media_player"
        return None

    def _load_presence_sensors(self) -> None:
        if self.area.is_meta():
            # MetaAreas track their children
            child_areas: list[str] = self.area.get_child_areas()
            for child_area in child_areas:
                canonical_id = self.area.simply_magic_entity_id(
                    SENSOR_DOMAIN, EntityNames.STATE, area_name=child_area
                )
                legacy_id = f"{SENSOR_DOMAIN}.simply_magic_area_state_{child_area}"
                for eid in (canonical_id, legacy_id):
                    if eid not in self._sensors:
                        self._sensors.append(eid)
            return

        configured_children = self.area.config.get(CONF_CHILD_AREAS, [])
        if isinstance(configured_children, list):
            for child_area in configured_children:
                if not child_area:
                    continue
                canonical_id = self.area.simply_magic_entity_id(
                    SENSOR_DOMAIN, EntityNames.STATE, area_name=str(child_area)
                )
                if canonical_id not in self._sensors:
                    self._sensors.append(canonical_id)

        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        valid_presence_platforms = adv_conf.get(
            CONF_PRESENCE_DEVICE_PLATFORMS, DEFAULT_PRESENCE_DEVICE_PLATFORMS
        )
        configured_classes = (
            set(
                adv_conf.get(
                    CONF_PRESENCE_SENSOR_DEVICE_CLASS,
                    DEFAULT_PRESENCE_DEVICE_SENSOR_CLASS,
                )
            )
            | CONTACT_SENSOR_DEVICE_CLASSES
        )
        include_entities = set(adv_conf.get(CONF_INCLUDE_ENTITIES, []))

        for component, entities in self.area.entities.items():
            if component == "mqtt_room" + SENSOR_DOMAIN:
                # Handle the mqtt_room entities
                self._mqqt_room_sensors.extend(
                    [entity[ATTR_ENTITY_ID] for entity in entities]
                )
                continue

            if component not in valid_presence_platforms:
                continue

            for entity in entities:
                if not entity:
                    continue

                ent_id = entity.get(ATTR_ENTITY_ID)
                if not ent_id:
                    continue

                if component == BINARY_SENSOR_DOMAIN and ent_id not in include_entities:
                    if ATTR_DEVICE_CLASS not in entity:
                        continue

                    if entity[ATTR_DEVICE_CLASS] not in configured_classes:
                        continue

                if ent_id not in self._sensors:
                    self._sensors.append(ent_id)

    async def _load_attributes(self) -> None:
        # Set attributes
        if not self.area.is_meta():
            self._attr_extra_state_attributes[ATTR_STATE] = self.area.state
        else:
            self._attr_extra_state_attributes.update(
                {
                    ATTR_AREAS: self.area.get_child_areas(),
                    ATTR_ACTIVE_AREAS: self.area.get_active_areas(),
                }
            )

        # Add common attributes
        self._attr_extra_state_attributes.update(
            {
                ATTR_ACTIVE_SENSORS: [],
                ATTR_LAST_ACTIVE_SENSORS: [],
                ATTR_FILTERED_FAN_SENSORS: [],
                ATTR_RADAR_FAN_OVERRIDE_SENSORS: [],
                ATTR_PRESENCE_SENSORS: self._sensors,
                ATTR_TYPE: self.area.config.get(CONF_TYPE),
                ATTR_LIGHTING_PROFILE: getattr(
                    self.area, "lighting_profile", LightingProfile.STANDARD
                ),
            }
        )

    def _update_attributes(self) -> None:
        self._attr_extra_state_attributes[ATTR_STATE] = self.area.state
        self._attr_extra_state_attributes[ATTR_LIGHTING_PROFILE] = getattr(
            self.area, "lighting_profile", LightingProfile.STANDARD
        )
        self._attr_extra_state_attributes[ATTR_CLEAR_TIMEOUT] = (
            self._get_clear_timeout()
        )
        self._attr_extra_state_attributes[ATTR_EXTENDED_TIMEOUT] = (
            self._get_extended_timeout()
        )
        self._attr_extra_state_attributes[ATTR_FILTERED_FAN_SENSORS] = getattr(
            self, "_filtered_fan_sensors", []
        )
        self._attr_extra_state_attributes[ATTR_RADAR_FAN_OVERRIDE_SENSORS] = getattr(
            self, "_radar_fan_override_sensors", []
        )
        ignored_stuck = getattr(self, "_ignored_stuck_sensors", [])
        if ignored_stuck:
            self._attr_extra_state_attributes[ATTR_IGNORED_STUCK_SENSORS] = (
                ignored_stuck
            )
        else:
            self._attr_extra_state_attributes.pop(ATTR_IGNORED_STUCK_SENSORS, None)
        if getattr(self, "_wasp_in_box_latched", False):
            self._attr_extra_state_attributes[ATTR_WASP_IN_BOX_ACTIVE] = True
        else:
            self._attr_extra_state_attributes.pop(ATTR_WASP_IN_BOX_ACTIVE, None)
        state_reason = getattr(self, "_last_state_reason", None)
        if state_reason:
            self._attr_extra_state_attributes[ATTR_STATE_REASON] = state_reason
        else:
            self._attr_extra_state_attributes.pop(ATTR_STATE_REASON, None)
        unhealthy = getattr(self, "_unhealthy_devices", None)
        if unhealthy:
            self._attr_extra_state_attributes[ATTR_UNHEALTHY_DEVICES] = unhealthy
        else:
            self._attr_extra_state_attributes.pop(ATTR_UNHEALTHY_DEVICES, None)

        if self.area.is_meta():
            self._attr_extra_state_attributes[ATTR_ACTIVE_AREAS] = (
                self.area.get_active_areas()
            )

    ####
    ####     State Change Handling
    def get_current_area_state(self) -> AreaState:
        """Get the current state for the area based on the various entities and controls."""
        # If it is in manual mode, set the state to manual.
        if not self.area.is_control_enabled(ControlType.System):
            self._contact_triggered = False
            self._sensor_changed_in_extended = False
            self._last_state_reason = "system_control_off"
            self._remove_clear_timeout()
            self._remove_extended_timeout()
            return AreaState.AREA_STATE_MANUAL

        # Bedroom meta-areas / multi-room bedroom areas are considered unoccupied when all lights are off
        if self._is_lights_off_unoccupied_enabled() and self._are_all_area_lights_off():
            self._contact_triggered = False
            self._sensor_changed_in_extended = False
            self._last_state_reason = "all_bedroom_lights_off"
            self._remove_clear_timeout()
            self._remove_extended_timeout()
            if self.area.is_meta():
                self._attr_extra_state_attributes[ATTR_ACTIVE_AREAS] = set()
            self._attr_extra_state_attributes["active_sensors"] = []
            return AreaState.AREA_STATE_CLEAR

        # Get Main occupancy state
        occupied_state = self._get_sensors_state()
        self._last_occupied_sensor_state = occupied_state

        _LOGGER.debug("Sensor state %s", occupied_state)  # type: ignore

        last_off_ref = self._last_off_time
        if (
            self._is_light_manually_off()
            and getattr(self, "_last_manual_off_time", None) is not None
            and self._last_manual_off_time > last_off_ref
        ):
            last_off_ref = self._last_manual_off_time

        seconds_since_last_change: int = int(
            (datetime.now(UTC) - last_off_ref).total_seconds()
        )

        clear_timeout: int = self._get_effective_clear_timeout()
        extended_timeout: int = self._get_extended_timeout() + clear_timeout
        if not occupied_state:
            # If a contact sensor edge-triggered or a sensor changed in extended mode,
            # transition to occupied and schedule the clear_timeout countdown
            if self._contact_triggered or self._sensor_changed_in_extended:
                self._last_state_reason = (
                    "contact_or_switch_pulse"
                    if self._contact_triggered
                    else "sensor_changed_in_extended"
                )
                self._contact_triggered = False
                self._sensor_changed_in_extended = False
                self._remove_extended_timeout()
                self._remove_clear_timeout()
                self._set_clear_timeout(clear_timeout)
                return AreaState.AREA_STATE_OCCUPIED
            # If the area was already clear, non-occupied sensor state keeps it clear
            elif self.area.state == AreaState.AREA_STATE_CLEAR:
                self._last_state_reason = (
                    "sensors_clear_or_ignored"
                    if self._ignored_stuck_sensors
                    else None
                )
                self._remove_clear_timeout()
                self._remove_extended_timeout()
                return AreaState.AREA_STATE_CLEAR

            # If the area was in extended mode, check if extended timeout has elapsed
            elif self.area.state == AreaState.AREA_STATE_EXTENDED:
                if seconds_since_last_change >= extended_timeout:
                    self._last_state_reason = "extended_timeout_expired"
                    self._remove_extended_timeout()
                    return AreaState.AREA_STATE_CLEAR
                if not self._is_on_extended_timeout():
                    remaining = extended_timeout - seconds_since_last_change
                    if remaining > 0:
                        self._set_extended_timeout(remaining)
                self._last_state_reason = (
                    f"extended_timeout_remaining:{max(0, extended_timeout - seconds_since_last_change)}s"
                )
                return AreaState.AREA_STATE_EXTENDED

            # If area was previously occupied: start or continue clear_timeout countdown
            if seconds_since_last_change < clear_timeout:
                remaining = clear_timeout - seconds_since_last_change
                self._last_state_reason = f"clear_timeout_remaining:{remaining}s"
                target_ts = self._attr_extra_state_attributes.get(ATTR_CLEAR_TIMEOUT_TS)
                now_ts = datetime.now(UTC).timestamp()
                if not self._is_on_clear_timeout() or (
                    target_ts is not None
                    and (float(target_ts) - now_ts) > remaining + 1
                ):
                    self._set_clear_timeout(remaining)
            if seconds_since_last_change >= clear_timeout:
                if seconds_since_last_change >= extended_timeout:
                    self._last_state_reason = "extended_timeout_expired"
                    self._remove_extended_timeout()
                    return AreaState.AREA_STATE_CLEAR
                _LOGGER.debug("%s: Clearing the imput, state extended", self.area.slug)  # type: ignore
                self._remove_clear_timeout()
                if (
                    not self._is_on_extended_timeout()
                    and seconds_since_last_change < extended_timeout
                ):
                    self._set_extended_timeout(
                        extended_timeout - seconds_since_last_change
                    )
                self._last_state_reason = (
                    f"extended_timeout_remaining:{max(0, extended_timeout - seconds_since_last_change)}s"
                )
                return AreaState.AREA_STATE_EXTENDED
        else:
            self._contact_triggered = False
            self._sensor_changed_in_extended = False
            self._remove_clear_timeout()
            self._remove_extended_timeout()
            active = self._attr_extra_state_attributes.get("active_sensors") or []
            if self._wasp_in_box_latched:
                self._last_state_reason = "wasp_in_box_door_closed"
            elif active:
                self._last_state_reason = f"active_sensors:{','.join(str(s) for s in active[:3])}"
            else:
                self._last_state_reason = "occupied"

        # Pure occupancy state
        return AreaState.AREA_STATE_OCCUPIED

    def _write_or_schedule_ha_state(self) -> None:
        """Write state immediately when on the event loop, or schedule thread-safely."""
        if (
            self.hass is not None
            and self.entity_id
            and getattr(self, "platform", None) is not None
            and self.hass.loop_thread_id == threading.get_ident()
        ):
            self.async_write_ha_state()
            return
        self.schedule_update_ha_state()

    def _trigger_update_state(self) -> None:
        """Execute _update_state immediately on the event loop or thread-safely from a worker thread."""
        if self.hass.loop_thread_id == threading.get_ident():
            self._update_state(datetime.now(UTC))
        else:
            self.hass.loop.call_soon_threadsafe(
                self._update_state, datetime.now(UTC)
            )

    @callback
    def _validate_state_consistency(
        self, has_active_sensors: bool | None = None
    ) -> None:
        """Validate area state consistency and schedule clear timeout if needed.

        Catches edge cases where:
        1. Area is stuck occupied due to a race condition or sensor unavailability
        2. Clear timeout was lost or expired during Home Assistant shutdown
        """
        if self.area.state in (AreaState.AREA_STATE_CLEAR, AreaState.AREA_STATE_MANUAL):
            return

        if has_active_sensors is None:
            has_active_sensors = self._get_sensors_state()
        has_timeout_pending = (
            self._is_on_clear_timeout() or self._is_on_extended_timeout()
        )

        if not has_active_sensors and not has_timeout_pending:
            _LOGGER.warning(
                "%s: State inconsistency detected - occupied with no active sensors "
                "and no timeout scheduled. Scheduling clear timeout.",
                self.area.name,
            )
            clear_timeout = self._get_effective_clear_timeout()
            seconds_since_off = int(
                (datetime.now(UTC) - self._last_off_time).total_seconds()
            )
            if seconds_since_off >= clear_timeout:
                self.area.state = AreaState.AREA_STATE_CLEAR
                self._attr_native_value = AreaState.AREA_STATE_CLEAR
                self._update_attributes()
                self._write_or_schedule_ha_state()
            else:
                self._set_clear_timeout(clear_timeout - seconds_since_off)

    @callback
    def _update_state(self, extra: datetime | None = None) -> None:
        last_state = self.area.state
        self._last_occupied_sensor_state = None
        new_state = self.get_current_area_state()

        if last_state == new_state:
            prev_profile = self._attr_extra_state_attributes.get(ATTR_LIGHTING_PROFILE)
            self._update_attributes()
            if (
                prev_profile is not None
                and self._attr_extra_state_attributes.get(ATTR_LIGHTING_PROFILE)
                != prev_profile
            ):
                self._write_or_schedule_ha_state()
            self._validate_state_consistency(
                has_active_sensors=self._last_occupied_sensor_state
            )
            return

        # Calculate what's new
        _LOGGER.debug(  # type: ignore
            "%s: Current state: %s, last state: %s",
            self.name,
            new_state,
            last_state,
        )

        # Update the state so the on/off works correctly.
        self.area.state = new_state
        self._attr_native_value = new_state

        self._update_attributes()
        self._write_or_schedule_ha_state()

        _LOGGER.debug(
            "Reporting state change for %s (new state: %s/last state: %s)",
            self.area.name,
            new_state,
            last_state,
        )

        self._validate_state_consistency(
            has_active_sensors=self._last_occupied_sensor_state
        )

    @callback
    def _lighting_profile_changed(self, event: Event[EventStateChangedData]) -> None:
        if event.data.get("new_state") is None:
            return
        self._attr_extra_state_attributes[ATTR_LIGHTING_PROFILE] = (
            event.data["new_state"].state
        )
        self.schedule_update_ha_state()

    @callback
    def _light_group_state_change(self, event: Event[EventStateChangedData]) -> None:
        """Re-evaluate area state when light group enters manual-off, bedroom lights turn off/on, or a user manually operates a wall switch/dimmer."""
        new_state = event.data.get("new_state")
        if new_state is None or new_state.state in INVALID_STATES:
            return
        old_state = event.data.get("old_state")
        entity_id = str(event.data.get("entity_id", ""))
        if self._is_lights_off_unoccupied_enabled():
            if (
                new_state.state == STATE_OFF
                and getattr(self, "_wasp_in_box_latched", False)
                and self._are_all_area_lights_off()
            ):
                self._wasp_in_box_latched = False
                self._wasp_in_box_since = None
            self._trigger_update_state()
            return
        if (
            new_state.state == STATE_OFF
            and new_state.attributes.get(ATTR_MANUAL_CONTROL) is True
            and self.area.state == AreaState.AREA_STATE_OCCUPIED
        ):
            self._last_manual_off_time = datetime.now(UTC)
            if getattr(self, "_wasp_in_box_latched", False):
                self._wasp_in_box_latched = False
                self._wasp_in_box_since = None
            self._trigger_update_state()
            return

        # Human switch / dimmer interaction in the room acts as an occupancy pulse
        # when the area has a stuck/dead-battery sensor, is in extended state, or is an enclosed bathroom/toilet with closed doors.
        if (
            not self.area.is_meta()
            and bool(self._sensors)
            and new_state.state == STATE_ON
            and self.area.is_control_enabled(ControlType.System)
            and (
                self.area.state == AreaState.AREA_STATE_EXTENDED
                or bool(getattr(self, "_ignored_stuck_sensors", None))
                or any(
                    self._is_sensor_device_battery_dead_or_offline(sid)
                    for sid in self._sensors
                )
                or (
                    self._is_enclosed_bathroom_or_toilet_area()
                    and self._are_all_area_doors_closed()
                )
            )
        ):
            area_lg_id = self.area.simply_magic_entity_id(
                LIGHT_DOMAIN, EntityNames.LIGHT
            )
            lg_obj = getattr(self.area, "_light_group", None)
            now_ts = datetime.now(UTC).timestamp()
            in_auto_transition = (
                lg_obj is not None
                and now_ts < float(getattr(lg_obj, "_automation_transition_until", 0.0))
                and not new_state.attributes.get(ATTR_MANUAL_CONTROL)
            )
            is_manual_switch_event = bool(
                new_state.attributes.get(ATTR_MANUAL_CONTROL) is True
                or (
                    entity_id != area_lg_id
                    and not in_auto_transition
                    and (
                        old_state is None
                        or old_state.state == STATE_OFF
                        or old_state.attributes.get("brightness")
                        != new_state.attributes.get("brightness")
                    )
                )
            )
            if is_manual_switch_event:
                self._contact_triggered = True
                self._last_off_time = datetime.now(UTC)
                if (
                    self._is_enclosed_bathroom_or_toilet_area()
                    and self._are_all_area_doors_closed()
                ):
                    self._wasp_in_box_latched = True
                    if self._wasp_in_box_since is None:
                        self._wasp_in_box_since = datetime.now(UTC)
                self._remove_clear_timeout()
                self._remove_extended_timeout()
                self._trigger_update_state()

    @callback
    def _group_entity_state_change(self, event: Event[EventStateChangedData]) -> None:
        if event.event_type != "state_changed":
            return
        if event.data["new_state"] is None:
            return

        to_state: str = str(event.data["new_state"].state)
        entity_id: str = str(event.data["entity_id"])

        _LOGGER.debug(
            "%s: Secondary state change: entity '%s' changed to %s",
            self.area.name,
            entity_id,
            to_state,
        )

        old_state = event.data.get("old_state")
        old_state_val = old_state.state if old_state is not None else None

        if to_state in INVALID_STATES:
            _LOGGER.debug(
                "%s: sensor '%s' has invalid state %s",
                self.area.name,
                entity_id,
                to_state,
            )
            return

        if (
            self.area.state == AreaState.AREA_STATE_EXTENDED
            and entity_id in self._mqqt_room_sensors
            and old_state_val != to_state
        ):
            _LOGGER.info(
                "%s: Room presence '%s' changed from %s to %s while in extended state; returning to occupied",
                self.area.name,
                entity_id,
                old_state_val,
                to_state,
            )
            self._sensor_changed_in_extended = True
            self._last_off_time = datetime.now(UTC)
            self._remove_extended_timeout()
            self._remove_clear_timeout()

        self._trigger_update_state()

    ###       Clearing

    def _get_clear_timeout(self) -> int:
        return int(self.area.config.get(CONF_CLEAR_TIMEOUT, 60))

    def _is_light_manually_off(self) -> bool:
        """Return True if the area light group is currently OFF under manual override."""
        if self.area.is_meta():
            return False
        light_entity_id = self.area.simply_magic_entity_id(
            LIGHT_DOMAIN, EntityNames.LIGHT
        )
        light_state = self.hass.states.get(light_entity_id)
        return bool(
            light_state is not None
            and light_state.state == STATE_OFF
            and light_state.attributes.get(ATTR_MANUAL_CONTROL) is True
        )

    def _get_effective_clear_timeout(self) -> int:
        """Return clear_timeout, shortened when the user manually turned off the room lights."""
        base_timeout = self._get_clear_timeout()
        if self._is_light_manually_off():
            return min(base_timeout, DEFAULT_MANUAL_OFF_CLEAR_TIMEOUT)
        return base_timeout

    def _set_clear_timeout(self, timeout: int) -> None:
        if self._clear_timeout_callback:
            self._remove_clear_timeout()

        _LOGGER.debug("%s: Scheduling clear in %s seconds", self.area.name, timeout)  # type: ignore
        self._attr_extra_state_attributes["clear"] = True
        self._attr_extra_state_attributes[ATTR_CLEAR_TIMEOUT_TS] = (
            datetime.now(UTC) + timedelta(seconds=timeout)
        ).timestamp()
        self._attr_extra_state_attributes[ATTR_LAST_OFF_TIME] = (
            self._last_off_time.timestamp()
        )
        self._clear_timeout_callback = async_call_later(
            self.hass,
            timeout,
            self._update_state,
        )

    def _remove_clear_timeout(self) -> None:
        if not self._clear_timeout_callback:
            return

        _LOGGER.debug(  # type: ignore
            "%s: Clearing timeout",
            self.area.name,
        )

        self._attr_extra_state_attributes["clear"] = False
        self._attr_extra_state_attributes.pop(ATTR_CLEAR_TIMEOUT_TS, None)
        self._clear_timeout_callback()
        self._clear_timeout_callback = None

    def _is_on_clear_timeout(self) -> bool:
        return self._clear_timeout_callback is not None

    @callback
    def _cleanup_timers(self) -> None:
        self._contact_triggered = False
        self._sensor_changed_in_extended = False
        self._remove_clear_timeout()
        self._remove_extended_timeout()
        self._attr_extra_state_attributes.pop("clear", None)
        self._attr_extra_state_attributes.pop("extended", None)
        self._attr_extra_state_attributes.pop(ATTR_CLEAR_TIMEOUT_TS, None)
        self._attr_extra_state_attributes.pop(ATTR_EXTENDED_TIMEOUT_TS, None)
        self._attr_extra_state_attributes.pop(ATTR_LAST_OFF_TIME, None)

    ###       Extended

    def _get_extended_timeout(self) -> int:
        return int(self.area.config.get(CONF_EXTENDED_TIMEOUT, 60))

    def _set_extended_timeout(self, timeout: int) -> None:
        if self._extended_timeout_callback:
            self._remove_extended_timeout()

        _LOGGER.info("%s: Scheduling extended in %s seconds", self.area.name, timeout)  # type: ignore
        self._attr_extra_state_attributes["extended"] = True
        self._attr_extra_state_attributes[ATTR_EXTENDED_TIMEOUT_TS] = (
            datetime.now(UTC) + timedelta(seconds=timeout)
        ).timestamp()
        self._attr_extra_state_attributes[ATTR_LAST_OFF_TIME] = (
            self._last_off_time.timestamp()
        )
        self._extended_timeout_callback = async_call_later(
            self.hass,
            timeout,
            self._update_state,
        )

    def _remove_extended_timeout(self) -> None:
        if not self._extended_timeout_callback:
            return

        self._attr_extra_state_attributes["extended"] = False
        self._attr_extra_state_attributes.pop(ATTR_EXTENDED_TIMEOUT_TS, None)
        self._extended_timeout_callback()
        self._extended_timeout_callback = None

    def _is_on_extended_timeout(self) -> bool:
        return self._extended_timeout_callback is not None

    #### Sensor controls.

    def _humidity_sensor_change(self, event: Event[EventStateChangedData]) -> None:
        if event.data["new_state"] is None:
            return
        to_state = event.data["new_state"].state
        entity_id = event.data["entity_id"]
        if to_state in INVALID_STATES:
            _LOGGER.debug(
                "%s: sensor '%s' has invalid state %s",
                self.name,
                entity_id,
                to_state,
            )
            return
        self._trigger_update_state()

    @callback
    def _sensor_state_change(self, event: Event[EventStateChangedData]) -> None:
        """Actions when the sensor state has changed."""
        if event.data["new_state"] is None:
            return
        to_state = event.data["new_state"].state
        entity_id = event.data["entity_id"]

        _LOGGER.debug(
            "%s: sensor '%s' changed to {%s}",
            self.name,
            entity_id,
            to_state,
        )

        old_state = event.data.get("old_state")
        old_state_val = old_state.state if old_state is not None else None
        meta_occupied_states = [
            STATE_ON,
            AreaState.AREA_STATE_OCCUPIED,
            AreaState.AREA_STATE_BRIGHT,
            AreaState.AREA_STATE_SLEEP,
            AreaState.AREA_STATE_ACCENTED,
        ]
        is_state_sensor = entity_id.startswith(
            (
                f"{SENSOR_DOMAIN}.simply_magic_areas_state_",
                f"{SENSOR_DOMAIN}.simply_magic_area_state_",
            )
        )
        valid_on_states = (
            meta_occupied_states
            if (self.area.is_meta() or is_state_sensor)
            else (
                self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS).get(
                    CONF_ON_STATES, DEFAULT_ON_STATES
                )
                or [STATE_ON]
            )
        )

        if to_state in INVALID_STATES:
            _LOGGER.debug(
                "%s: sensor '%s' has invalid state %s",
                self.name,
                entity_id,
                to_state,
            )
            # If an active presence sensor became unavailable/broken while area was occupied,
            # update _last_off_time and re-evaluate so the area does not get stuck occupied.
            if (
                old_state_val is not None
                and old_state_val not in INVALID_STATES
                and old_state_val in valid_on_states
                and not self._is_contact_sensor(entity_id, old_state)
            ):
                if self.area.state == AreaState.AREA_STATE_OCCUPIED:
                    self._last_off_time = datetime.now(UTC)
                self._trigger_update_state()
            return

        # Contact sensors (door, window, opening, garage_door) act strictly as edge-triggers
        # when transitioning between valid states (on -> off or off -> on).
        if self._is_contact_sensor(entity_id, event.data["new_state"]):
            if (
                old_state is None
                or old_state_val in INVALID_STATES
                or old_state_val == to_state
            ):
                return
            _LOGGER.info(
                "%s: Contact sensor '%s' transitioned from %s to %s; triggering occupancy pulse",
                self.name,
                entity_id,
                old_state_val,
                to_state,
            )
            if to_state == STATE_ON:
                # Door opened -> release any closed-door wasp-in-a-box latch
                self._wasp_in_box_latched = False
                self._wasp_in_box_since = None
            elif (
                to_state == STATE_OFF
                and self._is_enclosed_bathroom_or_toilet_area()
                and self.area.state == AreaState.AREA_STATE_OCCUPIED
                and self._are_all_area_doors_closed()
            ):
                # Door closed while bathroom/toilet is occupied -> engage wasp-in-a-box latch
                self._wasp_in_box_latched = True
                self._wasp_in_box_since = datetime.now(UTC)
            self._contact_triggered = True
            self._last_off_time = datetime.now(UTC)
            self._attr_extra_state_attributes[ATTR_LAST_ACTIVE_SENSORS] = [entity_id]
            self._remove_clear_timeout()
            self._remove_extended_timeout()
            self._trigger_update_state()
            return

        if (
            self.area.state == AreaState.AREA_STATE_EXTENDED
            and old_state_val not in INVALID_STATES
            and old_state_val is not None
            and old_state_val != to_state
        ):
            _LOGGER.info(
                "%s: Sensor '%s' changed from %s to %s while in extended state; returning to occupied",
                self.name,
                entity_id,
                old_state_val,
                to_state,
            )
            self._sensor_changed_in_extended = True
            self._last_off_time = datetime.now(UTC)
            self._remove_extended_timeout()
            self._remove_clear_timeout()

        if to_state and to_state not in valid_on_states:
            _LOGGER.debug(
                "Setting last non-normal time %s %s",
                event.data["old_state"],
                event.data["new_state"],
            )
            if self.area.state == AreaState.AREA_STATE_OCCUPIED:
                self._last_off_time = datetime.now(UTC)  # Update last_off_time
        else:
            # Presence sensor turned ON: cancel any pending clear or extended timeouts
            self._remove_clear_timeout()
            self._remove_extended_timeout()

        self._trigger_update_state()

    def _get_sensors_state(self) -> bool:
        """Get the current state of the sensor."""
        meta_occupied_states = [
            STATE_ON,
            AreaState.AREA_STATE_OCCUPIED,
            AreaState.AREA_STATE_BRIGHT,
            AreaState.AREA_STATE_SLEEP,
            AreaState.AREA_STATE_ACCENTED,
        ]
        valid_states = (
            meta_occupied_states
            if self.area.is_meta()
            else self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS).get(
                CONF_ON_STATES, DEFAULT_ON_STATES
            )
        )

        _LOGGER.debug(
            "[Area: %s] Updating state. (Valid states: %s)",
            self.area.slug,
            valid_states,
        )

        if valid_states is None:
            valid_states = [STATE_ON]

        active_sensors: list[str] = []
        available_continuous_sensors: list[str] = []
        filtered_fan_sensors: list[str] = []
        radar_fan_override_sensors: list[str] = []
        ignored_stuck_sensors: list[str] = []
        active_areas: set[str] = set()

        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        enable_mmwave_filter = bool(
            adv_conf.get(CONF_MMWAVE_FAN_FILTER, DEFAULT_MMWAVE_FAN_FILTER)
        )

        # Loop over all entities and check their state
        for sensor in self._sensors:
            try:
                entity = self.hass.states.get(sensor)

                if not entity:
                    _LOGGER.info(
                        "[Area: %s] Could not get sensor state: %s entity not found, skipping",
                        self.area.slug,
                        sensor,
                    )
                    continue

                # Contact sensors are edge-triggered only; their static state never holds occupancy
                if self._is_contact_sensor(sensor, entity):
                    continue

                _LOGGER.debug(
                    "[Area: %s] Sensor %s state: %s",
                    self.area.slug,
                    sensor,
                    entity.state,
                )

                # Skip unavailable entities
                if entity.state in INVALID_STATES:
                    _LOGGER.debug(
                        "[Area: %s] Sensor '%s' is unavailable, skipping",
                        self.area.slug,
                        sensor,
                    )
                    continue

                available_continuous_sensors.append(sensor)

                is_area_state_sensor = sensor.startswith(
                    (
                        f"{SENSOR_DOMAIN}.simply_magic_areas_state_",
                        f"{SENSOR_DOMAIN}.simply_magic_area_state_",
                    )
                )
                sensor_valid_states = (
                    meta_occupied_states if is_area_state_sensor else valid_states
                )

                if sensor.startswith(f"{MEDIA_PLAYER_DOMAIN}."):
                    mp_ignore_reason = self._is_stale_or_non_playing_media_player(
                        sensor, entity
                    )
                    if mp_ignore_reason is not None:
                        if (
                            entity.state in sensor_valid_states
                            or entity.state.lower() == STATE_PLAYING
                        ) and mp_ignore_reason == "stale_background_media_player":
                            ignored_stuck_sensors.append(
                                f"{sensor} ({mp_ignore_reason})"
                            )
                        continue
                    active_sensors.append(sensor)
                    continue

                if entity.state in sensor_valid_states:
                    stuck_reason = self._get_stuck_pir_reason(sensor, entity)
                    if stuck_reason is not None:
                        _LOGGER.info(
                            "[Area: %s] Ignoring stuck PIR motion sensor %s (%s)",
                            self.area.slug,
                            sensor,
                            stuck_reason,
                        )
                        ignored_stuck_sensors.append(f"{sensor} ({stuck_reason})")
                        continue
                    if enable_mmwave_filter and self._mmwave_filter:
                        is_fan, has_human, has_signals = (
                            self._mmwave_filter.evaluate_radar_signals(
                                sensor, entity, self._sensors
                            )
                        )
                        if is_fan:
                            if has_signals and has_human:
                                _LOGGER.info(
                                    "[Area: %s] Radar %s detects fan, but secondary signals confirm human presence",
                                    self.area.slug,
                                    sensor,
                                )
                                radar_fan_override_sensors.append(sensor)
                                active_sensors.append(sensor)
                                continue
                            else:
                                _LOGGER.info(
                                    "[Area: %s] Sensor %s filtered as fan blade interference (fan is running)",
                                    self.area.slug,
                                    sensor,
                                )
                                filtered_fan_sensors.append(sensor)
                                available_continuous_sensors.remove(sensor)
                                continue

                    _LOGGER.debug(
                        "[Area: %s] Valid presence sensor found: %s",
                        self.area.slug,
                        sensor,
                    )
                    active_sensors.append(sensor)

            except Exception as e:  # noqa: BLE001
                _LOGGER.error(
                    "[%s] Error getting entity state for '%s': %s",
                    self.area.slug,
                    sensor,
                    str(e),
                )

        # Track the mqtt room stuff.
        mqtt_room = (
            self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS).get(
                CONF_MQTT_ROOM_PRESENCE
            )
            if self.area.has_feature(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
            else None
        )
        if mqtt_room is None:
            mqtt_room = self.area.config.get(
                CONF_MQTT_ROOM_PRESENCE, DEFAULT_MQTT_ROOM_PRESENCE
            )
        if mqtt_room:
            for mqtt_room_sensor in self._mqqt_room_sensors:
                try:
                    entity = self.hass.states.get(mqtt_room_sensor)
                    if entity and entity.state == self.area.name.lower():
                        active_sensors.append(mqtt_room_sensor)
                except Exception as e:  # noqa: BLE001
                    _LOGGER.error(  # type: ignore
                        "[%s] Error getting entity state for '%s': %s",
                        self.area.slug,
                        mqtt_room_sensor,
                        str(e),
                    )

        # Track the up/down trend.
        humidity_trend = self.hass.states.get(
            self.area.simply_magic_entity_id(
                SENSOR_DOMAIN,
                EntityNames.HUMIDITY_STATISTICS,
            )
        )
        if (
            humidity_trend is not None
            and humidity_trend.state != STATE_UNAVAILABLE
            and humidity_trend.state != STATE_UNKNOWN
        ):
            humidity_feature_config = self.area.feature_config(CONF_FEATURE_HUMIDITY)
            deadband = humidity_feature_config.get(
                CONF_HUMIDITY_DEADBAND, DEFAULT_HUMIDITY_DEADBAND
            )
            trend_val = float(humidity_trend.state)
            if abs(trend_val) > deadband:
                self._attr_extra_state_attributes[ATTR_HUMIDITY_ZERO_TS] = None
            elif self._attr_extra_state_attributes.get(ATTR_HUMIDITY_ZERO_TS) is None:
                self._attr_extra_state_attributes[ATTR_HUMIDITY_ZERO_TS] = datetime.now(
                    UTC
                ).timestamp()
            if self._attr_extra_state_attributes[ATTR_HUMIDITY_ZERO_TS] is not None:
                zero_time: int = int(
                    (
                        datetime.now(UTC)
                        - datetime.fromtimestamp(
                            int(
                                self._attr_extra_state_attributes[ATTR_HUMIDITY_ZERO_TS]
                            ),
                            UTC,
                        )
                    ).total_seconds()
                )
                if zero_time > humidity_feature_config.get(
                    CONF_HUMIDITY_ZERO_WAIT_TIME, DEFAULT_HUMIDITY_ZERO_WAIT_TIME
                ):
                    self._attr_extra_state_attributes[ATTR_HUMIDITY_ON] = False

            # Calculate humidity delta if reference sensor is configured
            humidity_delta: float | None = None
            ref_sensor = humidity_feature_config.get(CONF_REFERENCE_HUMIDITY_SENSOR)
            if ref_sensor:
                ref_state = self.hass.states.get(ref_sensor)
                area_humidity_id = self.area.simply_magic_entity_id(
                    SENSOR_DOMAIN, SensorDeviceClass.HUMIDITY
                )
                area_state = self.hass.states.get(area_humidity_id)
                if (
                    ref_state
                    and ref_state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
                    and area_state
                    and area_state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
                ):
                    try:
                        ref_val = (
                            float(ref_state.attributes["current_humidity"])
                            if "current_humidity" in ref_state.attributes
                            and ref_state.attributes["current_humidity"] is not None
                            else float(ref_state.state)
                        )
                        area_val = float(area_state.state)
                        humidity_delta = area_val - ref_val
                    except (ValueError, TypeError):
                        pass

            # Delta shutoff check
            delta_shutoff = humidity_feature_config.get(
                CONF_HUMIDITY_DELTA_SHUTOFF, DEFAULT_HUMIDITY_DELTA_SHUTOFF
            )
            if (
                humidity_delta is not None
                and self._attr_extra_state_attributes.get(ATTR_HUMIDITY_ON, False)
                and humidity_delta <= delta_shutoff
            ):
                self._attr_extra_state_attributes[ATTR_HUMIDITY_ON] = False

            # Work out if it is trending up.
            trending_up = float(humidity_trend.state) >= humidity_feature_config.get(
                CONF_HUMIDITY_TREND_UP_CUT_OFF, DEFAULT_HUMIDITY_TREND_UP_CUT_OFF
            )
            if trending_up:
                can_activate = True
                delta_threshold = humidity_feature_config.get(
                    CONF_HUMIDITY_DELTA_THRESHOLD, DEFAULT_HUMIDITY_DELTA_THRESHOLD
                )
                if humidity_delta is not None and humidity_delta < delta_threshold:
                    can_activate = False

                gate_time = humidity_feature_config.get(
                    CONF_HUMIDITY_PRESENCE_GATE_TIME,
                    DEFAULT_HUMIDITY_PRESENCE_GATE_TIME,
                )
                if (
                    gate_time > 0
                    and self.state == AreaState.AREA_STATE_CLEAR
                    and self._last_off_time is not None
                ):
                    time_since_clear = (
                        datetime.now(UTC) - self._last_off_time
                    ).total_seconds()
                    if time_since_clear > gate_time:
                        can_activate = False

                if can_activate:
                    self._attr_extra_state_attributes[ATTR_HUMIDITY_ON] = True

            if self._attr_extra_state_attributes.get(ATTR_HUMIDITY_ON, False):
                if float(humidity_trend.state) > humidity_feature_config.get(
                    CONF_HUMIDITY_TREND_DOWN_CUT_OFF,
                    DEFAULT_HUMIDITY_TREND_DOWN_CUT_OFF,
                ):
                    active_sensors.append(humidity_trend.entity_id)
                else:
                    self._attr_extra_state_attributes[ATTR_HUMIDITY_ON] = False

            # Make the last off time stay until this is not on any more.
            if float(humidity_trend.state) < humidity_feature_config.get(
                CONF_HUMIDITY_TREND_DOWN_CUT_OFF,
                DEFAULT_HUMIDITY_TREND_DOWN_CUT_OFF,
            ):
                self._attr_extra_state_attributes[ATTR_HUMIDITY_ON] = False
                self._last_off_time = datetime.now(UTC)

        # Wasp-in-a-Box closed-door latch for enclosed bathrooms/toilets with door contact sensors:
        # If motion/presence was detected while the bathroom/toilet door is closed (STATE_OFF),
        # maintain occupancy while the door remains continuously closed (up to 45 min max).
        if self._is_enclosed_bathroom_or_toilet_area():
            if self._are_all_area_doors_closed():
                if active_sensors:
                    self._wasp_in_box_latched = True
                    if self._wasp_in_box_since is None:
                        self._wasp_in_box_since = datetime.now(UTC)
                elif self._wasp_in_box_latched:
                    since = self._wasp_in_box_since or datetime.now(UTC)
                    if (
                        datetime.now(UTC) - since
                    ).total_seconds() <= DEFAULT_WASP_IN_BOX_MAX_HOLD_TIMEOUT and not self._is_light_manually_off():
                        doors = self._get_area_door_contact_sensors()
                        if doors:
                            active_sensors.append(doors[0])
                    else:
                        self._wasp_in_box_latched = False
                        self._wasp_in_box_since = None
            else:
                self._wasp_in_box_latched = False
                self._wasp_in_box_since = None
        else:
            self._wasp_in_box_latched = False
            self._wasp_in_box_since = None

        self._attr_extra_state_attributes["active_sensors"] = active_sensors
        self._filtered_fan_sensors = filtered_fan_sensors
        self._radar_fan_override_sensors = radar_fan_override_sensors
        self._ignored_stuck_sensors = ignored_stuck_sensors
        self._attr_extra_state_attributes[ATTR_FILTERED_FAN_SENSORS] = (
            filtered_fan_sensors
        )
        self._attr_extra_state_attributes[ATTR_RADAR_FAN_OVERRIDE_SENSORS] = (
            radar_fan_override_sensors
        )
        if ignored_stuck_sensors:
            self._attr_extra_state_attributes[ATTR_IGNORED_STUCK_SENSORS] = (
                ignored_stuck_sensors
            )
        else:
            self._attr_extra_state_attributes.pop(ATTR_IGNORED_STUCK_SENSORS, None)
        if self._wasp_in_box_latched:
            self._attr_extra_state_attributes[ATTR_WASP_IN_BOX_ACTIVE] = True
        else:
            self._attr_extra_state_attributes.pop(ATTR_WASP_IN_BOX_ACTIVE, None)

        # Make a copy that doesn't gets cleared out, for debugging
        if active_sensors:
            self._attr_extra_state_attributes["last_active_sensors"] = active_sensors

        _LOGGER.debug(
            "[Area: %s] Active sensors: %s",
            self.area.slug,
            active_sensors,
        )

        if self.area.is_meta():
            active_areas = set(self.area.get_active_areas())
            _LOGGER.debug(
                "[Area: %s] Active areas: %s",
                self.area.slug,
                active_areas,
            )
            self._attr_extra_state_attributes[ATTR_ACTIVE_AREAS] = active_areas

        if self._mode == "all":
            return (
                len(available_continuous_sensors) > 0
                and len(active_sensors) == len(available_continuous_sensors)
            )
        return len(active_sensors) > 0
