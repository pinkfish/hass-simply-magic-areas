"""Device health auditing, Z-Wave diagnostics, and Home Assistant Repairs for Simply Magic Areas."""

from __future__ import annotations

import logging
import re
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN
from homeassistant.components.button import SERVICE_PRESS
from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
)
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_ENTITY_ID,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    device_registry as dr,
)
from homeassistant.helpers import (
    entity_registry as er,
)
from homeassistant.helpers import (
    issue_registry as ir,
)
from homeassistant.util import dt as dt_util

from .base.magic import MagicArea
from .const import (
    DATA_AREA_OBJECT,
    DOMAIN,
    INVALID_STATES,
    META_AREA_BEDROOMS,
    META_AREA_EXTERIOR,
    META_AREA_GLOBAL,
    META_AREA_INTERIOR,
    MODULE_DATA,
)
from .util import call_service_non_blocking

_LOGGER = logging.getLogger(__name__)

LOW_BATTERY_THRESHOLD_PCT = 10.0
OFFLINE_LAST_SEEN_HOURS = 48.0
UNAVAILABLE_ISSUE_HOURS = 1.0
MMWAVE_STUCK_HOURS = 2.0
ESPHOME_RELOAD_COOLDOWN_SECONDS = 900.0  # 15 minutes
ESPHOME_RESTART_COOLDOWN_SECONDS = 1800.0  # 30 minutes

ISSUE_DEAD_OR_OFFLINE_DEVICE = "device_offline_or_dead"
ISSUE_LOW_OR_DEAD_BATTERY = "device_low_or_dead_battery"
ISSUE_STUCK_MOTION_SENSOR = "device_stuck_motion_sensor"


def extract_esphome_config_entry_id(
    hass: HomeAssistant, device_entry: dr.DeviceEntry | None
) -> str | None:
    """Return the ESPHome ConfigEntry ID for a device if it belongs to the esphome integration."""
    if device_entry is None:
        return None
    for entry_id in getattr(device_entry, "config_entries", set()) or set():
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is not None and entry.domain == "esphome":
            return entry.entry_id
    return None


def _is_mmwave_entity_or_device(
    entity_id: str, device_entry: dr.DeviceEntry | None
) -> bool:
    """Return True if an entity or its parent device is an ESPHome / mmWave / LD2410 / radar sensor."""
    tokens = [entity_id.lower()]
    if device_entry is not None:
        for attr in ("name", "name_by_user", "model", "manufacturer"):
            val = getattr(device_entry, attr, None)
            if val:
                tokens.append(str(val).lower())
    joined = " ".join(tokens)
    return any(
        kw in joined
        for kw in ("mmwave", "radar", "ld2410", "ld2450", "ld2420", "presence", "esphome")
    )


def _is_safe_restart_button(entity_id: str) -> bool:
    """Return True if entity_id is a safe restart/reboot button (never factory_reset or safe_mode)."""
    lower = entity_id.lower()
    if not lower.startswith(f"{BUTTON_DOMAIN}."):
        return False
    if any(
        danger in lower
        for danger in ("factory", "reset_all", "safe_mode", "clear_config", "erase")
    ):
        return False
    return any(
        kw in lower
        for kw in ("restart", "reboot", "restart_ld2410", "restart_radar")
    )


def extract_zwave_node_id(device_entry: dr.DeviceEntry | None) -> int | None:
    """Extract the Z-Wave Node ID from a Home Assistant DeviceEntry if it is a Z-Wave JS device."""
    if device_entry is None:
        return None
    for domain, ident in getattr(device_entry, "identifiers", set()) or set():
        if domain == "zwave_js":
            # Identifiers look like "3223375944-86" or "3223375944-86-12:513:9"
            parts = str(ident).split("-")
            if len(parts) >= 2:
                with suppress(ValueError):
                    return int(parts[1])
    return None


def _get_device_siblings(
    hass: HomeAssistant,
    entity_id: str,
    ent_reg: er.EntityRegistry | None = None,
) -> tuple[str | None, list[str]]:
    """Return (device_id, sibling_entity_ids) for an entity."""
    siblings: list[str] = []
    device_id: str | None = None
    if ent_reg is not None:
        with suppress(Exception):
            entry = ent_reg.async_get(entity_id)
            if entry is not None and entry.device_id:
                device_id = entry.device_id
                for dev_entry in er.async_entries_for_device(
                    ent_reg, device_id, include_disabled_entities=False
                ):
                    if dev_entry.entity_id not in siblings:
                        siblings.append(dev_entry.entity_id)

    obj_id = entity_id.split(".", 1)[-1]
    m = re.match(
        r"^(?P<base>.+?)_(?:motion_detection|sensor_state_motion|motion|occupancy|presence)(?P<suffix>_\d+)?$",
        obj_id,
    )
    if m:
        base = m.group("base")
        suffix = m.group("suffix") or ""
        for cid in (
            f"{SENSOR_DOMAIN}.{base}_battery_level{suffix}",
            f"{SENSOR_DOMAIN}.{base}_battery{suffix}",
            f"{BINARY_SENSOR_DOMAIN}.{base}_replace_battery_now{suffix}",
            f"{BINARY_SENSOR_DOMAIN}.{base}_low_battery_level{suffix}",
            f"{BINARY_SENSOR_DOMAIN}.{base}_low_battery{suffix}",
            f"{SENSOR_DOMAIN}.{base}_node_status{suffix}",
            f"{SENSOR_DOMAIN}.{base}_last_seen{suffix}",
            f"{BUTTON_DOMAIN}.{base}_idle_home_security_motion_sensor_status{suffix}",
            f"{BUTTON_DOMAIN}.{base}_ping{suffix}",
        ):
            if cid not in siblings and hass.states.get(cid) is not None:
                siblings.append(cid)

    if entity_id not in siblings:
        siblings.insert(0, entity_id)
    return device_id, siblings


def audit_area_health(hass: HomeAssistant, area: MagicArea) -> list[dict[str, Any]]:
    """Audit all devices/entities in an area for missing/dead Z-Wave nodes, dead/low batteries, unavailable entities, and stuck sensors."""
    if area.is_meta():
        return []

    ent_reg: er.EntityRegistry | None = None
    dev_reg: dr.DeviceRegistry | None = None
    with suppress(Exception):
        ent_reg = er.async_get(hass)
        dev_reg = dr.async_get(hass)

    now = datetime.now(UTC)
    issues: list[dict[str, Any]] = []
    seen_issue_keys: set[tuple[str, str]] = set()

    # Collect all monitored entity IDs in this area
    monitored_entity_ids: list[str] = []
    state_sensor = getattr(area, "_state_sensor", None)
    if state_sensor is not None:
        for sid in getattr(state_sensor, "_sensors", []):
            if sid not in monitored_entity_ids:
                monitored_entity_ids.append(sid)

    if isinstance(getattr(area, "entities", None), dict):
        for comp, ents in area.entities.items():
            if comp.startswith(DOMAIN) or not isinstance(ents, list):
                continue
            for ent in ents:
                eid = ent.get(ATTR_ENTITY_ID) if isinstance(ent, dict) else None
                if eid and eid not in monitored_entity_ids:
                    monitored_entity_ids.append(eid)

    # Track stuck sensors reported by AreaStateSensor
    stuck_by_entity: dict[str, str] = {}
    if state_sensor is not None:
        for entry_str in getattr(state_sensor, "_ignored_stuck_sensors", []) or []:
            if " (" in entry_str and entry_str.endswith(")"):
                eid_part, reason_part = entry_str.rsplit(" (", 1)
                stuck_by_entity[eid_part] = reason_part[:-1]

    def _add_issue(
        issue_type: str,
        entity_id: str,
        device_id: str | None,
        reason: str,
        recommended_action: str,
        extra: dict[str, Any] | None = None,
    ) -> None:
        dedup_key = (issue_type, device_id or entity_id)
        if dedup_key in seen_issue_keys:
            return
        seen_issue_keys.add(dedup_key)

        dev_entry = (
            dev_reg.async_get(device_id)
            if dev_reg is not None and device_id is not None
            else None
        )
        zwave_node_id = extract_zwave_node_id(dev_entry)
        device_name = (
            (dev_entry.name_by_user or dev_entry.name)
            if dev_entry is not None
            else entity_id
        )
        manufacturer = getattr(dev_entry, "manufacturer", None) if dev_entry else None
        model = getattr(dev_entry, "model", None) if dev_entry else None

        record: dict[str, Any] = {
            "area": area.name,
            "area_slug": area.slug,
            "issue_type": issue_type,
            "entity_id": entity_id,
            "device_id": device_id,
            "device_name": device_name,
            "zwave_node_id": zwave_node_id,
            "manufacturer": manufacturer,
            "model": model,
            "reason": reason,
            "recommended_action": recommended_action,
        }
        if extra:
            record.update(extra)
        issues.append(record)

    for entity_id in monitored_entity_ids:
        st = hass.states.get(entity_id)
        device_id, siblings = _get_device_siblings(hass, entity_id, ent_reg)
        dev_entry = (
            dev_reg.async_get(device_id)
            if dev_reg is not None and device_id is not None
            else None
        )
        esphome_entry_id = extract_esphome_config_entry_id(hass, dev_entry)
        is_esphome_mmwave = esphome_entry_id is not None or _is_mmwave_entity_or_device(
            entity_id, dev_entry
        )

        # Collect sibling device health entities (battery, node_status, last_seen, recovery buttons)
        battery_pct: float | None = None
        last_seen_iso: str | None = None
        node_status: str | None = None
        ping_button_id: str | None = None
        idle_button_id: str | None = None
        restart_button_id: str | None = None

        for sib_id in siblings:
            sib_st = hass.states.get(sib_id)
            sib_lower = sib_id.lower()
            if sib_id.startswith(f"{BUTTON_DOMAIN}."):
                if "idle_home_security_motion_sensor_status" in sib_lower:
                    idle_button_id = sib_id
                elif sib_lower.endswith("_ping") or "_ping_" in sib_lower:
                    ping_button_id = sib_id
                elif _is_safe_restart_button(sib_id) and (
                    restart_button_id is None
                    or any(
                        kw in sib_lower
                        for kw in ("ld2410", "ld2450", "radar", "mmwave")
                    )
                ):
                    restart_button_id = sib_id
                continue
            if sib_st is None or sib_st.state in INVALID_STATES:
                continue

            sib_dc = sib_st.attributes.get(ATTR_DEVICE_CLASS)
            if sib_id.startswith(f"{SENSOR_DOMAIN}.") and (
                sib_dc == SensorDeviceClass.BATTERY
                or "_battery_level" in sib_lower
                or sib_lower.endswith("_battery")
            ):
                with suppress(ValueError, TypeError):
                    battery_pct = float(sib_st.state)
            elif (
                sib_id.startswith(f"{BINARY_SENSOR_DOMAIN}.")
                and "replace_battery" in sib_lower
                and sib_st.state == STATE_ON
            ):
                _add_issue(
                    ISSUE_LOW_OR_DEAD_BATTERY,
                    entity_id,
                    device_id,
                    f"Device reports replace_battery_now=on ({sib_id})",
                    "Replace the device's batteries.",
                    {"battery_level": battery_pct},
                )
            elif sib_id.startswith(f"{SENSOR_DOMAIN}.") and "node_status" in sib_lower:
                node_status = str(sib_st.state).lower()
            elif sib_id.startswith(f"{SENSOR_DOMAIN}.") and "last_seen" in sib_lower:
                last_seen_iso = str(sib_st.state)

        # 1. Check unavailable/lost entity (including ESPHome mmWave devices lost after HA recovery)
        if st is not None and st.state == STATE_UNAVAILABLE:
            last_changed = getattr(st, "last_changed", None)
            unavail_hours = (
                round((now - last_changed).total_seconds() / 3600.0, 1)
                if isinstance(last_changed, datetime)
                else None
            )
            if (
                esphome_entry_id is not None
                or unavail_hours is None
                or unavail_hours >= UNAVAILABLE_ISSUE_HOURS
            ):
                _add_issue(
                    ISSUE_DEAD_OR_OFFLINE_DEVICE,
                    entity_id,
                    device_id,
                    f"Entity {entity_id} is unavailable",
                    (
                        "Reload the ESPHome device integration or power-cycle the ESPHome mmWave sensor."
                        if esphome_entry_id is not None
                        else "Check power/batteries or ping/re-interview the device in Home Assistant."
                    ),
                    {
                        "unavailable_hours": unavail_hours,
                        "esphome_entry_id": esphome_entry_id,
                        "restart_button": restart_button_id,
                    },
                )

        # 1b. Check frozen/stuck ESPHome mmWave sensor (continuously ON > 2 hours with all lights OFF)
        if (
            is_esphome_mmwave
            and entity_id.startswith(f"{BINARY_SENSOR_DOMAIN}.")
            and st is not None
            and st.state == STATE_ON
            and state_sensor is not None
            and callable(getattr(state_sensor, "_is_any_area_light_on", None))
            and not state_sensor._is_any_area_light_on()
        ):
            last_changed = getattr(st, "last_changed", None)
            if isinstance(last_changed, datetime):
                stuck_hours = (now - last_changed).total_seconds() / 3600.0
                if stuck_hours >= MMWAVE_STUCK_HOURS:
                    _add_issue(
                        ISSUE_STUCK_MOTION_SENSOR,
                        entity_id,
                        device_id,
                        f"ESPHome mmWave sensor stuck ON for {stuck_hours:.1f} hours with all room lights OFF",
                        "Restart the ESPHome mmWave radar module or run simply_magic_areas.heal_stuck_sensors.",
                        {
                            "stuck_reason": "esphome_mmwave_stuck_on",
                            "stuck_hours": round(stuck_hours, 1),
                            "esphome_entry_id": esphome_entry_id,
                            "restart_button": restart_button_id,
                        },
                    )

        if battery_pct is not None and battery_pct <= LOW_BATTERY_THRESHOLD_PCT:
            _add_issue(
                ISSUE_LOW_OR_DEAD_BATTERY,
                entity_id,
                device_id,
                f"Battery critically low or dead ({battery_pct:.0f}%)",
                "Replace the device's batteries immediately.",
                {"battery_level": battery_pct, "last_seen": last_seen_iso},
            )

        if node_status == "dead":
            _add_issue(
                ISSUE_DEAD_OR_OFFLINE_DEVICE,
                entity_id,
                device_id,
                "Z-Wave node status is dead",
                "Check power/breaker or run simply_magic_areas.heal_stuck_sensors to ping the node.",
                {
                    "node_status": node_status,
                    "last_seen": last_seen_iso,
                    "ping_button": ping_button_id,
                },
            )

        if last_seen_iso is not None:
            last_seen_dt = dt_util.parse_datetime(last_seen_iso)
            if last_seen_dt is not None:
                hours_unseen = (now - dt_util.as_utc(last_seen_dt)).total_seconds() / 3600.0
                if hours_unseen >= OFFLINE_LAST_SEEN_HOURS:
                    _add_issue(
                        ISSUE_DEAD_OR_OFFLINE_DEVICE,
                        entity_id,
                        device_id,
                        f"Device has not checked in for {hours_unseen / 24.0:.1f} days (last_seen: {last_seen_iso})",
                        "Device is likely dead-battery or out of Z-Wave/Zigbee range. Replace battery or wake/re-interview device.",
                        {
                            "battery_level": battery_pct,
                            "last_seen": last_seen_iso,
                            "hours_unseen": round(hours_unseen, 1),
                            "ping_button": ping_button_id,
                        },
                    )

        # 3. Check stuck sensor flagged by AreaStateSensor
        if entity_id in stuck_by_entity:
            _add_issue(
                ISSUE_STUCK_MOTION_SENSOR,
                entity_id,
                device_id,
                f"Sensor ignored as stuck ({stuck_by_entity[entity_id]})",
                "Check battery/placement or press the Z-Wave Idle Motion Reset button.",
                {
                    "stuck_reason": stuck_by_entity[entity_id],
                    "battery_level": battery_pct,
                    "last_seen": last_seen_iso,
                    "idle_button": idle_button_id,
                },
            )

    return issues


def sync_area_repair_issues(
    hass: HomeAssistant, area: MagicArea, issues: list[dict[str, Any]]
) -> None:
    """Create or clear Home Assistant Repairs issues for unhealthy devices in an area."""
    if area.is_meta():
        return

    active_issue_ids: set[str] = set()
    tracked_map: dict[str, set[str]] = hass.data.setdefault(
        "simply_magic_areas_repair_issues", {}
    )
    prev_issue_ids: set[str] = tracked_map.get(area.slug, set())

    for issue in issues:
        key_suffix = re.sub(
            r"[^a-z0-9_]+",
            "_",
            str(issue.get("device_id") or issue.get("entity_id") or "unknown").lower(),
        )
        issue_id = f"{area.slug}_{issue['issue_type']}_{key_suffix}"
        active_issue_ids.add(issue_id)

        zwave_str = (
            f" (Z-Wave Node {issue['zwave_node_id']})"
            if issue.get("zwave_node_id") is not None
            else ""
        )
        model_str = (
            f" [{issue.get('manufacturer', '')} {issue.get('model', '')}]".strip()
            if issue.get("manufacturer") or issue.get("model")
            else ""
        )
        with suppress(Exception):
            ir.async_create_issue(
                hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=issue["issue_type"],
                translation_placeholders={
                    "area": str(area.name),
                    "device": f"{issue['device_name']}{zwave_str}{' ' + model_str if model_str else ''}",
                    "entity_id": str(issue["entity_id"]),
                    "reason": str(issue["reason"]),
                    "recommended_action": str(issue["recommended_action"]),
                },
            )

    # Clear resolved repair issues for this area
    for stale_id in prev_issue_ids - active_issue_ids:
        with suppress(Exception):
            ir.async_delete_issue(hass, DOMAIN, stale_id)

    tracked_map[area.slug] = active_issue_ids


def _format_issue_summary(issue: dict[str, Any], include_area: bool = False) -> str:
    """Format a concise human-readable summary string for an unhealthy device issue."""
    node_str = (
        f" (Node {issue['zwave_node_id']})"
        if issue.get("zwave_node_id") is not None
        else ""
    )
    prefix = f"[{issue['area']}] " if include_area and issue.get("area") else ""
    return f"{prefix}{issue['device_name']}{node_str}: {issue['reason']}"


def _auto_ping_dead_zwave_nodes(
    hass: HomeAssistant, issues: list[dict[str, Any]]
) -> list[str]:
    """Auto-ping dead mains-powered Z-Wave nodes (rate-limited to once per 30 min per button)."""
    now_ts = datetime.now(UTC).timestamp()
    ping_ts_map: dict[str, float] = hass.data.setdefault(
        "simply_magic_areas_dead_node_ping_ts", {}
    )
    pinged: list[str] = []
    for issue in issues:
        ping_btn = issue.get("ping_button")
        if (
            not ping_btn
            or issue.get("node_status") != "dead"
            or issue.get("battery_level") is not None
        ):
            continue
        if now_ts - ping_ts_map.get(ping_btn, 0.0) < 1800.0:
            continue
        ping_ts_map[ping_btn] = now_ts
        pinged.append(ping_btn)
        _LOGGER.info(
            "Auto-pinging dead mains-powered Z-Wave node via %s (%s)",
            ping_btn,
            issue.get("device_name"),
        )
        call_service_non_blocking(
            hass, BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: ping_btn}
        )
    return pinged


def _auto_recover_esphome_mmwave_devices(
    hass: HomeAssistant,
    issues: list[dict[str, Any]],
    force: bool = False,
) -> tuple[list[str], list[str]]:
    """Auto-recover lost or frozen ESPHome mmWave devices by reloading stalled ESPHome config entries and pressing safe restart buttons."""
    now_ts = datetime.now(UTC).timestamp()
    reload_ts_map: dict[str, float] = hass.data.setdefault(
        "simply_magic_areas_esphome_reload_ts", {}
    )
    restart_ts_map: dict[str, float] = hass.data.setdefault(
        "simply_magic_areas_esphome_restart_ts", {}
    )
    reloaded_entries: list[str] = []
    restarted_buttons: list[str] = []

    for issue in issues:
        # Stage 1: Reload stalled ESPHome ConfigEntry when the device is unavailable
        esphome_entry_id = issue.get("esphome_entry_id")
        if (
            esphome_entry_id
            and issue.get("issue_type") == ISSUE_DEAD_OR_OFFLINE_DEVICE
            and esphome_entry_id not in reloaded_entries
            and (
                force
                or (now_ts - reload_ts_map.get(esphome_entry_id, 0.0))
                >= ESPHOME_RELOAD_COOLDOWN_SECONDS
            )
        ):
            reload_ts_map[esphome_entry_id] = now_ts
            reloaded_entries.append(esphome_entry_id)
            _LOGGER.info(
                "Reloading stalled ESPHome config entry %s for unavailable device %s",
                esphome_entry_id,
                issue.get("device_name"),
            )
            hass.async_create_task(
                hass.config_entries.async_reload(esphome_entry_id)
            )
            continue

        # Stage 2: Press safe restart button when an ESPHome mmWave sensor is online but stuck ON
        restart_btn = issue.get("restart_button")
        if (
            restart_btn
            and issue.get("stuck_reason") == "esphome_mmwave_stuck_on"
            and restart_btn not in restarted_buttons
            and (
                force
                or (now_ts - restart_ts_map.get(restart_btn, 0.0))
                >= ESPHOME_RESTART_COOLDOWN_SECONDS
            )
        ):
            restart_ts_map[restart_btn] = now_ts
            restarted_buttons.append(restart_btn)
            _LOGGER.info(
                "Pressing safe restart button %s for frozen ESPHome mmWave device %s",
                restart_btn,
                issue.get("device_name"),
            )
            call_service_non_blocking(
                hass, BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: restart_btn}
            )

    return reloaded_entries, restarted_buttons


def audit_all_areas_health(
    hass: HomeAssistant,
    area_slug: str | None = None,
    sync_repairs: bool = True,
    auto_ping_dead_mains: bool = False,
    refresh_stuck_rooms: bool = False,
) -> dict[str, Any]:
    """Audit all loaded Simply Magic Areas (or a single area_slug), roll up unhealthy devices to Meta-Areas, and return a structured health report."""
    report_areas: dict[str, list[dict[str, Any]]] = {}
    meta_areas: list[MagicArea] = []
    total_issues = 0
    auto_pinged_buttons: list[str] = []
    reloaded_esphome_entries: list[str] = []
    restarted_esphome_buttons: list[str] = []

    for entry_data in hass.data.get(MODULE_DATA, {}).values():
        if not isinstance(entry_data, dict):
            continue
        area = entry_data.get(DATA_AREA_OBJECT)
        if area is None:
            continue
        if area.is_meta():
            meta_areas.append(area)
            continue
        if area_slug and area.slug != area_slug and area.id != area_slug:
            continue
        area_issues = audit_area_health(hass, area)
        state_sensor = getattr(area, "_state_sensor", None)
        if state_sensor is not None:
            state_sensor._unhealthy_devices = [
                _format_issue_summary(i, include_area=False) for i in area_issues
            ]
            if callable(getattr(state_sensor, "_update_attributes", None)):
                state_sensor._update_attributes()
            if callable(getattr(state_sensor, "_write_or_schedule_ha_state", None)):
                with suppress(Exception):
                    state_sensor._write_or_schedule_ha_state()
            if refresh_stuck_rooms and area_issues and callable(
                getattr(state_sensor, "_trigger_update_state", None)
            ):
                state_sensor._trigger_update_state()
        if sync_repairs:
            sync_area_repair_issues(hass, area, area_issues)
        if auto_ping_dead_mains and area_issues:
            auto_pinged_buttons.extend(_auto_ping_dead_zwave_nodes(hass, area_issues))
            reloaded, restarted = _auto_recover_esphome_mmwave_devices(
                hass, area_issues, force=False
            )
            reloaded_esphome_entries.extend(reloaded)
            restarted_esphome_buttons.extend(restarted)
        if area_issues:
            report_areas[area.slug] = area_issues
            total_issues += len(area_issues)

    # Roll up child rooms' unhealthy devices onto their parent Meta-Areas (Interior, Bedrooms, Exterior, Global)
    if not area_slug:
        for meta in meta_areas:
            meta_state_sensor = getattr(meta, "_state_sensor", None)
            if meta_state_sensor is None:
                continue
            meta_id_lower = str(getattr(meta, "id", "")).lower()
            child_slugs = set(meta.get_child_areas()) if hasattr(meta, "get_child_areas") else set()
            rolled_up: list[str] = []
            for slug, area_issues in report_areas.items():
                include_in_meta = (
                    meta_id_lower == META_AREA_GLOBAL.lower()
                    or slug in child_slugs
                )
                if not include_in_meta and meta_id_lower in (
                    META_AREA_INTERIOR.lower(),
                    META_AREA_BEDROOMS.lower(),
                    META_AREA_EXTERIOR.lower(),
                ):
                    for entry_data in hass.data.get(MODULE_DATA, {}).values():
                        if not isinstance(entry_data, dict):
                            continue
                        child_obj = entry_data.get(DATA_AREA_OBJECT)
                        if child_obj is not None and child_obj.slug == slug:
                            if meta_id_lower == META_AREA_EXTERIOR.lower():
                                include_in_meta = child_obj.is_exterior()
                            elif meta_id_lower == META_AREA_BEDROOMS.lower():
                                include_in_meta = child_obj.is_bedroom_or_ensuite()
                            elif meta_id_lower == META_AREA_INTERIOR.lower():
                                include_in_meta = child_obj.is_main_house_area()
                            break
                if include_in_meta:
                    for issue in area_issues:
                        summary = _format_issue_summary(issue, include_area=True)
                        if summary not in rolled_up:
                            rolled_up.append(summary)
            meta_state_sensor._unhealthy_devices = rolled_up
            if callable(getattr(meta_state_sensor, "_update_attributes", None)):
                meta_state_sensor._update_attributes()
            if callable(getattr(meta_state_sensor, "_write_or_schedule_ha_state", None)):
                with suppress(Exception):
                    meta_state_sensor._write_or_schedule_ha_state()

    result: dict[str, Any] = {
        "total_issues": total_issues,
        "areas_with_issues": len(report_areas),
        "issues_by_area": report_areas,
    }
    if auto_pinged_buttons:
        result["auto_pinged_buttons"] = auto_pinged_buttons
    if reloaded_esphome_entries:
        result["reloaded_esphome_entries"] = reloaded_esphome_entries
    if restarted_esphome_buttons:
        result["restarted_esphome_buttons"] = restarted_esphome_buttons
    return result


def heal_stuck_sensors_and_dead_nodes(
    hass: HomeAssistant, area_slug: str | None = None
) -> dict[str, Any]:
    """Press Z-Wave idle motion reset buttons, ping dead Z-Wave nodes, reload unavailable ESPHome mmWave entries, and restart frozen mmWave devices."""
    report = audit_all_areas_health(hass, area_slug=area_slug, sync_repairs=True)
    pressed_idle_buttons: list[str] = []
    pressed_ping_buttons: list[str] = []
    reloaded_esphome_entries: list[str] = []
    restarted_esphome_buttons: list[str] = []

    for area_issues in report["issues_by_area"].values():
        reloaded, restarted = _auto_recover_esphome_mmwave_devices(
            hass, area_issues, force=True
        )
        reloaded_esphome_entries.extend(reloaded)
        restarted_esphome_buttons.extend(restarted)
        for issue in area_issues:
            idle_btn = issue.get("idle_button")
            if idle_btn and idle_btn not in pressed_idle_buttons:
                pressed_idle_buttons.append(idle_btn)
                call_service_non_blocking(
                    hass, BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: idle_btn}
                )
            ping_btn = issue.get("ping_button")
            if (
                ping_btn
                and issue.get("node_status") == "dead"
                and ping_btn not in pressed_ping_buttons
            ):
                pressed_ping_buttons.append(ping_btn)
                call_service_non_blocking(
                    hass, BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: ping_btn}
                )

    for entry_data in hass.data.get(MODULE_DATA, {}).values():
        if not isinstance(entry_data, dict):
            continue
        area = entry_data.get(DATA_AREA_OBJECT)
        if area is None:
            continue
        if area_slug and area.slug != area_slug and area.id != area_slug:
            continue
        state_sensor = getattr(area, "_state_sensor", None)
        if state_sensor is not None and callable(
            getattr(state_sensor, "_trigger_update_state", None)
        ):
            state_sensor._trigger_update_state()
        profile_sensor = getattr(area, "_lighting_profile_sensor", None)
        if profile_sensor is not None and callable(
            getattr(profile_sensor, "refresh_profile", None)
        ):
            profile_sensor.refresh_profile()

    return {
        "pressed_idle_buttons": pressed_idle_buttons,
        "pressed_ping_buttons": pressed_ping_buttons,
        "reloaded_esphome_entries": reloaded_esphome_entries,
        "restarted_esphome_buttons": restarted_esphome_buttons,
        "health_report": report,
    }


def reset_area_overrides(
    hass: HomeAssistant, area_slug: str | None = None
) -> dict[str, Any]:
    """Reset manual light/fan overrides and re-evaluate state & lighting profiles for an area (or all areas)."""
    reset_areas: list[str] = []
    for entry_data in hass.data.get(MODULE_DATA, {}).values():
        if not isinstance(entry_data, dict):
            continue
        area = entry_data.get(DATA_AREA_OBJECT)
        if area is None:
            continue
        if area_slug and area.slug != area_slug and area.id != area_slug:
            continue

        light_group = getattr(area, "_light_group", None)
        if light_group is not None:
            if hasattr(light_group, "_manual_control"):
                light_group._manual_control = False
            if hasattr(light_group, "_manual_brightness_override"):
                light_group._manual_brightness_override = False
            if isinstance(getattr(light_group, "_attr_extra_state_attributes", None), dict):
                light_group._attr_extra_state_attributes.pop("manual_control", None)
            if callable(getattr(light_group, "schedule_update_ha_state", None)):
                with suppress(Exception):
                    light_group.schedule_update_ha_state()

        fan_group = getattr(area, "_fan_group", None)
        if fan_group is not None and hasattr(fan_group, "_manual_control"):
            fan_group._manual_control = False

        state_sensor = getattr(area, "_state_sensor", None)
        if state_sensor is not None:
            state_sensor._wasp_in_box_latched = False
            state_sensor._wasp_in_box_since = None
            if callable(getattr(state_sensor, "_trigger_update_state", None)):
                state_sensor._trigger_update_state()

        profile_sensor = getattr(area, "_lighting_profile_sensor", None)
        if profile_sensor is not None and callable(
            getattr(profile_sensor, "refresh_profile", None)
        ):
            profile_sensor.refresh_profile()

        reset_areas.append(area.slug)

    return {"reset_areas": reset_areas}
