# Fressnapf Tracker – walks and live tracking (test version)

An **unofficial test version** of the Home Assistant core integration `fressnapf_tracker`
(based on Home Assistant 2026.11, library `fressnapftracker==0.3.1`). It is a custom
component that overrides the built-in integration while it is installed. It exists to try
out two ideas discussed in
[eifinger/fressnapftracker#14](https://github.com/eifinger/fressnapftracker/issues/14) and
[#15](https://github.com/eifinger/fressnapftracker/issues/15). It is **not** a replacement
for the core integration and not meant for production use.

## What is added compared to the core integration

- **Walks** (`walks.py`): distance and walking time derived from the tracker's positions
  (total / day / week / month), a "last walk" sensor, a "walk in progress" binary sensor
  and the events `fressnapf_tracker_walk_started` / `fressnapf_tracker_walk_ended`.
  A walk counts as confirmed once the tracker is 100 m (straight line) away from where it started; time alone is not enough. GPS jitter and outliers are filtered.
  A walk ends after 10 minutes without progress, so short stops and the way home stay part of one walk.
  The last walk also reports its start and total duration (`last_walk_start`, `last_walk_total_min`).
- **Live tracking switch** (`live.py`, `switch.py`): calls `PUT .../enable_live_tracking/`
  (10 minutes, about one position every 20 seconds) and renews it before it ends.
  Because the library has no public method for this yet, the code uses the private
  `ApiClient._device_request`.
- **Faster polling** (`const.py`): 60 s, 20 s while the tracker is awake or a walk is running.
  This is only for testing; it is too aggressive as a default for everyone.

## Known limitation

The v2 API only returns the latest position per request. With the core's 15-minute polling a
walk cannot be measured accurately, which is why this version polls more often. See
issue #14 for the open question.

## Installation (test only)

1. Copy `custom_components/fressnapf_tracker` to `/config/custom_components/` (replace the
   folder if you already have one; keep a backup).
2. Restart Home Assistant.
3. Remove the folder again to go back to the built-in integration.

No credentials or personal data are included in this repository.
