"""Sensor platform for fressnapf_tracker."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import override

from fressnapftracker import Tracker

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfLength, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import (
    FressnapfTrackerConfigEntry,
    FressnapfTrackerDataUpdateCoordinator,
)
from .entity import FressnapfTrackerBaseEntity, FressnapfTrackerEntity
from .walks import PERIODS, parse_utc, period_start

# Coordinator is used to centralize the data updates
PARALLEL_UPDATES = 0


def _parse_timestamp(value: str | None) -> datetime | None:
    """Parse an API timestamp, assuming UTC if no timezone is given."""
    if value is None or (parsed := dt_util.parse_datetime(value)) is None:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


@dataclass(frozen=True, kw_only=True)
class FressnapfTrackerSensorDescription(SensorEntityDescription):
    """Class describing Fressnapf Tracker sensor entities."""

    value_fn: Callable[[Tracker], int | datetime | None]
    exists_fn: Callable[[Tracker], bool] = lambda _: True


SENSOR_ENTITY_DESCRIPTIONS: tuple[FressnapfTrackerSensorDescription, ...] = (
    FressnapfTrackerSensorDescription(
        key="battery",
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.battery,
    ),
    FressnapfTrackerSensorDescription(
        key="last_seen",
        translation_key="last_seen",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: _parse_timestamp(data.last_seen_timestamp),
    ),
    FressnapfTrackerSensorDescription(
        key="subscription_end",
        translation_key="subscription_end",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=lambda data: data.servicebooking is not None,
        value_fn=lambda data: (
            _parse_timestamp(data.servicebooking.servicebooking_until)
            if data.servicebooking is not None
            else None
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FressnapfTrackerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Fressnapf Tracker sensors."""

    async_add_entities(
        FressnapfTrackerSensor(coordinator, sensor_description)
        for sensor_description in SENSOR_ENTITY_DESCRIPTIONS
        for coordinator in entry.runtime_data
        if sensor_description.exists_fn(coordinator.data)
    )
    for coordinator in entry.runtime_data:
        async_add_entities(
            [
                DistanceTotalSensor(coordinator),
                WalkTimeTotalSensor(coordinator),
                LastWalkEndSensor(coordinator),
                LastWalkDistanceSensor(coordinator),
                LastWalkDurationSensor(coordinator),
                *(PeriodDistanceSensor(coordinator, p) for p in PERIODS),
                *(PeriodWalkTimeSensor(coordinator, p) for p in PERIODS),
            ]
        )


class FressnapfTrackerSensor(FressnapfTrackerEntity, SensorEntity):
    """fressnapf_tracker sensor for general information."""

    entity_description: FressnapfTrackerSensorDescription

    @property
    @override
    def native_value(self) -> int | datetime | None:
        """Return the state of the resources if it has been received yet."""
        return self.entity_description.value_fn(self.coordinator.data)


class _WalkSensor(FressnapfTrackerBaseEntity, SensorEntity):
    """Base for sensors computed from the walk statistics."""

    def __init__(
        self, coordinator: FressnapfTrackerDataUpdateCoordinator, key: str
    ) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._attr_translation_key = key
        self._attr_unique_id = f"{self.id}_{key}"


class DistanceTotalSensor(_WalkSensor):
    """Total distance of all walks."""

    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.KILOMETERS
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: FressnapfTrackerDataUpdateCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator, "distance_total")

    @property
    @override
    def native_value(self) -> float:
        """Return the distance in km."""
        return round(self.coordinator.walk.distance / 1000, 3)


class WalkTimeTotalSensor(_WalkSensor):
    """Total walking time."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: FressnapfTrackerDataUpdateCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator, "walk_time_total")

    @property
    @override
    def native_value(self) -> float:
        """Return the time in hours."""
        return round(self.coordinator.walk.walk_time / 3600, 4)


class PeriodDistanceSensor(_WalkSensor):
    """Distance in the current day, week or month."""

    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.KILOMETERS
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    def __init__(
        self, coordinator: FressnapfTrackerDataUpdateCoordinator, period: str
    ) -> None:
        """Initialize."""
        super().__init__(coordinator, f"distance_{period}")
        self._period = period

    @property
    @override
    def native_value(self) -> float:
        """Return the distance in km."""
        return round(self.coordinator.walk.period_value(self._period, "dist") / 1000, 3)

    @property
    @override
    def last_reset(self) -> datetime:
        """Return the start of the period."""
        return period_start(self._period, dt_util.now())


class PeriodWalkTimeSensor(_WalkSensor):
    """Walking time in the current day, week or month."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    def __init__(
        self, coordinator: FressnapfTrackerDataUpdateCoordinator, period: str
    ) -> None:
        """Initialize."""
        super().__init__(coordinator, f"walk_time_{period}")
        self._period = period

    @property
    @override
    def native_value(self) -> float:
        """Return the time in hours."""
        return round(self.coordinator.walk.period_value(self._period, "time") / 3600, 4)

    @property
    @override
    def last_reset(self) -> datetime:
        """Return the start of the period."""
        return period_start(self._period, dt_util.now())


class LastWalkEndSensor(_WalkSensor):
    """When the last walk ended."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: FressnapfTrackerDataUpdateCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator, "last_walk_end")

    @property
    @override
    def native_value(self) -> datetime | None:
        """Return the end of the last walk."""
        return parse_utc(self.coordinator.walk.last_walk.get("end"))


class LastWalkDistanceSensor(_WalkSensor):
    """Distance of the last walk."""

    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.KILOMETERS
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: FressnapfTrackerDataUpdateCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator, "last_walk_distance")

    @property
    @override
    def native_value(self) -> float | None:
        """Return the distance in km."""
        last = self.coordinator.walk.last_walk
        return round(last["dist"] / 1000, 3) if "dist" in last else None


class LastWalkDurationSensor(_WalkSensor):
    """Duration of the last walk."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator: FressnapfTrackerDataUpdateCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator, "last_walk_duration")

    @property
    @override
    def native_value(self) -> float | None:
        """Return the duration in minutes."""
        last = self.coordinator.walk.last_walk
        return round(last["time"] / 60, 1) if "time" in last else None
