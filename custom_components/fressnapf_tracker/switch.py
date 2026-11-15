"""Switch platform for Fressnapf Tracker."""

from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any, override

from fressnapftracker import FressnapfTrackerError

from homeassistant.components.switch import (
    SwitchDeviceClass,
    SwitchEntity,
    SwitchEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import CALLBACK_TYPE, HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .coordinator import (
    FressnapfTrackerConfigEntry,
    FressnapfTrackerDataUpdateCoordinator,
)
from .entity import FressnapfTrackerBaseEntity, FressnapfTrackerEntity
from .live import async_enable_live_tracking
from .services import handle_fressnapf_tracker_exception

PARALLEL_UPDATES = 1

_LOGGER = logging.getLogger(__name__)

# Live tracking runs for 10 minutes; renew it before it ends.
LIVE_RENEW_INTERVAL = timedelta(minutes=8)

SWITCH_ENTITY_DESCRIPTION = SwitchEntityDescription(
    translation_key="energy_saving",
    entity_category=EntityCategory.CONFIG,
    device_class=SwitchDeviceClass.SWITCH,
    key="energy_saving",
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FressnapfTrackerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Fressnapf Tracker switches."""

    async_add_entities(
        FressnapfTrackerSwitch(coordinator, SWITCH_ENTITY_DESCRIPTION)
        for coordinator in entry.runtime_data
        if coordinator.data.tracker_settings.features.energy_saving_mode
    )
    async_add_entities(
        FressnapfTrackerLiveSwitch(coordinator) for coordinator in entry.runtime_data
    )


class FressnapfTrackerSwitch(FressnapfTrackerEntity, SwitchEntity):
    """Fressnapf Tracker switch."""

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on the device."""
        try:
            await self.coordinator.client.set_energy_saving(True)
        except FressnapfTrackerError as e:
            handle_fressnapf_tracker_exception(e)
        await self.coordinator.async_request_refresh()

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off the device."""
        try:
            await self.coordinator.client.set_energy_saving(False)
        except FressnapfTrackerError as e:
            handle_fressnapf_tracker_exception(e)
        await self.coordinator.async_request_refresh()

    @property
    @override
    def is_on(self) -> bool:
        """Return true if device is on."""
        if TYPE_CHECKING:
            # The entity is not created if energy_saving is None
            assert self.coordinator.data.energy_saving is not None
        return self.coordinator.data.energy_saving.value == 1


class FressnapfTrackerLiveSwitch(
    FressnapfTrackerBaseEntity, SwitchEntity, RestoreEntity
):
    """Keep live tracking running by renewing it before it ends.

    The Fressnapf API only knows "enable for 10 minutes" and has no way to
    stop it or to read whether it is running. The switch therefore shows
    whether Home Assistant renews live tracking; after switching off, the
    tracker may keep reporting quickly for up to 10 more minutes.
    """

    _attr_translation_key = "live_tracking"

    def __init__(self, coordinator: FressnapfTrackerDataUpdateCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{self.id}_live_tracking"
        self._attr_is_on = False
        self._unsub: CALLBACK_TYPE | None = None
        self._last_renewed: datetime | None = None

    @override
    async def async_added_to_hass(self) -> None:
        """Resume renewing after a restart if it was on."""
        await super().async_added_to_hass()
        if (state := await self.async_get_last_state()) and state.state == "on":
            self._attr_is_on = True
            self._start_renewal()
            self.coordinator.config_entry.async_create_background_task(
                self.hass, self._async_renew(), "fressnapf_tracker_live_resume"
            )

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Stop renewing."""
        self._stop_renewal()

    def _start_renewal(self) -> None:
        self._stop_renewal()
        self._unsub = async_track_time_interval(
            self.hass, self._async_renew, LIVE_RENEW_INTERVAL
        )

    def _stop_renewal(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None

    async def _async_enable(self) -> None:
        await async_enable_live_tracking(self.coordinator.client)

    async def _async_renew(self, _now: datetime | None = None) -> None:
        try:
            await self._async_enable()
        except ConfigEntryAuthFailed:
            # Token expired: stop renewing and let the user sign in again. The
            # switch stays on, so renewing resumes after the re-authentication.
            self._stop_renewal()
            self.coordinator.config_entry.async_start_reauth(self.hass)
            return
        except HomeAssistantError as err:
            _LOGGER.warning("Could not renew live tracking: %s", err)
            return
        self._last_renewed = dt_util.utcnow()
        self.async_write_ha_state()

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start live tracking and keep renewing it."""
        try:
            await self._async_enable()
        except ConfigEntryAuthFailed:
            self.coordinator.config_entry.async_start_reauth(self.hass)
            raise
        self._last_renewed = dt_util.utcnow()
        self._attr_is_on = True
        self._start_renewal()
        self.async_write_ha_state()
        await self.coordinator.async_request_refresh()

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop renewing; live tracking ends by itself within 10 minutes."""
        self._stop_renewal()
        self._attr_is_on = False
        self.async_write_ha_state()

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return when live tracking was last started or renewed."""
        return {
            "last_renewed": (
                self._last_renewed.isoformat() if self._last_renewed else None
            )
        }
