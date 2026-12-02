"""Serialize presenter controls and source ticks behind one simulation clock."""
from datetime import datetime, timedelta, timezone
from threading import Event, RLock, Thread
from uuid import uuid4

from .alerts import AlertService, evaluate_run
from .fleet import Fleet, KINDS, device_rows
from .network import Network
from .signatures import SourceIdentities


def utc_now():
    return datetime.now(timezone.utc)


class Simulation:
    def __init__(self, store, tick_seconds=2, seed=42, *, sealed_through=None):
        if tick_seconds <= 0:
            raise ValueError("tick_seconds must be positive")
        self.store = store
        self.alerts = AlertService(store)
        self.fleet = Fleet(seed=seed)
        rows = device_rows()
        self.sites = {r["id"]: r["site"] for r in rows}
        self.kinds = {r["id"]: r["kind"] for r in rows}
        self.network = Network(self.sites, seed=seed, sealed_through=sealed_through or store.sealed_outbox_id)
        self.identities = SourceIdentities(self.sites)
        self.tick_seconds = tick_seconds
        self.timeout = timedelta(seconds=3 * tick_seconds)
        self.lock = RLock()
        self.stopping = Event()
        self.worker = None
        self.last_error = None
        self.clock = None
        self.partition_actions = {}
        self.device_state = {}
        self.last_seen = {}
        self.faults = set()
        for device in store.rows("devices"):
            device_id = device["id"]
            self.fleet.configure(device_id, device["config"])
            self.device_state[device_id] = device["status"]
            if device["last_seen"]:
                self.last_seen[device_id] = datetime.fromisoformat(device["last_seen"])
            if device["status"] == "killed":
                self.network.kill(device_id)
        self.faults.update(a["device_id"] for a in store.rows("alerts") if a["state"] == "open")

    def start(self):
        with self.lock:
            if self.worker and self.worker.is_alive():
                return
            self.stopping.clear()
            self.last_error = None
            self.worker = Thread(target=self._run, name="edge-simulator", daemon=True)
            self.worker.start()

    def stop(self):
        self.stopping.set()
        if self.worker:
            self.worker.join()

    def _run(self):
        try:
            while not self.stopping.is_set():
                self.tick()
                self.stopping.wait(self.tick_seconds)
        except Exception as exc:
            if self.stopping.is_set() or (self.store.stop is not None and self.store.stop.is_set()):
                return
            with self.lock:
                self.last_error = f"{type(exc).__name__}: {exc}"
            raise

    def _action(self, kind, target, when, actor, payload=None, cause=None):
        record_id = str(uuid4())
        self.store.mutate(
            "operator_actions",
            {"id": record_id, "actor": actor, "action": kind, "target_id": target,
             "at": when, "payload": payload or {}},
            event_kind=kind, caused_by=cause or actor, valid_time=when,
        )
        return record_id

    def _transition(self, device_id, state, when, cause):
        if self.device_state.get(device_id) == state:
            return
        event = {"online": "device_back", "dark": "device_dark",
                 "killed": "device_killed", "fault": "device_fault"}[state]
        self.store.mutate("devices", {"id": device_id, "status": state},
                          event_kind=event, caused_by=cause, valid_time=when, op_kind="update")
        self.device_state[device_id] = state

    def _reported_state(self, device_id):
        if device_id in self.network.killed:
            return "killed"
        return "fault" if device_id in self.faults else "online"

    def _deliver(self, event, connection):
        kind = event["kind"]
        device_id = event["device_id"]
        payload = event["payload"]
        when = event["valid_time"]
        evidence = {"source_event_id": event["id"]}
        meta = dict(event_kind=kind, caused_by=event["caused_by"], valid_time=when,
                    confidence=event["confidence"], evidence=evidence)
        if kind == "reading":
            table, row = "readings", {**payload, "received_time": self.clock}
        elif kind == "pipeline_run":
            evidence.update(input_ids=event["evidence"], source_signature=self.identities.verify(event))
            table, row = "operator_actions", {"id": event["id"], "actor": device_id, "action": kind,
                                              "target_id": device_id, "at": when, "payload": payload}
        elif kind == "heartbeat":
            table, row = "devices", {"id": device_id, "last_seen": when}
            meta["op_kind"] = "update"
        elif kind == "alert_raised":
            table, row = "alerts", payload
            evidence.update(event["evidence"])
        else:
            raise ValueError(f"unknown source event {kind!r}")
        # One connection per delivery pass, one committed transaction per event.
        with self.store.transaction(connection) as conn:
            receipt_id = self.store.mutate(table, row, conn=conn, **meta)
        if kind == "heartbeat":
            self.last_seen[device_id] = datetime.fromisoformat(when)
        elif kind == "alert_raised":
            self.faults.add(device_id)
        return receipt_id

    def _update_device_states(self, now):
        for device_id, site in self.sites.items():
            state = self._reported_state(device_id)
            seen = self.last_seen.get(device_id, now)
            if state != "killed" and now - seen > self.timeout:
                state = "dark"
            cause = self.partition_actions.get(device_id) or self.partition_actions.get(site) or device_id
            self._transition(device_id, state, now, cause)

    def tick(self, now=None):
        with self.lock:
            now = now or utc_now()
            self.clock = now
            for event in self.fleet.tick(now, disabled=self.network.killed):
                if event["kind"] == "pipeline_run":
                    event = self.identities.sign(event)
                self.network.submit(event, now)
                if event["kind"] == "pipeline_run":
                    for alert in evaluate_run(event):
                        self.network.submit(alert, now)
            with self.store.connect() as conn:
                self.network.flush(now, lambda event: self._deliver(event, conn))
            self._update_device_states(now)

    def _members(self, target):
        if target in self.sites:
            return [target]
        members = [key for key, site in self.sites.items() if site == target]
        if not members:
            raise ValueError(f"unknown site or device {target!r}")
        return members

    def control(self, action, *, target="Remote", device_id=None, site=None, profile="normal",
                alert_id=None, actor="presenter", patch=None, now=None):
        with self.lock:
            now = now or utc_now()
            self.clock = now
            if action == "partition":
                self._members(target)
                if target in self.network.partitions:
                    raise ValueError(f"{target} already partitioned")
                cause = self._action("partition_started", target, now, actor)
                self.network.partition(target)
                self.partition_actions[target] = cause
            elif action == "heal":
                if target not in self.network.partitions:
                    raise ValueError(f"{target} is connected")
                cause = self.partition_actions[target]
                self._action("partition_healed", target, now, actor, cause=cause)
                with self.store.connect() as conn:
                    count = self.network.heal(target, now, lambda event: self._deliver(event, conn))
                self._action("queue_drained", target, now, "network", {"count": count}, cause)
                self._update_device_states(now)
                del self.partition_actions[target]
            elif action in ("kill", "restore"):
                if device_id not in self.sites:
                    raise ValueError("choose a fleet device")
                if (device_id in self.network.killed) == (action == "kill"):
                    raise ValueError(f"{device_id} already {'killed' if action == 'kill' else 'running'}")
                cause = self._action(action, device_id, now, actor)
                if action == "kill":
                    self.network.kill(device_id)
                else:
                    self.network.restore(device_id)
                self._transition(device_id, self._reported_state(device_id), now, cause)
            elif action == "latency":
                site = site or target
                self.network.set_profile(site, profile)
                self._action("latency_profile", site, now, actor, {"profile": profile})
            elif action in ("impossible", "remote_threshold"):
                device_id = "F-3" if action == "impossible" else "R-5"
                if device_id in self.network.killed:
                    raise ValueError(f"restore {device_id} before injecting an incident")
                if action == "remote_threshold" and not self.network.is_partitioned(device_id):
                    raise ValueError("partition Remote before injecting its threshold incident")
                if action == "impossible":
                    self.fleet.inject_impossible()
                else:
                    self.fleet.inject_remote_threshold()
            elif action in ("ack", "dismiss"):
                change = self.alerts.acknowledge if action == "ack" else self.alerts.dismiss
                change(alert_id, actor)
                self.faults = {row["device_id"] for row in self.store.rows("alerts") if row["state"] == "open"}
                self._update_device_states(now)
            elif action == "config":
                if device_id not in self.sites or not isinstance(patch, dict):
                    raise ValueError("config requires a fleet device and a JSON object")
                thresholds = patch.get("thresholds", {})
                if not isinstance(thresholds, dict) or thresholds.keys() - set(KINDS[self.kinds[device_id]]):
                    raise ValueError(f"thresholds must name metrics measured by {device_id}")
                device = self.alerts.configure(device_id, patch, actor)
                self.fleet.configure(device_id, device["config"])
            else:
                raise ValueError(f"unknown control {action!r}")
            result = self.status()
            if action == "heal":
                result["replayed"] = count
            return result

    def status(self):
        with self.lock:
            return {"clock": self.clock.isoformat() if self.clock else None,
                    "running": bool(self.worker and self.worker.is_alive()),
                    "error": self.last_error, "partitions": sorted(self.network.partitions),
                    "killed": sorted(self.network.killed), "network": self.network.stats()}
