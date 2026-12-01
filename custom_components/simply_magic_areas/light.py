"""Light controls for magic areas."""

import logging
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.group.light import LightGroup
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    LightEntityDescription,
)
from homeassistant.components.light import (
    DOMAIN as LIGHT_DOMAIN,
)
from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
)
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_ENTITY_ID,
    EVENT_HOMEASSISTANT_STOP,
    EVENT_STATE_CHANGED,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_HOME,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers.device_registry import async_get as async_get_dr
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.entity_registry import async_get as async_get_er
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
)
from homeassistant.util import dt as dt_util

from .base.entities import MagicEntity
from .base.magic import ControlType, MagicArea, StateConfigData
from .config.area_state import AreaState, LightingProfile
from .config.entity_names import EntityNames
from .const import (
    ATTR_ARRIVAL_PREWARM_ACTIVE,
    ATTR_ARRIVAL_PREWARM_REASON,
    ATTR_ARRIVAL_PREWARM_TS,
    ATTR_DARK_LUX_FLOOR,
    ATTR_DARKNESS_RATIO,
    ATTR_EXTERIOR_LIGHTING_ACTIVE,
    ATTR_EXTERIOR_OVERRIDE_UNTIL_SLEEP,
    ATTR_EXTERIOR_POST_TIMER_ACTIVE,
    ATTR_EXTERIOR_TIMER_TS,
    ATTR_EXTERIOR_TRIGGER_REASON,
    ATTR_HAS_PRESENCE_SENSORS,
    ATTR_HISTORICAL_DAYLIGHT_LUX,
    ATTR_IS_WINDOWLESS,
    ATTR_LAST_UPDATE_FROM_ENTITY,
    ATTR_LUX_PER_DIM_PCT,
    ATTR_MANUAL_CONTROL,
    ATTR_MANUAL_TIMEOUT_TS,
    ATTR_PRESENCE_SENSORS,
    ATTR_SLEEP_WAKEUP_BOOST,
    ATTR_SWITCH_DEFAULT_DIM_ENTITIES,
    ATTR_SWITCH_DEFAULT_DIM_LEVEL,
    ATTR_TARGET_DAYLIGHT_LUX,
    BINARY_SENSOR_DOMAIN,
    CAMERA_DOMAIN,
    CONF_ALL_AWAY_SWEEP,
    CONF_ARRIVAL_PREWARM,
    CONF_ARRIVAL_PREWARM_TIMEOUT,
    CONF_DARK_LUX_FLOOR,
    CONF_DAYLIGHT_LUX_LEVEL,
    CONF_EXTENDED_WARNING_DIM,
    CONF_EXTERIOR_ARRIVAL_TRIGGER,
    CONF_EXTERIOR_AUTO_LIGHTS,
    CONF_EXTERIOR_LATE_NIGHT_LIGHTS,
    CONF_EXTERIOR_LIGHTING_TIMEOUT,
    CONF_EXTERIOR_MANUAL_ONLY_LIGHTS,
    CONF_EXTERIOR_OVERRIDE_UNTIL_SLEEP,
    CONF_EXTERIOR_SUNSET_OFFSET,
    CONF_EXTERIOR_SUNSET_TRIGGER,
    CONF_FEATURE_ADVANCED_LIGHT_GROUPS,
    CONF_INCLUDE_ENTITIES,
    CONF_LEARN_DAYLIGHT_LUX,
    CONF_LEARN_LIGHTING_PREFERENCES,
    CONF_MANUAL_TIMEOUT,
    CONF_MAX_BRIGHTNESS_LEVEL,
    CONF_MIN_BRIGHTNESS_LEVEL,
    CONF_REFERENCE_ILLUMINANCE_SENSOR,
    CONF_SLEEP_WAKEUP_DELAY,
    CONTACT_SENSOR_DEVICE_CLASSES,
    DATA_AREA_OBJECT,
    DEFAULT_ACTUATOR_RETRY_DELAYS,
    DEFAULT_ALL_AWAY_SWEEP,
    DEFAULT_ARRIVAL_PREWARM_TIMEOUT,
    DEFAULT_BRIGHTNESS_SMOOTHING_DEADBAND,
    DEFAULT_DARK_LUX_FLOOR,
    DEFAULT_EXTENDED_WARNING_DIM,
    DEFAULT_EXTERIOR_ARRIVAL_TRIGGER,
    DEFAULT_EXTERIOR_AUTO_LIGHTS,
    DEFAULT_EXTERIOR_LIGHTING_TIMEOUT,
    DEFAULT_EXTERIOR_OVERRIDE_UNTIL_SLEEP,
    DEFAULT_EXTERIOR_SUNSET_OFFSET,
    DEFAULT_EXTERIOR_SUNSET_TRIGGER,
    DEFAULT_LEARN_LIGHTING_PREFERENCES,
    DEFAULT_LIGHT_SETTLE_TIME,
    DEFAULT_LUX_MAX_SETTLE_STEPS,
    DEFAULT_LUX_MAX_STEP_DIM_PCT,
    DEFAULT_LUX_SETTLE_DELAY,
    DEFAULT_MANUAL_OFF_UNOCCUPIED_DELAY,
    DEFAULT_MANUAL_TIMEOUT,
    DEFAULT_MAX_BRIGHTNESS_LEVEL,
    DEFAULT_MIN_BRIGHTNESS_LEVEL,
    DEFAULT_SLEEP_WAKEUP_DELAY,
    DOMAIN,
    ENTRY_AREA_KEYWORDS,
    INVALID_STATES,
    LIVING_AREA_KEYWORDS,
    META_AREA_EXTERIOR,
    META_AREA_GLOBAL,
    META_AREA_INTERIOR,
    MODULE_DATA,
    bright_lights,
    extended_lights,
    occupied_lights,
    sleep_lights,
)
from .ml.lighting_learner import OnlineBayesianLightingLearner
from .util import call_service_non_blocking

_LOGGER = logging.getLogger(__name__)
ATTR_LAST_ON_ILLUMINANCE: str = "last_on_illuminance"
NUMBER_DOMAIN: str = "number"
SERVICE_SET_VALUE: str = "set_value"

SWITCH_DEFAULT_DIM_KEYWORDS: tuple[str, ...] = (
    "default_level",
    "default_brightness",
    "default_dim",
    "default_on_level",
    "default_turn_on",
    "custom_brightness",
    "forced_brightness",
    "forced_switch_on_brightness",
    "preset_light_level",
    "preset_level",
    "single_tap_turn_on_brightness",
    "turn_on_brightness",
    "local_start_level",
    "start_up_current_level",
    "startup_current_level",
    "on_level",
)

SWITCH_DEFAULT_DIM_EXCLUSIONS: tuple[str, ...] = (
    "ramp",
    "speed",
    "duration",
    "time",
    "rate",
    "min_",
    "max_",
    "minimum",
    "maximum",
    "led_indicator",
    "notification",
    "auto_off",
    "auto_turn_off",
    "double_tap",
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
):
    """Set up the Area config entry."""
    area: MagicArea = hass.data[MODULE_DATA][config_entry.entry_id][DATA_AREA_OBJECT]
    existing_light_entities: list[str] = []
    if DOMAIN + LIGHT_DOMAIN in area.entities:
        existing_light_entities = [
            e[ATTR_ENTITY_ID] for e in area.entities[DOMAIN + LIGHT_DOMAIN]
        ]
    # Check if there are any lights
    if not area.has_entities(LIGHT_DOMAIN):
        _LOGGER.debug("No %s entities for area %s ", LIGHT_DOMAIN, area.name)
        _cleanup_light_entities(area.hass, [], existing_light_entities)
        return
    if not area.is_control_enabled(ControlType.Light):
        _LOGGER.info("%s: Lights disabled for area (%s) ", area.name, LIGHT_DOMAIN)
        _cleanup_light_entities(area.hass, [], existing_light_entities)
        return

    light_groups: list[AreaLightGroup] = []

    # Create light groups
    light_entities = [e[ATTR_ENTITY_ID] for e in area.entities[LIGHT_DOMAIN]]
    if area.is_meta():
        # light_groups.append(MagicLightGroup(area, light_entities))
        pass
    else:
        # Create the ones with no entity automatically plus ones with an entity set
        light_group_object = AreaLightGroup(area, light_entities)
        light_groups.append(light_group_object)

    # Create all groups
    async_add_entities(light_groups)
    group_ids: list[str] = [e.entity_id for e in light_groups]
    _cleanup_light_entities(area.hass, group_ids, existing_light_entities)


def _cleanup_light_entities(
    hass: HomeAssistant, new_ids: list[str], old_ids: list[str]
) -> None:
    entity_registry = async_get_er(hass)
    for ent_id in old_ids:
        if ent_id in new_ids:
            continue
        _LOGGER.warning("Deleting old entity %s", ent_id)
        entity_registry.async_remove(ent_id)


class AreaLightGroup(MagicEntity, LightGroup):
    """The light group to control the area lights specifically.

    There is one light group created that will mutate with the different
    sets of lights to control for the various states.  The state will
    always reflect the current state of the system and lights entities in
    that state.
    """

    @property
    def is_exterior(self) -> bool:
        """Return True if this area is an exterior area or exterior meta-area."""
        return self.area.is_exterior() or (
            self.area.is_meta() and self.area.id.lower() == META_AREA_EXTERIOR.lower()
        )

    def __init__(self, area: MagicArea, entities: list[str]) -> None:
        """Init the light group for the area."""
        MagicEntity.__init__(self, area, domain=LIGHT_DOMAIN, translation_key="light")
        LightGroup.__init__(
            self,
            name=None,
            entity_ids=entities,
            unique_id=self._attr_unique_id,
            mode=False,
        )

        self.entity_description = LightEntityDescription(
            key="light",
            name=f"{self.area.name} Lights (Simply Magic Areas)",
            icon="mdi:ceiling-light",
            device_class=LIGHT_DOMAIN,
        )

        delattr(self, "_attr_name")
        self._manual_timeout_cb: CALLBACK_TYPE | None = None
        self._manual_off_unoccupied_timer_cb: CALLBACK_TYPE | None = None
        self._manual_brightness_override: bool = False
        self._attr_icon: str = "mdi:ceiling-light"
        self._last_turn_off_ts: float = 0.0
        self._last_turn_on_ts: float = 0.0
        self._retry_timer_cb: CALLBACK_TYPE | None = None
        self._retry_attempt: int = 0
        self._expected_state: str | None = None
        self._expected_brightness: int | None = None
        self._command_in_flight_until: float = 0.0
        self._automation_transition_until: float = 0.0
        self._last_member_manual_ts: float = 0.0
        self._last_member_invalid_transition_ts: float = 0.0
        self._member_invalid_transition_ts: dict[str, float] = {}
        self._sync_settle_until: float = 0.0
        self._last_sync_dispatch_ts: float = 0.0
        self._settle_timer_cb: CALLBACK_TYPE | None = None
        self._last_sync_source_entity: str | None = None
        self._last_sync_target_state: str | None = None
        self._last_sync_target_brightness: int | None = None
        self._active_service_task: Any = None
        self._active_group_forward_task: Any = None
        self._active_number_tasks: list[Any] = []
        self._last_dispatched_sig: tuple[str, Any, Any] | None = None
        self._last_dispatched_ts: float = 0.0

        # Exterior lighting state
        self._exterior_timer_cb: CALLBACK_TYPE | None = None
        self._exterior_timer_ts: float | None = None
        self._exterior_trigger_reason: str | None = None
        self._pre_sunset_timer_cb: CALLBACK_TYPE | None = None
        self._pre_sunset_triggered: bool = False
        adv_init = area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        self._exterior_override_until_sleep: bool = bool(
            getattr(area, "exterior_override_until_sleep", False)
            or adv_init.get(
                CONF_EXTERIOR_OVERRIDE_UNTIL_SLEEP,
                area.config.get(
                    CONF_EXTERIOR_OVERRIDE_UNTIL_SLEEP,
                    DEFAULT_EXTERIOR_OVERRIDE_UNTIL_SLEEP,
                ),
            )
        )

        # Interior arrival pre-warming and sustained sleep wake-up state
        self._arrival_prewarm_timer_cb: CALLBACK_TYPE | None = None
        self._arrival_prewarm_ts: float | None = None
        self._arrival_prewarm_reason: str | None = None
        self._sleep_wakeup_timer_cb: CALLBACK_TYPE | None = None
        self._sleep_wakeup_boost_active: bool = False
        self._lux_settle_timer_cb: CALLBACK_TYPE | None = None
        self._lux_settle_pre_lux: float | None = None
        self._lux_settle_ambient_lux: float | None = None
        self._lux_settle_pre_dim_pct: float = 0.0
        self._lux_settle_commanded_dim_pct: float = 0.0
        self._lux_settle_target_daylight_lux: float | None = None
        self._lux_settle_step_count: int = 0
        self._lux_settle_last_direction: int = 0
        self._hass_stop_unsub: CALLBACK_TYPE | None = None

        # Add static attributes
        self._all_lights: list[str] = list(entities)
        self.last_update_from_entity: bool = False
        self._attr_extra_state_attributes["lights"] = self._entity_ids
        self._attr_extra_state_attributes[ATTR_LAST_UPDATE_FROM_ENTITY] = False

        self._lighting_learner: OnlineBayesianLightingLearner = (
            OnlineBayesianLightingLearner(area.hass, area.slug)
        )
        self._attr_extra_state_attributes.update(
            self._lighting_learner.get_attributes()
        )

        if self.is_exterior:
            self._attr_extra_state_attributes[ATTR_EXTERIOR_LIGHTING_ACTIVE] = False
            self._attr_extra_state_attributes[ATTR_EXTERIOR_TIMER_TS] = None
            self._attr_extra_state_attributes[ATTR_EXTERIOR_TRIGGER_REASON] = None
            self._attr_extra_state_attributes[ATTR_EXTERIOR_OVERRIDE_UNTIL_SLEEP] = (
                self._exterior_override_until_sleep
            )

    async def async_added_to_hass(self) -> None:
        """Run when this is added into hass."""
        self.area._light_group = self  # type: ignore[attr-defined]
        await self._lighting_learner.async_load()
        self._attr_extra_state_attributes.update(
            self._lighting_learner.get_attributes()
        )

        # Get last state
        last_state = await self.async_get_last_state()

        if last_state:
            _LOGGER.debug(
                "%s restored [state=%s]",
                self.name,
                last_state.state,
            )
            self._attr_is_on = last_state.state == STATE_ON

            if ATTR_LAST_UPDATE_FROM_ENTITY in last_state.attributes:
                self.last_update_from_entity = bool(
                    last_state.attributes[ATTR_LAST_UPDATE_FROM_ENTITY]
                )
                self._attr_extra_state_attributes[ATTR_LAST_UPDATE_FROM_ENTITY] = (
                    self.last_update_from_entity
                )

            if ATTR_MANUAL_CONTROL in last_state.attributes:
                is_manual = bool(last_state.attributes[ATTR_MANUAL_CONTROL])
                if is_manual:
                    self._attr_extra_state_attributes[ATTR_MANUAL_CONTROL] = True
                    target_ts = last_state.attributes.get(ATTR_MANUAL_TIMEOUT_TS)
                    now_ts = datetime.now(UTC).timestamp()
                    if target_ts is not None:
                        try:
                            remaining = float(target_ts) - now_ts
                            if remaining > 0:
                                self._attr_extra_state_attributes[
                                    ATTR_MANUAL_TIMEOUT_TS
                                ] = float(target_ts)
                                self._manual_timeout_cb = async_call_later(
                                    self.hass, remaining, self._reset_manual_timeout
                                )
                            else:
                                self._reset_manual_timeout()
                        except (ValueError, TypeError):
                            self._reset_manual_timeout()
                    else:
                        manual_timeout = self.area.config.get(
                            CONF_MANUAL_TIMEOUT, DEFAULT_MANUAL_TIMEOUT
                        )
                        self._attr_extra_state_attributes[ATTR_MANUAL_TIMEOUT_TS] = (
                            now_ts + manual_timeout
                        )
                        self._manual_timeout_cb = async_call_later(
                            self.hass, manual_timeout, self._reset_manual_timeout
                        )

            if (
                self.is_exterior
                and ATTR_EXTERIOR_OVERRIDE_UNTIL_SLEEP in last_state.attributes
            ):
                self._exterior_override_until_sleep = bool(
                    last_state.attributes[ATTR_EXTERIOR_OVERRIDE_UNTIL_SLEEP]
                )
                self._attr_extra_state_attributes[
                    ATTR_EXTERIOR_OVERRIDE_UNTIL_SLEEP
                ] = self._exterior_override_until_sleep
            if self.is_exterior and ATTR_EXTERIOR_LIGHTING_ACTIVE in last_state.attributes:
                ext_active = bool(last_state.attributes[ATTR_EXTERIOR_LIGHTING_ACTIVE])
                target_ts = last_state.attributes.get(ATTR_EXTERIOR_TIMER_TS)
                trigger_reason = last_state.attributes.get(ATTR_EXTERIOR_TRIGGER_REASON)
                now_ts = datetime.now(UTC).timestamp()
                if ext_active and target_ts is not None and self._is_exterior_dark():
                    try:
                        remaining = float(target_ts) - now_ts
                        if remaining > 0:
                            self._exterior_timer_ts = float(target_ts)
                            self._exterior_trigger_reason = (
                                str(trigger_reason) if trigger_reason else "restored"
                            )
                            self._attr_extra_state_attributes[
                                ATTR_EXTERIOR_LIGHTING_ACTIVE
                            ] = True
                            self._attr_extra_state_attributes[
                                ATTR_EXTERIOR_TIMER_TS
                            ] = self._exterior_timer_ts
                            self._attr_extra_state_attributes[
                                ATTR_EXTERIOR_TRIGGER_REASON
                            ] = self._exterior_trigger_reason
                            self._exterior_timer_cb = async_call_later(
                                self.hass, remaining, self._exterior_timer_expired
                            )
                        else:
                            self._clear_exterior_lighting()
                    except (ValueError, TypeError):
                        self._clear_exterior_lighting()
                else:
                    self._clear_exterior_lighting()
        else:
            self._attr_is_on = False

        self.schedule_update_ha_state()

        # Setup state change listeners
        await self._setup_listeners()

        self._sync_switch_default_dim_level()

        await super().async_added_to_hass()

    @callback
    def async_update_group_state(self) -> None:
        """Update group state while preventing multi-bulb mid-transition bounce."""
        super().async_update_group_state()
        now_ts = datetime.now(UTC).timestamp()
        if len(self._get_local_room_lights()) > 1 and (
            now_ts <= getattr(self, "_command_in_flight_until", 0.0)
            or now_ts <= getattr(self, "_sync_settle_until", 0.0)
        ):
            expected = getattr(self, "_expected_state", None)
            if expected == STATE_OFF:
                self._attr_is_on = False
            elif expected == STATE_ON:
                self._attr_is_on = True
                expected_b = getattr(self, "_expected_brightness", None)
                if expected_b is not None:
                    self._attr_brightness = int(expected_b)

    def _cancel_active_service_task(self) -> None:
        """Cancel any in-flight or queued light service call task so commands never stack up."""
        task = getattr(self, "_active_service_task", None)
        if task is not None:
            if hasattr(task, "done") and not task.done():
                task.cancel()
            self._active_service_task = None
        num_tasks = getattr(self, "_active_number_tasks", None)
        if num_tasks:
            for t in num_tasks:
                if t is not None and hasattr(t, "done") and not t.done():
                    t.cancel()
            num_tasks.clear()

    def _dispatch_light_command(
        self,
        service: str,
        service_data: dict[str, Any],
        is_retry: bool = False,
    ) -> None:
        """Dispatch a light command with single-flight coalescing, task cancellation, and deduplication."""
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            self._cancel_active_service_task()
            return

        now_ts = datetime.now(UTC).timestamp()
        sig = (
            service,
            str(service_data.get(ATTR_ENTITY_ID)),
            service_data.get(ATTR_BRIGHTNESS),
        )
        prev_task = getattr(self, "_active_service_task", None)
        prev_running = (
            prev_task is not None
            and hasattr(prev_task, "done")
            and not prev_task.done()
        )
        if not is_retry and prev_running and getattr(self, "_last_dispatched_sig", None) == sig:
            _LOGGER.debug(
                "%s: Skipping duplicate %s command %s already in flight",
                self.name,
                service,
                sig,
            )
            return

        # Cancel any superseded in-flight command task so commands never stack up in a queue
        self._cancel_active_service_task()
        self._last_dispatched_sig = sig
        self._last_dispatched_ts = now_ts
        self._active_service_task = call_service_non_blocking(
            self.hass,
            LIGHT_DOMAIN,
            service,
            service_data,
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Handle turn_on service calls (including manual UI brightness/dimmer adjustments)."""
        now_ts = datetime.now(UTC).timestamp()
        req_b = kwargs.get(ATTR_BRIGHTNESS)
        if req_b is None and "brightness_pct" in kwargs:
            with suppress(ValueError, TypeError):
                req_b = round(float(kwargs["brightness_pct"]) * 255.0 / 100.0)
                kwargs[ATTR_BRIGHTNESS] = req_b

        last_sig = getattr(self, "_last_dispatched_sig", None)
        is_internal_dispatch = (
            last_sig is not None
            and (now_ts - getattr(self, "_last_dispatched_ts", 0.0)) < 2.0
            and last_sig[0] == SERVICE_TURN_ON
            and (
                req_b is None
                or last_sig[2] is None
                or abs(int(req_b) - int(last_sig[2]))
                <= DEFAULT_BRIGHTNESS_SMOOTHING_DEADBAND
            )
            and (
                self.last_update_from_entity
                or now_ts <= getattr(self, "_command_in_flight_until", 0.0)
            )
        )

        if not is_internal_dispatch and self.area.is_control_enabled(ControlType.System):
            self._cancel_retry_timer()
            self._cancel_lux_settle_timer()
            self._cancel_manual_off_unoccupied_timer()
            if self._manual_timeout_cb is not None:
                self._manual_timeout_cb()
                self._manual_timeout_cb = None
            self._command_in_flight_until = now_ts + 2.5
            self._automation_transition_until = 0.0
            self._expected_state = STATE_ON
            self._attr_is_on = True
            self._set_controlled_by_this_entity(False)
            if self.is_exterior:
                self.set_exterior_override_until_sleep(
                    True, turn_on_if_enabled=False
                )
            if req_b is not None:
                self._expected_brightness = int(req_b)
                self._attr_brightness = int(req_b)
                self._manual_brightness_override = True
                self._record_manual_brightness_preference(int(req_b))

        sync_source = getattr(self, "_last_sync_source_entity", None)
        orig_entity_ids = list(self._entity_ids)
        exclude_sync_source = (
            is_internal_dispatch
            and sync_source is not None
            and now_ts <= getattr(self, "_sync_settle_until", 0.0)
            and len(orig_entity_ids) > 1
            and sync_source in orig_entity_ids
        )
        if exclude_sync_source:
            self._entity_ids = [
                eid for eid in orig_entity_ids if eid != sync_source
            ]
        try:
            await super().async_turn_on(**kwargs)
        finally:
            if exclude_sync_source:
                self._entity_ids = orig_entity_ids

        if not is_internal_dispatch and self.area.is_control_enabled(ControlType.System):
            if req_b is not None:
                self._schedule_actuator_retry(
                    STATE_ON, int(req_b), allow_manual=True
                )
            self.schedule_update_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Handle turn_off service calls (including manual UI turn-off)."""
        now_ts = datetime.now(UTC).timestamp()
        last_sig = getattr(self, "_last_dispatched_sig", None)
        is_internal_dispatch = (
            last_sig is not None
            and (now_ts - getattr(self, "_last_dispatched_ts", 0.0)) < 2.0
            and last_sig[0] == SERVICE_TURN_OFF
            and (
                self.last_update_from_entity
                or now_ts <= getattr(self, "_command_in_flight_until", 0.0)
            )
        )

        if not is_internal_dispatch and self.area.is_control_enabled(ControlType.System):
            self._cancel_retry_timer()
            self._cancel_lux_settle_timer()
            self._command_in_flight_until = now_ts + 2.5
            self._automation_transition_until = 0.0
            self._expected_state = STATE_OFF
            self._expected_brightness = None
            self._manual_brightness_override = False
            self._attr_is_on = False
            if self.is_exterior:
                self.set_exterior_override_until_sleep(False)
                self._clear_exterior_lighting()
            if not self._has_presence_sensors():
                self._reset_control()
            else:
                self._set_controlled_by_this_entity(False)
                if self._manual_timeout_cb is not None:
                    self._manual_timeout_cb()
                    self._manual_timeout_cb = None
                self._schedule_manual_off_unoccupied_clear_if_needed()

        await super().async_turn_off(**kwargs)

        if not is_internal_dispatch and self.area.is_control_enabled(ControlType.System):
            self._schedule_actuator_retry(STATE_OFF, allow_manual=True)
            self.schedule_update_ha_state()

    async def _setup_listeners(self) -> None:
        self.async_on_remove(
            async_track_state_change_event(
                self.hass,
                [self.entity_id],
                self._update_group_state,
            )
        )
        local_room_lights = self._get_local_room_lights()
        if len(local_room_lights) > 1 or self.is_exterior:
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass,
                    local_room_lights,
                    self._member_light_state_change,
                )
            )
        self.async_on_remove(
            async_track_state_change_event(
                self.hass,
                [
                    self.area.simply_magic_entity_id(SENSOR_DOMAIN, EntityNames.STATE),
                    self.area.simply_magic_entity_id(
                        SWITCH_DOMAIN, EntityNames.LIGHT_CONTROL
                    ),
                ],
                self._area_state_change,
            )
        )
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
                self._system_control_change,
            )
        )
        self.async_on_remove(
            async_track_state_change_event(
                self.hass,
                [
                    self.area.simply_magic_entity_id(
                        SENSOR_DOMAIN, EntityNames.LIGHTING_PROFILE
                    )
                ],
                self._profile_change,
            )
        )

        if self.is_exterior:
            self._schedule_pre_sunset_timer()
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass,
                    ["sun.sun"],
                    self._sun_state_change,
                )
            )
            house_sleep_entities = [
                self.area.simply_magic_entity_id(
                    SWITCH_DOMAIN, EntityNames.SLEEP_MODE
                ),
            ]
            for meta_slug in (
                META_AREA_INTERIOR.lower(),
                META_AREA_GLOBAL.lower(),
                META_AREA_EXTERIOR.lower(),
            ):
                prof_id = self.area.simply_magic_entity_id(
                    SENSOR_DOMAIN, EntityNames.LIGHTING_PROFILE, area_name=meta_slug
                )
                sw_id = self.area.simply_magic_entity_id(
                    SWITCH_DOMAIN, EntityNames.SLEEP_MODE, area_name=meta_slug
                )
                for eid in (prof_id, sw_id):
                    if eid and eid not in house_sleep_entities:
                        house_sleep_entities.append(eid)
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass,
                    house_sleep_entities,
                    self._exterior_house_sleep_change,
                )
            )
            override_switch_entities = [
                self.area.simply_magic_entity_id(
                    SWITCH_DOMAIN, EntityNames.EXTERIOR_SLEEP_OVERRIDE
                ),
                self.area.simply_magic_entity_id(
                    SWITCH_DOMAIN,
                    EntityNames.EXTERIOR_SLEEP_OVERRIDE,
                    area_name=META_AREA_EXTERIOR.lower(),
                ),
            ]
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass,
                    override_switch_entities,
                    self._exterior_sleep_override_switch_change,
                )
            )
            lux_entities = self._get_exterior_illuminance_entities()
            if lux_entities:
                self.async_on_remove(
                    async_track_state_change_event(
                        self.hass,
                        lux_entities,
                        self._exterior_illuminance_change,
                    )
                )
            motion_entities = self._get_exterior_motion_entities()
            if motion_entities:
                self.async_on_remove(
                    async_track_state_change_event(
                        self.hass,
                        motion_entities,
                        self._exterior_motion_sensor_change,
                    )
                )
            cam_entities = (
                self.area.get_camera_entities()
                if hasattr(self.area, "get_camera_entities")
                else [
                    e[ATTR_ENTITY_ID]
                    for e in self.area.entities.get(CAMERA_DOMAIN, [])
                ]
            )
            if cam_entities:
                self.async_on_remove(
                    async_track_state_change_event(
                        self.hass,
                        cam_entities,
                        self._camera_state_change,
                    )
                )

        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_STATE_CHANGED,
                self._handle_global_state_change,
            )
        )

    def stop_all_active_control(self) -> None:
        """Immediately cancel all active light automation, retry, settle, and wakeup timers."""
        self._cancel_active_service_task()
        self._cancel_retry_timer()
        self._cancel_settle_timer()
        self._cancel_lux_settle_timer()
        self._clear_arrival_prewarm()
        self._cancel_sleep_wakeup_timer()
        self._cancel_manual_off_unoccupied_timer()
        self._cancel_pre_sunset_timer()
        if self._manual_timeout_cb is not None:
            self._manual_timeout_cb()
            self._manual_timeout_cb = None
        if self._exterior_timer_cb is not None:
            self._exterior_timer_cb()
            self._exterior_timer_cb = None
        if getattr(self, "_hass_stop_unsub", None) is not None:
            self._hass_stop_unsub()
            self._hass_stop_unsub = None
        self._command_in_flight_until = 0.0
        self._automation_transition_until = 0.0
        self._sync_settle_until = 0.0
        self._last_dispatched_sig = None
        self._last_dispatched_ts = 0.0
        self.last_update_from_entity = False

    @callback
    def _on_hass_stop(self, _event: Event | None = None) -> None:
        """Cancel active timers when Home Assistant stops."""
        self._hass_stop_unsub = None
        self.stop_all_active_control()

    def _ensure_hass_stop_listener(self) -> None:
        """Ensure timers are cancelled if Home Assistant stops before entity removal."""
        if (
            getattr(self, "_hass_stop_unsub", None) is None
            and self.hass is not None
            and hasattr(self.hass, "bus")
        ):
            self._hass_stop_unsub = self.hass.bus.async_listen_once(
                EVENT_HOMEASSISTANT_STOP,
                self._on_hass_stop,
            )

    @callback
    def _system_control_change(self, event: Event[EventStateChangedData]) -> None:
        """Handle changes to the area system control switch."""
        new_state = event.data.get("new_state")
        if new_state is None or new_state.state in INVALID_STATES:
            return
        if new_state.state.lower() != STATE_ON:
            _LOGGER.debug(
                "%s: System control turned off; stopping all active light control and timers",
                self.name,
            )
            self.area.system_control_enabled = False
            self.stop_all_active_control()
        else:
            self.area.system_control_enabled = True

    ### State Change Handling
    @callback
    def _area_state_change(self, event: Event[EventStateChangedData]) -> None:
        if event.event_type != "state_changed":
            return
        if event.data["old_state"] is None or event.data["new_state"] is None:
            return
        if event.data["old_state"].state == event.data["new_state"].state:
            return

        from_state = event.data["old_state"].state
        if event.data["new_state"].state not in AreaState:
            _LOGGER.debug(
                "Light group (invalid to) %s. New state: %s / Last state %s",
                self.name,
                event.data["new_state"].state,
                from_state,
            )
            return
        to_state = AreaState(event.data["new_state"].state)
        from_state = (
            AreaState(event.data["old_state"].state)
            if event.data["old_state"].state in AreaState
            else None
        )

        _LOGGER.debug(
            "Light group %s. New state: %s / Last state %s",
            self.name,
            to_state,
            from_state,
        )

        active_occupied_states = {
            AreaState.AREA_STATE_OCCUPIED,
            AreaState.AREA_STATE_BRIGHT,
            AreaState.AREA_STATE_SLEEP,
            AreaState.AREA_STATE_ACCENTED,
        }
        occupied_states = active_occupied_states | {AreaState.AREA_STATE_EXTENDED}

        is_manually_off = not self._is_controlled_by_this_entity() and (
            not self.is_on or getattr(self, "_expected_state", None) == STATE_OFF
        )
        holding_manual_dim = bool(
            getattr(self, "_manual_brightness_override", False)
            and (self.is_on or self._has_any_working_light_on())
        )
        reentered_from_extended = (
            from_state == AreaState.AREA_STATE_EXTENDED
            and to_state in active_occupied_states
            and not holding_manual_dim
        )
        left_occupied_while_manually_off = (
            is_manually_off
            and to_state in (AreaState.AREA_STATE_EXTENDED, AreaState.AREA_STATE_CLEAR)
        )

        was_occupied = from_state in occupied_states
        now_occupied = to_state in occupied_states
        occupancy_changed = (
            (was_occupied != now_occupied)
            or (from_state == AreaState.AREA_STATE_MANUAL)
            or reentered_from_extended
            or left_occupied_while_manually_off
        )

        if (
            to_state == AreaState.AREA_STATE_MANUAL
            or not self.area.is_control_enabled(ControlType.System)
        ):
            self.stop_all_active_control()
            _LOGGER.debug("%s: In manual mode, leaving lights as is", self.name)
            return

        if not self.is_exterior and not self._has_presence_sensors():
            if from_state == AreaState.AREA_STATE_MANUAL:
                self._reset_control()
                if self.is_on or self._has_any_working_light_on():
                    conf = self._get_active_profile_config()
                    if conf is not None:
                        self._turn_on_light(conf)
            return

        if occupancy_changed:
            if not self._is_controlled_by_this_entity():
                if self.is_exterior and getattr(
                    self, "_exterior_override_until_sleep", False
                ):
                    _LOGGER.debug(
                        "%s: Exterior override until sleep is active; preserving override across occupancy change (%s -> %s)",
                        self.name,
                        from_state,
                        to_state,
                    )
                else:
                    _LOGGER.info(
                        "%s: Occupancy state changed from %s to %s; resetting manual override",
                        self.name,
                        from_state,
                        to_state,
                    )
                    self._reset_control()
        elif not self._is_controlled_by_this_entity():
            _LOGGER.debug(
                "%s: In manual override and occupancy status did not change (%s -> %s); holding state",
                self.name,
                from_state,
                to_state,
            )
            return

        if to_state == AreaState.AREA_STATE_CLEAR:
            self._cancel_sleep_wakeup_timer()
            if self.is_exterior:
                if getattr(self, "_exterior_override_until_sleep", False):
                    return
                if (
                    from_state in occupied_states
                    and self._attr_extra_state_attributes.get(
                        ATTR_EXTERIOR_LIGHTING_ACTIVE, False
                    )
                    and self._is_exterior_dark()
                ):
                    _LOGGER.debug(
                        "%s: Movement ceased in exterior area at night; restarting 2-hour countdown",
                        self.name,
                    )
                    self._trigger_exterior_lighting(reason="motion")
                    return
                if not self._is_exterior_dark():
                    self._clear_exterior_lighting()
                    self._turn_off_light()
                    return
                if self._attr_extra_state_attributes.get(
                    ATTR_EXTERIOR_LIGHTING_ACTIVE, False
                ):
                    return
            if self._attr_extra_state_attributes.get(
                ATTR_ARRIVAL_PREWARM_ACTIVE, False
            ):
                _LOGGER.debug(
                    "%s: Arrival pre-warm active; keeping entry lights on while waiting for entry",
                    self.name,
                )
                return
            self._turn_off_light()
            return

        if to_state in (
            AreaState.AREA_STATE_OCCUPIED,
            AreaState.AREA_STATE_BRIGHT,
            AreaState.AREA_STATE_SLEEP,
            AreaState.AREA_STATE_ACCENTED,
        ):
            if self.is_exterior:
                if not self._is_exterior_auto_lights_enabled():
                    return
                if not self._is_exterior_dark():
                    _LOGGER.debug(
                        "%s: Exterior area occupied during daytime; lights suppressed",
                        self.name,
                    )
                    return
                self._trigger_exterior_lighting(reason="motion")
                return

            if self._attr_extra_state_attributes.get(
                ATTR_ARRIVAL_PREWARM_ACTIVE, False
            ):
                self._clear_arrival_prewarm()

            conf = self._get_active_profile_config()
            if conf is not None:
                self._turn_on_light(conf, force=True)
            self._schedule_sleep_wakeup_if_needed()
            return

        if to_state == AreaState.AREA_STATE_EXTENDED:
            self._cancel_sleep_wakeup_timer()
            if left_occupied_while_manually_off:
                return
            if self.is_exterior:
                if getattr(self, "_exterior_override_until_sleep", False):
                    return
                if not self._is_exterior_auto_lights_enabled():
                    return
                if not self._is_exterior_dark():
                    self._turn_off_light()
                    return
                self._trigger_exterior_lighting(reason="motion")
                return

            now_ts = datetime.now(UTC).timestamp()
            turning_off_in_flight = (
                getattr(self, "_expected_state", None) == STATE_OFF
                or (now_ts - getattr(self, "_last_turn_off_ts", 0.0)) < 5.0
            )
            if turning_off_in_flight:
                return

            if self.area.has_configured_state(to_state):
                conf = self.area.state_config(to_state)
                adv_conf = self.area.feature_config(
                    CONF_FEATURE_ADVANCED_LIGHT_GROUPS
                )
                ext_dim_key = extended_lights.state_dim_level()
                has_explicit_ext_dim = (
                    ext_dim_key in adv_conf or ext_dim_key in self.area.config
                )
                if conf is not None and (conf.dim_level > 0 or has_explicit_ext_dim):
                    self._turn_on_light(conf)
                elif self.is_on or self._has_any_working_light_on():
                    warning_pct = int(
                        adv_conf.get(
                            CONF_EXTENDED_WARNING_DIM,
                            self.area.config.get(
                                CONF_EXTENDED_WARNING_DIM,
                                DEFAULT_EXTENDED_WARNING_DIM,
                            ),
                        )
                    )
                    if warning_pct > 0:
                        active_conf = self._get_active_profile_config()
                        base_dim = (
                            active_conf.dim_level
                            if active_conf is not None and active_conf.dim_level > 0
                            else occupied_lights.default_dim_level
                        )
                        target_dim = max(
                            10, min(100, round(base_dim * warning_pct / 100))
                        )
                        lights_list = (
                            list(conf.lights)
                            if conf is not None and conf.lights
                            else list(self._entity_ids)
                        )
                        warning_conf = StateConfigData(
                            name="extended_warning",
                            entity=None,
                            entity_state_on=STATE_ON,
                            dim_level=target_dim,
                            for_state=AreaState.AREA_STATE_EXTENDED,
                            icon=extended_lights.icon,
                            control_entity=self.area.simply_magic_entity_id(
                                SWITCH_DOMAIN, EntityNames.LIGHT_CONTROL
                            ),
                            lights=lights_list,
                        )
                        self._turn_on_light(warning_conf, dim_only=True)
                    else:
                        self._turn_off_light()
            else:
                self._turn_off_light()
            return

    def _has_presence_sensors(self) -> bool:
        """Return True if this room has presence or contact sensors configured."""
        state_sensor_id = self.area.simply_magic_entity_id(
            SENSOR_DOMAIN, EntityNames.STATE
        )
        state_sensor = self.hass.states.get(state_sensor_id)
        if state_sensor is not None:
            if ATTR_HAS_PRESENCE_SENSORS in state_sensor.attributes:
                return bool(state_sensor.attributes[ATTR_HAS_PRESENCE_SENSORS])
            if ATTR_PRESENCE_SENSORS in state_sensor.attributes:
                sensors = state_sensor.attributes[ATTR_PRESENCE_SENSORS]
                if isinstance(sensors, (list, tuple, set)):
                    return len(sensors) > 0
            if state_sensor.state in (
                AreaState.AREA_STATE_OCCUPIED,
                AreaState.AREA_STATE_EXTENDED,
            ):
                return True
        if self.area.state in (
            AreaState.AREA_STATE_OCCUPIED,
            AreaState.AREA_STATE_EXTENDED,
        ):
            return True
        return self.area.has_configured_presence_sensors()

    def _is_switch_default_dim_entity(self, entity_id: str) -> bool:
        """Return True if entity_id is a switch/dimmer default turn-on brightness number entity."""
        if not entity_id.startswith(f"{NUMBER_DOMAIN}."):
            return False
        object_id = entity_id.split(".", 1)[1].lower()
        st = self.hass.states.get(entity_id)
        friendly = (
            str(st.attributes.get("friendly_name", "")).lower().replace(" ", "_")
            if st is not None
            else ""
        )
        combined = f"{object_id} {friendly}"
        if any(excl in combined for excl in SWITCH_DEFAULT_DIM_EXCLUSIONS):
            return False
        return any(kw in combined for kw in SWITCH_DEFAULT_DIM_KEYWORDS)

    def _get_switch_default_dim_entities(self) -> list[str]:
        """Discover switch default turn-on dim level number.* entities for this room's lights."""
        area_lights = [
            e[ATTR_ENTITY_ID]
            for e in self.area.entities.get(LIGHT_DOMAIN, [])
            if ATTR_ENTITY_ID in e
        ] or list(self._entity_ids)
        num_state_ids = tuple(self.hass.states.async_entity_ids(NUMBER_DOMAIN))
        cache_key = (
            tuple(area_lights),
            num_state_ids,
            getattr(self.area, "id", None),
            getattr(self.area, "slug", None),
        )
        if (
            getattr(self, "_switch_dim_cache_key", None) == cache_key
            and hasattr(self, "_switch_dim_cache_val")
        ):
            return list(self._switch_dim_cache_val)

        matched: list[str] = []

        # 1. Explicit number entities loaded into the area
        for ent in self.area.entities.get(NUMBER_DOMAIN, []):
            ent_id = ent.get(ATTR_ENTITY_ID) if isinstance(ent, dict) else None
            if (
                ent_id
                and self._is_switch_default_dim_entity(ent_id)
                and ent_id not in matched
            ):
                matched.append(ent_id)

        # 2. Entity Registry device/area siblings of the room's lights
        try:
            er = async_get_er(self.hass)
            if er is not None and hasattr(er, "entities"):
                light_device_ids: set[str] = set()
                for light_id in area_lights:
                    entry = er.async_get(light_id)
                    if entry is not None and getattr(entry, "device_id", None):
                        light_device_ids.add(entry.device_id)
                candidate_entries: list[Any] = []
                if hasattr(er.entities, "get_entries_for_device_id") and hasattr(
                    er.entities, "get_entries_for_area_id"
                ):
                    for dev_id in light_device_ids:
                        candidate_entries.extend(
                            er.entities.get_entries_for_device_id(dev_id)
                        )
                    if getattr(self.area, "id", None):
                        candidate_entries.extend(
                            er.entities.get_entries_for_area_id(self.area.id)
                        )
                else:
                    candidate_entries = list(er.entities.values())
                for entry in candidate_entries:
                    if getattr(entry, "disabled_by", None) is not None:
                        continue
                    ent_id = getattr(entry, "entity_id", "")
                    if not ent_id.startswith(f"{NUMBER_DOMAIN}."):
                        continue
                    if (
                        (
                            getattr(entry, "device_id", None) in light_device_ids
                            or getattr(entry, "area_id", None) == self.area.id
                        )
                        and self._is_switch_default_dim_entity(ent_id)
                        and ent_id not in matched
                    ):
                        matched.append(ent_id)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Unable to inspect entity registry for switch dim entities: %s", err)

        # 3. State machine number.* entities matching light object_ids or area slug
        prefixes: list[str] = []
        if getattr(self.area, "slug", None):
            prefixes.append(self.area.slug.lower())
        for light_id in area_lights:
            if "." in light_id:
                obj_id = light_id.split(".", 1)[1].lower()
                prefixes.append(obj_id)
                for suffix in ("_light", "_lights", "_dimmer", "_switch"):
                    if obj_id.endswith(suffix) and len(obj_id[: -len(suffix)]) >= 4:
                        prefixes.append(obj_id[: -len(suffix)])

        for num_id in num_state_ids:
            if num_id in matched:
                continue
            num_obj = num_id.split(".", 1)[1].lower()
            if any(pref in num_obj for pref in prefixes) and self._is_switch_default_dim_entity(
                num_id
            ):
                matched.append(num_id)

        self._switch_dim_cache_key = cache_key
        self._switch_dim_cache_val = list(matched)
        return matched

    def _sync_switch_default_dim_level(self, profile: str | None = None) -> None:
        """Set default turn-on dim level on smart switches in the room for the active profile."""
        active_profile = profile or getattr(
            self.area, "lighting_profile", LightingProfile.STANDARD
        )
        if self.is_exterior:
            target_pct = 100
        elif active_profile in (LightingProfile.SLEEP, AreaState.AREA_STATE_SLEEP):
            conf = self._get_profile_config_for(LightingProfile.SLEEP)
            raw_pct = (
                conf.dim_level
                if conf is not None
                else sleep_lights.default_dim_level
            )
            target_pct = max(
                1,
                min(
                    100,
                    int(raw_pct) if raw_pct > 0 else sleep_lights.default_dim_level,
                ),
            )
        elif active_profile in (
            LightingProfile.ACCENTED,
            AreaState.AREA_STATE_ACCENTED,
        ):
            conf = self._get_profile_config_for(LightingProfile.ACCENTED)
            raw_pct = conf.dim_level if conf is not None else 100
            target_pct = max(1, min(100, int(raw_pct) if raw_pct > 0 else 100))
        else:
            conf = (
                self.area.state_config(AreaState.AREA_STATE_OCCUPIED)
                if self.area.has_configured_state(AreaState.AREA_STATE_OCCUPIED)
                else None
            )
            raw_pct = (
                conf.dim_level
                if conf is not None
                else occupied_lights.default_dim_level
            )
            target_pct = max(
                1,
                min(
                    100,
                    int(raw_pct)
                    if raw_pct > 0
                    else occupied_lights.default_dim_level,
                ),
            )

        dim_entities = self._get_switch_default_dim_entities()
        if not dim_entities:
            return

        self._attr_extra_state_attributes[ATTR_SWITCH_DEFAULT_DIM_ENTITIES] = (
            dim_entities
        )
        self._attr_extra_state_attributes[ATTR_SWITCH_DEFAULT_DIM_LEVEL] = target_pct

        if not self.area.is_control_enabled(ControlType.System):
            return

        for num_id in dim_entities:
            st = self.hass.states.get(num_id)
            if st is not None and st.state in INVALID_STATES:
                continue
            try:
                min_val = float(st.attributes.get("min", 0)) if st is not None else 0.0
            except (ValueError, TypeError):
                min_val = 0.0
            try:
                max_val = (
                    float(st.attributes.get("max", 100)) if st is not None else 100.0
                )
            except (ValueError, TypeError):
                max_val = 100.0

            if max_val == 99:
                scaled = max(int(min_val), min(99, round(target_pct * 99 / 100)))
            elif max_val > 100:
                scaled = max(
                    int(min_val),
                    min(int(max_val), round(target_pct * max_val / 100)),
                )
            else:
                scaled = max(int(min_val), min(int(max_val), round(target_pct)))

            if st is not None:
                try:
                    if abs(float(st.state) - float(scaled)) < 0.5:
                        continue
                except (ValueError, TypeError):
                    pass

            num_task = call_service_non_blocking(
                self.hass,
                NUMBER_DOMAIN,
                SERVICE_SET_VALUE,
                {ATTR_ENTITY_ID: num_id, "value": scaled},
            )
            if hasattr(self, "_active_number_tasks"):
                self._active_number_tasks = [
                    t
                    for t in self._active_number_tasks
                    if t is not None and hasattr(t, "done") and not t.done()
                ]
                self._active_number_tasks.append(num_task)

    def _get_current_lighting_profile(self) -> str:
        """Return the current active lighting profile for this area (refreshing stale overnight sleep if needed)."""
        profile_sensor = getattr(self.area, "_lighting_profile_sensor", None)
        area_profile = getattr(self.area, "lighting_profile", None)
        profile_entity_id = self.area.simply_magic_entity_id(
            SENSOR_DOMAIN, EntityNames.LIGHTING_PROFILE
        )
        profile_state = (
            self.hass.states.get(profile_entity_id) if self.hass else None
        )
        candidate = (
            str(area_profile)
            if area_profile in (LightingProfile.SLEEP, AreaState.AREA_STATE_SLEEP)
            else (
                str(profile_state.state)
                if profile_state is not None
                and profile_state.state not in INVALID_STATES
                else str(area_profile or LightingProfile.STANDARD)
            )
        )
        if (
            candidate in (LightingProfile.SLEEP, AreaState.AREA_STATE_SLEEP)
            and profile_sensor is not None
            and callable(getattr(profile_sensor, "refresh_profile", None))
        ):
            with suppress(Exception):
                profile_sensor.refresh_profile()
            area_profile = getattr(self.area, "lighting_profile", None)
            profile_state = (
                self.hass.states.get(profile_entity_id) if self.hass else None
            )
            if profile_state is not None and profile_state.state not in INVALID_STATES:
                if area_profile in (LightingProfile.SLEEP, AreaState.AREA_STATE_SLEEP):
                    return str(area_profile)
                return str(profile_state.state)
            return str(area_profile or LightingProfile.STANDARD)
        return candidate

    def _get_profile_config_for(
        self, profile: str, dim_only: bool = False
    ) -> StateConfigData | None:
        """Resolve lighting profile configuration for a specific profile."""
        is_sleep_profile = profile in (
            LightingProfile.SLEEP,
            AreaState.AREA_STATE_SLEEP,
        )
        enforce_non_zero_dim = (
            dim_only or is_sleep_profile or not self._has_presence_sensors()
        )
        occ_conf = (
            self.area.state_config(AreaState.AREA_STATE_OCCUPIED)
            if self.area.has_configured_state(AreaState.AREA_STATE_OCCUPIED)
            else None
        )
        if self.area.has_configured_state(profile):
            conf = self.area.state_config(profile)
            if (
                conf is not None
                and enforce_non_zero_dim
                and conf.dim_level <= 0
            ):
                fallback_dim = (
                    int(sleep_lights.default_dim_level)
                    if is_sleep_profile
                    else (
                        occ_conf.dim_level
                        if occ_conf and occ_conf.dim_level > 0
                        else occupied_lights.default_dim_level
                    )
                )
                return StateConfigData(
                    name=conf.name,
                    entity=conf.entity,
                    entity_state_on=conf.entity_state_on,
                    dim_level=fallback_dim,
                    for_state=conf.for_state,
                    icon=conf.icon,
                    control_entity=conf.control_entity,
                    lights=list(conf.lights),
                )
            return conf

        default_lights = (
            list(occ_conf.lights)
            if occ_conf
            else (
                [
                    e[ATTR_ENTITY_ID]
                    for e in self.area.entities.get(LIGHT_DOMAIN, [])
                    if ATTR_ENTITY_ID in e
                ]
                or list(self._entity_ids)
            )
        )
        if profile in (
            LightingProfile.SLEEP,
            AreaState.AREA_STATE_SLEEP,
            LightingProfile.BRIGHT,
            AreaState.AREA_STATE_BRIGHT,
        ) and default_lights:
            lg = (
                sleep_lights
                if is_sleep_profile
                else bright_lights
            )
            adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
            lights = (
                adv_conf.get(lg.advanced_lights_to_control(), default_lights)
                or default_lights
            )
            dim_level = int(
                adv_conf.get(
                    lg.state_dim_level(),
                    self.area.config.get(lg.state_dim_level(), lg.default_dim_level),
                )
            )
            if enforce_non_zero_dim and dim_level <= 0:
                dim_level = (
                    int(sleep_lights.default_dim_level)
                    if is_sleep_profile
                    else (
                        occ_conf.dim_level
                        if occ_conf and occ_conf.dim_level > 0
                        else occupied_lights.default_dim_level
                    )
                )
            return StateConfigData(
                name=lg.name,
                entity=None,
                entity_state_on=adv_conf.get(lg.advanced_state_check(), "on"),
                dim_level=dim_level,
                for_state=lg.enable_state,
                icon=lg.icon,
                control_entity=self.area.simply_magic_entity_id(
                    SWITCH_DOMAIN, EntityNames.LIGHT_CONTROL
                ),
                lights=list(lights),
            )

        if occ_conf is not None:
            return occ_conf
        return None

    def _get_active_profile_config(self) -> StateConfigData | None:
        """Resolve the active lighting profile configuration."""
        profile = self._get_current_lighting_profile()
        if profile in (LightingProfile.SLEEP, AreaState.AREA_STATE_SLEEP):
            return self._get_profile_config_for(profile)
        if self.area.has_configured_state(profile):
            return self.area.state_config(profile)
        if not self._has_presence_sensors():
            return self._get_profile_config_for(profile)
        if self.area.has_configured_state(AreaState.AREA_STATE_OCCUPIED):
            return self.area.state_config(AreaState.AREA_STATE_OCCUPIED)
        return None

    @callback
    def _profile_change(self, event: Event[EventStateChangedData]) -> None:
        """Handle changes to the area's lighting profile."""
        if event.data.get("new_state") is None:
            return
        new_profile = event.data["new_state"].state
        old_profile = (
            event.data["old_state"].state
            if event.data.get("old_state") is not None
            else None
        )
        if new_profile == old_profile:
            return

        _LOGGER.debug(
            "%s: Lighting profile changed from %s to %s",
            self.name,
            old_profile,
            new_profile,
        )
        self.area.lighting_profile = new_profile

        if (
            self.area.state == AreaState.AREA_STATE_MANUAL
            or not self.area.is_control_enabled(ControlType.System)
        ):
            self._cancel_sleep_wakeup_timer()
            return

        # Pre-stage smart switch default turn-on dim levels across all rooms
        self._sync_switch_default_dim_level(new_profile)
        is_sleep_profile = new_profile in (
            LightingProfile.SLEEP,
            AreaState.AREA_STATE_SLEEP,
        )
        was_sleep_profile = old_profile in (
            LightingProfile.SLEEP,
            AreaState.AREA_STATE_SLEEP,
        )
        if not is_sleep_profile:
            self._cancel_sleep_wakeup_timer()
        else:
            self._schedule_sleep_wakeup_if_needed()

        if self.is_exterior:
            if is_sleep_profile:
                self._handle_exterior_sleep_entry()
            return

        occupied_states = {
            AreaState.AREA_STATE_OCCUPIED,
            AreaState.AREA_STATE_BRIGHT,
            AreaState.AREA_STATE_SLEEP,
            AreaState.AREA_STATE_ACCENTED,
        }

        is_currently_on = bool(self.is_on or self._has_any_working_light_on())

        # Once the location enters sleep mode, any currently-ON lights must auto-dim immediately
        if is_sleep_profile:
            profile_sensor = getattr(self.area, "_lighting_profile_sensor", None)
            if profile_sensor is not None and callable(
                getattr(profile_sensor, "refresh_profile", None)
            ):
                with suppress(Exception):
                    profile_sensor.refresh_profile()
                verified_profile = getattr(
                    self.area, "lighting_profile", new_profile
                )
                if verified_profile not in (
                    LightingProfile.SLEEP,
                    AreaState.AREA_STATE_SLEEP,
                ):
                    _LOGGER.debug(
                        "%s: Stale sleep profile notification ignored after refresh (actual=%s)",
                        self.name,
                        verified_profile,
                    )
                    new_profile = str(verified_profile)
                    is_sleep_profile = False

        if is_sleep_profile:
            self._manual_brightness_override = False
            if is_currently_on:
                conf = self._get_profile_config_for(new_profile, dim_only=True)
                if conf is not None:
                    self._turn_on_light(conf, force=True, dim_only=True)
            else:
                _LOGGER.debug(
                    "%s: Lights are off; maintaining off state on sleep profile transition",
                    self.name,
                )
            return

        # When transitioning out of sleep mode, clear manual dim hold so lights restore to the new profile's level
        if was_sleep_profile and getattr(self, "_manual_brightness_override", False):
            self._manual_brightness_override = False

        if getattr(self, "_manual_brightness_override", False):
            _LOGGER.debug(
                "%s: In manual brightness override; holding dim level across non-sleep profile change from %s to %s",
                self.name,
                old_profile,
                new_profile,
            )
            return

        # Prevent STANDARD <-> BRIGHT lux feedback oscillation when lights are already ON
        awake_non_accent_profiles = (
            LightingProfile.STANDARD,
            LightingProfile.BRIGHT,
            AreaState.AREA_STATE_BRIGHT,
            AreaState.AREA_STATE_OCCUPIED,
        )
        if (
            is_currently_on
            and old_profile in awake_non_accent_profiles
            and new_profile in awake_non_accent_profiles
            and not self.area.has_configured_state(LightingProfile.BRIGHT)
            and not self.area.has_configured_state(AreaState.AREA_STATE_BRIGHT)
        ):
            _LOGGER.debug(
                "%s: Lights already ON during %s -> %s profile change without explicit bright config; holding dim level",
                self.name,
                old_profile,
                new_profile,
            )
            return

        # If light is manually ON (in a sensor or sensorless room) or room has no sensors,
        # only adjust the dim level without changing the ON/OFF state.
        if not self._is_controlled_by_this_entity() or not self._has_presence_sensors():
            if is_currently_on:
                conf = self._get_profile_config_for(new_profile, dim_only=True)
                if conf is not None:
                    self._turn_on_light(conf, force=True, dim_only=True)
            else:
                _LOGGER.debug(
                    "%s: Lights are off; maintaining manual off state on profile change from %s to %s",
                    self.name,
                    old_profile,
                    new_profile,
                )
            return

        # Normal automatic occupancy in a sensor-equipped room
        if self.area.state in occupied_states:
            if is_currently_on:
                conf = self._get_active_profile_config()
                if conf is not None:
                    self._turn_on_light(conf)
            else:
                _LOGGER.debug(
                    "%s: Lights are off; maintaining state on profile change from %s to %s",
                    self.name,
                    old_profile,
                    new_profile,
                )

    @callback
    def _update_group_state(self, event: Event[EventStateChangedData]) -> None:
        new_state = event.data.get("new_state")
        old_state = event.data.get("old_state")
        if old_state is None or new_state is None:
            return

        if old_state.attributes.get("restored"):
            # On state restored, if already scheduled from async_added_to_hass, do not rearm.
            if not self._is_controlled_by_this_entity() and self._manual_timeout_cb is None:
                manual_timeout = self.area.config.get(
                    CONF_MANUAL_TIMEOUT, DEFAULT_MANUAL_TIMEOUT
                )
                now_ts = datetime.now(UTC).timestamp()
                self._attr_extra_state_attributes[ATTR_MANUAL_TIMEOUT_TS] = (
                    now_ts + manual_timeout
                )
                self._manual_timeout_cb = async_call_later(
                    self.hass, manual_timeout, self._reset_manual_timeout
                )
            return

        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            self._attr_is_on = new_state.state == STATE_ON
            self.last_update_from_entity = False
            return

        now_ts = datetime.now(UTC).timestamp()
        in_command_grace = now_ts <= getattr(self, "_command_in_flight_until", 0.0)
        if not in_command_grace:
            self.last_update_from_entity = False
        in_sync_settle = now_ts <= getattr(self, "_sync_settle_until", 0.0)
        is_multi_light_room = len(self._get_local_room_lights()) > 1
        expected_state = getattr(self, "_expected_state", None)
        expected_brightness = getattr(self, "_expected_brightness", None)

        # In multi-light rooms, _member_light_state_change handles individual member lights
        # directly. Ignore LightGroup's virtual OR-state and mean-brightness recalculations
        # on self.entity_id so one bulb turning off/on/unavailable never fakes a manual slider move.
        if (
            is_multi_light_room
            or (now_ts - getattr(self, "_last_member_manual_ts", 0.0)) < 2.0
            or (now_ts - getattr(self, "_last_member_invalid_transition_ts", 0.0)) < 5.0
            or in_sync_settle
        ):
            if (in_command_grace or in_sync_settle) and expected_state == STATE_OFF:
                self._attr_is_on = False
            elif (in_command_grace or in_sync_settle) and expected_state == STATE_ON:
                self._attr_is_on = True
            else:
                self._attr_is_on = new_state.state == STATE_ON
            self.last_update_from_entity = False
            return

        # Check for user manual brightness adjustment while light remains ON
        if (
            old_state.state == STATE_ON
            and new_state.state == STATE_ON
            and old_state.attributes.get(ATTR_BRIGHTNESS)
            != new_state.attributes.get(ATTR_BRIGHTNESS)
        ):
            old_brightness = old_state.attributes.get(ATTR_BRIGHTNESS)
            new_brightness = new_state.attributes.get(ATTR_BRIGHTNESS)
            if (
                expected_state == STATE_OFF
                or (
                    self.last_update_from_entity
                    and expected_brightness is None
                )
                or (
                    expected_state == STATE_ON
                    and new_brightness is not None
                    and expected_brightness is not None
                    and abs(int(new_brightness) - int(expected_brightness))
                    <= DEFAULT_BRIGHTNESS_SMOOTHING_DEADBAND
                )
                or (
                    in_command_grace
                    and expected_state == STATE_ON
                    and new_brightness is not None
                    and expected_brightness is not None
                    and isinstance(old_brightness, (int, float))
                    and abs(int(new_brightness) - int(expected_brightness))
                    < abs(int(old_brightness) - int(expected_brightness))
                )
            ):
                self.last_update_from_entity = False
                return

            if new_brightness is not None and isinstance(new_brightness, (int, float)):
                self.last_update_from_entity = False
                self._cancel_retry_timer()
                self._cancel_lux_settle_timer()
                self._expected_state = STATE_ON
                self._expected_brightness = int(new_brightness)
                self._command_in_flight_until = 0.0
                self._automation_transition_until = 0.0
                self._record_manual_brightness_preference(int(new_brightness))
                self._manual_brightness_override = True
                self._set_controlled_by_this_entity(False)
                if self.is_exterior:
                    self.set_exterior_override_until_sleep(
                        True, turn_on_if_enabled=False
                    )
                self._sync_room_lights(
                    STATE_ON,
                    target_brightness=int(new_brightness),
                    source_entity_id=self.entity_id,
                )
                self.schedule_update_ha_state()
            return

        # Skip non ON/OFF state changes or attribute-only updates
        if old_state.state == new_state.state:
            return
        if old_state.state not in [
            STATE_ON,
            STATE_OFF,
        ] or new_state.state not in [
            STATE_ON,
            STATE_OFF,
        ]:
            return

        self._attr_is_on = new_state.state == STATE_ON

        # If this update was initiated by internal automation (or delayed bulb/Z-Wave report
        # converging to the expected state), consume the flag and return
        if (
            self.last_update_from_entity
            or (
                self._is_controlled_by_this_entity()
                and expected_state is not None
                and new_state.state == expected_state
            )
            or (
                in_command_grace
                and (
                    new_state.state == expected_state
                    or (
                        expected_state == STATE_ON
                        and new_state.state == STATE_OFF
                        and (now_ts - getattr(self, "_last_turn_off_ts", 0.0)) < 5.0
                    )
                    or (
                        expected_state == STATE_OFF
                        and new_state.state == STATE_ON
                        and (now_ts - getattr(self, "_last_turn_on_ts", 0.0)) < 5.0
                    )
                )
            )
        ):
            self.last_update_from_entity = False
            return

        # External manual interaction (physical switch, UI, external integration)
        self._cancel_retry_timer()
        self._expected_state = new_state.state
        if new_state.state == STATE_OFF:
            self._expected_brightness = None
        elif new_state.attributes.get(ATTR_BRIGHTNESS) is not None:
            self._expected_brightness = int(new_state.attributes[ATTR_BRIGHTNESS])
        self._command_in_flight_until = 0.0
        self._automation_transition_until = 0.0
        self._manual_brightness_override = False

        if not self._has_presence_sensors() and new_state.state == STATE_OFF:
            if self.is_exterior:
                self.set_exterior_override_until_sleep(False)
                self._clear_exterior_lighting()
            self._reset_control()
            self._sync_room_lights(STATE_OFF, source_entity_id=self.entity_id)
            self.schedule_update_ha_state()
            return

        _LOGGER.debug(
            "%s: Light turned %s externally; entering manual override until occupied state change",
            self.name,
            new_state.state,
        )

        if self.is_exterior:
            if new_state.state == STATE_OFF:
                self.set_exterior_override_until_sleep(False)
                self._clear_exterior_lighting()
            else:
                self.set_exterior_override_until_sleep(
                    True, turn_on_if_enabled=False
                )

        self._set_controlled_by_this_entity(False)
        if self._manual_timeout_cb is not None:
            self._manual_timeout_cb()
            self._manual_timeout_cb = None

        if new_state.state == STATE_OFF:
            self._sync_room_lights(STATE_OFF, source_entity_id=self.entity_id)
            self._schedule_manual_off_unoccupied_clear_if_needed()
            self.schedule_update_ha_state()
            return

        self._cancel_manual_off_unoccupied_timer()

        # When a switch is manually turned ON in any room (sensor or sensorless),
        # still adjust the dim level if the room is in sleep/accented mode without changing ON/OFF state
        if (
            old_state.state == STATE_OFF
            and new_state.state == STATE_ON
            and self.area.state != AreaState.AREA_STATE_MANUAL
            and self.area.is_control_enabled(ControlType.System)
        ):
            active_profile = self._get_current_lighting_profile()
            if active_profile in (
                LightingProfile.SLEEP,
                AreaState.AREA_STATE_SLEEP,
                LightingProfile.ACCENTED,
                AreaState.AREA_STATE_ACCENTED,
            ):
                conf = self._get_profile_config_for(active_profile, dim_only=True)
                if conf is not None and 0 < conf.dim_level < 100:
                    _LOGGER.debug(
                        "%s: Light switched ON manually during %s mode; adjusting dim level to %s%%",
                        self.name,
                        active_profile,
                        conf.dim_level,
                    )
                    self._turn_on_light(conf, force=True, dim_only=True)
                    return
            self._sync_room_lights(
                STATE_ON,
                target_brightness=new_state.attributes.get(ATTR_BRIGHTNESS),
                source_entity_id=self.entity_id,
            )

        self.schedule_update_ha_state()

    def _record_manual_brightness_preference(self, target_brightness: int) -> None:
        """Record a manual brightness preference sample in the local Bayesian learner."""
        lux = self._get_illuminance()
        profile = getattr(
            self.area, "lighting_profile", LightingProfile.STANDARD
        )
        sun_state = self.hass.states.get("sun.sun")
        solar_elevation = None
        if sun_state and "elevation" in sun_state.attributes:
            try:
                solar_elevation = float(sun_state.attributes["elevation"])
            except (ValueError, TypeError):
                pass

        _LOGGER.info(
            "%s: Manual brightness adjustment to %s (lux=%s); learning preference",
            self.name,
            target_brightness,
            lux,
        )
        self._lighting_learner.learn_preference(
            lux=lux,
            profile=profile,
            solar_elevation=solar_elevation,
            target_brightness=int(target_brightness),
        )
        self._attr_extra_state_attributes.update(
            self._lighting_learner.get_attributes()
        )

    def _get_local_room_lights(self) -> list[str]:
        """Return light entity_ids strictly belonging to this single room (never across rooms or meta-areas)."""
        if self.area.is_meta():
            return []
        candidates = (
            list(self._all_lights) if self._all_lights else list(self._entity_ids)
        )
        group_attr_flags = tuple(
            bool(
                (st := self.hass.states.get(c)) is not None
                and isinstance(st.attributes.get(ATTR_ENTITY_ID), (list, tuple))
            )
            for c in candidates
        )
        cache_key = (
            tuple(candidates),
            group_attr_flags,
            getattr(self.area, "id", None),
            getattr(self.area, "slug", None),
        )
        if (
            getattr(self, "_local_lights_cache_key", None) == cache_key
            and hasattr(self, "_local_lights_cache_val")
        ):
            return list(self._local_lights_cache_val)
        entity_registry = async_get_er(self.hass)
        device_registry = async_get_dr(self.hass)
        local_lights: list[str] = []
        for ent_id in candidates:
            if ent_id == self.entity_id or ent_id.startswith(
                f"{LIGHT_DOMAIN}.simply_magic_areas_"
            ):
                continue
            st = self.hass.states.get(ent_id)
            if st is not None and isinstance(
                st.attributes.get(ATTR_ENTITY_ID), (list, tuple)
            ):
                continue
            reg_entry = entity_registry.async_get(ent_id)
            if reg_entry is not None:
                ent_area_id = reg_entry.area_id
                if not ent_area_id and reg_entry.device_id:
                    dev_entry = device_registry.async_get(reg_entry.device_id)
                    if dev_entry is not None:
                        ent_area_id = dev_entry.area_id
                if ent_area_id and ent_area_id not in (
                    self.area.id,
                    self.area.slug,
                    self.area.name,
                ):
                    continue
            if ent_id not in local_lights:
                local_lights.append(ent_id)
        self._local_lights_cache_key = cache_key
        self._local_lights_cache_val = list(local_lights)
        return local_lights

    @callback
    def _member_light_state_change(self, event: Event[EventStateChangedData]) -> None:
        """Handle manual changes on individual member lights and synchronize all lights in the room."""
        if self.area.is_meta():
            return
        entity_id = event.data.get("entity_id")
        old_state = event.data.get("old_state")
        new_state = event.data.get("new_state")
        if not entity_id or old_state is None or new_state is None:
            return
        if entity_id not in self._get_local_room_lights():
            return
        if old_state.attributes.get("restored"):
            return
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            return

        now_ts = datetime.now(UTC).timestamp()
        expected_state = getattr(self, "_expected_state", None)
        expected_brightness = getattr(self, "_expected_brightness", None)

        # Smart bulbs transitioning to/from unavailable/unknown (e.g. switched power cut or boot)
        # must never be mistaken for a human manual override.
        if old_state.state in INVALID_STATES or new_state.state in INVALID_STATES:
            self._last_member_invalid_transition_ts = now_ts
            if not hasattr(self, "_member_invalid_transition_ts"):
                self._member_invalid_transition_ts = {}
            self._member_invalid_transition_ts[entity_id] = now_ts
            if (
                old_state.state in INVALID_STATES
                and new_state.state == STATE_ON
                and expected_state in (STATE_ON, STATE_OFF)
            ):
                if expected_state == STATE_OFF:
                    self._schedule_actuator_retry(
                        STATE_OFF,
                        allow_manual=not self._is_controlled_by_this_entity(),
                    )
                elif expected_brightness is not None:
                    cur_b = new_state.attributes.get(ATTR_BRIGHTNESS)
                    if cur_b is None or abs(int(cur_b) - int(expected_brightness)) > 8:
                        self._schedule_actuator_retry(
                            STATE_ON,
                            expected_brightness,
                            allow_manual=not self._is_controlled_by_this_entity(),
                        )
            return

        if old_state.state not in (STATE_ON, STATE_OFF) or new_state.state not in (
            STATE_ON,
            STATE_OFF,
        ):
            return

        in_command_grace = now_ts <= getattr(self, "_command_in_flight_until", 0.0)
        if not in_command_grace:
            self.last_update_from_entity = False
        in_sync_settle = now_ts <= getattr(self, "_sync_settle_until", 0.0)
        sync_source = getattr(self, "_last_sync_source_entity", None)
        sync_target_state = getattr(self, "_last_sync_target_state", None)
        sync_target_b = getattr(self, "_last_sync_target_brightness", None)

        # Anti-oscillation commitment & settling guard: while a multi-light sync is settling,
        # ignore contradictory/ramp reports from other member lights, and coalesce (smooth)
        # rapid follow-up ramp steps from the source light into a single settled state/brightness.
        if in_sync_settle and sync_source is not None:
            if entity_id != sync_source:
                return
            if old_state.state == STATE_ON and new_state.state == STATE_ON:
                new_b = new_state.attributes.get(ATTR_BRIGHTNESS)
                if sync_target_state == STATE_OFF:
                    return
                if new_b is not None and isinstance(new_b, (int, float)):
                    if (
                        sync_target_b is not None
                        and abs(int(new_b) - int(sync_target_b))
                        <= DEFAULT_BRIGHTNESS_SMOOTHING_DEADBAND
                    ):
                        return
                    if (
                        in_command_grace
                        and (now_ts - getattr(self, "_last_sync_dispatch_ts", 0.0))
                        < DEFAULT_LIGHT_SETTLE_TIME
                    ):
                        self._last_member_manual_ts = now_ts
                        self._expected_brightness = int(new_b)
                        self._last_sync_target_brightness = int(new_b)
                        self._attr_brightness = int(new_b)
                        self._manual_brightness_override = True
                        if self._has_presence_sensors():
                            self._set_controlled_by_this_entity(False)
                        self._schedule_light_settle(entity_id)
                        return
            elif new_state.state == sync_target_state:
                return
            elif (
                new_state.state == STATE_OFF
                and sync_target_state == STATE_ON
            ):
                # Source dimmer finished ramping down to OFF after an initial intermediate brightness report
                self._cancel_settle_timer()
                self._last_member_manual_ts = now_ts
                self._cancel_retry_timer()
                self._expected_state = STATE_OFF
                self._command_in_flight_until = 0.0
                self._manual_brightness_override = False
                self._attr_is_on = False
                if not self._has_presence_sensors():
                    if self.is_exterior:
                        self._clear_exterior_lighting()
                    self._reset_control()
                else:
                    if self.is_exterior:
                        self._clear_exterior_lighting()
                    self._set_controlled_by_this_entity(False)
                    self._schedule_manual_off_unoccupied_clear_if_needed()
                self._sync_room_lights(
                    STATE_OFF, source_entity_id=entity_id, force_dispatch=True
                )
                self.schedule_update_ha_state()
                return

        # 1. Member light brightness changed while remaining ON
        if old_state.state == STATE_ON and new_state.state == STATE_ON:
            old_b = old_state.attributes.get(ATTR_BRIGHTNESS)
            new_b = new_state.attributes.get(ATTR_BRIGHTNESS)
            if (
                old_b is None
                or old_b == new_b
                or new_b is None
                or not isinstance(new_b, (int, float))
            ):
                return
            # Smooth out small hardware PWM/quantization brightness jitter
            if (
                isinstance(old_b, (int, float))
                and abs(int(new_b) - int(old_b))
                <= DEFAULT_BRIGHTNESS_SMOOTHING_DEADBAND
            ):
                return
            if (
                (
                    (self.last_update_from_entity or in_command_grace)
                    and expected_brightness is None
                )
                or (
                    now_ts
                    - getattr(self, "_member_invalid_transition_ts", {}).get(
                        entity_id, 0.0
                    )
                )
                < 5.0
                or (
                    expected_state == STATE_ON
                    and expected_brightness is not None
                    and abs(int(new_b) - int(expected_brightness))
                    <= DEFAULT_BRIGHTNESS_SMOOTHING_DEADBAND
                )
                or (
                    expected_state == STATE_ON
                    and expected_brightness is not None
                    and isinstance(old_b, (int, float))
                    and abs(int(new_b) - int(expected_brightness))
                    < abs(int(old_b) - int(expected_brightness))
                )
            ):
                return
            if expected_state == STATE_OFF:
                # Controller expects lights OFF; a bulb reporting brightness while still ON
                # is either ramping down to OFF or missed the turn_off command.
                if not in_command_grace:
                    self._schedule_actuator_retry(
                        STATE_OFF,
                        allow_manual=not self._is_controlled_by_this_entity(),
                    )
                return
            if (
                expected_state == STATE_ON
                and expected_brightness is not None
                and self._is_controlled_by_this_entity()
                and isinstance(old_b, (int, float))
                and (
                    self.last_update_from_entity
                    or in_command_grace
                    or now_ts <= getattr(self, "_automation_transition_until", 0.0)
                )
                and (
                    abs(int(old_b) - int(expected_brightness))
                    > DEFAULT_BRIGHTNESS_SMOOTHING_DEADBAND
                    or not self._are_all_working_lights_at_brightness(
                        int(expected_brightness)
                    )
                )
            ):
                # During an automated profile/dim transition, align lagging bulbs moving toward
                # expected_brightness instead of letting them trigger a manual override loop.
                self._schedule_actuator_retry(STATE_ON, expected_brightness)
                return

            self._last_member_manual_ts = now_ts
            self._cancel_retry_timer()
            self._cancel_lux_settle_timer()
            self._expected_state = STATE_ON
            self._expected_brightness = int(new_b)
            self._command_in_flight_until = 0.0
            self._automation_transition_until = 0.0
            self._record_manual_brightness_preference(int(new_b))
            self._manual_brightness_override = True
            self._set_controlled_by_this_entity(False)
            if self.is_exterior:
                self.set_exterior_override_until_sleep(
                    True, turn_on_if_enabled=False
                )
            self._sync_room_lights(
                STATE_ON,
                target_brightness=int(new_b),
                source_entity_id=entity_id,
            )
            self.schedule_update_ha_state()
            return

        # 2. Member light turned ON or OFF
        # A member light reaching the state already expected by the controller (even if slow)
        # or echoing a superseded command is never a manual override.
        recent_expected_cmd = (
            self.last_update_from_entity
            or in_command_grace
            or now_ts <= getattr(self, "_automation_transition_until", 0.0)
            or getattr(self, "_retry_timer_cb", None) is not None
            or (
                expected_state == STATE_ON
                and (now_ts - getattr(self, "_last_turn_on_ts", 0.0)) < 15.0
            )
            or (
                expected_state == STATE_OFF
                and (now_ts - getattr(self, "_last_turn_off_ts", 0.0)) < 15.0
            )
        )
        other_members_at_expected = (
            expected_state is not None
            and any(
                st.state == expected_state
                for eid, st in self._get_available_member_states()
                if eid != entity_id
            )
        )
        if expected_state is not None and new_state.state == expected_state and (
            recent_expected_cmd or other_members_at_expected
        ):
            if expected_state == STATE_ON and expected_brightness is not None:
                cur_b = new_state.attributes.get(ATTR_BRIGHTNESS)
                if (
                    cur_b is not None
                    and isinstance(cur_b, (int, float))
                    and abs(int(cur_b) - int(expected_brightness))
                    > DEFAULT_BRIGHTNESS_SMOOTHING_DEADBAND
                ):
                    self._schedule_actuator_retry(
                        STATE_ON,
                        expected_brightness,
                        allow_manual=not self._is_controlled_by_this_entity(),
                    )
            return

        # Out-of-phase command echo: if turn_off was quickly superseded by turn_on (or vice versa),
        # a slow bulb reporting the superseded state within 8s is an echo, not a manual override.
        last_on_ts = getattr(self, "_last_turn_on_ts", 0.0)
        last_off_ts = getattr(self, "_last_turn_off_ts", 0.0)
        if (
            expected_state == STATE_ON
            and new_state.state == STATE_OFF
            and last_off_ts > 0.0
            and (now_ts - last_off_ts) < 8.0
            and last_on_ts >= last_off_ts
        ):
            self._schedule_actuator_retry(
                STATE_ON,
                expected_brightness,
                allow_manual=not self._is_controlled_by_this_entity(),
            )
            return
        if (
            expected_state == STATE_OFF
            and new_state.state == STATE_ON
            and last_on_ts > 0.0
            and (now_ts - last_on_ts) < 8.0
            and last_off_ts >= last_on_ts
        ):
            self._schedule_actuator_retry(
                STATE_OFF,
                allow_manual=not self._is_controlled_by_this_entity(),
            )
            return

        if (self.last_update_from_entity or in_command_grace) and expected_state is None:
            return

        self._last_member_manual_ts = now_ts
        self._cancel_retry_timer()
        self._expected_state = new_state.state
        if new_state.state == STATE_OFF:
            self._expected_brightness = None
        self._command_in_flight_until = 0.0
        self._automation_transition_until = 0.0
        self._manual_brightness_override = False
        self._attr_is_on = new_state.state == STATE_ON

        if new_state.state == STATE_OFF:
            if not self._has_presence_sensors():
                if self.is_exterior:
                    self.set_exterior_override_until_sleep(False)
                    self._clear_exterior_lighting()
                self._reset_control()
            else:
                if self.is_exterior:
                    self.set_exterior_override_until_sleep(False)
                    self._clear_exterior_lighting()
                self._set_controlled_by_this_entity(False)
                if self._manual_timeout_cb is not None:
                    self._manual_timeout_cb()
                    self._manual_timeout_cb = None
                self._schedule_manual_off_unoccupied_clear_if_needed()
            self._sync_room_lights(STATE_OFF, source_entity_id=entity_id)
            self.schedule_update_ha_state()
            return

        # Member light turned ON manually
        self._cancel_manual_off_unoccupied_timer()
        self._set_controlled_by_this_entity(False)
        if self.is_exterior:
            self.set_exterior_override_until_sleep(
                True, turn_on_if_enabled=False
            )
        if self._manual_timeout_cb is not None:
            self._manual_timeout_cb()
            self._manual_timeout_cb = None

        active_profile = self._get_current_lighting_profile()
        if active_profile in (
            LightingProfile.SLEEP,
            AreaState.AREA_STATE_SLEEP,
            LightingProfile.ACCENTED,
            AreaState.AREA_STATE_ACCENTED,
        ):
            conf = self._get_profile_config_for(active_profile, dim_only=True)
            if conf is not None and 0 < conf.dim_level < 100:
                _LOGGER.debug(
                    "%s: Member light %s switched ON manually during %s mode; syncing room dim level to %s%%",
                    self.name,
                    entity_id,
                    active_profile,
                    conf.dim_level,
                )
                self._last_sync_source_entity = entity_id
                self._last_sync_target_state = STATE_ON
                self._last_sync_target_brightness = int(conf.dim_level * 255 / 100)
                self._sync_settle_until = now_ts + 5.0
                self._turn_on_light(conf, force=True, dim_only=True)
                return

        target_b = new_state.attributes.get(ATTR_BRIGHTNESS)
        if not self._has_local_lux_sensor():
            # In a room without a light sensor, turning on when awake should always be full (100% / 255)
            # unless the user explicitly dimmed a light while it was already on.
            conf = self._get_active_profile_config()
            if conf is not None and conf.dim_level > 0:
                target_b = int(conf.dim_level * 255 / 100)
            elif target_b is None:
                target_b = 255
        elif target_b is None:
            conf = self._get_active_profile_config()
            if conf is not None and conf.dim_level > 0:
                target_b = int(conf.dim_level * 255 / 100)
        self._sync_room_lights(
            STATE_ON,
            target_brightness=int(target_b) if target_b is not None else None,
            source_entity_id=entity_id,
        )
        self.schedule_update_ha_state()

    def _cancel_settle_timer(self) -> None:
        """Cancel any pending light settling/smoothing debounce timer."""
        if getattr(self, "_settle_timer_cb", None) is not None:
            self._settle_timer_cb()
            self._settle_timer_cb = None

    def _schedule_light_settle(self, source_entity_id: str) -> None:
        """Schedule a settling callback to flush the final settled state/brightness after a dimmer ramp."""
        self._cancel_settle_timer()
        self._last_sync_source_entity = source_entity_id
        self._settle_timer_cb = async_call_later(
            self.hass,
            DEFAULT_LIGHT_SETTLE_TIME,
            self._flush_settled_room_lights,
        )

    @callback
    def _flush_settled_room_lights(self, _now: datetime | None = None) -> None:
        """Apply the final settled state and brightness of the source light after a ramp completes."""
        self._settle_timer_cb = None
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            return
        source_id = getattr(self, "_last_sync_source_entity", None)
        st = self.hass.states.get(source_id) if source_id else None
        settled_state = (
            st.state
            if st is not None and st.state in (STATE_ON, STATE_OFF)
            else getattr(self, "_last_sync_target_state", None)
        )
        if settled_state not in (STATE_ON, STATE_OFF):
            return
        if settled_state == STATE_OFF:
            self._attr_is_on = False
            self._sync_room_lights(
                STATE_OFF, source_entity_id=source_id, force_dispatch=True
            )
            self.schedule_update_ha_state()
            return

        settled_b = (
            st.attributes.get(ATTR_BRIGHTNESS)
            if st is not None and st.state == STATE_ON
            else getattr(self, "_last_sync_target_brightness", None)
        )
        if settled_b is not None and isinstance(settled_b, (int, float)):
            if getattr(self, "_manual_brightness_override", False):
                self._record_manual_brightness_preference(int(settled_b))
            self._sync_room_lights(
                STATE_ON,
                target_brightness=int(settled_b),
                source_entity_id=source_id,
                force_dispatch=True,
            )
            self.schedule_update_ha_state()

    def _sync_room_lights(
        self,
        target_state: str,
        target_brightness: int | None = None,
        source_entity_id: str | None = None,
        force_dispatch: bool = False,
    ) -> None:
        """Synchronize all lights in this single room to match a manual state or brightness change."""
        if self.area.is_meta():
            return
        if not self.area.is_control_enabled(ControlType.System):
            return
        if self.area.state == AreaState.AREA_STATE_MANUAL:
            return

        self._expected_state = target_state
        if target_state == STATE_OFF:
            self._expected_brightness = None
        elif target_brightness is not None:
            self._expected_brightness = int(target_brightness)

        room_lights = self._get_local_room_lights()
        if len(room_lights) <= 1:
            return
        if room_lights and self._entity_ids != room_lights:
            self._entity_ids = room_lights

        now_ts = datetime.now(UTC).timestamp()
        in_command_grace = now_ts <= getattr(self, "_command_in_flight_until", 0.0)
        prev_source = getattr(self, "_last_sync_source_entity", None)
        prev_state = getattr(self, "_last_sync_target_state", None)
        self._last_sync_source_entity = source_entity_id
        self._last_sync_target_state = target_state
        self._last_sync_target_brightness = (
            int(target_brightness) if target_brightness is not None else None
        )
        self._sync_settle_until = now_ts + 5.0

        # If the same source light is rapidly ramping its brightness within the settle window,
        # coalesce the intermediate ramp steps into the settle timer instead of spamming commands.
        if (
            not force_dispatch
            and in_command_grace
            and source_entity_id is not None
            and source_entity_id == prev_source
            and target_state == STATE_ON
            and prev_state == STATE_ON
            and (now_ts - getattr(self, "_last_sync_dispatch_ts", 0.0))
            < DEFAULT_LIGHT_SETTLE_TIME
        ):
            self._expected_state = STATE_ON
            if target_brightness is not None:
                self._expected_brightness = int(target_brightness)
            self._schedule_light_settle(source_entity_id)
            return

        self._cancel_settle_timer()
        self._last_sync_dispatch_ts = now_ts

        available = self._get_available_member_states()
        if target_state == STATE_OFF:
            out_of_sync = [
                ent_id for ent_id, st in available if st.state != STATE_OFF
            ]
            if not out_of_sync:
                return
            _LOGGER.debug(
                "%s: Synchronizing room lights %s to OFF after manual change on %s",
                self.name,
                out_of_sync,
                source_entity_id,
            )
            self._last_turn_off_ts = now_ts
            self.last_update_from_entity = True
            self._attr_is_on = False
            self._command_in_flight_until = now_ts + 2.5
            self._dispatch_light_command(
                SERVICE_TURN_OFF,
                {ATTR_ENTITY_ID: self.entity_id},
            )
            self._schedule_actuator_retry(STATE_OFF, allow_manual=True)
            return

        if target_state == STATE_ON:
            out_of_sync = []
            for ent_id, st in available:
                if st.state != STATE_ON:
                    out_of_sync.append(ent_id)
                elif (
                    target_brightness is not None
                    and ent_id != source_entity_id
                ):
                    cur_b = st.attributes.get(ATTR_BRIGHTNESS)
                    if cur_b is not None and abs(int(cur_b) - int(target_brightness)) > 8:
                        out_of_sync.append(ent_id)
            if not out_of_sync:
                return
            _LOGGER.debug(
                "%s: Synchronizing room lights %s to ON (brightness=%s) after manual change on %s",
                self.name,
                out_of_sync,
                target_brightness,
                source_entity_id,
            )
            self._last_turn_on_ts = now_ts
            self.last_update_from_entity = True
            self._attr_is_on = True
            if target_brightness is not None:
                self._attr_brightness = int(target_brightness)
            self._command_in_flight_until = now_ts + 2.5
            service_data: dict[str, object] = {ATTR_ENTITY_ID: self.entity_id}
            if target_brightness is not None:
                service_data[ATTR_BRIGHTNESS] = int(target_brightness)
            self._dispatch_light_command(
                SERVICE_TURN_ON,
                service_data,
            )
            self._schedule_actuator_retry(
                STATE_ON, target_brightness, allow_manual=True
            )

    @callback
    def _reset_manual_timeout(self, now: datetime | None = None) -> None:
        if self._manual_timeout_cb is not None:
            self._manual_timeout_cb = None
        self._set_controlled_by_this_entity(True)
        self.schedule_update_ha_state()

    ####  Light Handling
    def _get_available_member_states(self) -> list[tuple[str, State]]:
        """Return available (non-unavailable/unknown) member light states."""
        available: list[tuple[str, State]] = []
        for ent_id in self._entity_ids:
            st = self.hass.states.get(ent_id)
            if st is not None and st.state not in INVALID_STATES:
                available.append((ent_id, st))
        return available

    def _has_any_working_light_on(self) -> bool:
        """Return True if at least one available member light is ON."""
        available = self._get_available_member_states()
        if available:
            return any(st.state == STATE_ON for _, st in available)
        return bool(self.is_on)

    def _has_any_working_light_off(self) -> bool:
        """Return True if at least one available member light is OFF."""
        available = self._get_available_member_states()
        if available:
            return any(st.state == STATE_OFF for _, st in available)
        return not bool(self.is_on)

    def _are_all_working_lights_at_brightness(self, brightness: int) -> bool:
        """Return True if all available member lights are ON and at the target brightness."""
        available = self._get_available_member_states()
        if not available:
            return self.brightness is not None and abs(int(self.brightness) - int(brightness)) <= 8
        has_member_b = False
        for _ent_id, st in available:
            if st.state != STATE_ON:
                return False
            cur_b = st.attributes.get(ATTR_BRIGHTNESS)
            if cur_b is not None:
                has_member_b = True
                if abs(int(cur_b) - int(brightness)) > 8:
                    return False
        if has_member_b:
            return True
        return self.brightness is not None and abs(int(self.brightness) - int(brightness)) <= 8

    def _get_unresponsive_lights(self, target_state: str) -> list[str]:
        """Return available member lights that have not reached target_state (and expected brightness)."""
        expected_b = getattr(self, "_expected_brightness", None)
        available = self._get_available_member_states()
        if available:
            unresponsive: list[str] = []
            for ent_id, st in available:
                if st.state != target_state or (
                    target_state == STATE_ON
                    and expected_b is not None
                    and st.attributes.get(ATTR_BRIGHTNESS) is not None
                    and abs(int(st.attributes[ATTR_BRIGHTNESS]) - int(expected_b)) > 8
                ):
                    unresponsive.append(ent_id)
            return unresponsive
        group_state = self.hass.states.get(self.entity_id)
        if (
            group_state is not None
            and group_state.state not in INVALID_STATES
            and group_state.state != target_state
        ):
            return [self.entity_id]
        return []

    def _cancel_retry_timer(self) -> None:
        """Cancel any pending actuator sliding backoff retry timer."""
        self._cancel_settle_timer()
        self._cancel_lux_settle_timer()
        if getattr(self, "_retry_timer_cb", None) is not None:
            self._retry_timer_cb()
            self._retry_timer_cb = None
        self._retry_attempt = 0
        self._retry_allow_manual = False

    def _schedule_actuator_retry(
        self,
        target_state: str,
        brightness: int | None = None,
        allow_manual: bool = False,
    ) -> None:
        """Schedule sliding backoff retry to verify Z-Wave/physical lights responded."""
        self._cancel_retry_timer()
        self._expected_state = target_state
        self._expected_brightness = brightness
        self._retry_allow_manual = allow_manual
        if not DEFAULT_ACTUATOR_RETRY_DELAYS:
            return
        self._retry_timer_cb = async_call_later(
            self.hass,
            DEFAULT_ACTUATOR_RETRY_DELAYS[0],
            self._execute_actuator_retry,
        )

    @callback
    def _execute_actuator_retry(self, _now: datetime | None = None) -> None:
        """Check if available member lights reached expected state; retry with backoff if not."""
        self._retry_timer_cb = None
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            return
        if not getattr(
            self, "_retry_allow_manual", False
        ) and not self._is_controlled_by_this_entity():
            return
        target_state = getattr(self, "_expected_state", None)
        if target_state not in (STATE_ON, STATE_OFF):
            return

        unresponsive = self._get_unresponsive_lights(target_state)
        if not unresponsive:
            self._retry_attempt = 0
            return

        self._retry_attempt += 1
        _LOGGER.warning(
            "%s: Lights %s did not respond to %s command; retrying (attempt %d/%d)",
            self.name,
            unresponsive,
            target_state,
            self._retry_attempt,
            len(DEFAULT_ACTUATOR_RETRY_DELAYS),
        )
        now_ts = datetime.now(UTC).timestamp()
        self.last_update_from_entity = True
        self._command_in_flight_until = now_ts + 2.5
        self._automation_transition_until = now_ts + 6.0
        if target_state == STATE_ON:
            self._last_turn_on_ts = now_ts
            self._attr_is_on = True
            service_data: dict[str, object] = {ATTR_ENTITY_ID: self.entity_id}
            if getattr(self, "_expected_brightness", None) is not None:
                service_data[ATTR_BRIGHTNESS] = self._expected_brightness
            self._dispatch_light_command(
                SERVICE_TURN_ON, service_data, is_retry=True
            )
        else:
            self._last_turn_off_ts = now_ts
            self._attr_is_on = False
            service_data = {ATTR_ENTITY_ID: self.entity_id}
            self._dispatch_light_command(
                SERVICE_TURN_OFF, service_data, is_retry=True
            )

        if self._retry_attempt < len(DEFAULT_ACTUATOR_RETRY_DELAYS):
            next_delay = DEFAULT_ACTUATOR_RETRY_DELAYS[self._retry_attempt]
            self._retry_timer_cb = async_call_later(
                self.hass,
                next_delay,
                self._execute_actuator_retry,
            )

    def _has_local_lux_sensor(self) -> bool:
        """Return True only if this room has its own local (or explicitly configured reference) illuminance sensor."""
        if self.area.has_local_illuminance_sensor():
            return True
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        ref_sensor = adv_conf.get(
            CONF_REFERENCE_ILLUMINANCE_SENSOR
        ) or self.area.config.get(CONF_REFERENCE_ILLUMINANCE_SENSOR)
        if ref_sensor and isinstance(ref_sensor, str):
            state = self.hass.states.get(ref_sensor)
            if state and state.state not in ("unavailable", "unknown", None):
                try:
                    val = float(state.state)
                    return val >= 0
                except (ValueError, TypeError):
                    return False
        return False

    def _cancel_lux_settle_timer(self) -> None:
        """Cancel any pending 30-second lux settle tracking timer."""
        if getattr(self, "_lux_settle_timer_cb", None) is not None:
            self._lux_settle_timer_cb()
            self._lux_settle_timer_cb = None

    def _schedule_lux_settle_check(
        self,
        pre_lux: float,
        pre_dim_pct: float,
        commanded_dim_pct: float,
        target_daylight_lux: float | None,
        ambient_lux: float | None = None,
        reset_steps: bool = True,
    ) -> None:
        """Schedule a 30-second settle check to measure lux change and step gently toward the daylight target."""
        self._cancel_lux_settle_timer()
        self._lux_settle_pre_lux = float(pre_lux)
        self._lux_settle_pre_dim_pct = float(pre_dim_pct)
        self._lux_settle_commanded_dim_pct = float(commanded_dim_pct)
        self._lux_settle_target_daylight_lux = (
            float(target_daylight_lux) if target_daylight_lux is not None else None
        )
        if reset_steps:
            self._lux_settle_ambient_lux = (
                float(ambient_lux) if ambient_lux is not None else float(pre_lux)
            )
            self._lux_settle_step_count = 0
            self._lux_settle_last_direction = 0
        elif ambient_lux is not None:
            self._lux_settle_ambient_lux = float(ambient_lux)
        self._ensure_hass_stop_listener()
        self._lux_settle_timer_cb = async_call_later(
            self.hass,
            DEFAULT_LUX_SETTLE_DELAY,
            self._lux_settle_timer_expired,
        )

    @callback
    def _lux_settle_timer_expired(self, _now: datetime | None = None) -> None:
        """Measure settled lux after 30s, learn lux-per-dim gain, and take slow small steps toward daylight level."""
        self._lux_settle_timer_cb = None
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
            or getattr(self, "_manual_brightness_override", False)
        ):
            return
        if not self.is_on and not self._has_any_working_light_on():
            return
        if not self._has_local_lux_sensor():
            return

        settled_lux = self.area.get_effective_illuminance()
        if settled_lux is None:
            return

        pre_lux = getattr(self, "_lux_settle_pre_lux", None)
        pre_dim_pct = float(getattr(self, "_lux_settle_pre_dim_pct", 0.0))
        commanded_dim_pct = float(getattr(self, "_lux_settle_commanded_dim_pct", 0.0))
        target_daylight_lux = getattr(self, "_lux_settle_target_daylight_lux", None)
        ambient_lux = getattr(self, "_lux_settle_ambient_lux", None)
        if ambient_lux is None:
            ambient_lux = float(
                self._attr_extra_state_attributes.get(ATTR_LAST_ON_ILLUMINANCE, 0.0)
                or 0.0
            )

        if pre_lux is not None and self._lighting_learner is not None:
            delta_dim_pct = commanded_dim_pct - pre_dim_pct
            delta_lux = float(settled_lux) - float(pre_lux)
            learned_gain = self._lighting_learner.record_lux_dim_response(
                delta_dim_pct=delta_dim_pct,
                delta_lux=delta_lux,
            )
            if learned_gain is not None:
                self._attr_extra_state_attributes[ATTR_LUX_PER_DIM_PCT] = round(
                    learned_gain, 3
                )
            self._attr_extra_state_attributes.update(
                self._lighting_learner.get_attributes()
            )

        if (
            target_daylight_lux is None
            or target_daylight_lux <= 0
            or self._is_nighttime()
            or not self._is_controlled_by_this_entity()
            or self._get_current_lighting_profile()
            in (LightingProfile.SLEEP, AreaState.AREA_STATE_SLEEP)
        ):
            self.schedule_update_ha_state()
            return

        # If settled lux is already within deadband of target daylight lux, save and finish
        if abs(float(settled_lux) - float(target_daylight_lux)) <= 5.0:
            if self._lighting_learner is not None:
                self._lighting_learner.save_worked_out_dim_level(
                    ambient_lux=float(ambient_lux),
                    target_daylight_lux=float(target_daylight_lux),
                    dim_pct=round(commanded_dim_pct),
                )
                self._attr_extra_state_attributes.update(
                    self._lighting_learner.get_attributes()
                )
            self.schedule_update_ha_state()
            return

        ideal_dim_pct: int | None = None
        if self._lighting_learner is not None:
            ideal_dim_pct = self._lighting_learner.calculate_dim_pct_for_target_lux(
                current_lux=float(settled_lux),
                current_dim_pct=commanded_dim_pct,
                target_daylight_lux=float(target_daylight_lux),
            )
        if ideal_dim_pct is None and float(settled_lux) > 0 and commanded_dim_pct > 0:
            ideal_dim_pct = max(
                1,
                min(
                    100,
                    round(
                        commanded_dim_pct
                        * (float(target_daylight_lux) / float(settled_lux))
                    ),
                ),
            )

        if ideal_dim_pct is None:
            self.schedule_update_ha_state()
            return

        if ideal_dim_pct <= 0:
            if self._lighting_learner is not None:
                self._lighting_learner.save_worked_out_dim_level(
                    ambient_lux=float(ambient_lux),
                    target_daylight_lux=float(target_daylight_lux),
                    dim_pct=0,
                )
                self._attr_extra_state_attributes.update(
                    self._lighting_learner.get_attributes()
                )
            self._turn_off_light(force=True)
            return

        delta_pct = float(ideal_dim_pct) - float(commanded_dim_pct)
        if abs(delta_pct) < 2.0:
            if self._lighting_learner is not None:
                self._lighting_learner.save_worked_out_dim_level(
                    ambient_lux=float(ambient_lux),
                    target_daylight_lux=float(target_daylight_lux),
                    dim_pct=round(commanded_dim_pct),
                )
                self._attr_extra_state_attributes.update(
                    self._lighting_learner.get_attributes()
                )
            self.schedule_update_ha_state()
            return

        step_dir = 1 if delta_pct > 0 else -1
        last_dir = int(getattr(self, "_lux_settle_last_direction", 0))
        # Never oscillate up and down (no binary-search bounce): if direction reverses, save and stop
        if last_dir != 0 and step_dir != last_dir:
            if self._lighting_learner is not None:
                self._lighting_learner.save_worked_out_dim_level(
                    ambient_lux=float(ambient_lux),
                    target_daylight_lux=float(target_daylight_lux),
                    dim_pct=round(commanded_dim_pct),
                )
                self._attr_extra_state_attributes.update(
                    self._lighting_learner.get_attributes()
                )
            self.schedule_update_ha_state()
            return

        # Clamp each 30s adjustment to a small slow step (<= 10%) so the lights never look like they are flashing;
        # if the remaining residual after this step would be tiny (<= 3%), snap directly to ideal_dim_pct on this step.
        if abs(delta_pct) <= float(DEFAULT_LUX_MAX_STEP_DIM_PCT) + 3.0:
            new_dim_pct = max(1, min(100, int(ideal_dim_pct)))
        else:
            step_size = min(abs(delta_pct), float(DEFAULT_LUX_MAX_STEP_DIM_PCT))
            new_dim_pct = max(
                1, min(100, round(float(commanded_dim_pct) + step_dir * step_size))
            )

        new_brightness = max(1, min(255, round(new_dim_pct * 255 / 100)))
        cur_brightness = (
            getattr(self, "_expected_brightness", None)
            or self.brightness
            or round(commanded_dim_pct * 255 / 100)
        )
        if abs(int(new_brightness) - int(cur_brightness)) <= 2:
            if self._lighting_learner is not None:
                self._lighting_learner.save_worked_out_dim_level(
                    ambient_lux=float(ambient_lux),
                    target_daylight_lux=float(target_daylight_lux),
                    dim_pct=new_dim_pct,
                )
                self._attr_extra_state_attributes.update(
                    self._lighting_learner.get_attributes()
                )
            self.schedule_update_ha_state()
            return

        self._lux_settle_step_count = (
            int(getattr(self, "_lux_settle_step_count", 0)) + 1
        )
        self._lux_settle_last_direction = step_dir
        reached_ideal = new_dim_pct == ideal_dim_pct
        max_steps_reached = (
            self._lux_settle_step_count >= DEFAULT_LUX_MAX_SETTLE_STEPS
        )

        if (reached_ideal or max_steps_reached) and self._lighting_learner is not None:
            self._lighting_learner.save_worked_out_dim_level(
                ambient_lux=float(ambient_lux),
                target_daylight_lux=float(target_daylight_lux),
                dim_pct=new_dim_pct,
            )
            self._attr_extra_state_attributes.update(
                self._lighting_learner.get_attributes()
            )

        _LOGGER.info(
            "%s: 30s settled lux=%s (target=%s, gain=%s lx/%%) -> slow step %d/%d from %.0f%% to %d%% (ideal %d%%, brightness %d)",
            self.name,
            settled_lux,
            target_daylight_lux,
            getattr(self._lighting_learner, "lux_per_dim_pct", None),
            self._lux_settle_step_count,
            DEFAULT_LUX_MAX_SETTLE_STEPS,
            commanded_dim_pct,
            new_dim_pct,
            ideal_dim_pct,
            new_brightness,
        )
        now_ts = datetime.now(UTC).timestamp()
        self._last_turn_on_ts = now_ts
        self.last_update_from_entity = True
        self._attr_is_on = True
        self._attr_brightness = int(new_brightness)
        self._expected_state = STATE_ON
        self._expected_brightness = int(new_brightness)
        self._command_in_flight_until = now_ts + 2.5
        self._automation_transition_until = now_ts + 6.0
        self.schedule_update_ha_state()
        self._dispatch_light_command(
            SERVICE_TURN_ON,
            {
                ATTR_ENTITY_ID: self.entity_id,
                ATTR_BRIGHTNESS: int(new_brightness),
            },
        )
        self._schedule_actuator_retry(STATE_ON, int(new_brightness))

        if not reached_ideal and not max_steps_reached:
            self._schedule_lux_settle_check(
                pre_lux=float(settled_lux),
                pre_dim_pct=float(commanded_dim_pct),
                commanded_dim_pct=float(new_dim_pct),
                target_daylight_lux=float(target_daylight_lux),
                ambient_lux=float(ambient_lux),
                reset_steps=False,
            )

    def _has_illuminance_sensor(self) -> bool:
        """Return True if this room has a local or configured reference illuminance sensor."""
        return self._has_local_lux_sensor()

    def _turn_on_light(
        self,
        conf: StateConfigData,
        force: bool = False,
        dim_only: bool = False,
        allow_sensorless: bool = False,
    ) -> None:
        """Turn on the light group."""
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            return

        if not force and not self._is_controlled_by_this_entity():
            _LOGGER.debug(
                "%s: Light in manual override, aborting automatic turn on",
                self.name,
            )
            return

        enforce_dim_only = dim_only or (
            not allow_sensorless
            and not self.is_exterior
            and not self._has_presence_sensors()
        )
        if (
            enforce_dim_only
            and not self.is_on
            and not self._has_any_working_light_on()
        ):
            _LOGGER.debug(
                "%s: Light is off and dim_only is active; preserving manual off state",
                self.name,
            )
            return

        was_already_on = bool(self.is_on or self._has_any_working_light_on())
        prev_b = (
            self.brightness
            or getattr(self, "_expected_brightness", None)
            or 255
        )
        prev_dim_pct = round(float(prev_b) * 100.0 / 255.0, 1) if was_already_on else 0.0
        has_lux_sensor = self._has_local_lux_sensor()
        live_lux = self.area.get_effective_illuminance() if has_lux_sensor else None

        self._entity_ids = conf.lights
        self.async_update_group_state()
        _LOGGER.debug(
            "Update light group %s %s %s %s %s",
            self.is_on,
            self.brightness,
            self.area.entities.keys(),
            conf.lights,
            self.area.entities[LIGHT_DOMAIN],
        )

        active_profile = self._get_current_lighting_profile()
        is_sleep_mode = (
            active_profile in (LightingProfile.SLEEP, AreaState.AREA_STATE_SLEEP)
            or conf.for_state == AreaState.AREA_STATE_SLEEP
        )
        if self.is_exterior:
            # Outside areas always turn on to full brightness (100% / 255)
            brightness = 255
        elif not has_lux_sensor:
            # If there is no lux sensor in the room, lights go on full (100%) or dimmed based on sleep state
            if is_sleep_mode or conf.for_state in (
                AreaState.AREA_STATE_EXTENDED,
                AreaState.AREA_STATE_CLEAR,
                AreaState.AREA_STATE_ACCENTED,
            ):
                brightness = int(conf.dim_level * 255 / 100)
            else:
                brightness = (
                    int(conf.dim_level * 255 / 100)
                    if conf.dim_level > 0
                    else 255
                )
        else:
            brightness = int(conf.dim_level * 255 / 100)

        now_ts = datetime.now(UTC).timestamp()
        recent_turn_off = (now_ts - getattr(self, "_last_turn_off_ts", 0.0)) < 3.0
        all_working_on = not self._has_any_working_light_off()
        if (
            not force
            and not recent_turn_off
            and self.is_on
            and all_working_on
            and self._are_all_working_lights_at_brightness(brightness)
        ):
            self._expected_state = STATE_ON
            self._expected_brightness = brightness
            _LOGGER.debug("%s: Already on at %s", self.name, brightness)
            return

        luminesence = self._get_illuminance() if has_lux_sensor else 0.0

        # Determine effective floor and daylight levels
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        dark_lux_floor = float(
            getattr(self.area, "dark_lux_floor", None)
            or adv_conf.get(CONF_DARK_LUX_FLOOR)
            or self.area.config.get(CONF_DARK_LUX_FLOOR, DEFAULT_DARK_LUX_FLOOR)
        )
        is_windowless = bool(getattr(self.area, "is_windowless", False))
        historical_daylight = getattr(self.area, "historical_daylight_lux", None)
        target_daylight_lux: float | None = None
        used_saved_dim_level = False

        # If exterior, no lux sensor in the room, or windowless/nighttime/sleep/dark_floor:
        # do not scale down brightness by lux
        if (
            self.is_exterior
            or not has_lux_sensor
            or is_sleep_mode
            or is_windowless
            or self._is_nighttime()
            or luminesence <= dark_lux_floor
        ):
            darkness_ratio = 1.0
            _LOGGER.debug(
                "%s: Exterior/no lux sensor or ambient lux %s <= dark floor %s (or windowless/nighttime/sleep) -> brightness %s",
                self.name,
                luminesence,
                dark_lux_floor,
                brightness,
            )
        else:
            manual_daylight = float(
                adv_conf.get(CONF_DAYLIGHT_LUX_LEVEL)
                or self.area.config.get(CONF_DAYLIGHT_LUX_LEVEL, 0)
            )
            learn_daylight = bool(
                adv_conf.get(CONF_LEARN_DAYLIGHT_LUX)
                or self.area.config.get(CONF_LEARN_DAYLIGHT_LUX, False)
            )
            if manual_daylight > (dark_lux_floor + 5.0):
                lower_lux = dark_lux_floor
                upper_lux = manual_daylight
            elif (
                learn_daylight
                and historical_daylight is not None
                and historical_daylight > (dark_lux_floor + 5.0)
            ):
                # Autonomously learned multi-day daylight baseline for this specific room's sensor
                lower_lux = dark_lux_floor
                upper_lux = float(historical_daylight)
            else:
                # Configured / fallback thresholds
                lower_lux = float(
                    self.area.config.get(
                        CONF_MIN_BRIGHTNESS_LEVEL, DEFAULT_MIN_BRIGHTNESS_LEVEL
                    )
                )
                upper_lux = float(
                    self.area.config.get(
                        CONF_MAX_BRIGHTNESS_LEVEL, DEFAULT_MAX_BRIGHTNESS_LEVEL
                    )
                )

            target_daylight_lux = float(upper_lux)

            saved_dim_pct = (
                self._lighting_learner.get_saved_dim_level(
                    ambient_lux=float(luminesence),
                    target_daylight_lux=float(upper_lux),
                )
                if self._lighting_learner is not None
                else None
            )

            if luminesence >= upper_lux:
                darkness_ratio = 0.0
                brightness = 0
                _LOGGER.debug(
                    "%s: Ambient lux %s exceeds daylight level %s -> brightness 0",
                    self.name,
                    luminesence,
                    upper_lux,
                )
            elif saved_dim_pct is not None:
                used_saved_dim_level = self._lighting_learner.has_saved_dim_level_for_lux(
                    float(luminesence)
                )
                darkness_ratio = saved_dim_pct / 100.0
                brightness = (
                    0
                    if saved_dim_pct <= 0
                    else max(1, min(255, round(brightness * darkness_ratio)))
                )
                _LOGGER.debug(
                    "%s: Using previously saved daylight dim level %d%% for ambient lux=%s (exact=%s) -> brightness %s",
                    self.name,
                    saved_dim_pct,
                    luminesence,
                    used_saved_dim_level,
                    brightness,
                )
            elif (
                self._lighting_learner is not None
                and getattr(self._lighting_learner, "lux_per_dim_pct", None) is not None
            ):
                needed_dim_pct = self._lighting_learner.calculate_dim_pct_for_target_lux(
                    current_lux=float(luminesence),
                    current_dim_pct=0.0,
                    target_daylight_lux=float(upper_lux),
                )
                if needed_dim_pct is not None:
                    darkness_ratio = needed_dim_pct / 100.0
                    brightness = round(brightness * darkness_ratio)
                elif luminesence > lower_lux:
                    darkness_ratio = (upper_lux - luminesence) / (upper_lux - lower_lux)
                    brightness = int(brightness * darkness_ratio)
                else:
                    darkness_ratio = 1.0
            elif luminesence > lower_lux:
                darkness_ratio = (upper_lux - luminesence) / (upper_lux - lower_lux)
                brightness = int(brightness * darkness_ratio)
                _LOGGER.debug(
                    "%s: Proportional darkness compensation: lux=%s, range=[%s, %s], ratio=%.2f -> brightness %s",
                    self.name,
                    luminesence,
                    lower_lux,
                    upper_lux,
                    darkness_ratio,
                    brightness,
                )
            else:
                darkness_ratio = 1.0

        self._attr_extra_state_attributes.update(
            {
                ATTR_LAST_ON_ILLUMINANCE: luminesence,
                ATTR_DARK_LUX_FLOOR: dark_lux_floor,
                ATTR_DARKNESS_RATIO: round(darkness_ratio, 2),
                ATTR_IS_WINDOWLESS: is_windowless,
            }
        )
        if target_daylight_lux is not None:
            self._attr_extra_state_attributes[ATTR_TARGET_DAYLIGHT_LUX] = round(
                float(target_daylight_lux), 1
            )
        if historical_daylight is not None:
            self._attr_extra_state_attributes[ATTR_HISTORICAL_DAYLIGHT_LUX] = round(
                float(historical_daylight), 1
            )

        # Apply local ML Bayesian preference learning only when room has a lux sensor
        # and we haven't already locked in a worked-out saved daylight dim level
        learn_preferences = bool(
            adv_conf.get(
                CONF_LEARN_LIGHTING_PREFERENCES,
                DEFAULT_LEARN_LIGHTING_PREFERENCES,
            )
        )
        if (
            not self.is_exterior
            and has_lux_sensor
            and not used_saved_dim_level
            and learn_preferences
            and self._lighting_learner
            and self._lighting_learner.sample_count > 0
            and brightness > 0
        ):
            sun_state = self.hass.states.get("sun.sun")
            solar_elevation = None
            if sun_state and "elevation" in sun_state.attributes:
                try:
                    solar_elevation = float(sun_state.attributes["elevation"])
                except (ValueError, TypeError):
                    pass
            ml_brightness = self._lighting_learner.predict_brightness(
                lux=luminesence,
                profile=getattr(
                    self.area, "lighting_profile", LightingProfile.STANDARD
                ),
                solar_elevation=solar_elevation,
                default_brightness=brightness,
            )
            if ml_brightness > 0:
                if (
                    self._get_current_lighting_profile()
                    in (LightingProfile.SLEEP, AreaState.AREA_STATE_SLEEP)
                    and not getattr(self, "_sleep_wakeup_boost_active", False)
                ):
                    ml_brightness = min(
                        ml_brightness, int(conf.dim_level * 255 / 100)
                    )
                _LOGGER.debug(
                    "%s: ML adaptive lighting adjusted brightness from %s to %s (samples=%s, conf=%.2f)",
                    self.name,
                    brightness,
                    ml_brightness,
                    self._lighting_learner.sample_count,
                    self._lighting_learner.confidence,
                )
                brightness = ml_brightness

        if self._lighting_learner:
            self._attr_extra_state_attributes.update(
                self._lighting_learner.get_attributes()
            )

        if not self.area.is_control_enabled(ControlType.System):
            return

        if enforce_dim_only and brightness <= 0:
            brightness = max(1, int(conf.dim_level * 255 / 100) or 255)

        if brightness == 0:
            _LOGGER.debug("%s: Brightness is 0", self.name)
            self._turn_off_light(force=True)
            return

        if (
            not force
            and not recent_turn_off
            and self.is_on
            and all_working_on
            and self._are_all_working_lights_at_brightness(brightness)
        ):
            self._expected_state = STATE_ON
            self._expected_brightness = brightness
            _LOGGER.debug(
                "%s: Already settled at smoothed brightness %s",
                self.name,
                brightness,
            )
            return

        _LOGGER.debug("Turning on lights")
        now_ts = datetime.now(UTC).timestamp()
        self._last_turn_on_ts = now_ts
        self.last_update_from_entity = True
        self._attr_is_on = True
        self._sync_settle_until = 0.0
        self._last_sync_source_entity = None
        self._command_in_flight_until = now_ts + 2.5
        self._automation_transition_until = now_ts + 6.0
        self.schedule_update_ha_state()
        service_data = {
            ATTR_ENTITY_ID: self.entity_id,
            ATTR_BRIGHTNESS: brightness,
        }
        self._dispatch_light_command(SERVICE_TURN_ON, service_data)
        self._schedule_actuator_retry(STATE_ON, brightness)

        if (
            not self.is_exterior
            and has_lux_sensor
            and not used_saved_dim_level
            and live_lux is not None
            and isinstance(live_lux, (int, float))
        ):
            commanded_dim_pct = round(float(brightness) * 100.0 / 255.0, 1)
            if abs(commanded_dim_pct - prev_dim_pct) >= 5.0:
                self._schedule_lux_settle_check(
                    pre_lux=float(live_lux),
                    pre_dim_pct=prev_dim_pct,
                    commanded_dim_pct=commanded_dim_pct,
                    target_daylight_lux=target_daylight_lux,
                    ambient_lux=float(luminesence),
                    reset_steps=True,
                )

        return

    def _turn_off_light(
        self, force: bool = False, allow_sensorless: bool = False
    ) -> None:
        """Turn off the light group."""
        self._cancel_lux_settle_timer()
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            return
        if (
            not allow_sensorless
            and not self.is_exterior
            and not self._has_presence_sensors()
        ):
            _LOGGER.debug(
                "%s: Sensorless room on/off state is manual; aborting automatic turn off",
                self.name,
            )
            return

        if not force and not self._is_controlled_by_this_entity():
            _LOGGER.debug(
                "%s: Light in manual override, aborting automatic turn off",
                self.name,
            )
            return

        if not force and self._attr_extra_state_attributes.get(
            ATTR_ARRIVAL_PREWARM_ACTIVE, False
        ):
            _LOGGER.debug(
                "%s: Arrival pre-warm timer is active, aborting turn off",
                self.name,
            )
            return

        occupied_states = {
            AreaState.AREA_STATE_OCCUPIED,
            AreaState.AREA_STATE_BRIGHT,
            AreaState.AREA_STATE_SLEEP,
            AreaState.AREA_STATE_ACCENTED,
        }
        # Safety check: Never turn off lights if the area is currently in an occupied state (unless forced)
        if not force and self.area.state in occupied_states:
            _LOGGER.debug(
                "%s: Area is in occupied state %s, aborting turn off",
                self.name,
                self.area.state,
            )
            return

        # Exterior safety check: Never turn off if exterior timer or override-until-sleep is active unless forced
        if (
            not force
            and self.is_exterior
            and (
                self._attr_extra_state_attributes.get(
                    ATTR_EXTERIOR_LIGHTING_ACTIVE, False
                )
                or getattr(self, "_exterior_override_until_sleep", False)
            )
        ):
            _LOGGER.debug(
                "%s: Exterior lighting timer is active, aborting turn off",
                self.name,
            )
            return

        if not self.is_on and not self._has_any_working_light_on():
            self._expected_state = STATE_OFF
            self._expected_brightness = None
            self._manual_brightness_override = False
            _LOGGER.debug("%s: Light already off", self.name)
            return

        if not self.area.is_control_enabled(ControlType.System):
            return

        self._manual_brightness_override = False
        now_ts = datetime.now(UTC).timestamp()
        self._last_turn_off_ts = now_ts
        self.last_update_from_entity = True
        self._attr_is_on = False
        self._sync_settle_until = 0.0
        self._last_sync_source_entity = None
        self._command_in_flight_until = now_ts + 2.5
        self._automation_transition_until = now_ts + 6.0
        service_data = {ATTR_ENTITY_ID: self.entity_id}
        # await self.async_turn_off()
        self._dispatch_light_command(SERVICE_TURN_OFF, service_data)
        self._schedule_actuator_retry(STATE_OFF)

        return

    def _get_illuminance(self) -> float:
        if self.is_on or self._has_any_working_light_on():
            if ATTR_LAST_ON_ILLUMINANCE in self._attr_extra_state_attributes:
                return (
                    self._attr_extra_state_attributes[ATTR_LAST_ON_ILLUMINANCE] or 0.0
                )
            return 0.0

        val = self.area.get_effective_illuminance()
        if val is None:
            self._attr_extra_state_attributes[ATTR_LAST_ON_ILLUMINANCE] = 0.0
            return 0.0
        self._attr_extra_state_attributes[ATTR_LAST_ON_ILLUMINANCE] = val
        return val

    #### Control Release
    def _is_controlled_by_this_entity(self) -> bool:
        return not self._attr_extra_state_attributes.get(ATTR_MANUAL_CONTROL, False)

    def _set_controlled_by_this_entity(self, enabled: bool) -> None:
        if enabled:
            self._manual_brightness_override = False
            self._attr_extra_state_attributes.pop(ATTR_MANUAL_CONTROL, None)
            self._attr_extra_state_attributes.pop(ATTR_MANUAL_TIMEOUT_TS, None)
        else:
            self._attr_extra_state_attributes[ATTR_MANUAL_CONTROL] = True

    def _reset_control(self) -> None:
        self._cancel_manual_off_unoccupied_timer()
        if self._manual_timeout_cb is not None:
            self._manual_timeout_cb()
            self._manual_timeout_cb = None
        self._set_controlled_by_this_entity(True)
        if self.hass and self.entity_id:
            cur_state = self.hass.states.get(self.entity_id)
            expected_ha_state = STATE_ON if self._attr_is_on else STATE_OFF
            if cur_state is not None and cur_state.state != expected_ha_state:
                self.last_update_from_entity = True
        self.schedule_update_ha_state()

    def _cancel_manual_off_unoccupied_timer(self) -> None:
        """Cancel any pending unoccupied manual-off clear timer."""
        if self._manual_off_unoccupied_timer_cb is not None:
            self._manual_off_unoccupied_timer_cb()
            self._manual_off_unoccupied_timer_cb = None

    def _schedule_manual_off_unoccupied_clear_if_needed(self) -> None:
        """Quickly clear manual-off status if the space is already marked unoccupied."""
        self._cancel_manual_off_unoccupied_timer()
        if self.area.state in (
            AreaState.AREA_STATE_EXTENDED,
            AreaState.AREA_STATE_CLEAR,
        ):
            self._manual_off_unoccupied_timer_cb = async_call_later(
                self.hass,
                DEFAULT_MANUAL_OFF_UNOCCUPIED_DELAY,
                self._manual_off_unoccupied_timer_expired,
            )

    @callback
    def _manual_off_unoccupied_timer_expired(
        self, _now: datetime | None = None
    ) -> None:
        """Clear manual-off override once the brief unoccupied settle delay expires."""
        self._manual_off_unoccupied_timer_cb = None
        if (
            not self._is_controlled_by_this_entity()
            and not self.is_on
            and self.area.state
            in (AreaState.AREA_STATE_EXTENDED, AreaState.AREA_STATE_CLEAR)
        ):
            _LOGGER.info(
                "%s: Space is unoccupied (%s) after manual turn-off; clearing manual override",
                self.name,
                self.area.state,
            )
            self._reset_control()

    #### Exterior Nighttime Lighting Control
    def _is_nighttime(self) -> bool:
        """Return True if it is currently nighttime (sun below horizon or elevation <= 0)."""
        sun_state = self.hass.states.get("sun.sun")
        if sun_state is not None:
            if sun_state.state == "below_horizon":
                return True
            if sun_state.state == "above_horizon":
                return False
            elevation = sun_state.attributes.get("elevation")
            if elevation is not None:
                try:
                    return float(elevation) <= 0
                except (ValueError, TypeError):
                    pass
        return False

    def _get_exterior_sunset_offset(self) -> float:
        """Return the pre-sunset offset in seconds for exterior areas (default 3600s / 1 hour)."""
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        val = adv_conf.get(
            CONF_EXTERIOR_SUNSET_OFFSET,
            self.area.config.get(
                CONF_EXTERIOR_SUNSET_OFFSET, DEFAULT_EXTERIOR_SUNSET_OFFSET
            ),
        )
        try:
            return max(0.0, float(val))
        except (ValueError, TypeError):
            return float(DEFAULT_EXTERIOR_SUNSET_OFFSET)

    def _get_seconds_until_sunset(self) -> float | None:
        """Return seconds until next sunset when sun is above horizon, or None."""
        sun_state = self.hass.states.get("sun.sun")
        if sun_state is None or sun_state.state == "below_horizon":
            return None
        attrs = sun_state.attributes
        if "seconds_to_sunset" in attrs and attrs["seconds_to_sunset"] is not None:
            try:
                return float(attrs["seconds_to_sunset"])
            except (ValueError, TypeError):
                pass
        if "minutes_to_sunset" in attrs and attrs["minutes_to_sunset"] is not None:
            try:
                return float(attrs["minutes_to_sunset"]) * 60.0
            except (ValueError, TypeError):
                pass
        next_setting = attrs.get("next_setting")
        if next_setting is not None:
            dt_val: datetime | None = None
            if isinstance(next_setting, datetime):
                dt_val = next_setting
            elif isinstance(next_setting, str):
                dt_val = dt_util.parse_datetime(next_setting)
            if dt_val is not None:
                delta = (dt_util.as_utc(dt_val) - dt_util.utcnow()).total_seconds()
                if delta >= -60.0:
                    return max(0.0, float(delta))
        return None

    def _is_within_pre_sunset_or_night(self) -> bool:
        """Return True if it is currently nighttime or within 1 hour (sunset_offset) before sunset."""
        if self._is_nighttime():
            return True
        sec_to_sunset = self._get_seconds_until_sunset()
        if sec_to_sunset is not None:
            return 0.0 <= sec_to_sunset <= self._get_exterior_sunset_offset()
        return False

    def _is_exterior_lux_very_low(self) -> bool:
        """Return True if the outdoor illuminance sensor reports a very low light level (<= dark_lux_floor)."""
        val = self.area.get_effective_illuminance()
        if val is None:
            return False
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        dark_lux_floor = float(
            getattr(self.area, "dark_lux_floor", None)
            or adv_conf.get(CONF_DARK_LUX_FLOOR)
            or self.area.config.get(CONF_DARK_LUX_FLOOR, DEFAULT_DARK_LUX_FLOOR)
        )
        try:
            return float(val) <= dark_lux_floor
        except (ValueError, TypeError):
            return False

    def _is_exterior_dark(self) -> bool:
        """Return True if outside lights are allowed to turn on (within 1h before sunset, nighttime, or very low outdoor lux)."""
        return self._is_within_pre_sunset_or_night() or self._is_exterior_lux_very_low()

    def _get_exterior_illuminance_entities(self) -> list[str]:
        """Return illuminance sensor entity IDs tracked for this exterior area."""
        entities: list[str] = []
        local_lux = self.area.simply_magic_entity_id(
            SENSOR_DOMAIN, EntityNames.ILLUMINANCE
        )
        if local_lux:
            entities.append(local_lux)
        for ent in self.area.entities.get(SENSOR_DOMAIN, []):
            if isinstance(ent, dict):
                eid = ent.get(ATTR_ENTITY_ID)
                if eid and eid not in entities:
                    entities.append(eid)
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        ref_sensor = self.area.config.get(
            CONF_REFERENCE_ILLUMINANCE_SENSOR,
            adv_conf.get(CONF_REFERENCE_ILLUMINANCE_SENSOR),
        )
        if ref_sensor and ref_sensor not in entities:
            entities.append(str(ref_sensor))
        return entities

    def _get_exterior_motion_entities(self) -> list[str]:
        """Return binary_sensor and included presence/motion/door entity IDs in this exterior area."""
        entities: list[str] = []
        for ent in self.area.entities.get(BINARY_SENSOR_DOMAIN, []):
            if isinstance(ent, dict):
                eid = ent.get(ATTR_ENTITY_ID)
                if eid and eid not in entities:
                    entities.append(eid)
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        for inc in (
            adv_conf.get(CONF_INCLUDE_ENTITIES)
            or self.area.config.get(CONF_INCLUDE_ENTITIES)
            or []
        ):
            if inc and str(inc) not in entities:
                entities.append(str(inc))
        return entities

    def _is_contact_or_door_sensor(self, entity_id: str, state_obj: State | None = None) -> bool:
        """Return True if entity_id is a door, garage_door, window, or opening contact sensor."""
        for ent in self.area.entities.get(BINARY_SENSOR_DOMAIN, []):
            if (
                isinstance(ent, dict)
                and ent.get(ATTR_ENTITY_ID) == entity_id
                and ent.get(ATTR_DEVICE_CLASS) in CONTACT_SENSOR_DEVICE_CLASSES
            ):
                return True
        if state_obj is not None and state_obj.attributes.get(ATTR_DEVICE_CLASS) in CONTACT_SENSOR_DEVICE_CLASSES:
            return True
        eid_lower = entity_id.lower()
        return any(kw in eid_lower for kw in ("door", "garage", "gate", "window"))

    @callback
    def _exterior_motion_sensor_change(
        self, event: Event[EventStateChangedData]
    ) -> None:
        """Handle direct motion/presence/door sensor transitions in exterior areas."""
        if not self.is_exterior:
            return
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            return
        if not self._is_exterior_auto_lights_enabled():
            return
        new_state = event.data.get("new_state")
        old_state = event.data.get("old_state")
        if new_state is None or new_state.state in INVALID_STATES:
            return
        if old_state is not None and old_state.state == new_state.state:
            return
        entity_id = str(event.data.get("entity_id", ""))
        is_contact = self._is_contact_or_door_sensor(entity_id, new_state)
        tripped = (
            (
                is_contact
                and old_state is not None
                and old_state.state not in INVALID_STATES
                and new_state.state in (STATE_ON, STATE_OFF, "open", "closed")
            )
            or new_state.state in (STATE_ON, "open", "detected", STATE_HOME, "playing")
        )
        if tripped:
            if not self._is_exterior_dark():
                return
            self._reset_control()
            self._trigger_exterior_lighting(reason="motion")

    def _is_exterior_auto_lights_enabled(self) -> bool:
        """Return True if automatic exterior lighting is enabled for this area."""
        if not self.area.is_control_enabled(ControlType.Light):
            return False
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        val = adv_conf.get(
            CONF_EXTERIOR_AUTO_LIGHTS,
            self.area.config.get(
                CONF_EXTERIOR_AUTO_LIGHTS, DEFAULT_EXTERIOR_AUTO_LIGHTS
            ),
        )
        return bool(val)

    def _get_exterior_automatic_lights(
        self, base_lights: list[str] | None = None
    ) -> list[str]:
        """Return the exterior lights eligible for automatic activation (excluding manual-only lights)."""
        candidates = list(base_lights if base_lights is not None else self._all_lights)
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        manual_only = set(
            adv_conf.get(CONF_EXTERIOR_MANUAL_ONLY_LIGHTS)
            or self.area.config.get(CONF_EXTERIOR_MANUAL_ONLY_LIGHTS)
            or []
        )
        if not manual_only:
            return candidates
        return [eid for eid in candidates if eid not in manual_only]

    def _get_exterior_late_night_lights(self) -> list[str]:
        """Return the subset of exterior lights configured to remain on after the 2-hour post-sunset cutoff until sleep."""
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        explicit = (
            adv_conf.get(CONF_EXTERIOR_LATE_NIGHT_LIGHTS)
            or self.area.config.get(CONF_EXTERIOR_LATE_NIGHT_LIGHTS)
            or adv_conf.get("clear_lights")
            or self.area.config.get("clear_lights")
            or []
        )
        if not explicit or not isinstance(explicit, (list, tuple, set)):
            return []
        return [str(eid) for eid in explicit if eid in self._all_lights]

    def set_exterior_override_until_sleep(
        self, enabled: bool, turn_on_if_enabled: bool = False
    ) -> None:
        """Set or clear the override that keeps outside lights on until the house goes to sleep."""
        if not self.is_exterior:
            return
        enabled_bool = bool(enabled)
        self._exterior_override_until_sleep = enabled_bool
        self.area.exterior_override_until_sleep = enabled_bool  # type: ignore[attr-defined]
        self._attr_extra_state_attributes[ATTR_EXTERIOR_OVERRIDE_UNTIL_SLEEP] = (
            enabled_bool
        )

        override_switch = getattr(self.area, "_exterior_sleep_override_switch", None)
        if override_switch is not None and hasattr(
            override_switch, "set_synced_state"
        ):
            override_switch.set_synced_state(enabled_bool)
        elif self.hass is not None:
            sw_id = self.area.simply_magic_entity_id(
                SWITCH_DOMAIN, EntityNames.EXTERIOR_SLEEP_OVERRIDE
            )
            st = self.hass.states.get(sw_id)
            target_st = STATE_ON if enabled_bool else STATE_OFF
            if st is not None and st.state != target_st:
                self.hass.states.async_set(sw_id, target_st)

        if (
            enabled_bool
            and turn_on_if_enabled
            and self.area.is_control_enabled(ControlType.System)
            and self.area.state != AreaState.AREA_STATE_MANUAL
        ):
            self._set_controlled_by_this_entity(False)
            self._entity_ids = list(self._all_lights)
            now_ts = datetime.now(UTC).timestamp()
            self._last_turn_on_ts = now_ts
            self.last_update_from_entity = True
            self._attr_is_on = True
            self._attr_brightness = 255
            self._expected_state = STATE_ON
            self._expected_brightness = 255
            self._command_in_flight_until = now_ts + 2.5
            self._automation_transition_until = now_ts + 6.0
            self._dispatch_light_command(
                SERVICE_TURN_ON,
                {ATTR_ENTITY_ID: self.entity_id, ATTR_BRIGHTNESS: 255},
            )
            self._schedule_actuator_retry(STATE_ON, 255, allow_manual=True)

        self.schedule_update_ha_state()

    @callback
    def _exterior_sleep_override_switch_change(
        self, event: Event[EventStateChangedData]
    ) -> None:
        """Handle changes to the exterior override-until-sleep switch entity."""
        if not self.is_exterior:
            return
        new_state = event.data.get("new_state")
        old_state = event.data.get("old_state")
        if new_state is None or new_state.state in INVALID_STATES:
            return
        if old_state is not None and old_state.state == new_state.state:
            return
        override_switch = getattr(self.area, "_exterior_sleep_override_switch", None)
        expected = getattr(override_switch, "_expected_synced_state", None)
        is_on = new_state.state == STATE_ON
        if expected is not None and expected == is_on:
            override_switch._expected_synced_state = None
            return
        self.set_exterior_override_until_sleep(is_on, turn_on_if_enabled=is_on)
        if not is_on and not self._attr_extra_state_attributes.get(
            ATTR_EXTERIOR_LIGHTING_ACTIVE, False
        ):
            self._reset_control()
            self._turn_off_light(force=True)

    def _cancel_pre_sunset_timer(self) -> None:
        """Cancel any scheduled 1-hour pre-sunset activation timer."""
        if getattr(self, "_pre_sunset_timer_cb", None) is not None:
            self._pre_sunset_timer_cb()
            self._pre_sunset_timer_cb = None

    def _schedule_pre_sunset_timer(self) -> None:
        """Schedule a timer to fire at (next_setting - exterior_sunset_offset) when sun is above horizon."""
        self._cancel_pre_sunset_timer()
        if not self.is_exterior or self._is_nighttime():
            return
        sec_to_sunset = self._get_seconds_until_sunset()
        offset = self._get_exterior_sunset_offset()
        if sec_to_sunset is not None and sec_to_sunset > offset:
            delay = sec_to_sunset - offset
            self._ensure_hass_stop_listener()
            self._pre_sunset_timer_cb = async_call_later(
                self.hass,
                delay,
                self._pre_sunset_timer_expired,
            )

    @callback
    def _pre_sunset_timer_expired(self, _now: datetime | None = None) -> None:
        """Trigger exterior lighting when the 1-hour pre-sunset mark is reached."""
        self._pre_sunset_timer_cb = None
        if not self.is_exterior:
            return
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            return
        if not self._is_exterior_sunset_trigger_enabled():
            return
        if self._is_house_in_sleep_mode():
            return
        self._pre_sunset_triggered = True
        _LOGGER.info(
            "%s: 1 hour before sunset reached, triggering exterior lighting",
            self.name,
        )
        self._trigger_exterior_lighting(reason="sunset")

    def _is_house_in_sleep_mode(self) -> bool:
        """Return True if the house or this exterior area is currently in sleep mode."""
        if self._get_current_lighting_profile() in (
            LightingProfile.SLEEP,
            AreaState.AREA_STATE_SLEEP,
        ):
            return True
        if getattr(self.area, "sleep_mode_enabled", False) is True:
            return True
        local_sw = self.area.simply_magic_entity_id(
            SWITCH_DOMAIN, EntityNames.SLEEP_MODE
        )
        st_local = self.hass.states.get(local_sw)
        if st_local is not None and st_local.state == STATE_ON:
            return True
        for meta_slug in (
            META_AREA_INTERIOR.lower(),
            META_AREA_GLOBAL.lower(),
            META_AREA_EXTERIOR.lower(),
        ):
            prof_id = self.area.simply_magic_entity_id(
                SENSOR_DOMAIN, EntityNames.LIGHTING_PROFILE, area_name=meta_slug
            )
            st_prof = self.hass.states.get(prof_id)
            if st_prof is not None and st_prof.state == LightingProfile.SLEEP:
                return True
            sw_id = self.area.simply_magic_entity_id(
                SWITCH_DOMAIN, EntityNames.SLEEP_MODE, area_name=meta_slug
            )
            st_sw = self.hass.states.get(sw_id)
            if st_sw is not None and st_sw.state == STATE_ON:
                return True
        for entry_data in self.hass.data.get(MODULE_DATA, {}).values():
            if not isinstance(entry_data, dict):
                continue
            other = entry_data.get(DATA_AREA_OBJECT)
            if other is None:
                continue
            if other.is_meta() and str(getattr(other, "id", "")).lower() in (
                META_AREA_INTERIOR.lower(),
                META_AREA_GLOBAL.lower(),
                META_AREA_EXTERIOR.lower(),
            ) and (
                getattr(other, "lighting_profile", None) == LightingProfile.SLEEP
                or getattr(other, "sleep_mode_enabled", False) is True
            ):
                return True
        return False

    def _handle_exterior_sleep_entry(self) -> None:
        """Turn off outside lights and clear active exterior timer and override when the house enters sleep mode."""
        if not self.is_exterior:
            return
        _LOGGER.info(
            "%s: House entered sleep mode; turning off exterior lights",
            self.name,
        )
        self._manual_brightness_override = False
        self.set_exterior_override_until_sleep(False)
        self._attr_extra_state_attributes.pop(
            ATTR_EXTERIOR_POST_TIMER_ACTIVE, None
        )
        self._clear_exterior_lighting()
        self._reset_control()
        self._entity_ids = list(self._all_lights)
        self._turn_off_light(force=True)

    @callback
    def _exterior_house_sleep_change(
        self, event: Event[EventStateChangedData]
    ) -> None:
        """Handle house sleep mode / profile transitions for exterior areas."""
        if not self.is_exterior:
            return
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            return
        new_state = event.data.get("new_state")
        old_state = event.data.get("old_state")
        if new_state is None:
            return
        if old_state is not None and old_state.state == new_state.state:
            return
        entity_id = str(event.data.get("entity_id", ""))
        entered_sleep = (
            entity_id.startswith(f"{SENSOR_DOMAIN}.")
            and new_state.state in (LightingProfile.SLEEP, AreaState.AREA_STATE_SLEEP)
        ) or (
            entity_id.startswith(f"{SWITCH_DOMAIN}.")
            and new_state.state == STATE_ON
        )
        if entered_sleep:
            self._handle_exterior_sleep_entry()

    @callback
    def _exterior_illuminance_change(
        self, event: Event[EventStateChangedData]
    ) -> None:
        """Handle outdoor illuminance sensor updates for low-lux exterior activation."""
        if not self.is_exterior:
            return
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            return
        new_state = event.data.get("new_state")
        if new_state is None or new_state.state in INVALID_STATES:
            return
        if self._is_exterior_lux_very_low():
            if not self.is_on and not self._has_any_working_light_on():
                if (
                    self._is_exterior_sunset_trigger_enabled()
                    and not self._is_house_in_sleep_mode()
                ):
                    _LOGGER.info(
                        "%s: Outdoor light level is very low; triggering exterior lighting",
                        self.name,
                    )
                    self._trigger_exterior_lighting(reason="low_lux")
                elif self._has_active_motion():
                    self._trigger_exterior_lighting(reason="motion")
        elif (
            not self._is_within_pre_sunset_or_night()
            and self._attr_extra_state_attributes.get(ATTR_EXTERIOR_TRIGGER_REASON)
            == "low_lux"
        ):
            self._clear_exterior_lighting()
            self._turn_off_light(force=True)

    def _get_exterior_timeout(self) -> float:
        """Get the configured or default exterior lighting timeout in seconds."""
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        val = (
            adv_conf.get(CONF_EXTERIOR_LIGHTING_TIMEOUT)
            or self.area.config.get(CONF_EXTERIOR_LIGHTING_TIMEOUT)
            or DEFAULT_EXTERIOR_LIGHTING_TIMEOUT
        )
        try:
            return float(val)
        except (ValueError, TypeError):
            return float(DEFAULT_EXTERIOR_LIGHTING_TIMEOUT)

    def _is_exterior_sunset_trigger_enabled(self) -> bool:
        """Check if exterior sunset trigger is enabled."""
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        return bool(
            adv_conf.get(
                CONF_EXTERIOR_SUNSET_TRIGGER,
                self.area.config.get(
                    CONF_EXTERIOR_SUNSET_TRIGGER, DEFAULT_EXTERIOR_SUNSET_TRIGGER
                ),
            )
        )

    def _is_exterior_arrival_trigger_enabled(self) -> bool:
        """Check if exterior arrival trigger is enabled."""
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        return bool(
            adv_conf.get(
                CONF_EXTERIOR_ARRIVAL_TRIGGER,
                self.area.config.get(
                    CONF_EXTERIOR_ARRIVAL_TRIGGER, DEFAULT_EXTERIOR_ARRIVAL_TRIGGER
                ),
            )
        )

    def _trigger_exterior_lighting(self, reason: str) -> None:
        """Trigger exterior nighttime lighting and arm the 2-hour stay-on timer."""
        if not self.is_exterior or not self._is_exterior_dark():
            return
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            return
        if not self._is_exterior_auto_lights_enabled():
            return

        auto_lights = self._get_exterior_automatic_lights()
        if not auto_lights:
            return

        if self._exterior_timer_cb is not None:
            self._exterior_timer_cb()
            self._exterior_timer_cb = None

        base_timeout = self._get_exterior_timeout()
        if reason == "sunset":
            sec_to_sunset = self._get_seconds_until_sunset()
            timeout = (
                base_timeout + sec_to_sunset
                if sec_to_sunset is not None and sec_to_sunset > 0
                else base_timeout
            )
        else:
            timeout = base_timeout

        now_ts = datetime.now(UTC).timestamp()
        self._exterior_timer_ts = now_ts + timeout
        self._exterior_trigger_reason = reason

        self._attr_extra_state_attributes.pop(
            ATTR_EXTERIOR_POST_TIMER_ACTIVE, None
        )
        self._attr_extra_state_attributes[ATTR_EXTERIOR_LIGHTING_ACTIVE] = True
        self._attr_extra_state_attributes[ATTR_EXTERIOR_TIMER_TS] = (
            self._exterior_timer_ts
        )
        self._attr_extra_state_attributes[ATTR_EXTERIOR_TRIGGER_REASON] = (
            self._exterior_trigger_reason
        )

        self._ensure_hass_stop_listener()
        self._exterior_timer_cb = async_call_later(
            self.hass, timeout, self._exterior_timer_expired
        )

        conf = self._get_active_profile_config()
        if conf is not None:
            filtered_lights = self._get_exterior_automatic_lights(conf.lights)
            if not filtered_lights:
                return
            ext_conf = StateConfigData(
                name=conf.name,
                entity=conf.entity,
                entity_state_on=conf.entity_state_on,
                dim_level=100,
                for_state=conf.for_state,
                icon=conf.icon,
                control_entity=conf.control_entity,
                lights=filtered_lights,
            )
            self._turn_on_light(ext_conf, force=True)
        else:
            if not self.is_on or self.brightness != 255:
                self._entity_ids = auto_lights
                self.last_update_from_entity = True
                self._attr_is_on = True
                self._attr_brightness = 255
                self._command_in_flight_until = datetime.now(UTC).timestamp() + 2.5
                service_data = {
                    ATTR_ENTITY_ID: self.entity_id,
                    ATTR_BRIGHTNESS: 255,
                }
                self._dispatch_light_command(SERVICE_TURN_ON, service_data)
                self._schedule_actuator_retry(STATE_ON, 255)

        self.schedule_update_ha_state()

    @callback
    def _exterior_timer_expired(self, now: datetime | None = None) -> None:
        """Handle expiration of the exterior stay-on timer (2 hours after sunset or motion)."""
        self._exterior_timer_cb = None
        if not self.is_exterior:
            return
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            return

        if getattr(self, "_exterior_override_until_sleep", False):
            _LOGGER.info(
                "%s: Exterior timer expired, but override-until-sleep is active; keeping lights on until house goes to sleep",
                self.name,
            )
            return

        if self._has_active_motion() and self._is_exterior_dark():
            _LOGGER.info(
                "%s: Exterior timer expired but motion is still active at night; restarting timer",
                self.name,
            )
            self._trigger_exterior_lighting(reason="motion")
            return

        late_night_lights = self._get_exterior_late_night_lights()
        lights_to_turn_off = [
            eid for eid in self._all_lights if eid not in late_night_lights
        ]
        self._clear_exterior_lighting()

        if (
            late_night_lights
            and lights_to_turn_off
            and not self._is_house_in_sleep_mode()
        ):
            _LOGGER.info(
                "%s: 2-hour exterior timer expired; turning off most lights %s and keeping late-night lights %s on until sleep",
                self.name,
                lights_to_turn_off,
                late_night_lights,
            )
            self._attr_extra_state_attributes[
                ATTR_EXTERIOR_POST_TIMER_ACTIVE
            ] = True
            self._entity_ids = list(late_night_lights)
            now_ts = datetime.now(UTC).timestamp()
            self._last_turn_off_ts = now_ts
            self.last_update_from_entity = True
            self._command_in_flight_until = now_ts + 2.5
            self._automation_transition_until = now_ts + 6.0
            call_service_non_blocking(
                self.hass,
                LIGHT_DOMAIN,
                SERVICE_TURN_OFF,
                {ATTR_ENTITY_ID: lights_to_turn_off},
            )
            self.schedule_update_ha_state()
            return

        _LOGGER.info(
            "%s: Exterior timer expired with no active motion; turning off lights",
            self.name,
        )
        self._entity_ids = list(self._all_lights)
        self._turn_off_light(force=True)

    def _clear_exterior_lighting(self) -> None:
        """Clear exterior timer and reset extra state attributes."""
        if self._exterior_timer_cb is not None:
            self._exterior_timer_cb()
            self._exterior_timer_cb = None
        self._exterior_timer_ts = None
        self._exterior_trigger_reason = None
        if self.is_exterior:
            self._attr_extra_state_attributes[ATTR_EXTERIOR_LIGHTING_ACTIVE] = False
            self._attr_extra_state_attributes[ATTR_EXTERIOR_TIMER_TS] = None
            self._attr_extra_state_attributes[ATTR_EXTERIOR_TRIGGER_REASON] = None
            self._attr_extra_state_attributes[ATTR_EXTERIOR_OVERRIDE_UNTIL_SLEEP] = (
                self._exterior_override_until_sleep
            )
            self.schedule_update_ha_state()

    def _has_active_motion(self) -> bool:
        """Check if motion or occupancy is currently detected in this exterior area."""
        occupied_states = {
            AreaState.AREA_STATE_OCCUPIED,
            AreaState.AREA_STATE_BRIGHT,
            AreaState.AREA_STATE_SLEEP,
            AreaState.AREA_STATE_ACCENTED,
        }
        if self.area.state in occupied_states:
            return True

        # Check camera entities (never treat continuous 'streaming' state such as Google Nest 24/7 streams as motion)
        cam_entities = (
            self.area.get_camera_entities()
            if hasattr(self.area, "get_camera_entities")
            else [
                e[ATTR_ENTITY_ID]
                for e in self.area.entities.get(CAMERA_DOMAIN, [])
            ]
        )
        for cam_id in cam_entities:
            state = self.hass.states.get(cam_id)
            if state is not None:
                if state.state in ("recording", "motion", STATE_ON):
                    return True
                if (
                    state.attributes.get("motion_detected") is True
                    or state.attributes.get("person_detected") is True
                ):
                    return True

        return False

    @callback
    def _sun_state_change(self, event: Event[EventStateChangedData]) -> None:
        """Handle sun state changes for 1-hour pre-sunset/sunset activation and sunrise deactivation."""
        if not self.is_exterior:
            return
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            return
        new_state = event.data.get("new_state")
        old_state = event.data.get("old_state")
        if new_state is None:
            return

        self._schedule_pre_sunset_timer()

        # Sunrise / daytime outside pre-sunset window
        if new_state.state == "above_horizon" and not self._is_within_pre_sunset_or_night():
            self._pre_sunset_triggered = False
            if old_state is not None and old_state.state == "above_horizon":
                return
            if self._is_exterior_lux_very_low():
                return
            _LOGGER.info("%s: Sunrise detected, clearing exterior lighting", self.name)
            self.set_exterior_override_until_sleep(False)
            self._attr_extra_state_attributes.pop(
                ATTR_EXTERIOR_POST_TIMER_ACTIVE, None
            )
            self._clear_exterior_lighting()
            self._reset_control()
            self._entity_ids = list(self._all_lights)
            self._turn_off_light(force=True)
            return

        # When sun crosses below_horizon after pre-sunset trigger, ensure timer runs for 2 hours after sunset
        if (
            new_state.state == "below_horizon"
            and (old_state is None or old_state.state != "below_horizon")
            and self._pre_sunset_triggered
            and self._attr_extra_state_attributes.get(
                ATTR_EXTERIOR_LIGHTING_ACTIVE, False
            )
            and self._exterior_trigger_reason == "sunset"
            and not self._is_house_in_sleep_mode()
        ):
            if self._exterior_timer_cb is not None:
                self._exterior_timer_cb()
                self._exterior_timer_cb = None
            timeout = self._get_exterior_timeout()
            self._exterior_timer_ts = datetime.now(UTC).timestamp() + timeout
            self._attr_extra_state_attributes[ATTR_EXTERIOR_TIMER_TS] = (
                self._exterior_timer_ts
            )
            self._ensure_hass_stop_listener()
            self._exterior_timer_cb = async_call_later(
                self.hass, timeout, self._exterior_timer_expired
            )
            self.schedule_update_ha_state()
            return

        # Within 1 hour before sunset or below_horizon
        if self._is_within_pre_sunset_or_night():
            if self._pre_sunset_triggered:
                return
            if (
                not self._is_exterior_sunset_trigger_enabled()
                or not self._is_exterior_auto_lights_enabled()
            ):
                return
            self._pre_sunset_triggered = True
            if self._is_house_in_sleep_mode():
                return
            _LOGGER.info("%s: Sunset (or 1h pre-sunset) detected, triggering exterior lighting", self.name)
            self._trigger_exterior_lighting(reason="sunset")

    @callback
    def _person_state_change(self, event: Event[EventStateChangedData]) -> None:
        """Handle resident person state changes for arrival pre-warming and all-away departure."""
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            return
        new_state = event.data.get("new_state")
        old_state = event.data.get("old_state")
        if old_state is None or new_state is None:
            return
        if old_state.state == new_state.state:
            return

        # Resident arrival: person transitions from non-home to home
        if (
            new_state.state == STATE_HOME
            and old_state.state != STATE_HOME
            and old_state.state not in INVALID_STATES
        ):
            if self.is_exterior:
                if not self._is_exterior_arrival_trigger_enabled():
                    return
                if not self._is_exterior_dark():
                    _LOGGER.debug(
                        "%s: Person %s arrived home during daytime; exterior lighting suppressed",
                        self.name,
                        event.data.get("entity_id"),
                    )
                    return
                _LOGGER.info(
                    "%s: Person %s arrived home, triggering exterior lighting",
                    self.name,
                    event.data.get("entity_id"),
                )
                self._reset_control()
                self._trigger_exterior_lighting(reason="arrival")
            elif self._is_entry_area():
                self._trigger_arrival_prewarm(reason="person_arrival")
            return

        # Resident departure: person transitions from home to away
        if (
            old_state.state == STATE_HOME
            and new_state.state != STATE_HOME
            and not self.is_exterior
            and self._are_all_persons_away()
        ):
            self._handle_all_away_departure()

    @callback
    def _proximity_state_change(self, event: Event[EventStateChangedData]) -> None:
        """Handle proximity sensor updates to trigger exterior lighting or pre-warm entry lighting before arrival."""
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            return
        if not self.is_exterior and not self._is_entry_area():
            return
        new_state = event.data.get("new_state")
        if new_state is None or new_state.state in INVALID_STATES:
            return
        dir_of_travel = str(
            new_state.attributes.get("dir_of_travel", "")
        ).lower()
        if dir_of_travel != "towards":
            return
        try:
            distance = float(new_state.state)
        except (ValueError, TypeError):
            return
        if 0 < distance <= 1500:
            if self.is_exterior:
                if self._is_exterior_arrival_trigger_enabled() and self._is_exterior_dark():
                    self._reset_control()
                    self._trigger_exterior_lighting(reason="arrival")
            elif self._is_interior_vacant():
                self._trigger_arrival_prewarm(reason="proximity_approaching")

    def _is_entry_area(self) -> bool:
        """Return True if this interior room is an entry/front room eligible for arrival pre-warming."""
        if self.is_exterior or self.area.is_meta():
            return False
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        explicit = adv_conf.get(
            CONF_ARRIVAL_PREWARM,
            self.area.config.get(CONF_ARRIVAL_PREWARM, None),
        )
        if explicit is not None:
            return bool(explicit)

        slug = (getattr(self.area, "slug", "") or "").lower()
        name = (getattr(self.area, "name", "") or "").lower().replace(" ", "_")
        combined = f"{slug} {name}"
        if any(kw in combined for kw in ENTRY_AREA_KEYWORDS):
            return True

        for ent in self.area.entities.get(BINARY_SENSOR_DOMAIN, []):
            if not isinstance(ent, dict):
                continue
            ent_id = str(ent.get(ATTR_ENTITY_ID, "")).lower()
            st = self.hass.states.get(ent_id) if ent_id else None
            dev_cls = ent.get(ATTR_DEVICE_CLASS) or (
                st.attributes.get(ATTR_DEVICE_CLASS) if st is not None else None
            )
            if dev_cls == BinarySensorDeviceClass.GARAGE_DOOR:
                return True
            if dev_cls == BinarySensorDeviceClass.DOOR and any(
                kw in ent_id
                for kw in ("front", "entry", "foyer", "main", "mudroom", "garage")
            ):
                return True
        return False

    def _is_dark_for_arrival(self) -> bool:
        """Return True if it is within 1h before sunset, nighttime, or the room is dark enough to need arrival lighting."""
        if self._is_within_pre_sunset_or_night():
            return True
        sun_state = self.hass.states.get("sun.sun")
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        dark_lux_floor = float(
            getattr(self.area, "dark_lux_floor", None)
            or adv_conf.get(CONF_DARK_LUX_FLOOR)
            or self.area.config.get(CONF_DARK_LUX_FLOOR, DEFAULT_DARK_LUX_FLOOR)
        )
        val = self.area.get_effective_illuminance()
        if val is not None:
            return float(val) <= dark_lux_floor
        return sun_state is None

    def _is_interior_vacant(self) -> bool:
        """Return True if all interior areas are currently clear."""
        interior_state = self.hass.states.get(
            "sensor.simply_magic_areas_state_interior"
        )
        if interior_state is not None:
            return interior_state.state == AreaState.AREA_STATE_CLEAR

        occupied_states = {
            AreaState.AREA_STATE_OCCUPIED,
            AreaState.AREA_STATE_BRIGHT,
            AreaState.AREA_STATE_SLEEP,
            AreaState.AREA_STATE_ACCENTED,
            AreaState.AREA_STATE_EXTENDED,
        }
        for entry_data in self.hass.data.get(MODULE_DATA, {}).values():
            if not isinstance(entry_data, dict):
                continue
            other_area = entry_data.get(DATA_AREA_OBJECT)
            if (
                other_area is not None
                and not other_area.is_meta()
                and not other_area.is_exterior()
                and not other_area.is_bedroom_or_ensuite()
                and getattr(other_area, "state", None) in occupied_states
            ):
                return False
        return True

    def _get_arrival_prewarm_timeout(self) -> float:
        """Return the arrival pre-warm timeout in seconds."""
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        val = adv_conf.get(
            CONF_ARRIVAL_PREWARM_TIMEOUT,
            self.area.config.get(
                CONF_ARRIVAL_PREWARM_TIMEOUT, DEFAULT_ARRIVAL_PREWARM_TIMEOUT
            ),
        )
        try:
            return float(val)
        except (ValueError, TypeError):
            return float(DEFAULT_ARRIVAL_PREWARM_TIMEOUT)

    def _trigger_arrival_prewarm(self, reason: str) -> None:
        """Pre-warm interior entry/front-room lights when a resident arrives or approaches home at night."""
        if not self._is_entry_area() or not self._is_dark_for_arrival():
            return
        if (
            self.area.state == AreaState.AREA_STATE_MANUAL
            or not self.area.is_control_enabled(ControlType.System)
        ):
            return
        if not self._is_exterior_arrival_trigger_enabled():
            return

        if self._arrival_prewarm_timer_cb is not None:
            self._arrival_prewarm_timer_cb()
            self._arrival_prewarm_timer_cb = None

        timeout = self._get_arrival_prewarm_timeout()
        now_ts = datetime.now(UTC).timestamp()
        self._arrival_prewarm_ts = now_ts + timeout
        self._arrival_prewarm_reason = reason
        self._attr_extra_state_attributes[ATTR_ARRIVAL_PREWARM_ACTIVE] = True
        self._attr_extra_state_attributes[ATTR_ARRIVAL_PREWARM_TS] = (
            self._arrival_prewarm_ts
        )
        self._attr_extra_state_attributes[ATTR_ARRIVAL_PREWARM_REASON] = reason

        self._arrival_prewarm_timer_cb = async_call_later(
            self.hass, timeout, self._arrival_prewarm_expired
        )

        self._reset_control()
        active_profile = getattr(
            self.area, "lighting_profile", LightingProfile.STANDARD
        )
        conf = self._get_profile_config_for(active_profile, dim_only=True)
        if conf is not None:
            _LOGGER.info(
                "%s: Pre-warming entry lights for resident arrival (%s)",
                self.name,
                reason,
            )
            self._turn_on_light(conf, force=True, allow_sensorless=True)
        self.schedule_update_ha_state()

    def _clear_arrival_prewarm(self) -> None:
        """Cancel arrival pre-warm timer and clean up state attributes."""
        if self._arrival_prewarm_timer_cb is not None:
            self._arrival_prewarm_timer_cb()
            self._arrival_prewarm_timer_cb = None
        self._arrival_prewarm_ts = None
        self._arrival_prewarm_reason = None
        self._attr_extra_state_attributes.pop(ATTR_ARRIVAL_PREWARM_ACTIVE, None)
        self._attr_extra_state_attributes.pop(ATTR_ARRIVAL_PREWARM_TS, None)
        self._attr_extra_state_attributes.pop(ATTR_ARRIVAL_PREWARM_REASON, None)

    @callback
    def _arrival_prewarm_expired(self, _now: datetime | None = None) -> None:
        """Handle expiration of the arrival pre-warm window if no occupancy followed."""
        self._arrival_prewarm_timer_cb = None
        self._clear_arrival_prewarm()
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            self.schedule_update_ha_state()
            return
        if self.area.state == AreaState.AREA_STATE_CLEAR:
            self._turn_off_light(force=True, allow_sensorless=True)
        self.schedule_update_ha_state()

    def _is_all_away_sweep_enabled(self) -> bool:
        """Return True if all-away departure light sweep is enabled."""
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        return bool(
            adv_conf.get(
                CONF_ALL_AWAY_SWEEP,
                self.area.config.get(CONF_ALL_AWAY_SWEEP, DEFAULT_ALL_AWAY_SWEEP),
            )
        )

    def _are_all_persons_away(self) -> bool:
        """Return True if at least one person entity exists and all valid person entities are away."""
        person_states = self.hass.states.async_all("person")
        valid_states = [
            st for st in person_states if st.state not in INVALID_STATES
        ]
        return bool(valid_states) and all(
            st.state != STATE_HOME for st in valid_states
        )

    def _handle_all_away_departure(self) -> None:
        """Sweep forgotten lights off and clear manual overrides when all residents leave home."""
        if self.is_exterior or not self._is_all_away_sweep_enabled():
            return
        if (
            self.area.state == AreaState.AREA_STATE_MANUAL
            or not self.area.is_control_enabled(ControlType.System)
        ):
            return
        self._clear_arrival_prewarm()
        self._cancel_sleep_wakeup_timer()
        self._reset_control()
        if (
            self.area.state == AreaState.AREA_STATE_CLEAR
            or not self._has_presence_sensors()
        ) and (self.is_on or self._has_any_working_light_on()):
            _LOGGER.info(
                "%s: All residents away; sweeping forgotten lights off",
                self.name,
            )
            self._turn_off_light(force=True, allow_sensorless=True)

    def _is_living_area(self) -> bool:
        """Return True if this room is a daytime/living area eligible for sustained sleep wake-up."""
        if self.is_exterior or self.area.is_meta():
            return False
        slug = (getattr(self.area, "slug", "") or "").lower()
        name = (getattr(self.area, "name", "") or "").lower().replace(" ", "_")
        return any(kw in f"{slug} {name}" for kw in LIVING_AREA_KEYWORDS)

    def _get_sleep_wakeup_delay(self) -> float:
        """Return the sustained-occupancy delay in seconds before boosting sleep brightness in living areas."""
        adv_conf = self.area.feature_config(CONF_FEATURE_ADVANCED_LIGHT_GROUPS)
        val = adv_conf.get(
            CONF_SLEEP_WAKEUP_DELAY,
            self.area.config.get(
                CONF_SLEEP_WAKEUP_DELAY, DEFAULT_SLEEP_WAKEUP_DELAY
            ),
        )
        try:
            return float(val)
        except (ValueError, TypeError):
            return float(DEFAULT_SLEEP_WAKEUP_DELAY)

    def _cancel_sleep_wakeup_timer(self) -> None:
        """Cancel any active sleep wake-up timer and reset boost flag."""
        if self._sleep_wakeup_timer_cb is not None:
            self._sleep_wakeup_timer_cb()
            self._sleep_wakeup_timer_cb = None
        self._sleep_wakeup_boost_active = False
        self._attr_extra_state_attributes.pop(ATTR_SLEEP_WAKEUP_BOOST, None)

    def _schedule_sleep_wakeup_if_needed(self) -> None:
        """Schedule a sustained-activity brightness boost when a living area is occupied during sleep mode."""
        if not self._is_living_area():
            return
        active_profile = getattr(
            self.area, "lighting_profile", LightingProfile.STANDARD
        )
        if (
            active_profile not in (LightingProfile.SLEEP, AreaState.AREA_STATE_SLEEP)
            or self.area.state != AreaState.AREA_STATE_OCCUPIED
        ):
            self._cancel_sleep_wakeup_timer()
            return
        delay = self._get_sleep_wakeup_delay()
        if delay <= 0:
            return
        if (
            self._sleep_wakeup_timer_cb is None
            and not self._sleep_wakeup_boost_active
        ):
            self._sleep_wakeup_timer_cb = async_call_later(
                self.hass, delay, self._sleep_wakeup_timer_expired
            )

    @callback
    def _sleep_wakeup_timer_expired(self, _now: datetime | None = None) -> None:
        """Promote living area brightness from sleep dim to standard when occupied continuously."""
        self._sleep_wakeup_timer_cb = None
        if not self._is_living_area():
            return
        if (
            self.area.state != AreaState.AREA_STATE_OCCUPIED
            or not self.area.is_control_enabled(ControlType.System)
            or not self._is_controlled_by_this_entity()
        ):
            return
        active_profile = getattr(
            self.area, "lighting_profile", LightingProfile.STANDARD
        )
        if active_profile not in (
            LightingProfile.SLEEP,
            AreaState.AREA_STATE_SLEEP,
        ):
            return
        occ_conf = self._get_profile_config_for(
            LightingProfile.STANDARD, dim_only=True
        )
        if occ_conf is not None:
            self._sleep_wakeup_boost_active = True
            self._attr_extra_state_attributes[ATTR_SLEEP_WAKEUP_BOOST] = True
            _LOGGER.info(
                "%s: Sustained occupancy in living area during sleep mode; disabling sleep mode and boosting lights to %s%%",
                self.name,
                occ_conf.dim_level,
            )
            profile_sensor = getattr(self.area, "_lighting_profile_sensor", None)
            if callable(getattr(profile_sensor, "disable_morning_sleep", None)):
                profile_sensor.disable_morning_sleep()
            for entry_data in self.hass.data.get(MODULE_DATA, {}).values():
                if not isinstance(entry_data, dict):
                    continue
                other_area = entry_data.get(DATA_AREA_OBJECT)
                if other_area is not None and (
                    other_area.is_main_house_area()
                    or (
                        other_area.is_meta()
                        and not other_area.is_bedroom_meta()
                        and not other_area.is_exterior()
                    )
                ):
                    other_ps = getattr(other_area, "_lighting_profile_sensor", None)
                    if callable(getattr(other_ps, "disable_morning_sleep", None)):
                        other_ps.disable_morning_sleep()
            self._turn_on_light(occ_conf, force=True, dim_only=True)
            self.schedule_update_ha_state()

    @callback
    def _camera_state_change(self, event: Event[EventStateChangedData]) -> None:
        """Handle camera state changes or attribute updates for motion/person/BlueIris trigger detection."""
        if not self.is_exterior:
            return
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            return
        new_state = event.data.get("new_state")
        if new_state is None:
            return
        old_state = event.data.get("old_state")

        # 1. Standard camera motion states (exclude 'streaming' so 24/7 Nest token refreshes never fake motion)
        motion_states = ("recording", "motion", STATE_ON)
        entered_motion_state = new_state.state in motion_states and (
            old_state is None or old_state.state not in motion_states
        )
        entered_motion_attr = (
            new_state.attributes.get("motion_detected") is True
            and (
                old_state is None
                or old_state.attributes.get("motion_detected") is not True
            )
        ) or (
            new_state.attributes.get("person_detected") is True
            and (
                old_state is None
                or old_state.attributes.get("person_detected") is not True
            )
        )

        # 2. BlueIris camera trigger / alert counter increment detection (BlueIris cameras stay 'idle')
        blueiris_triggered = False
        if old_state is not None:
            for bi_attr in ("Triggers #", "Alerts #"):
                new_val = new_state.attributes.get(bi_attr)
                old_val = old_state.attributes.get(bi_attr)
                if new_val is not None and old_val is not None:
                    with suppress(ValueError, TypeError):
                        if float(new_val) > float(old_val):
                            blueiris_triggered = True
                            break

        is_motion = entered_motion_state or entered_motion_attr or blueiris_triggered

        if is_motion:
            if not self._is_exterior_dark():
                _LOGGER.debug(
                    "%s: Camera %s detected motion during daytime; exterior lighting suppressed",
                    self.name,
                    event.data.get("entity_id"),
                )
                return
            _LOGGER.info(
                "%s: Camera %s detected motion at night, restarting exterior lighting clock",
                self.name,
                event.data.get("entity_id"),
            )
            self._trigger_exterior_lighting(reason="motion")

    @callback
    def _handle_global_state_change(self, event: Event[EventStateChangedData]) -> None:
        """Handle global state changed events for person, proximity, exterior arrival, and camera entities."""
        if (
            not self.area.is_control_enabled(ControlType.System)
            or self.area.state == AreaState.AREA_STATE_MANUAL
        ):
            return
        entity_id = event.data.get("entity_id", "")
        if entity_id.startswith(("person.", "device_tracker.")):
            self._person_state_change(event)
            return
        if entity_id.startswith("proximity."):
            self._proximity_state_change(event)
            return
        if (
            not self.is_exterior
            and entity_id.startswith(f"{LIGHT_DOMAIN}.")
            and entity_id != self.entity_id
        ):
            new_state = event.data.get("new_state")
            old_state = event.data.get("old_state")
            if (
                new_state is not None
                and new_state.attributes.get(ATTR_EXTERIOR_LIGHTING_ACTIVE) is True
                and (
                    old_state is None
                    or old_state.attributes.get(ATTR_EXTERIOR_LIGHTING_ACTIVE)
                    is not True
                )
                and new_state.attributes.get(ATTR_EXTERIOR_TRIGGER_REASON)
                in ("arrival", "motion")
                and self._is_entry_area()
                and self._is_interior_vacant()
            ):
                self._trigger_arrival_prewarm(reason="exterior_arrival")
            return
        if not self.is_exterior:
            return
        if entity_id.startswith("camera."):
            cam_entities = (
                self.area.get_camera_entities()
                if hasattr(self.area, "get_camera_entities")
                else [
                    e[ATTR_ENTITY_ID]
                    for e in self.area.entities.get(CAMERA_DOMAIN, [])
                ]
            )
            if entity_id in cam_entities:
                self._camera_state_change(event)

    async def async_will_remove_from_hass(self) -> None:
        """Clean up timers when removed from hass."""
        if getattr(self.area, "_light_group", None) is self:
            self.area._light_group = None  # type: ignore[attr-defined]
        self.stop_all_active_control()
        await super().async_will_remove_from_hass()
