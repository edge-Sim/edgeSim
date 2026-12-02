"""Reliable source buffers and a deterministic, simulated site link.

Delivery means a committed business write plus its transactional outbox entry.
Each source retains its delivered envelope until the shadow writer publishes
a durable receipt. Delivered envelopes are never resubmitted for transport.
"""
from collections import Counter, deque
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
import heapq
from itertools import count
from random import Random
from threading import RLock


@dataclass(order=True)
class Pending:
    valid_at: float
    order: int
    ready_at: float = field(compare=False)
    event: dict = field(compare=False)


@dataclass(frozen=True)
class Profile:
    latency: float
    jitter: float
    loss: float
    retry_delay: float


PROFILES = {
    "normal": Profile(0.03, 0.02, 0.002, 0.2),
    "degraded": Profile(0.5, 0.5, 0.15, 0.8),
}

SITE_DELAYS = {"Outpost": 0.02, "Factory": 0.005, "Remote": 0.12}


def _seconds(when):
    if isinstance(when, str):
        when = datetime.fromisoformat(when.replace("Z", "+00:00"))
    if not isinstance(when, datetime) or when.utcoffset() is None:
        raise ValueError("an absolute, timezone-aware timestamp is required")
    return when.timestamp()


class Network:
    def __init__(self, device_sites: dict[str, str], *, seed=42, sealed_through=None):
        self._sites = dict(device_sites)
        self._profile = {site: "normal" for site in device_sites.values()}
        self._queues = {device: [] for device in device_sites}
        self._awaiting = {device: deque() for device in device_sites}
        self._sealed_through = sealed_through
        self._counts = {site: Counter() for site in self._profile}
        self._seq = count()
        self._random = Random(seed)
        self._killed = set()
        self._partitions = set()
        self._lock = RLock()

    @property
    def killed(self):
        with self._lock:
            return frozenset(self._killed)

    @property
    def partitions(self):
        with self._lock:
            return frozenset(self._partitions)

    def is_killed(self, device_id):
        with self._lock:
            self._device(device_id)
            return device_id in self._killed

    def is_partitioned(self, device_id):
        with self._lock:
            site = self._device(device_id)
            return site in self._partitions or device_id in self._partitions

    def _device(self, device_id):
        if device_id not in self._sites:
            raise ValueError(f"unknown device {device_id}")
        return self._sites[device_id]

    def _members(self, target):
        if target in self._profile:
            return [d for d, s in self._sites.items() if s == target]
        self._device(target)
        return [target]

    def set_profile(self, site, profile):
        with self._lock:
            if site not in self._profile or profile not in PROFILES:
                raise ValueError(f"unknown site or profile: {site}, {profile}")
            self._profile[site] = profile

    def kill(self, device_id):
        with self._lock:
            self._device(device_id)
            self._killed.add(device_id)

    def restore(self, device_id):
        with self._lock:
            self._device(device_id)
            self._killed.discard(device_id)

    def partition(self, target):
        with self._lock:
            self._members(target)
            self._partitions.add(target)

    def submit(self, event, now):
        """Capture one source event and schedule its first transmission attempt."""
        with self._lock:
            device = event["device_id"]
            site = self._device(device)
            if event["site"] != site:
                raise ValueError(f"device {device} belongs to {site}")
            if device in self._killed:
                raise ValueError(f"killed device {device} cannot produce events")
            profile = PROFILES[self._profile[site]]
            delay = SITE_DELAYS.get(site, 0) + profile.latency
            ready_at = _seconds(now) + delay + self._random.uniform(0, profile.jitter)
            item = Pending(_seconds(event["valid_time"]), next(self._seq),
                           ready_at, deepcopy(event))
            heapq.heappush(self._queues[device], item)
            self._counts[site]["generated"] += 1

    def flush(self, now, deliver):
        """Attempt ready packets, retaining losses and failed deliveries for retry."""
        with self._lock:
            return self._drain(self._sites, _seconds(now), deliver, replay=False)

    def heal(self, target, now, deliver):
        """Replay the healed link's accumulated events in source-time order.

        Replaying a second time also safely resumes a previous failed replay.
        Overlapping partitions and powered-off devices keep their own buffers.
        """
        with self._lock:
            members = self._members(target)
            self._partitions.discard(target)
            return self._drain(members, _seconds(now), deliver, replay=True)

    def _drain(self, devices, now, deliver, *, replay):
        self._release_sealed()
        ready = []

        def schedule_head(device):
            queue = self._queues[device]
            if queue and (replay or queue[0].ready_at <= now):
                item = queue[0]
                heapq.heappush(ready, (item.valid_at, item.order, device))

        for device in devices:
            if device not in self._killed and not self.is_partitioned(device):
                schedule_head(device)

        total = 0
        while ready:
            _, _, device = heapq.heappop(ready)
            site = self._sites[device]
            queue = self._queues[device]
            item = queue[0]
            profile = PROFILES[self._profile[site]]
            if not replay and self._random.random() < profile.loss:
                item.ready_at = now + profile.retry_delay
                self._counts[site]["retries"] += 1
                continue
            # The sink must commit before returning. A failed sink leaves
            # this exact source event at the head for the next flush.
            receipt_id = deliver(deepcopy(item.event))
            if self._sealed_through is not None:
                self._awaiting[device].append((receipt_id, item.event))
            heapq.heappop(queue)
            self._counts[site]["delivered"] += 1
            total += 1
            schedule_head(device)
        return total

    def _release_sealed(self):
        if self._sealed_through is None or not any(self._awaiting.values()):
            return
        boundary = self._sealed_through()
        for device, copies in self._awaiting.items():
            while copies and copies[0][0] <= boundary:
                copies.popleft()
                self._counts[self._sites[device]]["sealed"] += 1

    def retained_events(self, site):
        """Original envelopes held by these devices at this sampling point."""
        with self._lock:
            self._release_sealed()
            copies = []
            for device in self._members(site):
                copies.extend(item.event for item in self._queues[device])
                copies.extend(event for _, event in self._awaiting[device])
            return deepcopy(copies)

    def stats(self):
        with self._lock:
            self._release_sealed()
            result = {}
            for site, counts in self._counts.items():
                devices = self._members(site)
                transport = sum(len(self._queues[d]) for d in devices)
                awaiting = sum(len(self._awaiting[d]) for d in devices)
                result[site] = {
                    "generated": counts["generated"],
                    "delivered": counts["delivered"],
                    "queued": transport + awaiting,
                    "in_transit": transport,
                    "awaiting_seal": awaiting,
                    "sealed": counts["sealed"],
                    "retries": counts["retries"],
                    "profile": self._profile[site],
                }
            return result
