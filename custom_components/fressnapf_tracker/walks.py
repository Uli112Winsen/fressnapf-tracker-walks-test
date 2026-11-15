"""Strecke und Spazierzeit eines Trackers (aus der It's-my-dog-Integration übernommen).

Reine Logik ohne Home-Assistant-Entitäten: Positionspunkte rein, Zähler und Ereignisse raus.
"""

from __future__ import annotations

from collections.abc import Callable
import copy
from datetime import UTC, datetime, timedelta
import logging
import math
from typing import Any

from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    EVENT_WALK_ENDED,
    EVENT_WALK_STARTED,
    STORAGE_KEY_PREFIX,
    STORAGE_VERSION,
    TRACK_FUTURE_TOLERANCE,
    TRACK_MAX_ACCURACY,
    TRACK_MAX_GAP,
    TRACK_MAX_SPEED,
    TRACK_MOVE_START,
    TRACK_STILL_WINDOW,
    TRACK_WALK_END_WINDOW,
    TRACK_WALK_MIN_DISTANCE,
    TRACK_WALK_MIN_TIME,
)

_LOGGER = logging.getLogger(__name__)

PERIODS = ("day", "week", "month")


def period_key(period: str, when: datetime) -> str:
    """Return the key of the period (local time) containing `when`."""
    loc = dt_util.as_local(when)
    if period == "day":
        return loc.date().isoformat()
    if period == "week":
        iso = loc.isocalendar()
        return f"{iso[0]}-W{iso[1]:02d}"
    return f"{loc.year}-{loc.month:02d}"


def period_start(period: str, when: datetime) -> datetime:
    """Return the start of the period (local time, weeks start on Monday)."""
    loc = dt_util.as_local(when)
    day = loc.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "day":
        return day
    if period == "week":
        return day - timedelta(days=day.weekday())
    return day.replace(day=1)


def parse_utc(value: Any) -> datetime | None:
    """Parse an ISO timestamp; timestamps without timezone are UTC."""
    if not value:
        return None
    try:
        parsed = dt_util.parse_datetime(str(value))
    except (ValueError, TypeError):
        return None
    if parsed is not None and parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def haversine(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Return the distance in meters."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _new_track() -> dict[str, Any]:
    return {"dist": 0.0, "time": 0.0, "ts": None, "lat": None, "lng": None, "per": {}}


class WalkTracker:
    """Counts distance and walking time of one tracker from its position points."""

    def __init__(
        self,
        device_id: str,
        fire: Callable[[str, dict[str, Any]], None],
        changed: Callable[[], None],
    ) -> None:
        """Initialize."""
        self.device_id = device_id
        self._fire = fire
        self._changed = changed
        self.tr: dict[str, Any] = _new_track()
        self._last_new: datetime | None = None  # when new points last arrived

    # ---- storage -------------------------------------------------------
    @classmethod
    def from_dict(
        cls,
        device_id: str,
        data: dict[str, Any],
        fire: Callable[[str, dict[str, Any]], None],
        changed: Callable[[], None],
    ) -> WalkTracker:
        """Restore a tracker from stored data."""
        obj = cls(device_id, fire, changed)
        t = data

        def num(key: str) -> float:
            try:
                value = float(t.get(key) or 0)
            except (TypeError, ValueError):
                return 0.0
            return value if math.isfinite(value) else 0.0

        def finite(value: Any) -> bool:
            return (
                isinstance(value, int | float)
                and not isinstance(value, bool)
                and math.isfinite(value)
            )

        def coord(key: str) -> float | None:
            try:
                return float(t[key])
            except (KeyError, TypeError, ValueError):
                return None

        per: dict[str, Any] = {}
        raw_per = t.get("per")
        if isinstance(raw_per, dict):
            for name in PERIODS:
                cur = raw_per.get(name)
                if (
                    isinstance(cur, dict)
                    and isinstance(cur.get("key"), str)
                    and finite(cur.get("d0"))
                    and finite(cur.get("t0"))
                ):
                    per[name] = dict(cur)
        raw_last = t.get("last")
        last: dict[str, Any] | None = None
        if isinstance(raw_last, dict):
            last = {}
            for key in ("end", "start"):
                if isinstance(raw_last.get(key), str):
                    last[key] = raw_last[key]
            for key in ("dist", "time", "total"):
                if finite(raw_last.get(key)):
                    last[key] = float(raw_last[key])
        obj.tr = {
            "dist": num("dist"),
            "time": num("time"),
            "ts": parse_utc(t.get("ts")),
            "lat": coord("lat"),
            "lng": coord("lng"),
            "per": per,
            "mv": bool(t.get("mv", False)),
            "alat": coord("alat"),
            "alng": coord("alng"),
            "pd": num("pd"),
            "pt": num("pt"),
            "aacc": num("aacc"),
            "lacc": num("lacc"),
            "qual": bool(t.get("qual", False)),
            "wlat": coord("wlat"),
            "wlng": coord("wlng"),
            "wd": num("wd"),
            "wt": num("wt"),
            "w0d": num("w0d"),
            "w0t": num("w0t"),
            "wts": parse_utc(t.get("wts")),
            "lp": parse_utc(t.get("lp")),
            "last": last,
        }
        tr = obj.tr
        if tr["ts"] is not None and tr["ts"] > dt_util.utcnow() + timedelta(
            seconds=TRACK_FUTURE_TOLERANCE
        ):
            tr["ts"] = None  # implausible timestamp in the future: start over
        if tr["ts"] is not None and (
            tr["lat"] is None
            or tr["lng"] is None
            or tr["alat"] is None
            or tr["alng"] is None
        ):
            # incomplete position state: start a fresh segment at the next point
            tr["ts"] = None
            tr["mv"] = tr["qual"] = False
        return obj

    def as_dict(self) -> dict[str, Any]:
        """Return the data to store."""
        t = self.tr
        return {
            "dist": round(t["dist"], 1),
            "time": round(t["time"], 1),
            "ts": t["ts"].isoformat() if t["ts"] else None,
            "lat": t["lat"],
            "lng": t["lng"],
            "per": copy.deepcopy(t.get("per") or {}),
            "mv": t.get("mv", False),
            "alat": t.get("alat"),
            "alng": t.get("alng"),
            "pd": round(t.get("pd", 0.0), 1),
            "pt": round(t.get("pt", 0.0), 1),
            "aacc": round(t.get("aacc", 0.0), 1),
            "lacc": round(t.get("lacc", 0.0), 1),
            "qual": t.get("qual", False),
            "wlat": t.get("wlat"),
            "wlng": t.get("wlng"),
            "wd": round(t.get("wd", 0.0), 1),
            "wt": round(t.get("wt", 0.0), 1),
            "w0d": round(t.get("w0d", 0.0), 1),
            "w0t": round(t.get("w0t", 0.0), 1),
            "wts": t["wts"].isoformat() if t.get("wts") else None,
            "lp": t["lp"].isoformat() if t.get("lp") else None,
            "last": copy.deepcopy(t.get("last")),
        }

    # ---- values --------------------------------------------------------
    @property
    def distance(self) -> float:
        """Total distance in meters."""
        return self.tr["dist"]

    @property
    def walk_time(self) -> float:
        """Total walking time in seconds."""
        return self.tr["time"]

    @property
    def is_walking(self) -> bool:
        """Return True while a confirmed walk is running."""
        return bool(self.tr.get("mv") and self.tr.get("qual"))

    @property
    def last_walk(self) -> dict[str, Any]:
        """Return the last finished walk (end, dist, time)."""
        return self.tr.get("last") or {}

    def period_value(self, period: str, field: str) -> float:
        """Return distance (m, field 'dist') or time (s, field 'time') of the current period."""
        cur = (self.tr.get("per") or {}).get(period)
        if not cur or cur["key"] != period_key(period, dt_util.now()):
            return 0.0
        base = cur.get("d0" if field == "dist" else "t0", 0.0)
        return max(self.tr[field] - base, 0.0)

    # ---- counting ------------------------------------------------------
    def _roll(self, when: datetime) -> None:
        """Start a new day/week/month period by remembering the counter as base."""
        tr = self.tr
        per = tr.setdefault("per", {})
        for p in PERIODS:
            key = period_key(p, when)
            if per.get(p, {}).get("key") != key:
                per[p] = {"key": key, "d0": tr["dist"], "t0": tr["time"]}

    def process_points(self, positions: list[dict[str, Any]]) -> None:
        """Add all new positions in chronological order to distance and time."""
        pts: list[tuple[datetime, float, float, float]] = []
        limit = dt_util.utcnow() + timedelta(seconds=TRACK_FUTURE_TOLERANCE)
        for p in positions:
            ts = parse_utc(p.get("sampled_at"))
            try:
                lat, lng = float(p["lat"]), float(p["lng"])
            except (KeyError, TypeError, ValueError):
                continue
            try:
                acc = float(p.get("h_pos_error") or 0)
            except (TypeError, ValueError):
                acc = 0.0
            if acc > TRACK_MAX_ACCURACY:
                continue  # too inaccurate (e.g. first fix after waking up)
            if ts is not None and ts <= limit:
                pts.append((ts, lat, lng, acc))
        if not pts:
            return
        pts.sort(key=lambda x: x[0])
        tr = self.tr
        if tr["ts"] is None:
            # first run: remember the newest point as start, do not count old points
            tr["ts"], tr["lat"], tr["lng"], tr["lacc"] = pts[-1]
            self._start_segment()
            self._roll(pts[-1][0])
            self._changed()
            return
        changed = False
        for ts, lat, lng, acc in pts:
            if ts <= tr["ts"]:
                continue
            dt = (ts - tr["ts"]).total_seconds()
            if dt > TRACK_MAX_GAP:
                # gap (tracker slept): new segment, add nothing
                if tr.get("mv"):
                    self._stop_walk(tr["ts"], commit=True)
                tr["ts"], tr["lat"], tr["lng"] = ts, lat, lng
                tr["lacc"] = acc
                self._start_segment()
                tr["aacc"] = acc
                changed = True
                continue
            step = haversine(tr["lat"], tr["lng"], lat, lng)
            if step / dt > TRACK_MAX_SPEED:
                continue  # GPS outlier, drop point
            from_anchor = haversine(tr["alat"], tr["alng"], lat, lng)
            # threshold grows with the inaccuracy of start point and current point
            thr = max(TRACK_MOVE_START, tr.get("aacc", 0.0) + acc)
            if tr.get("mv"):
                # on the move: remember step, book it only on progress (or at the end)
                tr["pd"] = tr.get("pd", 0.0) + step
                tr["pt"] = tr.get("pt", 0.0) + dt
                if from_anchor >= thr:
                    tr["lp"] = ts  # time of last progress (end when standing still)
                    if tr.get("qual"):
                        self._commit(ts)
                    else:
                        tr["wd"] = tr.get("wd", 0.0) + tr["pd"]
                        tr["wt"] = tr.get("wt", 0.0) + tr["pt"]
                        tr["pd"] = tr["pt"] = 0.0
                    tr["alat"], tr["alng"], tr["aacc"] = lat, lng, acc
                    if not tr.get("qual"):
                        self._maybe_qualify(ts, lat, lng)
                elif tr["pt"] > (
                    TRACK_WALK_END_WINDOW if tr.get("qual") else TRACK_STILL_WINDOW
                ):
                    # standing still for long: drop remembered noise
                    tr["pd"] = tr["pt"] = 0.0
                    self._stop_walk(ts, commit=False)
                    tr["alat"], tr["alng"], tr["aacc"] = lat, lng, acc
            else:
                tr["pt"] = tr.get("pt", 0.0) + dt
                if from_anchor >= thr:
                    # started moving: remember straight line from start point (candidate)
                    tr["mv"] = True
                    tr["qual"] = False
                    tr["wlat"], tr["wlng"] = tr["alat"], tr["alng"]
                    tr["wd"], tr["wt"] = from_anchor, tr["pt"]
                    tr["wts"] = ts - timedelta(seconds=tr["pt"])
                    tr["lp"] = ts
                    tr["pd"] = tr["pt"] = 0.0
                    tr["alat"], tr["alng"], tr["aacc"] = lat, lng, acc
                    self._maybe_qualify(ts, lat, lng)
                elif tr["pt"] > TRACK_STILL_WINDOW:
                    # no real movement for long: new start point, drop noise
                    tr["pt"] = 0.0
                    tr["alat"], tr["alng"], tr["aacc"] = lat, lng, acc
            tr["ts"], tr["lat"], tr["lng"] = ts, lat, lng
            tr["lacc"] = acc
            changed = True
        if changed:
            self._last_new = dt_util.utcnow()
            self._changed()

    def finish_idle(self) -> None:
        """End a walk when the tracker sent nothing for more than TRACK_MAX_GAP."""
        tr = self.tr
        if not (tr.get("mv") and tr.get("ts")):
            return
        # What counts is when something last arrived, not the measurement time:
        # late delivered points must not end a running walk.
        ref = max(tr["ts"], self._last_new or tr["ts"])
        if (dt_util.utcnow() - ref).total_seconds() > TRACK_MAX_GAP:
            self._stop_walk(tr["ts"], commit=True)
            self._start_segment()
            self._changed()

    def finish_all(self) -> None:
        """End a running walk (tracker removed)."""
        tr = self.tr
        if tr.get("mv") and tr.get("ts"):
            self._stop_walk(tr["ts"], commit=True)

    def _begin_walk(self, when: datetime) -> None:
        tr = self.tr
        tr["w0d"], tr["w0t"] = tr["dist"], tr["time"]
        started = tr.get("wts") or when
        self._fire(
            EVENT_WALK_STARTED,
            {"serial_number": self.device_id, "started": started.isoformat()},
        )

    def _end_walk(self, when: datetime) -> None:
        """Walk finished: remember result and fire the event."""
        tr = self.tr
        dist = max(tr["dist"] - tr.get("w0d", tr["dist"]), 0.0)
        secs = max(tr["time"] - tr.get("w0t", tr["time"]), 0.0)
        started = tr.get("wts")
        total = max((when - started).total_seconds(), secs) if started else secs
        tr["last"] = {
            "start": started.isoformat() if started else None,
            "end": when.isoformat(),
            "dist": round(dist, 1),
            "time": round(secs, 1),
            "total": round(total, 1),
        }
        self._fire(
            EVENT_WALK_ENDED,
            {
                "serial_number": self.device_id,
                "distance_m": round(dist, 1),
                "duration_s": round(secs, 1),
                "total_duration_s": round(total, 1),
                "ended": when.isoformat(),
            },
        )

    def _maybe_qualify(self, when: datetime, lat: float, lng: float) -> None:
        """Candidate becomes a walk when far enough from start or long enough on the move."""
        tr = self.tr
        if tr.get("qual") or tr.get("wlat") is None:
            return
        far = haversine(tr["wlat"], tr["wlng"], lat, lng) >= TRACK_WALK_MIN_DISTANCE
        long_enough = tr.get("wt", 0.0) >= TRACK_WALK_MIN_TIME
        if not (far or long_enough):
            return
        tr["qual"] = True
        self._roll(when)
        self._begin_walk(when)
        tr["dist"] += tr.get("wd", 0.0)
        tr["time"] += tr.get("wt", 0.0)
        tr["wd"] = tr["wt"] = 0.0

    def _stop_walk(self, when: datetime, commit: bool) -> None:
        """Stop moving. Confirmed walk: end event; candidate: discard everything."""
        tr = self.tr
        if tr.get("qual"):
            if commit:
                self._commit(when)
                end = when
            else:
                # ended by standing still: the last progress counts, not the detection
                end = min(tr.get("lp") or when, when)
            self._end_walk(end)
        tr["mv"] = False
        tr["qual"] = False
        tr["wts"] = None
        tr["lp"] = None
        tr["wd"] = tr["wt"] = 0.0
        tr["pd"] = tr["pt"] = 0.0

    def _commit(self, when: datetime) -> None:
        """Book remembered distance/time (counters only grow, they never shrink)."""
        tr = self.tr
        self._roll(when)
        tr["dist"] += tr.get("pd", 0.0)
        tr["time"] += tr.get("pt", 0.0)
        tr["pd"] = tr["pt"] = 0.0

    def _start_segment(self) -> None:
        """New segment: start point = current point, not on the move yet."""
        tr = self.tr
        tr["mv"] = False
        tr["qual"] = False
        tr["wd"] = tr["wt"] = 0.0
        tr["alat"], tr["alng"] = tr["lat"], tr["lng"]
        tr["aacc"] = tr.get("lacc", 0.0)
        tr["pd"] = tr["pt"] = 0.0


class WalkStore:
    """Persistent walk counters of all trackers of one config entry."""

    def __init__(self, hass: Any, entry_id: str) -> None:
        """Initialize."""
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{STORAGE_KEY_PREFIX}{entry_id}"
        )
        self._stored: dict[str, Any] = {}
        self.trackers: dict[str, WalkTracker] = {}

    async def async_load(self) -> None:
        """Load the stored counters."""
        data = await self._store.async_load()
        self._stored = data if isinstance(data, dict) else {}

    def _data(self) -> dict[str, Any]:
        data = dict(self._stored)
        data.update({key: tr.as_dict() for key, tr in self.trackers.items()})
        return data

    def schedule_save(self) -> None:
        """Save soon (delayed)."""
        self._store.async_delay_save(self._data, 30)

    async def async_save(self) -> None:
        """Save immediately (unload)."""
        await self._store.async_save(self._data())

    async def async_remove(self) -> None:
        """Delete the stored counters."""
        await self._store.async_remove()

    def tracker(self, device_id: str) -> WalkTracker:
        """Return the (restored) tracker for a device."""
        if device_id not in self.trackers:
            fire = self._hass.bus.async_fire
            restored: WalkTracker | None = None
            if isinstance(self._stored.get(device_id), dict):
                try:
                    restored = WalkTracker.from_dict(
                        device_id, self._stored[device_id], fire, self.schedule_save
                    )
                except (TypeError, ValueError, KeyError, AttributeError):
                    _LOGGER.warning("Discarding unreadable walk statistics of a tracker")
            if restored is not None:
                self.trackers[device_id] = restored
            else:
                self.trackers[device_id] = WalkTracker(
                    device_id, fire, self.schedule_save
                )
        return self.trackers[device_id]

    def forget(self, device_id: str) -> None:
        """Delete the counters of a removed tracker."""
        if (tracker := self.trackers.pop(device_id, None)) is not None:
            tracker.finish_all()
        self._stored.pop(device_id, None)
        self.schedule_save()
