"""Constants for the magic areas code."""

from itertools import chain

import voluptuous as vol
from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
)
from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
)
from homeassistant.components.climate import DOMAIN as CLIMATE_DOMAIN
from homeassistant.components.cover import DOMAIN as COVER_DOMAIN
from homeassistant.components.fan import DOMAIN as FAN_DOMAIN
from homeassistant.components.input_boolean import DOMAIN as INPUT_BOOLEAN_DOMAIN
from homeassistant.components.light import DOMAIN as LIGHT_DOMAIN
from homeassistant.components.media_player import DOMAIN as MEDIA_PLAYER_DOMAIN
from homeassistant.components.remote import DOMAIN as REMOTE_DOMAIN
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.components.sun import DOMAIN as SUN_DOMAIN
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    STATE_HOME,
    STATE_ON,
    STATE_OPEN,
    STATE_PLAYING,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.helpers import config_validation as cv

from .config.area_state import AreaState, LightingProfile
from .config.light_entity_config import LightEntityConf

DOMAIN = "simply_magic_areas"
MODULE_DATA = f"{DOMAIN}_data"
CAMERA_DOMAIN = "camera"

# Magic Areas Events
EVENT_MAGICAREAS_READY = "magicareas_ready"
EVENT_MAGICAREAS_AREA_READY = "magicareas_area_ready"

ALL_BINARY_SENSOR_DEVICE_CLASSES = [cls.value for cls in BinarySensorDeviceClass]

# Data Items
DATA_AREA_OBJECT = "area_object"
DATA_UNDO_UPDATE_LISTENER = "undo_update_listener"
DATA_ENTITY_LISTENER = "entity_listener"
DATA_DEVICE_LISTENER = "device_listener"

# Attributes
ATTR_STATE = "state"
ATTR_LIGHTING_PROFILE = "lighting_profile"
ATTR_AREAS = "areas"
ATTR_ACTIVE_AREAS = "active_areas"
ATTR_TYPE = "type"
ATTR_CLEAR_TIMEOUT = "clear_timeout"
ATTR_EXTENDED_TIMEOUT = "extended_timeout"
ATTR_CLEAR_TIMEOUT_TS = "clear_timeout_ts"
ATTR_EXTENDED_TIMEOUT_TS = "extended_timeout_ts"
ATTR_MANUAL_TIMEOUT_TS = "manual_timeout_ts"
ATTR_MANUAL_CONTROL = "manual_control"
ATTR_LAST_OFF_TIME = "last_off_time"
ATTR_ACTIVE_SENSORS = "active_sensors"
ATTR_LAST_ACTIVE_SENSORS = "last_active_sensors"
ATTR_PRESENCE_SENSORS = "presence_sensors"
ATTR_HAS_PRESENCE_SENSORS = "has_presence_sensors"
ATTR_SWITCH_DEFAULT_DIM_ENTITIES = "switch_default_dim_entities"
ATTR_SWITCH_DEFAULT_DIM_LEVEL = "switch_default_dim_level"
ATTR_ARRIVAL_PREWARM_ACTIVE = "arrival_prewarm_active"
ATTR_ARRIVAL_PREWARM_TS = "arrival_prewarm_ts"
ATTR_ARRIVAL_PREWARM_REASON = "arrival_prewarm_reason"
ATTR_SLEEP_WAKEUP_BOOST = "sleep_wakeup_boost"
ATTR_SLEEP_MODE = "sleep_mode"
ATTR_HVAC_CIRCULATION_ON = "hvac_circulation_on"
ATTR_HVAC_CIRCULATION_SPEED = "hvac_circulation_speed"
ATTR_LINKED_CLIMATE_ENTITIES = "linked_climate_entities"
ATTR_LAST_UPDATE_FROM_ENTITY: str = "last_update_from_entity"
DEFAULT_LIGHTING_PROFILE = LightingProfile.STANDARD

# Icons
ICON_SYSTEM_CONTROL = "mdi:head-cog"
ICON_SLEEP_MODE = "mdi:sleep"
ICON_EXTERIOR_SLEEP_OVERRIDE = "mdi:weather-night"

# MagicAreas Components
MAGIC_AREAS_COMPONENTS = [
    SWITCH_DOMAIN,
    BINARY_SENSOR_DOMAIN,
    SENSOR_DOMAIN,
    COVER_DOMAIN,
    LIGHT_DOMAIN,
    FAN_DOMAIN,
    CLIMATE_DOMAIN,
    MEDIA_PLAYER_DOMAIN,
]

MAGIC_AREAS_COMPONENTS_META = [
    SWITCH_DOMAIN,
    BINARY_SENSOR_DOMAIN,
    COVER_DOMAIN,
    SENSOR_DOMAIN,
    LIGHT_DOMAIN,
    CLIMATE_DOMAIN,
    MEDIA_PLAYER_DOMAIN,
]

MAGIC_DEVICE_ID_PREFIX = "simply_magic_areas_"

# Meta Areas
META_AREA_GLOBAL = "Global"
META_AREA_INTERIOR = "Interior"
META_AREA_EXTERIOR = "Exterior"
META_AREA_BEDROOMS = "Bedrooms"
META_AREAS = [
    META_AREA_GLOBAL,
    META_AREA_INTERIOR,
    META_AREA_EXTERIOR,
    META_AREA_BEDROOMS,
]

# Area Types
AREA_TYPE_META = "meta"
AREA_TYPE_INTERIOR = "interior"
AREA_TYPE_EXTERIOR = "exterior"
AREA_TYPE_BEDROOM = "bedroom"

AVAILABLE_ON_STATES = [STATE_ON, STATE_HOME, STATE_PLAYING, STATE_OPEN]

INVALID_STATES = [STATE_UNAVAILABLE, STATE_UNKNOWN]

CONTACT_SENSOR_DEVICE_CLASSES = {
    BinarySensorDeviceClass.DOOR,
    BinarySensorDeviceClass.GARAGE_DOOR,
    BinarySensorDeviceClass.OPENING,
    BinarySensorDeviceClass.WINDOW,
}

DEFAULT_ACTUATOR_RETRY_DELAYS: tuple[float, ...] = (3.5, 7.0, 15.0)
DEFAULT_LIGHT_SETTLE_TIME: float = 0.25
DEFAULT_BRIGHTNESS_SMOOTHING_DEADBAND: int = 8
DEFAULT_DAYLIGHT_HISTORY_DAYS: int = 14
DEFAULT_LUX_SETTLE_DELAY: float = 30.0
DEFAULT_LUX_MAX_STEP_DIM_PCT: int = 10
DEFAULT_LUX_MAX_SETTLE_STEPS: int = 6

ENTRY_AREA_KEYWORDS: tuple[str, ...] = (
    "front_room",
    "front",
    "foyer",
    "entry",
    "entryway",
    "mudroom",
    "mud_room",
    "vestibule",
    "entrance",
    "lobby",
)

LIVING_AREA_KEYWORDS: tuple[str, ...] = (
    "kitchen",
    "office",
    "living_room",
    "living",
    "study",
    "dining_room",
    "dining",
    "family_room",
    "den",
    "workshop",
)

BEDROOM_AREA_KEYWORDS: tuple[str, ...] = (
    "bedroom",
    "master_bedroom",
    "primary_bedroom",
    "guest_bedroom",
    "kids_bedroom",
    "nursery",
    "bunk_room",
    "ensuite",
    "en_suite",
    "master_bath",
    "master_bathroom",
    "primary_bath",
    "primary_bathroom",
)

CONF_CHILD_AREAS = "child_areas"
CONF_UNOCCUPIED_WHEN_LIGHTS_OFF, DEFAULT_UNOCCUPIED_WHEN_LIGHTS_OFF = (
    "unoccupied_when_lights_off",
    True,
)
CONF_AUTO_NIGHT_SLEEP, DEFAULT_AUTO_NIGHT_SLEEP = ("auto_night_sleep", True)
CONF_AUTO_SLEEP_AFTER_HOUR, DEFAULT_AUTO_SLEEP_AFTER_HOUR = (
    "auto_sleep_after_hour",
    22,
)
CONF_AUTO_SLEEP_END_HOUR, DEFAULT_AUTO_SLEEP_END_HOUR = ("auto_sleep_end_hour", 7)
CONF_BEDROOM_SLEEP_END_HOUR, DEFAULT_BEDROOM_SLEEP_END_HOUR = (
    "bedroom_sleep_end_hour",
    11,
)
CONF_SLEEP_MODE, DEFAULT_SLEEP_MODE = ("sleep_mode", False)

CONF_ARRIVAL_PREWARM, DEFAULT_ARRIVAL_PREWARM = ("arrival_prewarm", True)
CONF_ARRIVAL_PREWARM_TIMEOUT, DEFAULT_ARRIVAL_PREWARM_TIMEOUT = (
    "arrival_prewarm_timeout",
    600,
)
CONF_EXTENDED_WARNING_DIM, DEFAULT_EXTENDED_WARNING_DIM = (
    "extended_warning_dim",
    50,
)
CONF_ALL_AWAY_SWEEP, DEFAULT_ALL_AWAY_SWEEP = ("all_away_sweep", True)
CONF_SLEEP_WAKEUP_DELAY, DEFAULT_SLEEP_WAKEUP_DELAY = ("sleep_wakeup_delay", 300)
DEFAULT_STUCK_MOTION_SENSOR_TIMEOUT = 3600  # 1 hour max stuck PIR motion sensor timeout when room lights are off
DEFAULT_PIR_MMWAVE_DISAGREEMENT_TIMEOUT = 600  # 10 min PIR stuck timeout when companion mmWave sensor is OFF for >5 min
DEFAULT_PIR_SIBLING_DISAGREEMENT_TIMEOUT = 900  # 15 min PIR stuck timeout when companion PIR sensor in room is OFF and lights are OFF
DEFAULT_STALE_MEDIA_PLAYER_NIGHT_TIMEOUT = 7200  # 2 hour max night media player playing duration when lights and physical sensors are OFF
DEFAULT_WASP_IN_BOX_MAX_HOLD_TIMEOUT = 2700  # 45 min max closed-door bathroom/toilet occupancy latch

CONF_HVAC_RUN_OVERHEAD_FANS, DEFAULT_HVAC_RUN_OVERHEAD_FANS = (
    "hvac_run_overhead_fans",
    True,
)
CONF_HVAC_OVERHEAD_FAN_SPEED, DEFAULT_HVAC_OVERHEAD_FAN_SPEED = (
    "hvac_overhead_fan_speed",
    25,
)
CONF_LINKED_CLIMATE_ENTITY, DEFAULT_LINKED_CLIMATE_ENTITY = (
    "linked_climate_entity",
    None,
)

EXHAUST_FAN_KEYWORDS: tuple[str, ...] = (
    "exhaust",
    "vent",
    "extractor",
    "range_hood",
    "hood",
    "toilet",
    "wc",
    "powder",
    "restroom",
)

EXHAUST_AREA_KEYWORDS: tuple[str, ...] = (
    "bathroom",
    "bath",
    "toilet",
    "wc",
    "powder_room",
    "powder",
    "restroom",
    "washroom",
    "ensuite",
    "laundry",
)

OVERHEAD_FAN_KEYWORDS: tuple[str, ...] = (
    "ceiling",
    "overhead",
    "circulation",
    "paddle",
    "bedroom",
    "living",
    "office",
    "study",
    "dining",
    "family",
    "den",
)

# Configuration parameters
CONF_ID = "id"
CONF_NAME, DEFAULT_NAME = "name", ""  # cv.string
CONF_TYPE, DEFAULT_TYPE = "type", AREA_TYPE_INTERIOR  # cv.string
CONF_ENABLED_FEATURES = "features"
CONF_INCLUDE_ENTITIES = "include_entities"  # cv.entity_ids
CONF_EXCLUDE_ENTITIES = "exclude_entities"  # cv.entity_ids
(
    CONF_PRESENCE_DEVICE_PLATFORMS,
    DEFAULT_PRESENCE_DEVICE_PLATFORMS,
) = (
    "presence_device_platforms",
    [
        MEDIA_PLAYER_DOMAIN,
        BINARY_SENSOR_DOMAIN,
    ],
)  # cv.ensure_list
ALL_PRESENCE_DEVICE_PLATFORMS = [
    MEDIA_PLAYER_DOMAIN,
    BINARY_SENSOR_DOMAIN,
    REMOTE_DOMAIN,
    CAMERA_DOMAIN,
]
(
    CONF_PRESENCE_SENSOR_DEVICE_CLASS,
    DEFAULT_PRESENCE_DEVICE_SENSOR_CLASS,
) = (
    "presence_sensor_device_class",
    [
        BinarySensorDeviceClass.MOTION,
        BinarySensorDeviceClass.OCCUPANCY,
        BinarySensorDeviceClass.PRESENCE,
    ],
)  # cv.ensure_list
CONF_ON_STATES, DEFAULT_ON_STATES = (
    "on_states",
    [
        STATE_ON,
        STATE_OPEN,
    ],
)  # cv.ensure_list
CONF_AGGREGATES_MIN_ENTITIES, DEFAULT_AGGREGATES_MIN_ENTITIES = (
    "aggregates_min_entities",
    2,
)  # cv.positive_int
CONF_CLEAR_TIMEOUT, DEFAULT_CLEAR_TIMEOUT = "clear_timeout", 360  # cv.positive_int
CONF_EXTENDED_TIMEOUT, DEFAULT_EXTENDED_TIMEOUT = (
    "extended_timeout",
    360,
)  # cv.positive_int
CONF_MANUAL_TIMEOUT, DEFAULT_MANUAL_TIMEOUT = "manual_timeout", 60  # cv.positive_int
DEFAULT_MANUAL_OFF_CLEAR_TIMEOUT = 10
DEFAULT_MANUAL_OFF_UNOCCUPIED_DELAY = 2.0
CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL = (
    "update_interval",
    1800,
)  # cv.positive_int
CONF_ICON, DEFAULT_ICON = "icon", "mdi:texture-box"  # cv.string
CONF_NOTIFICATION_DEVICES, DEFAULT_NOTIFICATION_DEVICES = (
    "notification_devices",
    [],
)  # cv.entity_ids
CONF_NOTIFY_STATES, DEFAULT_NOTIFY_STATES = (
    "notification_states",
    [
        AreaState.AREA_STATE_EXTENDED,
    ],
)  # cv.ensure_list
# When to start dimmin the lights.
CONF_MIN_BRIGHTNESS_LEVEL, DEFAULT_MIN_BRIGHTNESS_LEVEL = ("min_brightness_level", 100)
# When to turn the lights off entirely.
CONF_MAX_BRIGHTNESS_LEVEL, DEFAULT_MAX_BRIGHTNESS_LEVEL = ("max_brightness_level", 200)
# Controlling the lights and the fan.
CONF_LIGHT_CONTROL, DEFAULT_LIGHT_CONTROL = ("light_control", True)
CONF_FAN_CONTROL, DEFAULT_FAN_CONTROL = ("fan_control", True)
CONF_FAN_SUPPRESS_IN_SLEEP, DEFAULT_FAN_SUPPRESS_IN_SLEEP = (
    "fan_suppress_in_sleep",
    False,
)
CONF_FAN_RUN_IN_EXTENDED = "fan_run_in_extended"
# Direct lux and referenced brightness
CONF_BRIGHT_LUX_THRESHOLD, DEFAULT_BRIGHT_LUX_THRESHOLD = "bright_lux_threshold", 0
CONF_BRIGHT_LUX_HYSTERESIS, DEFAULT_BRIGHT_LUX_HYSTERESIS = "bright_lux_hysteresis", 25
CONF_REFERENCE_ILLUMINANCE_SENSOR = "reference_illuminance_sensor"
CONF_REFERENCE_BRIGHT_AREA = "reference_bright_area"
CONF_DARK_LUX_FLOOR, DEFAULT_DARK_LUX_FLOOR = "dark_lux_floor", 10
CONF_LEARN_DAYLIGHT_LUX, DEFAULT_LEARN_DAYLIGHT_LUX = "learn_daylight_lux", True
CONF_DAYLIGHT_LUX_LEVEL, DEFAULT_DAYLIGHT_LUX_LEVEL = "daylight_lux_level", 0

# Exterior nighttime lighting
CONF_EXTERIOR_LIGHTING_TIMEOUT, DEFAULT_EXTERIOR_LIGHTING_TIMEOUT = (
    "exterior_lighting_timeout",
    7200,
)
CONF_EXTERIOR_SUNSET_OFFSET, DEFAULT_EXTERIOR_SUNSET_OFFSET = (
    "exterior_sunset_offset",
    3600,
)
CONF_EXTERIOR_SUNSET_TRIGGER, DEFAULT_EXTERIOR_SUNSET_TRIGGER = (
    "exterior_sunset_trigger",
    True,
)
CONF_EXTERIOR_ARRIVAL_TRIGGER, DEFAULT_EXTERIOR_ARRIVAL_TRIGGER = (
    "exterior_arrival_trigger",
    True,
)
CONF_EXTERIOR_AUTO_LIGHTS, DEFAULT_EXTERIOR_AUTO_LIGHTS = (
    "exterior_auto_lights",
    True,
)
CONF_EXTERIOR_OVERRIDE_UNTIL_SLEEP, DEFAULT_EXTERIOR_OVERRIDE_UNTIL_SLEEP = (
    "exterior_override_until_sleep",
    False,
)
CONF_EXTERIOR_LATE_NIGHT_LIGHTS = "exterior_late_night_lights"
CONF_EXTERIOR_MANUAL_ONLY_LIGHTS = "exterior_manual_only_lights"

# State attributes for lux and daylight calibration
ATTR_DARK_LUX_FLOOR = "dark_lux_floor"
ATTR_HISTORICAL_DAYLIGHT_LUX = "historical_daylight_lux"
ATTR_DAILY_DAYLIGHT_PEAKS = "daily_daylight_peaks"
ATTR_IS_WINDOWLESS = "is_windowless"
ATTR_DARKNESS_RATIO = "darkness_ratio"
ATTR_LUX_PER_DIM_PCT = "lux_per_dim_pct"
ATTR_TARGET_DAYLIGHT_LUX = "target_daylight_lux"
ATTR_SAVED_DAYLIGHT_DIM_LEVELS = "saved_daylight_dim_levels"

# State attributes for exterior lighting
ATTR_EXTERIOR_LIGHTING_ACTIVE = "exterior_lighting_active"
ATTR_EXTERIOR_TIMER_TS = "exterior_timer_ts"
ATTR_EXTERIOR_TRIGGER_REASON = "exterior_trigger_reason"
ATTR_EXTERIOR_OVERRIDE_UNTIL_SLEEP = "exterior_override_until_sleep"
ATTR_EXTERIOR_POST_TIMER_ACTIVE = "exterior_post_timer_active"

# State attributes for ML and sensor filtering
ATTR_FILTERED_FAN_SENSORS = "filtered_fan_sensors"
ATTR_RADAR_FAN_OVERRIDE_SENSORS = "radar_fan_override_sensors"
ATTR_IGNORED_STUCK_SENSORS = "ignored_stuck_sensors"
ATTR_WASP_IN_BOX_ACTIVE = "wasp_in_box_active"
ATTR_STATE_REASON = "state_reason"
ATTR_PROFILE_REASON = "profile_reason"
ATTR_UNHEALTHY_DEVICES = "unhealthy_devices"
ATTR_CAMERAS = "cameras"
ATTR_ML_ADAPTIVE_LIGHTING = "ml_adaptive_lighting"
ATTR_ML_PREFERENCE_SAMPLES = "ml_preference_samples"
ATTR_ML_PREDICTED_BRIGHTNESS = "ml_predicted_brightness"

# ML and mmWave sensor filtering configuration
CONF_LEARN_LIGHTING_PREFERENCES, DEFAULT_LEARN_LIGHTING_PREFERENCES = (
    "learn_lighting_preferences",
    True,
)
CONF_MMWAVE_FAN_FILTER, DEFAULT_MMWAVE_FAN_FILTER = (
    "mmwave_fan_filter",
    True,
)

# Controls for the humidity stats sensor.
CONF_HUMIDITY_TREND_DOWN_CUT_OFF, DEFAULT_HUMIDITY_TREND_DOWN_CUT_OFF = (
    "humidity_down",
    -0.015,
)
CONF_HUMIDITY_TREND_UP_CUT_OFF, DEFAULT_HUMIDITY_TREND_UP_CUT_OFF = (
    "humidity_up",
    0.03,
)
CONF_HUMIDITY_ZERO_WAIT_TIME, DEFAULT_HUMIDITY_ZERO_WAIT_TIME = (
    "humidity_wait_s",
    20 * 60,
)
CONF_REFERENCE_HUMIDITY_SENSOR, DEFAULT_REFERENCE_HUMIDITY_SENSOR = (
    "reference_humidity_sensor",
    None,
)
CONF_HUMIDITY_DELTA_THRESHOLD, DEFAULT_HUMIDITY_DELTA_THRESHOLD = (
    "humidity_delta_threshold",
    10.0,
)
CONF_HUMIDITY_DELTA_SHUTOFF, DEFAULT_HUMIDITY_DELTA_SHUTOFF = (
    "humidity_delta_shutoff",
    3.0,
)
CONF_HUMIDITY_DEADBAND, DEFAULT_HUMIDITY_DEADBAND = (
    "humidity_deadband",
    0.001,
)
CONF_HUMIDITY_MAX_FAN_TIME, DEFAULT_HUMIDITY_MAX_FAN_TIME = (
    "humidity_max_fan_time",
    3600,
)
CONF_HUMIDITY_PRESENCE_GATE_TIME, DEFAULT_HUMIDITY_PRESENCE_GATE_TIME = (
    "humidity_presence_gate_time",
    0,
)
CONF_LEARN_SHOWER_HUMIDITY, DEFAULT_LEARN_SHOWER_HUMIDITY = (
    "learn_shower_humidity",
    True,
)
ATTR_HUMIDITY_ON = "humidity_on"
ATTR_HUMIDITY_START_TS = "humidity_start_ts"
ATTR_HUMIDITY_DELTA = "humidity_delta"
ATTR_REFERENCE_HUMIDITY = "reference_humidity"
ATTR_HISTORICAL_HUMIDITY_BASELINE = "historical_humidity_baseline"
ATTR_HISTORICAL_SHOWER_COUNT = "historical_shower_count"
ATTR_HISTORICAL_SHOWER_DELTA_PEAK = "historical_shower_delta_peak"
ATTR_HISTORICAL_SHOWER_RATE_PEAK = "historical_shower_rate_peak"
ATTR_LEARNED_HUMIDITY_DELTA_THRESHOLD = "learned_humidity_delta_threshold"
ATTR_LEARNED_HUMIDITY_TREND_UP_CUTOFF = "learned_humidity_trend_up_cutoff"
ATTR_LEARNED_HUMIDITY_DELTA_SHUTOFF = "learned_humidity_delta_shutoff"
ATTR_SHOWER_PROBABILITY = "shower_probability"
ATTR_DRYING_RATE_K = "drying_rate_k"
ATTR_ESTIMATED_DRY_TS = "estimated_dry_ts"
# Mqtt room control
CONF_MQTT_ROOM_PRESENCE, DEFAULT_MQTT_ROOM_PRESENCE = ("mqqt_room", False)

# Setups to control all the lights, items to create
clear_lights = LightEntityConf(
    name="clear",
    is_advanced=True,
    default_dim_level=0.0,
    enable_state=AreaState.AREA_STATE_CLEAR,
    icon="mdi:off",
    has_entity=False,
)
bright_lights = LightEntityConf(
    name="bright",
    default_dim_level=0.0,
    enable_state=AreaState.AREA_STATE_BRIGHT,
    icon="mdi:ceiling-light",
    has_entity=True,
    is_advanced=True,
)
sleep_lights = LightEntityConf(
    name="sleep",
    default_dim_level=30.0,
    enable_state=AreaState.AREA_STATE_SLEEP,
    icon="mdi:sleep",
    has_entity=False,
    is_advanced=False,
)
occupied_lights = LightEntityConf(
    name="occupied",
    is_advanced=True,
    default_dim_level=100.0,
    enable_state=AreaState.AREA_STATE_OCCUPIED,
    icon="mdi:desk-lamp",
    has_entity=False,
)
extended_lights = LightEntityConf(
    name="extended",
    is_advanced=True,
    default_dim_level=0.0,
    enable_state=AreaState.AREA_STATE_EXTENDED,
    has_entity=False,
    icon="mdi:desk-lamp",
)
accented_lights = LightEntityConf(
    name="accented",
    is_advanced=True,
    default_dim_level=0.0,
    enable_state=AreaState.AREA_STATE_ACCENTED,
    has_entity=True,
    icon="mdi:desk-lamp",
)

# All the light setup pieces.
ALL_LIGHT_ENTITIES = [
    clear_lights,
    sleep_lights,
    bright_lights,
    extended_lights,
    occupied_lights,
    accented_lights,
]

# features
CONF_FEATURE_CLIMATE_GROUPS = "climate_groups"
CONF_FEATURE_GROUP_CREATION = "group_creation"
CONF_FEATURE_ADVANCED_LIGHT_GROUPS = "advanced_light_groups"
CONF_FEATURE_AREA_AWARE_MEDIA_PLAYER = "area_aware_media_player"
CONF_FEATURE_HEALTH = "health"
CONF_FEATURE_HUMIDITY = "humidity"

# Features of the group type
CONF_MEDIA_PLAYER_GROUPS = "media_player_groups"
CONF_COVER_GROUPS = "cover_groups"
CONF_AGGREGATION = "aggregates"

CONF_FEATURE_LIST_META = [
    CONF_FEATURE_ADVANCED_LIGHT_GROUPS,
    CONF_FEATURE_HUMIDITY,
    CONF_FEATURE_GROUP_CREATION,
    CONF_FEATURE_CLIMATE_GROUPS,
    CONF_FEATURE_HEALTH,
]

CONF_FEATURE_LIST = [
    *CONF_FEATURE_LIST_META,
    CONF_FEATURE_AREA_AWARE_MEDIA_PLAYER,
]

CONF_FEATURE_LIST_GLOBAL = CONF_FEATURE_LIST_META

# Climate Group Options
CONF_CLIMATE_GROUPS_TURN_ON_STATE, DEFAULT_CLIMATE_GROUPS_TURN_ON_STATE = (
    "turn_on_state",
    AreaState.AREA_STATE_EXTENDED,
)

AGGREGATE_MODE_ALL = [
    BinarySensorDeviceClass.CONNECTIVITY,
    BinarySensorDeviceClass.PLUG,
]

# Health related
DISTRESS_SENSOR_CLASSES = [
    BinarySensorDeviceClass.PROBLEM,
    BinarySensorDeviceClass.SMOKE,
    BinarySensorDeviceClass.MOISTURE,
    BinarySensorDeviceClass.SAFETY,
    BinarySensorDeviceClass.GAS,
]  # @todo make configurable

AGGREGATE_MODE_SUM = [
    SensorDeviceClass.POWER,
    SensorDeviceClass.CURRENT,
    SensorDeviceClass.ENERGY,
    SensorDeviceClass.GAS,
    SensorDeviceClass.WATER,
]

AGGREGATE_MODE_TOTAL_SENSOR = [
    SensorDeviceClass.ENERGY,
]

AGGREGATE_MODE_TOTAL_INCREASING_SENSOR = [
    SensorDeviceClass.GAS,
    SensorDeviceClass.WATER,
]

# Config Schema
GROUP_CREATION_FEATURE_SCHEMA = vol.Schema(
    {
        vol.Optional(
            CONF_AGGREGATES_MIN_ENTITIES, default=DEFAULT_AGGREGATES_MIN_ENTITIES
        ): cv.positive_int,
        vol.Optional(CONF_AGGREGATION): bool,
        vol.Optional(CONF_MEDIA_PLAYER_GROUPS): bool,
        vol.Optional(CONF_COVER_GROUPS): bool,
    },
)


CLIMATE_GROUP_FEATURE_SCHEMA = vol.Schema(
    {
        vol.Optional(
            CONF_CLIMATE_GROUPS_TURN_ON_STATE,
            default=DEFAULT_CLIMATE_GROUPS_TURN_ON_STATE,
        ): str,
        vol.Optional(
            CONF_HVAC_RUN_OVERHEAD_FANS,
            default=DEFAULT_HVAC_RUN_OVERHEAD_FANS,
        ): cv.boolean,
        vol.Optional(
            CONF_HVAC_OVERHEAD_FAN_SPEED,
            default=DEFAULT_HVAC_OVERHEAD_FAN_SPEED,
        ): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
        vol.Optional(
            CONF_LINKED_CLIMATE_ENTITY,
            default=DEFAULT_LINKED_CLIMATE_ENTITY,
        ): vol.Any(cv.entity_id, None, ""),
    }
)

HUMIDITY_GROUP_FEATURE_SCHEMA = vol.Schema(
    {
        vol.Optional(
            CONF_HUMIDITY_TREND_UP_CUT_OFF,
            default=DEFAULT_HUMIDITY_TREND_UP_CUT_OFF,
        ): float,
        vol.Optional(
            CONF_HUMIDITY_TREND_DOWN_CUT_OFF,
            default=DEFAULT_HUMIDITY_TREND_DOWN_CUT_OFF,
        ): float,
        vol.Optional(
            CONF_HUMIDITY_ZERO_WAIT_TIME,
            default=DEFAULT_HUMIDITY_ZERO_WAIT_TIME,
        ): int,
        vol.Optional(
            CONF_REFERENCE_HUMIDITY_SENSOR,
            default=DEFAULT_REFERENCE_HUMIDITY_SENSOR,
        ): vol.Any(cv.entity_id, None, ""),
        vol.Optional(
            CONF_HUMIDITY_DELTA_THRESHOLD,
            default=DEFAULT_HUMIDITY_DELTA_THRESHOLD,
        ): vol.Coerce(float),
        vol.Optional(
            CONF_HUMIDITY_DELTA_SHUTOFF,
            default=DEFAULT_HUMIDITY_DELTA_SHUTOFF,
        ): vol.Coerce(float),
        vol.Optional(
            CONF_HUMIDITY_DEADBAND,
            default=DEFAULT_HUMIDITY_DEADBAND,
        ): vol.Coerce(float),
        vol.Optional(
            CONF_HUMIDITY_MAX_FAN_TIME,
            default=DEFAULT_HUMIDITY_MAX_FAN_TIME,
        ): vol.Coerce(int),
        vol.Optional(
            CONF_HUMIDITY_PRESENCE_GATE_TIME,
            default=DEFAULT_HUMIDITY_PRESENCE_GATE_TIME,
        ): vol.Coerce(int),
        vol.Optional(
            CONF_LEARN_SHOWER_HUMIDITY,
            default=DEFAULT_LEARN_SHOWER_HUMIDITY,
        ): cv.boolean,
        vol.Optional(CONF_FAN_RUN_IN_EXTENDED): cv.boolean,
    }
)


ADVANCED_LIGHT_GROUP_FEATURE_SCHEMA: vol.Schema = vol.Schema(
    {
        k: v
        for lg in ALL_LIGHT_ENTITIES
        for k, v in lg.advanced_config_flow_schema().items()
    }
).extend(
    {
        vol.Optional(CONF_INCLUDE_ENTITIES, default=[]): cv.entity_ids,
        vol.Optional(CONF_EXCLUDE_ENTITIES, default=[]): cv.entity_ids,
        vol.Optional(
            CONF_UPDATE_INTERVAL, default=DEFAULT_UPDATE_INTERVAL
        ): cv.positive_int,
        vol.Optional(
            CONF_PRESENCE_DEVICE_PLATFORMS,
            default=DEFAULT_PRESENCE_DEVICE_PLATFORMS,
        ): cv.ensure_list,
        vol.Optional(
            CONF_PRESENCE_SENSOR_DEVICE_CLASS,
            default=DEFAULT_PRESENCE_DEVICE_SENSOR_CLASS,
        ): cv.ensure_list,
        vol.Optional(CONF_ON_STATES, default=DEFAULT_ON_STATES): cv.ensure_list,
        vol.Optional(CONF_DARK_LUX_FLOOR, default=DEFAULT_DARK_LUX_FLOOR): cv.positive_int,
        vol.Optional(CONF_LEARN_DAYLIGHT_LUX, default=DEFAULT_LEARN_DAYLIGHT_LUX): bool,
        vol.Optional(CONF_DAYLIGHT_LUX_LEVEL, default=DEFAULT_DAYLIGHT_LUX_LEVEL): cv.positive_int,
        vol.Optional(
            CONF_EXTERIOR_LIGHTING_TIMEOUT, default=DEFAULT_EXTERIOR_LIGHTING_TIMEOUT
        ): cv.positive_int,
        vol.Optional(CONF_EXTERIOR_SUNSET_OFFSET): cv.positive_int,
        vol.Optional(
            CONF_EXTERIOR_SUNSET_TRIGGER, default=DEFAULT_EXTERIOR_SUNSET_TRIGGER
        ): bool,
        vol.Optional(
            CONF_EXTERIOR_ARRIVAL_TRIGGER, default=DEFAULT_EXTERIOR_ARRIVAL_TRIGGER
        ): bool,
        vol.Optional(CONF_EXTERIOR_AUTO_LIGHTS): bool,
        vol.Optional(CONF_EXTERIOR_OVERRIDE_UNTIL_SLEEP): bool,
        vol.Optional(CONF_EXTERIOR_LATE_NIGHT_LIGHTS): cv.entity_ids,
        vol.Optional(CONF_EXTERIOR_MANUAL_ONLY_LIGHTS): cv.entity_ids,
        vol.Optional(
            CONF_LEARN_LIGHTING_PREFERENCES,
            default=DEFAULT_LEARN_LIGHTING_PREFERENCES,
        ): bool,
        vol.Optional(
            CONF_MMWAVE_FAN_FILTER,
            default=DEFAULT_MMWAVE_FAN_FILTER,
        ): bool,
        vol.Optional(
            CONF_MQTT_ROOM_PRESENCE,
            default=DEFAULT_MQTT_ROOM_PRESENCE,
        ): bool,
        vol.Optional(CONF_AUTO_SLEEP_END_HOUR): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=23)
        ),
        vol.Optional(CONF_BEDROOM_SLEEP_END_HOUR): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=23)
        ),
    }
)


AREA_AWARE_MEDIA_PLAYER_FEATURE_SCHEMA: vol.Schema = vol.Schema(
    {
        vol.Optional(CONF_NOTIFICATION_DEVICES, default=[]): cv.entity_ids,
        vol.Optional(CONF_NOTIFY_STATES, default=DEFAULT_NOTIFY_STATES): cv.ensure_list,
    }
)

ALL_FEATURES = set(CONF_FEATURE_LIST) | set(CONF_FEATURE_LIST_GLOBAL)

CONFIGURABLE_FEATURES: dict[str, vol.Schema] = {
    CONF_FEATURE_ADVANCED_LIGHT_GROUPS: ADVANCED_LIGHT_GROUP_FEATURE_SCHEMA,
    CONF_FEATURE_CLIMATE_GROUPS: CLIMATE_GROUP_FEATURE_SCHEMA,
    CONF_FEATURE_GROUP_CREATION: GROUP_CREATION_FEATURE_SCHEMA,
    CONF_FEATURE_AREA_AWARE_MEDIA_PLAYER: AREA_AWARE_MEDIA_PLAYER_FEATURE_SCHEMA,
    CONF_FEATURE_HUMIDITY: HUMIDITY_GROUP_FEATURE_SCHEMA,
}

NON_CONFIGURABLE_FEATURES_META = [
    CONF_FEATURE_ADVANCED_LIGHT_GROUPS,
    CONF_FEATURE_CLIMATE_GROUPS,
]

NON_CONFIGURABLE_FEATURES: dict[str, vol.Schema] = {
    feature: vol.Schema({})
    for feature in ALL_FEATURES
    if feature not in CONFIGURABLE_FEATURES
}

FEATURES_SCHEMA: vol.Schema = vol.Schema(
    {
        vol.Optional(feature): feature_schema
        for feature, feature_schema in chain(
            CONFIGURABLE_FEATURES.items(), NON_CONFIGURABLE_FEATURES.items()
        )
    }
)

# Simply Magic Areas
REGULAR_AREA_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_TYPE, default=DEFAULT_TYPE): vol.In(
            [AREA_TYPE_INTERIOR, AREA_TYPE_EXTERIOR, AREA_TYPE_BEDROOM]
        ),
        vol.Optional(CONF_CHILD_AREAS): cv.ensure_list,
        vol.Optional(CONF_UNOCCUPIED_WHEN_LIGHTS_OFF): cv.boolean,
        vol.Optional(CONF_SLEEP_MODE): cv.boolean,
        vol.Optional(CONF_AUTO_NIGHT_SLEEP): cv.boolean,
        vol.Optional(CONF_AUTO_SLEEP_AFTER_HOUR): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=23)
        ),
        vol.Optional(CONF_AUTO_SLEEP_END_HOUR): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=23)
        ),
        vol.Optional(CONF_BEDROOM_SLEEP_END_HOUR): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=23)
        ),
        vol.Optional(CONF_ENABLED_FEATURES, default={}): FEATURES_SCHEMA,
        vol.Optional(
            CONF_CLEAR_TIMEOUT, default=DEFAULT_CLEAR_TIMEOUT
        ): cv.positive_int,
        vol.Optional(
            CONF_EXTENDED_TIMEOUT, default=DEFAULT_EXTENDED_TIMEOUT
        ): cv.positive_int,
        vol.Optional(CONF_ICON, default=DEFAULT_ICON): cv.string,
        vol.Optional(CONF_LIGHT_CONTROL, default=DEFAULT_LIGHT_CONTROL): bool,
        vol.Optional(CONF_FAN_CONTROL, default=DEFAULT_FAN_CONTROL): bool,
        vol.Optional(
            CONF_FAN_SUPPRESS_IN_SLEEP, default=DEFAULT_FAN_SUPPRESS_IN_SLEEP
        ): bool,
        vol.Optional(CONF_FAN_RUN_IN_EXTENDED): cv.boolean,
        vol.Optional(CONF_HVAC_RUN_OVERHEAD_FANS): cv.boolean,
        vol.Optional(CONF_HVAC_OVERHEAD_FAN_SPEED): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=100)
        ),
        vol.Optional(CONF_LINKED_CLIMATE_ENTITY): vol.Any(cv.entity_id, None, ""),
        vol.Optional(CONF_MQTT_ROOM_PRESENCE): bool,
        vol.Optional(bright_lights.entity_name()): vol.Any(cv.entity_id, ""),
        vol.Optional(sleep_lights.entity_name()): vol.Any(cv.entity_id, ""),
        vol.Optional(CONF_MIN_BRIGHTNESS_LEVEL, default=DEFAULT_MIN_BRIGHTNESS_LEVEL): cv.positive_int,
        vol.Optional(CONF_MAX_BRIGHTNESS_LEVEL, default=DEFAULT_MAX_BRIGHTNESS_LEVEL): cv.positive_int,
        vol.Optional(CONF_DARK_LUX_FLOOR, default=DEFAULT_DARK_LUX_FLOOR): cv.positive_int,
        vol.Optional(CONF_LEARN_DAYLIGHT_LUX, default=DEFAULT_LEARN_DAYLIGHT_LUX): bool,
        vol.Optional(CONF_DAYLIGHT_LUX_LEVEL, default=DEFAULT_DAYLIGHT_LUX_LEVEL): cv.positive_int,
        vol.Optional(CONF_EXTERIOR_AUTO_LIGHTS): cv.boolean,
        vol.Optional(CONF_EXTERIOR_OVERRIDE_UNTIL_SLEEP): cv.boolean,
        vol.Optional(CONF_EXTERIOR_LATE_NIGHT_LIGHTS): cv.entity_ids,
        vol.Optional(CONF_EXTERIOR_MANUAL_ONLY_LIGHTS): cv.entity_ids,
    }
).extend(
    {k: v for lg in ALL_LIGHT_ENTITIES for k, v in lg.config_flow_schema().items()}
)

META_AREA_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_TYPE, default=AREA_TYPE_META): AREA_TYPE_META,
        vol.Optional(CONF_CHILD_AREAS, default=[]): cv.ensure_list,
        vol.Optional(CONF_UNOCCUPIED_WHEN_LIGHTS_OFF): cv.boolean,
        vol.Optional(CONF_SLEEP_MODE): cv.boolean,
        vol.Optional(CONF_AUTO_NIGHT_SLEEP): cv.boolean,
        vol.Optional(CONF_AUTO_SLEEP_AFTER_HOUR): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=23)
        ),
        vol.Optional(CONF_AUTO_SLEEP_END_HOUR): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=23)
        ),
        vol.Optional(CONF_BEDROOM_SLEEP_END_HOUR): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=23)
        ),
        vol.Optional(CONF_ENABLED_FEATURES, default={}): FEATURES_SCHEMA,
        vol.Optional(
            CONF_CLEAR_TIMEOUT, default=DEFAULT_CLEAR_TIMEOUT
        ): cv.positive_int,
        vol.Optional(
            CONF_EXTENDED_TIMEOUT, default=DEFAULT_EXTENDED_TIMEOUT
        ): cv.positive_int,
        vol.Optional(CONF_ICON, default=DEFAULT_ICON): cv.string,
        vol.Optional(sleep_lights.entity_name()): vol.Any(cv.entity_id, ""),
        vol.Optional(
            sleep_lights.state_dim_level(), default=sleep_lights.default_dim_level
        ): vol.Range(min=0, max=100),
        vol.Optional(accented_lights.entity_name(), default=""): vol.Any(cv.entity_id, ""),
        vol.Optional(
            accented_lights.state_dim_level(), default=accented_lights.default_dim_level
        ): vol.Range(min=0, max=100),
        vol.Optional(CONF_DARK_LUX_FLOOR, default=DEFAULT_DARK_LUX_FLOOR): cv.positive_int,
        vol.Optional(CONF_FAN_SUPPRESS_IN_SLEEP, default=DEFAULT_FAN_SUPPRESS_IN_SLEEP): bool,
    }
)

AREA_SCHEMA = vol.Any(REGULAR_AREA_SCHEMA, META_AREA_SCHEMA)

_DOMAIN_SCHEMA = vol.Schema({cv.slug: AREA_SCHEMA})

# VALIDATION_TUPLES
OPTIONS_AREA = [
    (
        CONF_TYPE,
        DEFAULT_TYPE,
        vol.In([AREA_TYPE_INTERIOR, AREA_TYPE_EXTERIOR, AREA_TYPE_BEDROOM]),
    ),
    (CONF_CLEAR_TIMEOUT, DEFAULT_CLEAR_TIMEOUT, int),
    (CONF_EXTENDED_TIMEOUT, DEFAULT_EXTENDED_TIMEOUT, int),
    (CONF_LIGHT_CONTROL, DEFAULT_LIGHT_CONTROL, bool),
    (CONF_FAN_CONTROL, DEFAULT_FAN_CONTROL, bool),
    (CONF_FAN_SUPPRESS_IN_SLEEP, DEFAULT_FAN_SUPPRESS_IN_SLEEP, bool),
]
for item in ALL_LIGHT_ENTITIES:
    OPTIONS_AREA.extend(item.config_flow_options())

OPTIONS_AREA_ADVANCED = [
    (CONF_INCLUDE_ENTITIES, [], cv.entity_ids),
    (CONF_EXCLUDE_ENTITIES, [], cv.entity_ids),
    (CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL, int),
    (
        CONF_PRESENCE_DEVICE_PLATFORMS,
        DEFAULT_PRESENCE_DEVICE_PLATFORMS,
        cv.ensure_list,
    ),
    (
        CONF_PRESENCE_SENSOR_DEVICE_CLASS,
        DEFAULT_PRESENCE_DEVICE_SENSOR_CLASS,
        cv.ensure_list,
    ),
    (
        CONF_ON_STATES,
        DEFAULT_ON_STATES,
        cv.ensure_list,
    ),
    (CONF_DARK_LUX_FLOOR, DEFAULT_DARK_LUX_FLOOR, int),
    (CONF_LEARN_DAYLIGHT_LUX, DEFAULT_LEARN_DAYLIGHT_LUX, bool),
    (CONF_DAYLIGHT_LUX_LEVEL, DEFAULT_DAYLIGHT_LUX_LEVEL, int),
    (CONF_MQTT_ROOM_PRESENCE, DEFAULT_MQTT_ROOM_PRESENCE, bool),
]

OPTIONS_AREA_META = [
    (CONF_CHILD_AREAS, [], cv.ensure_list),
    (CONF_CLEAR_TIMEOUT, DEFAULT_CLEAR_TIMEOUT, int),
    (CONF_EXTENDED_TIMEOUT, DEFAULT_EXTENDED_TIMEOUT, int),
    (CONF_ICON, DEFAULT_ICON, str),
    (sleep_lights.state_dim_level(), sleep_lights.default_dim_level, float),
    (CONF_BEDROOM_SLEEP_END_HOUR, DEFAULT_BEDROOM_SLEEP_END_HOUR, int),
    (accented_lights.entity_name(), "", cv.entity_id),
    (accented_lights.state_dim_level(), accented_lights.default_dim_level, float),
    (CONF_DARK_LUX_FLOOR, DEFAULT_DARK_LUX_FLOOR, int),
    (CONF_FAN_SUPPRESS_IN_SLEEP, DEFAULT_FAN_SUPPRESS_IN_SLEEP, bool),
]

INHERITABLE_CONF_KEYS = {
    sleep_lights.entity_name(),
    sleep_lights.state_dim_level(),
    CONF_BEDROOM_SLEEP_END_HOUR,
    bright_lights.entity_name(),
    bright_lights.state_dim_level(),
    accented_lights.entity_name(),
    accented_lights.state_dim_level(),
    CONF_CLEAR_TIMEOUT,
    CONF_EXTENDED_TIMEOUT,
    CONF_DARK_LUX_FLOOR,
    CONF_FAN_SUPPRESS_IN_SLEEP,
    CONF_HVAC_RUN_OVERHEAD_FANS,
    CONF_HVAC_OVERHEAD_FAN_SPEED,
    CONF_LINKED_CLIMATE_ENTITY,
}


OPTIONS_GROUP_CREATION = [
    (CONF_AGGREGATES_MIN_ENTITIES, DEFAULT_AGGREGATES_MIN_ENTITIES, int),
    (CONF_COVER_GROUPS, False, bool),
    (CONF_MEDIA_PLAYER_GROUPS, False, bool),
]

OPTIONS_CLIMATE_GROUP = [
    (CONF_CLIMATE_GROUPS_TURN_ON_STATE, DEFAULT_CLIMATE_GROUPS_TURN_ON_STATE, str),
    (CONF_HVAC_RUN_OVERHEAD_FANS, DEFAULT_HVAC_RUN_OVERHEAD_FANS, bool),
    (CONF_HVAC_OVERHEAD_FAN_SPEED, DEFAULT_HVAC_OVERHEAD_FAN_SPEED, int),
    (
        CONF_LINKED_CLIMATE_ENTITY,
        DEFAULT_LINKED_CLIMATE_ENTITY,
        vol.Any(cv.entity_id, None, ""),
    ),
]

OPTIONS_CLIMATE_GROUP_META = [
    (CONF_CLIMATE_GROUPS_TURN_ON_STATE, None, str),
    (CONF_HVAC_RUN_OVERHEAD_FANS, DEFAULT_HVAC_RUN_OVERHEAD_FANS, bool),
    (CONF_HVAC_OVERHEAD_FAN_SPEED, DEFAULT_HVAC_OVERHEAD_FAN_SPEED, int),
    (
        CONF_LINKED_CLIMATE_ENTITY,
        DEFAULT_LINKED_CLIMATE_ENTITY,
        vol.Any(cv.entity_id, None, ""),
    ),
]

OPTIONS_AREA_AWARE_MEDIA_PLAYER = [
    (CONF_NOTIFICATION_DEVICES, [], cv.entity_ids),
    (CONF_NOTIFY_STATES, DEFAULT_NOTIFY_STATES, cv.ensure_list),
]

OPTIONS_HUMIDITY = [
    (
        CONF_HUMIDITY_TREND_DOWN_CUT_OFF,
        DEFAULT_HUMIDITY_TREND_DOWN_CUT_OFF,
        float,
    ),
    (CONF_HUMIDITY_TREND_UP_CUT_OFF, DEFAULT_HUMIDITY_TREND_UP_CUT_OFF, float),
    (CONF_HUMIDITY_ZERO_WAIT_TIME, DEFAULT_HUMIDITY_ZERO_WAIT_TIME, int),
    (
        CONF_REFERENCE_HUMIDITY_SENSOR,
        DEFAULT_REFERENCE_HUMIDITY_SENSOR,
        vol.Any(cv.entity_id, None, ""),
    ),
    (CONF_HUMIDITY_DELTA_THRESHOLD, DEFAULT_HUMIDITY_DELTA_THRESHOLD, float),
    (CONF_HUMIDITY_DELTA_SHUTOFF, DEFAULT_HUMIDITY_DELTA_SHUTOFF, float),
    (CONF_HUMIDITY_DEADBAND, DEFAULT_HUMIDITY_DEADBAND, float),
    (CONF_HUMIDITY_MAX_FAN_TIME, DEFAULT_HUMIDITY_MAX_FAN_TIME, int),
    (CONF_HUMIDITY_PRESENCE_GATE_TIME, DEFAULT_HUMIDITY_PRESENCE_GATE_TIME, int),
    (CONF_LEARN_SHOWER_HUMIDITY, DEFAULT_LEARN_SHOWER_HUMIDITY, bool),
]


# Config Flow filters
CONFIG_FLOW_ENTITY_FILTER = [
    BINARY_SENSOR_DOMAIN,
    SENSOR_DOMAIN,
    SWITCH_DOMAIN,
    INPUT_BOOLEAN_DOMAIN,
]
CONFIG_FLOW_ENTITY_FILTER_EXT = [
    *CONFIG_FLOW_ENTITY_FILTER,
    LIGHT_DOMAIN,
    MEDIA_PLAYER_DOMAIN,
    CLIMATE_DOMAIN,
    SUN_DOMAIN,
]
