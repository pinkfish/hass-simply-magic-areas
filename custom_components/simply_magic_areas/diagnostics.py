"""Diagnostics support for Simply Magic Areas."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .base.magic import MagicArea
from .const import DATA_AREA_OBJECT, MODULE_DATA
from .health import audit_area_health


def _build_area_diagnostics(hass: HomeAssistant, area: MagicArea) -> dict[str, Any]:
    """Build a complete JSON-serializable diagnostic snapshot for a MagicArea."""
    state_sensor = getattr(area, "_state_sensor", None)
    profile_sensor = getattr(area, "_lighting_profile_sensor", None)
    light_group = getattr(area, "_light_group", None)
    fan_group = getattr(area, "_fan_group", None)

    sensor_details: list[dict[str, Any]] = []
    if state_sensor is not None:
        for sid in getattr(state_sensor, "_sensors", []):
            st = hass.states.get(sid)
            sensor_details.append(
                {
                    "entity_id": sid,
                    "state": st.state if st is not None else None,
                    "last_changed": (
                        st.last_changed.isoformat()
                        if st is not None and getattr(st, "last_changed", None)
                        else None
                    ),
                    "device_class": (
                        st.attributes.get("device_class") if st is not None else None
                    ),
                }
            )

    profile_debug: dict[str, Any] = {}
    if profile_sensor is not None:
        profile_debug = {
            "lighting_profile": str(getattr(area, "lighting_profile", "standard")),
            "profile_reason": getattr(profile_sensor, "_last_profile_reason", None),
            "manual_sleep_mode": bool(
                getattr(profile_sensor, "_manual_sleep_mode", False)
            ),
            "auto_sleep_latched": bool(
                getattr(profile_sensor, "_auto_sleep_latched", False)
            ),
            "was_nighttime_when_sleep_active": bool(
                getattr(profile_sensor, "_was_nighttime_when_sleep_active", False)
            ),
            "morning_wakeup_disabled_sleep": bool(
                getattr(profile_sensor, "_morning_wakeup_disabled_sleep", False)
            ),
            "is_bedroom_area": profile_sensor._is_bedroom_area(),
            "is_after_10pm_nighttime": profile_sensor._is_after_10pm_nighttime(),
            "historical_daylight_lux": getattr(
                profile_sensor, "_historical_daylight_lux", None
            ),
            "is_windowless": getattr(profile_sensor, "_is_windowless", False),
        }

    light_debug: dict[str, Any] = {}
    if light_group is not None:
        light_debug = {
            "entity_id": getattr(light_group, "entity_id", None),
            "is_on": getattr(light_group, "_attr_is_on", None),
            "manual_control": bool(getattr(light_group, "_manual_control", False)),
            "manual_brightness_override": bool(
                getattr(light_group, "_manual_brightness_override", False)
            ),
            "expected_state": getattr(light_group, "_expected_state", None),
            "expected_brightness": getattr(light_group, "_expected_brightness", None),
            "member_lights": list(getattr(light_group, "_entity_ids", [])),
        }

    fan_debug: dict[str, Any] = {}
    if fan_group is not None:
        fan_debug = {
            "entity_id": getattr(fan_group, "entity_id", None),
            "is_on": getattr(fan_group, "_attr_is_on", None),
            "manual_control": bool(getattr(fan_group, "_manual_control", False)),
            "member_fans": list(getattr(fan_group, "_entity_ids", [])),
        }

    health_issues = audit_area_health(hass, area)

    return {
        "area": {
            "id": area.id,
            "slug": area.slug,
            "name": area.name,
            "is_meta": area.is_meta(),
            "is_exterior": area.is_exterior(),
            "state": str(getattr(area, "state", "clear")),
            "lighting_profile": str(getattr(area, "lighting_profile", "standard")),
            "system_control_enabled": getattr(area, "system_control_enabled", True),
            "sleep_mode_enabled": getattr(area, "sleep_mode_enabled", False),
            "config": dict(getattr(area, "config", {})),
        },
        "state_sensor": {
            "entity_id": getattr(state_sensor, "entity_id", None),
            "state_reason": getattr(state_sensor, "_last_state_reason", None),
            "active_sensors": (
                state_sensor._attr_extra_state_attributes.get("active_sensors", [])
                if state_sensor is not None
                else []
            ),
            "ignored_stuck_sensors": (
                list(getattr(state_sensor, "_ignored_stuck_sensors", []))
                if state_sensor is not None
                else []
            ),
            "filtered_fan_sensors": (
                list(getattr(state_sensor, "_filtered_fan_sensors", []))
                if state_sensor is not None
                else []
            ),
            "wasp_in_box_active": bool(
                getattr(state_sensor, "_wasp_in_box_latched", False)
            ),
            "presence_sensors": sensor_details,
        },
        "lighting_profile_sensor": profile_debug,
        "light_group": light_debug,
        "fan_group": fan_debug,
        "health_issues": health_issues,
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a Simply Magic Areas config entry."""
    area_data = hass.data.get(MODULE_DATA, {}).get(entry.entry_id)
    area: MagicArea | None = (
        area_data.get(DATA_AREA_OBJECT) if isinstance(area_data, dict) else None
    )
    if area is None:
        return {"error": "Area not loaded", "entry_id": entry.entry_id}
    return _build_area_diagnostics(hass, area)


async def async_get_device_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry, device: dr.DeviceEntry
) -> dict[str, Any]:
    """Return diagnostics for a Simply Magic Areas device."""
    return await async_get_config_entry_diagnostics(hass, entry)
