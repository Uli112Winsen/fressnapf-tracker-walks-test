"""Binary Sensor platform for fressnapf_tracker."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, override

from fressnapftracker import Tracker

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import (
    FressnapfTrackerConfigEntry,
    FressnapfTrackerDataUpdateCoordinator,
)
from .entity import FressnapfTrackerBaseEntity, FressnapfTrackerEntity

# Coordinator is used to centralize the data updates
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class FressnapfTrackerBinarySensorDescription(BinarySensorEntityDescription):
    """Class describing Fressnapf Tracker binary_sensor entities."""

    value_fn: Callable[[Tracker], bool | None]
    exists_fn: Callable[[Tracker], bool] = lambda _: True


BINARY_SENSOR_ENTITY_DESCRIPTIONS: tuple[
    FressnapfTrackerBinarySensorDescription, ...
] = (
    FressnapfTrackerBinarySensorDescription(
        key="charging",
        device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.charging,
    ),
    FressnapfTrackerBinarySensorDescription(
        key="seen_recently",
        translation_key="seen_recently",
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=lambda data: data.led_activatable is not None,
        value_fn=lambda data: (
            data.led_activatable.seen_recently
            if data.led_activatable is not None
            else None
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FressnapfTrackerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Fressnapf Tracker binary_sensors."""

    async_add_entities(
        FressnapfTrackerBinarySensor(coordinator, sensor_description)
        for sensor_description in BINARY_SENSOR_ENTITY_DESCRIPTIONS
        for coordinator in entry.runtime_data
        if sensor_description.exists_fn(coordinator.data)
    )
    async_add_entities(WalkingBinarySensor(coordinator) for coordinator in entry.runtime_data)


class FressnapfTrackerBinarySensor(FressnapfTrackerEntity, BinarySensorEntity):
    """Fressnapf Tracker binary_sensor for general information."""

    entity_description: FressnapfTrackerBinarySensorDescription

    @property
    @override
    def is_on(self) -> bool | None:
        """Return True if the binary sensor is on."""
        return self.entity_description.value_fn(self.coordinator.data)


class WalkingBinarySensor(FressnapfTrackerBaseEntity, BinarySensorEntity):
    """On while a confirmed walk is running."""

    _attr_translation_key = "walking"

    def __init__(self, coordinator: FressnapfTrackerDataUpdateCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{self.id}_walking"

    @property
    @override
    def is_on(self) -> bool:
        """Return True while walking."""
        return self.coordinator.walk.is_walking

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the last finished walk."""
        last = self.coordinator.walk.last_walk
        return {
            "last_walk_start": last.get("start"),
            "last_walk_end": last.get("end"),
            "last_walk_distance_km": round(last["dist"] / 1000, 3) if "dist" in last else None,
            "last_walk_duration_min": round(last["time"] / 60, 1) if "time" in last else None,
            "last_walk_total_min": round(last["total"] / 60, 1) if "total" in last else None,
        }
