"""Magic Areas component for Home Assistant."""

import logging
from datetime import UTC, datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    Event,
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.helpers.area_registry import async_get as async_get_ar
from homeassistant.helpers.device_registry import (
    EVENT_DEVICE_REGISTRY_UPDATED,
    EventDeviceRegistryUpdatedData,
)
from homeassistant.helpers.entity_registry import (
    EVENT_ENTITY_REGISTRY_UPDATED,
    EventEntityRegistryUpdatedData,
)
from homeassistant.helpers.event import (
    async_call_later,
    async_track_time_interval,
)

from .base.magic import MagicArea, MagicMetaArea
from .const import (
    AREA_TYPE_BEDROOM,
    AREA_TYPE_EXTERIOR,
    AREA_TYPE_INTERIOR,
    AREA_TYPE_META,
    CONF_ID,
    CONF_NAME,
    CONF_TYPE,
    DATA_AREA_OBJECT,
    DATA_DEVICE_LISTENER,
    DATA_ENTITY_LISTENER,
    DATA_UNDO_UPDATE_LISTENER,
    DOMAIN,
    META_AREA_BEDROOMS,
    META_AREA_EXTERIOR,
    META_AREA_GLOBAL,
    META_AREA_INTERIOR,
    META_AREAS,
    MODULE_DATA,
)
from .health import (
    audit_all_areas_health,
    heal_stuck_sensors_and_dead_nodes,
    reset_area_overrides,
)
from .util import get_meta_area_object

_LOGGER = logging.getLogger(__name__)
DATA_PENDING_META_RELOADS = "simply_magic_areas_pending_meta_reloads"
DATA_META_RELOAD_TASK = "simply_magic_areas_meta_reload_task"
DATA_HEALTH_AUDIT_UNSUB = "simply_magic_areas_health_audit_unsub"
DATA_STARTUP_HEALTH_AUDIT_UNSUB = "simply_magic_areas_startup_health_audit_unsub"

SERVICE_AUDIT_HEALTH = "audit_health"
SERVICE_HEAL_STUCK_SENSORS = "heal_stuck_sensors"
SERVICE_RESET_AREA_OVERRIDES = "reset_area_overrides"


def _async_register_services(hass: HomeAssistant) -> None:
    """Register diagnostic and repair services once for Simply Magic Areas."""
    if not hass.services.has_service(DOMAIN, SERVICE_AUDIT_HEALTH):

        async def _handle_audit_health(call: ServiceCall) -> ServiceResponse:
            area_slug = call.data.get("area_slug")
            return audit_all_areas_health(
                hass,
                area_slug=str(area_slug) if area_slug else None,
                sync_repairs=True,
            )

        hass.services.async_register(
            DOMAIN,
            SERVICE_AUDIT_HEALTH,
            _handle_audit_health,
            supports_response=SupportsResponse.OPTIONAL,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_HEAL_STUCK_SENSORS):

        async def _handle_heal_stuck(call: ServiceCall) -> ServiceResponse:
            area_slug = call.data.get("area_slug")
            return heal_stuck_sensors_and_dead_nodes(
                hass,
                area_slug=str(area_slug) if area_slug else None,
            )

        hass.services.async_register(
            DOMAIN,
            SERVICE_HEAL_STUCK_SENSORS,
            _handle_heal_stuck,
            supports_response=SupportsResponse.OPTIONAL,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_RESET_AREA_OVERRIDES):

        async def _handle_reset_overrides(call: ServiceCall) -> ServiceResponse:
            area_slug = call.data.get("area_slug")
            return reset_area_overrides(
                hass,
                area_slug=str(area_slug) if area_slug else None,
            )

        hass.services.async_register(
            DOMAIN,
            SERVICE_RESET_AREA_OVERRIDES,
            _handle_reset_overrides,
            supports_response=SupportsResponse.OPTIONAL,
        )

    if DATA_HEALTH_AUDIT_UNSUB not in hass.data:

        @callback
        def _periodic_health_audit(_now: datetime | None = None) -> None:
            audit_all_areas_health(
                hass,
                sync_repairs=True,
                auto_ping_dead_mains=True,
                refresh_stuck_rooms=True,
            )

        hass.data[DATA_HEALTH_AUDIT_UNSUB] = async_track_time_interval(
            hass, _periodic_health_audit, timedelta(minutes=30)
        )
        hass.data[DATA_STARTUP_HEALTH_AUDIT_UNSUB] = async_call_later(
            hass, 120, _periodic_health_audit
        )


def _schedule_coalesced_meta_reload(hass: HomeAssistant, meta_entry_id: str) -> None:
    """Coalesce Meta-Area reloads across a startup batch so 25 rooms do not reload Meta-Areas 25 times."""
    if hass.data.get("simply_magic_areas_bulk_reload"):
        return
    pending: set[str] = hass.data.setdefault(DATA_PENDING_META_RELOADS, set())
    pending.add(meta_entry_id)

    existing_task = hass.data.get(DATA_META_RELOAD_TASK)
    if existing_task is not None and not existing_task.done():
        return

    async def _flush_pending_meta_reloads() -> None:
        try:
            if hass.data.get("simply_magic_areas_bulk_reload"):
                return
            to_reload = list(hass.data.pop(DATA_PENDING_META_RELOADS, set()))
            if not to_reload:
                return
            hass.data["simply_magic_areas_bulk_reload"] = True
            try:
                global_entry_id: str | None = None
                for entry_id in to_reload:
                    area_info = hass.data.get(MODULE_DATA, {}).get(entry_id)
                    area_obj = (
                        area_info.get(DATA_AREA_OBJECT)
                        if isinstance(area_info, dict)
                        else None
                    )
                    if (
                        area_obj is not None
                        and str(getattr(area_obj, "id", "")).lower()
                        == META_AREA_GLOBAL.lower()
                    ):
                        global_entry_id = entry_id
                        continue
                    if hass.config_entries.async_get_entry(entry_id) is not None:
                        await hass.config_entries.async_reload(entry_id)
                if (
                    global_entry_id is not None
                    and hass.config_entries.async_get_entry(global_entry_id) is not None
                ):
                    await hass.config_entries.async_reload(global_entry_id)
            finally:
                hass.data.pop("simply_magic_areas_bulk_reload", None)
        finally:
            hass.data.pop(DATA_META_RELOAD_TASK, None)

    hass.data[DATA_META_RELOAD_TASK] = hass.async_create_task(
        _flush_pending_meta_reloads()
    )



async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
):
    """Set up the component."""

    @callback
    def _async_registry_updated(
        event: (
            Event[EventEntityRegistryUpdatedData]
            | Event[EventDeviceRegistryUpdatedData]
        ),
    ) -> None:
        # Reload entities and then update the other pieces of the system.
        _LOGGER.debug(
            "%s: Updating entities from registry change", config_entry.data[CONF_NAME]
        )
        hass.config_entries.async_update_entry(
            config_entry,
            data={**config_entry.data, "entity_ts": datetime.now(UTC)},
        )

    async def _async_setup_integration(*args, **kwargs) -> None:
        """Load integration when Hass has finished starting."""
        _LOGGER.debug("Setting up entry for %s", area_name)

        meta_ids = [meta_area.lower() for meta_area in META_AREAS]
        is_meta_entry = config_entry.data.get(CONF_TYPE) == AREA_TYPE_META or (
            area_id in meta_ids
            and config_entry.data.get(CONF_TYPE) in (None, AREA_TYPE_META)
        )

        if not is_meta_entry:
            area_registry = async_get_ar(hass)
            area = area_registry.async_get_area(area_id)

            if not area:
                _LOGGER.debug("Could not find %s (%s) on registry", area_name, area_id)
                return

            _LOGGER.debug("Got area %s from registry: %s", area_name, area)

            magic_area = MagicArea(
                hass,
                area,
                config_entry,
            )
        else:
            meta_area = get_meta_area_object(area_name)
            magic_area = MagicMetaArea(hass, meta_area, config_entry)

        # Initialise magic area and wait to continue.
        await magic_area.initialize()

        _LOGGER.debug(
            "Magic Area %s (%s) created: %s",
            magic_area.name,
            magic_area.id,
            magic_area.config,
        )

        # Setup config uptate listener
        undo_listener = config_entry.add_update_listener(async_update_options)

        # Watch for area changes.
        entity_listener = hass.bus.async_listen(
            EVENT_ENTITY_REGISTRY_UPDATED,
            _async_registry_updated,
            _entity_registry_filter,
        )
        device_listener = hass.bus.async_listen(
            EVENT_DEVICE_REGISTRY_UPDATED,
            _async_registry_updated,
            _device_registry_filter,
        )

        hass.data[MODULE_DATA][config_entry.entry_id] = {
            DATA_AREA_OBJECT: magic_area,
            DATA_UNDO_UPDATE_LISTENER: undo_listener,
            DATA_ENTITY_LISTENER: entity_listener,
            DATA_DEVICE_LISTENER: device_listener,
        }

        # Setup platforms
        await hass.config_entries.async_forward_entry_setups(
            config_entry, magic_area.available_platforms()
        )
        magic_area.loaded_platforms.extend(magic_area.available_platforms())

        # Conditional reload of related meta-areas (coalesced across startup batch)
        meta_areas: dict[str, MagicArea] = {}

        for area in hass.data[MODULE_DATA].values():
            area_obj = area[DATA_AREA_OBJECT]
            if area_obj is not None and area_obj.is_meta():
                meta_areas[area_obj.id] = area_obj

        if not magic_area.is_meta():
            if magic_area.is_exterior():
                meta_area_key = META_AREA_EXTERIOR.lower()
            elif magic_area.is_bedroom_or_ensuite():
                meta_area_key = META_AREA_BEDROOMS.lower()
            else:
                meta_area_key = META_AREA_INTERIOR.lower()

            if meta_area_key in meta_areas:
                meta_area_object = meta_areas[meta_area_key]
                if meta_area_object.initialized:
                    _schedule_coalesced_meta_reload(
                        hass, meta_area_object.hass_config.entry_id
                    )
            global_key = META_AREA_GLOBAL.lower()
            if global_key in meta_areas and meta_areas[global_key].initialized:
                _schedule_coalesced_meta_reload(
                    hass, meta_areas[global_key].hass_config.entry_id
                )
        else:
            META_AREA_GLOBAL_ID = META_AREA_GLOBAL.lower()

            if (
                magic_area.id != META_AREA_GLOBAL_ID
                and META_AREA_GLOBAL_ID in meta_areas
                and meta_areas[META_AREA_GLOBAL_ID].initialized
            ):
                _schedule_coalesced_meta_reload(
                    hass, meta_areas[META_AREA_GLOBAL_ID].hass_config.entry_id
                )

    hass.data.setdefault(MODULE_DATA, {})
    _async_register_services(hass)

    area_id = config_entry.data[CONF_ID]
    area_name = config_entry.data[CONF_NAME]

    # Set up immediately during Home Assistant's normal config entry setup phase
    # (Entities fall back to EntityRegistry metadata if sensor states are not yet populated).
    await _async_setup_integration()

    return True


async def async_update_options(hass: HomeAssistant, config_entry: ConfigEntry):
    """Update options."""
    is_meta = config_entry.data.get(CONF_TYPE) == AREA_TYPE_META or str(
        config_entry.data.get(CONF_ID, "")
    ).lower() in [m.lower() for m in META_AREAS]

    if is_meta:
        hass.data["simply_magic_areas_bulk_reload"] = True
        try:
            await hass.config_entries.async_reload(config_entry.entry_id)

            meta_id = str(config_entry.data.get(CONF_ID, "")).lower()
            for entry in hass.config_entries.async_entries(DOMAIN):
                if entry.entry_id == config_entry.entry_id:
                    continue
                entry_type = entry.data.get(CONF_TYPE, AREA_TYPE_INTERIOR)
                entry_is_meta = entry.data.get(CONF_TYPE) == AREA_TYPE_META or str(
                    entry.data.get(CONF_ID, "")
                ).lower() in [m.lower() for m in META_AREAS]

                should_reload = (
                    meta_id == META_AREA_GLOBAL.lower()
                    or (
                        meta_id == META_AREA_INTERIOR.lower()
                        and entry_type in (AREA_TYPE_INTERIOR, AREA_TYPE_BEDROOM)
                        and not entry_is_meta
                    )
                    or (
                        meta_id == META_AREA_BEDROOMS.lower()
                        and entry_type in (AREA_TYPE_INTERIOR, AREA_TYPE_BEDROOM)
                        and not entry_is_meta
                    )
                    or (
                        meta_id == META_AREA_EXTERIOR.lower()
                        and entry_type == AREA_TYPE_EXTERIOR
                        and not entry_is_meta
                    )
                )

                if should_reload:
                    await hass.config_entries.async_reload(entry.entry_id)
        finally:
            hass.data.pop("simply_magic_areas_bulk_reload", None)
    else:
        await hass.config_entries.async_reload(config_entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Unload a config entry."""

    data = hass.data[MODULE_DATA]
    area_data = data[config_entry.entry_id]
    area = area_data[DATA_AREA_OBJECT]

    all_unloaded = await hass.config_entries.async_unload_platforms(
        config_entry, area.loaded_platforms
    )

    area_data[DATA_UNDO_UPDATE_LISTENER]()
    area_data[DATA_ENTITY_LISTENER]()
    if DATA_DEVICE_LISTENER in area_data:
        area_data[DATA_DEVICE_LISTENER]()

    if all_unloaded:
        data.pop(config_entry.entry_id)

    if not data:
        hass.data.pop(MODULE_DATA)
        old_task = hass.data.pop(DATA_META_RELOAD_TASK, None)
        if old_task is not None and not old_task.done():
            old_task.cancel()
        hass.data.pop(DATA_PENDING_META_RELOADS, None)
        unsub_health = hass.data.pop(DATA_HEALTH_AUDIT_UNSUB, None)
        if callable(unsub_health):
            unsub_health()
        unsub_startup_health = hass.data.pop(DATA_STARTUP_HEALTH_AUDIT_UNSUB, None)
        if callable(unsub_startup_health):
            unsub_startup_health()
        for svc in (
            SERVICE_AUDIT_HEALTH,
            SERVICE_HEAL_STUCK_SENSORS,
            SERVICE_RESET_AREA_OVERRIDES,
        ):
            if hass.services.has_service(DOMAIN, svc):
                hass.services.async_remove(DOMAIN, svc)

    return all_unloaded


@callback
def _entity_registry_filter(event_data: EventEntityRegistryUpdatedData) -> bool:
    """Filter entity registry events."""
    return event_data["action"] == "update" and "area_id" in event_data["changes"]


@callback
def _device_registry_filter(event_data: EventDeviceRegistryUpdatedData) -> bool:
    """Filter device registry events."""
    return event_data["action"] == "update" and "area_id" in event_data["changes"]
