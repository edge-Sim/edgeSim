"""Source-side fleet simulation. A disconnected device still calls tick()."""
from collections import deque
from copy import deepcopy
from datetime import datetime, timezone
from math import isfinite
from random import Random
from uuid import uuid4


# metric -> (unit, lower bound, upper bound)
METRICS = {
    "vibration": ("mm/s", 0, 25),
    "temperature": ("°C", -20, 120),
    "humidity": ("%", 0, 100),
    "pressure": ("kPa", 50, 400),
    "draw": ("kW", 0, 50),
    "voltage": ("V", 380, 420),
    "flow": ("L/min", 0, 500),
    "particulates": ("µg/m³", 0, 300),
    "co2": ("ppm", 400, 2000),
}
KINDS = {
    "vibration": ("vibration", "temperature"), "thermal": ("temperature", "humidity"),
    "pressure": ("pressure",), "power": ("draw", "voltage"),
    "flow": ("flow",), "air_quality": ("particulates", "co2"),
}
SITES = {
    "Outpost": ("thermal", "air_quality", "thermal", "power", "pressure", "flow", "air_quality", "thermal"),
    "Factory": ("power", "thermal", "vibration", "flow", "pressure", "vibration", "power", "flow"),
    "Remote": ("thermal", "air_quality", "power", "flow", "pressure", "thermal", "air_quality", "power"),
}


def device_rows():
    """Create the device registry with the same keys as the source-side fleet."""
    rows = []
    for site, kinds in SITES.items():
        for number, kind in enumerate(kinds, 1):
            identifier = f"{site[0]}-{number}"
            rows.append(dict(id=identifier, site=site, name=f"{site} {number}", kind=kind,
                             status="online", config={"thresholds": {"pressure": 300} if identifier == "R-5" else {}}))
    return rows


def bounds(kind, metric):
    unit, low, high = METRICS[metric]
    if (kind, metric) == ("vibration", "temperature"):
        low, high = 20, 95
    return unit, low, high


class Fleet:
    """Emit ordered source events per tick. Time and delivery are caller-controlled."""

    def __init__(self, seed=42, session_id=None):
        self._session = session_id if session_id is not None else uuid4().hex
        self._rows = {row["id"]: row for row in device_rows()}
        self._rng = {key: Random(f"{seed}:{key}") for key in self._rows}
        self._values = {}
        self._windows = {key: deque(maxlen=5) for key in self._rows}
        self._ticks = {key: 0 for key in self._rows}
        self._forced = {}
        for key, row in self._rows.items():
            for metric in KINDS[row["kind"]]:
                _, low, high = bounds(row["kind"], metric)
                self._values[key, metric] = low + (high - low) * self._rng[key].uniform(0.25, 0.55)

    def configure(self, device_id, patch):
        """Apply an operator config patch and return the complete new config."""
        row = self._rows[device_id]
        new = deepcopy(row["config"])
        changes = deepcopy(patch)
        if "thresholds" in changes:
            thresholds = changes.pop("thresholds")
            if not isinstance(thresholds, dict):
                raise ValueError("thresholds must be a metric-to-number mapping")
            for metric, value in thresholds.items():
                if metric not in KINDS[row["kind"]]:
                    raise ValueError(f"{device_id} does not measure {metric}")
                if isinstance(value, bool) or not isinstance(value, (float, int)) or not isfinite(value):
                    raise ValueError("threshold must be a finite number")
            new["thresholds"].update(thresholds)
        new.update(changes)
        row["config"] = new
        return deepcopy(new)

    def inject_impossible(self):
        self._forced["F-3"] = ("vibration", 480)

    def inject_remote_threshold(self):
        threshold = self._rows["R-5"]["config"]["thresholds"]["pressure"]
        if threshold >= 400:
            raise ValueError("R-5 pressure threshold must be below 400 kPa to run this incident")
        self._forced["R-5"] = ("pressure", min(400, max(325, threshold + 1)))

    def _reading_value(self, key, metric, low, high):
        span = high - low
        old = self._values[key, metric]
        center = low + span * 0.4
        # Mean reversion keeps ordinary equipment in its operating band.
        value = old + 0.1 * (center - old) + self._rng[key].uniform(-0.012, 0.012) * span
        self._values[key, metric] = min(high, max(low, value))
        return round(self._values[key, metric], 2)

    def tick(self, now: datetime, disabled=()):
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("source clock must include a timezone")
        now = now.astimezone(timezone.utc)
        valid = now.isoformat()
        stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
        events = []
        for key, row in self._rows.items():
            if key in disabled:
                continue
            self._ticks[key] += 1
            tick = self._ticks[key]
            batch = f"{key}/{self._session}/{stamp}/{tick}"
            forced = self._forced.pop(key, None)
            envelope = dict(device_id=key, site=row["site"], valid_time=valid, confidence=1.0, caused_by=key)
            metrics = {}
            for metric in KINDS[row["kind"]]:
                unit, low, high = bounds(row["kind"], metric)
                value = self._reading_value(key, metric, low, high)
                if forced and forced[0] == metric:
                    value = forced[1]
                identifier = f"reading/{batch}/{metric}"
                payload = dict(id=identifier, device_id=key, metric=metric, value=value, unit=unit, valid_time=valid)
                events.append(dict(envelope, id=identifier, kind="reading", evidence=[], payload=payload))
                metrics[metric] = dict(reading_id=identifier, value=value, unit=unit, min=low, max=high,
                                       threshold=row["config"]["thresholds"].get(metric))

            window = self._windows[key]
            window.append((valid, metrics))
            if forced or tick % 5 == 0:
                identifier = f"run/{batch}"
                inputs = [item["reading_id"] for _, sample in window for item in sample.values()]
                means = {m: round(sum(sample[m]["value"] for _, sample in window) / len(window), 3) for m in metrics}
                payload = dict(id=identifier, device_id=key, job_name=f"{row['kind']}-monitor",
                               start_time=valid, end_time=valid, inputs=inputs,
                               input_window={"start": window[0][0], "end": valid},
                               output_summary={"metrics": metrics, "mean": means})
                events.append(dict(envelope, id=identifier, kind="pipeline_run", evidence=inputs, payload=payload))
            identifier = f"heartbeat/{batch}"
            events.append(dict(envelope, id=identifier, kind="heartbeat", evidence=[],
                               payload=dict(id=identifier, device_id=key, valid_time=valid)))
        return events
