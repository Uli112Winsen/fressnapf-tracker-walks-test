"""Data update coordinator for Fressnapf Tracker integration."""

from collections import deque
from datetime import timedelta
import logging
from typing import override

from fressnapftracker import (
    ApiClient,
    Device,
    FressnapfTrackerError,
    FressnapfTrackerInvalidDeviceTokenError,
    Tracker,
)

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.httpx_client import get_async_client
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    SAMPLE_BUFFER,
    SCAN_INTERVAL_ACTIVE,
    SCAN_INTERVAL_IDLE,
    SERVICE_END,
)
from .walks import WalkTracker, parse_utc

_LOGGER = logging.getLogger(__name__)

SUBSCRIPTION_WARNING_DAYS = 30

type FressnapfTrackerConfigEntry = ConfigEntry[
    list[FressnapfTrackerDataUpdateCoordinator]
]


class FressnapfTrackerDataUpdateCoordinator(DataUpdateCoordinator[Tracker]):
    """Class to manage fetching data from the API."""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: FressnapfTrackerConfigEntry,
        device: Device,
        initial_data: Tracker,
        walk: WalkTracker,
    ) -> None:
        """Initialize."""
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=SCAN_INTERVAL_IDLE),
            config_entry=config_entry,
        )
        self.device = device
        self.client = ApiClient(
            serial_number=device.serialnumber,
            device_token=device.token,
            client=get_async_client(hass),
        )
        self.data = initial_data
        self.walk = walk
        # arrival times of positions, shown in the diagnostics to tune the walk detection
        self.samples: deque[dict[str, object]] = deque(maxlen=SAMPLE_BUFFER)
        self.update_subscription_issue(initial_data)
        self._process_position(initial_data)

    @property
    def _subscription_issue_id(self) -> str:
        """Return the issue ID for the expiring subscription."""
        return f"subscription_ending_{self.config_entry.entry_id}_{self.device.serialnumber}"

    def update_subscription_issue(self, tracker: Tracker) -> None:
        """Create or remove the repair issue for an ending subscription or service."""
        booking = tracker.servicebooking
        until = (
            parse_utc(booking.servicebooking_until)
            if booking is not None and booking.has_current_servicebooking
            else None
        )
        if until is None:
            self.delete_subscription_issue()
            return
        # Fressnapf shuts the service down on SERVICE_END, whatever the booking says.
        until_date = dt_util.as_local(until).date()
        service_ends_first = until_date >= SERVICE_END
        end = SERVICE_END if service_ends_first else until_date
        days = (end - dt_util.now().date()).days
        if days > SUBSCRIPTION_WARNING_DAYS or days < 0:
            self.delete_subscription_issue()
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._subscription_issue_id,
            config_entry_id=self.config_entry.entry_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=(
                "service_ending" if service_ends_first else "subscription_ending"
            ),
            translation_placeholders={
                "tracker_name": tracker.name,
                "days": str(days),
                "date": end.isoformat(),
            },
        )

    def delete_subscription_issue(self) -> None:
        """Remove the repair issue for the subscription."""
        ir.async_delete_issue(self.hass, DOMAIN, self._subscription_issue_id)

    @override
    async def _async_update_data(self) -> Tracker:
        try:
            tracker = await self.client.get_tracker()
        except FressnapfTrackerInvalidDeviceTokenError as exception:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN,
                translation_key="invalid_auth",
            ) from exception
        except FressnapfTrackerError as exception:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="api_error",
                translation_placeholders={"error_message": str(exception)},
            ) from exception
        self.update_subscription_issue(tracker)
        self._process_position(tracker)
        return tracker

    def _process_position(self, tracker: Tracker) -> None:
        """Feed the latest position into the walk statistics."""
        position = tracker.position
        if position is not None:
            sampled = position.sampled_at or position.timestamp or position.created_at
            if not self.samples or self.samples[-1]["sampled_at"] != sampled:
                self.samples.append(
                    {
                        "polled": dt_util.utcnow().isoformat(),
                        "sampled_at": sampled,
                        "accuracy": position.accuracy,
                    }
                )
            try:
                self.walk.process_points(
                    [
                        {
                            "sampled_at": sampled,
                            "lat": position.lat,
                            "lng": position.lng,
                            "h_pos_error": position.accuracy,
                        }
                    ]
                )
            except Exception:  # noqa: BLE001
                # statistics must never break the position and the other entities
                _LOGGER.exception("Could not update the walk statistics")
        try:
            self.walk.finish_idle()
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Could not update the walk statistics")
        seen = (
            tracker.led_activatable is not None and tracker.led_activatable.seen_recently
        )
        self.update_interval = timedelta(
            seconds=SCAN_INTERVAL_ACTIVE
            if seen or self.walk.is_walking
            else SCAN_INTERVAL_IDLE
        )
