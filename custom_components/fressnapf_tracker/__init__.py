"""The Fressnapf Tracker integration."""

import logging

from fressnapftracker import (
    ApiClient,
    AuthClient,
    Device,
    FressnapfTrackerAuthenticationError,
    FressnapfTrackerError,
    FressnapfTrackerInvalidTrackerResponseError,
    Tracker,
)

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ACCESS_TOKEN, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.helpers.httpx_client import get_async_client
from homeassistant.helpers.issue_registry import IssueSeverity, async_create_issue

from .const import CONF_USER_ID, DOMAIN
from .coordinator import (
    FressnapfTrackerConfigEntry,
    FressnapfTrackerDataUpdateCoordinator,
)
from .walks import WalkStore

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.DEVICE_TRACKER,
    Platform.LIGHT,
    Platform.SENSOR,
    Platform.SWITCH,
]

_LOGGER = logging.getLogger(__name__)


async def _get_valid_tracker(
    hass: HomeAssistant, entry: FressnapfTrackerConfigEntry, device: Device
) -> Tracker | None:
    """Test if the tracker returns valid data and return it.

    Malformed data might indicate the tracker is broken or
    hasn't been properly registered with the app.
    """
    client = ApiClient(
        serial_number=device.serialnumber,
        device_token=device.token,
        client=get_async_client(hass),
    )
    try:
        return await client.get_tracker()
    except FressnapfTrackerInvalidTrackerResponseError:
        _LOGGER.warning(
            "Tracker with serialnumber %s is invalid. Consider removing it via the App",
            device.serialnumber,
        )
        async_create_issue(
            hass,
            DOMAIN,
            f"invalid_fressnapf_tracker_{device.serialnumber}",
            config_entry_id=entry.entry_id,
            issue_domain=DOMAIN,
            learn_more_url="https://www.home-assistant.io/integrations/fressnapf_tracker/",
            is_fixable=False,
            severity=IssueSeverity.WARNING,
            translation_key="invalid_fressnapf_tracker",
            translation_placeholders={
                "tracker_id": device.serialnumber,
            },
        )
        return None
    except FressnapfTrackerError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="api_error",
            translation_placeholders={"error_message": str(err)},
        ) from err


async def async_setup_entry(
    hass: HomeAssistant, entry: FressnapfTrackerConfigEntry
) -> None:
    """Set up Fressnapf Tracker from a config entry."""
    auth_client = AuthClient(client=get_async_client(hass))
    try:
        devices = await auth_client.get_devices(
            user_id=entry.data[CONF_USER_ID],
            user_access_token=entry.data[CONF_ACCESS_TOKEN],
        )
    except FressnapfTrackerAuthenticationError as exception:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN,
            translation_key="invalid_auth",
        ) from exception
    except FressnapfTrackerError as exception:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="api_error",
            translation_placeholders={"error_message": str(exception)},
        ) from exception

    store = WalkStore(hass, entry.entry_id)
    await store.async_load()
    coordinators: list[FressnapfTrackerDataUpdateCoordinator] = []
    for device in devices:
        tracker = await _get_valid_tracker(hass, entry, device)
        if tracker is None:
            continue
        coordinator = FressnapfTrackerDataUpdateCoordinator(
            hass,
            entry,
            device,
            initial_data=tracker,
            walk=store.tracker(device.serialnumber),
        )
        coordinators.append(coordinator)

    entry.runtime_data = coordinators
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = store
    entry.async_on_unload(store.async_save)

    @callback
    def _forget_store() -> None:
        """Drop the store reference (must return None for async_on_unload)."""
        hass.data[DOMAIN].pop(entry.entry_id, None)

    entry.async_on_unload(_forget_store)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(
    hass: HomeAssistant, entry: FressnapfTrackerConfigEntry
) -> None:
    """Unload a config entry."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
    for coordinator in entry.runtime_data:
        coordinator.delete_subscription_issue()


async def async_remove_entry(hass: HomeAssistant, entry: FressnapfTrackerConfigEntry) -> None:
    """Delete the stored walk statistics together with the entry."""
    await WalkStore(hass, entry.entry_id).async_remove()


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: FressnapfTrackerConfigEntry, device_entry: DeviceEntry
) -> bool:
    """Allow removing a device only if its tracker is no longer in the account."""
    if entry.state is not ConfigEntryState.LOADED:
        # Without the loaded entry we cannot tell which trackers are still
        # in the account, so no device is removed
        return False
    coordinators = entry.runtime_data
    serial_numbers = {coordinator.device.serialnumber for coordinator in coordinators}
    stale = [
        identifier
        for domain, identifier in device_entry.identifiers
        if domain == DOMAIN
    ]
    if any(identifier in serial_numbers for identifier in stale):
        return False
    store: WalkStore | None = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if store is not None:
        for identifier in stale:
            store.forget(identifier)
    return True
