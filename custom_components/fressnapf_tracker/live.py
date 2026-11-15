"""Live tracking of a Fressnapf tracker.

The library does not support live tracking yet. The Fressnapf app starts it with
a PUT to enable_live_tracking, which keeps the tracker reporting a position
about every 20 seconds for 10 minutes. Until the library has a method for it,
the request is sent with the library's own device request helper, so it is
signed exactly like every other device call.
"""

from __future__ import annotations

from fressnapftracker import ApiClient, FressnapfTrackerError

from .services import handle_fressnapf_tracker_exception


async def async_enable_live_tracking(client: ApiClient) -> None:
    """Start (or restart) live tracking for 10 minutes."""
    try:
        await client._device_request("PUT", "/enable_live_tracking/")  # noqa: SLF001
    except FressnapfTrackerError as err:
        handle_fressnapf_tracker_exception(err)
