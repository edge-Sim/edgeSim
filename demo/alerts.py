"""Evaluate device pipelines at the source and apply operator decisions."""
from dataclasses import dataclass
from datetime import datetime, timezone
from math import isfinite
from uuid import uuid4

from .fleet import KINDS


@dataclass(frozen=True)
class AlertDraft:
    row: dict
    run_id: str
    evidence: dict

    def mutation(self):
        return dict(table="alerts", row=self.row, event_kind="alert_raised",
                    caused_by=self.run_id, evidence=self.evidence,
                    valid_time=self.row["raised_at"])


def evaluate_reading(*, device_id, metric, value, unit, reading_id, run_id,
                     valid_time, limits, threshold=None):
    """Use the device's measurement limits before testing its configured threshold."""
    low, high = limits
    if not low <= value <= high:
        kind = "impossible_value"
        detail = f"{metric} {value:g} {unit} outside [{low:g}, {high:g}] {unit}"
    elif threshold is not None and value > threshold:
        kind = "threshold"
        detail = f"{metric} {value:g} {unit} above {threshold:g} {unit}"
    else:
        return None
    row = {"id": f"alert-{reading_id}", "device_id": device_id, "kind": kind,
           "detail": detail, "raised_at": valid_time, "state": "open"}
    evidence = {"reading_id": reading_id, "run_id": run_id, "metric": metric,
                "value": value, "unit": unit, "limits": [low, high], "threshold": threshold}
    return AlertDraft(row, run_id, evidence)


def evaluate_run(event):
    """Produce transport events before the network can delay a pipeline result."""
    if event["kind"] != "pipeline_run":
        return []
    alerts = []
    for metric, sample in event["payload"]["output_summary"]["metrics"].items():
        draft = evaluate_reading(
            device_id=event["device_id"], metric=metric, value=sample["value"],
            unit=sample["unit"], reading_id=sample["reading_id"], run_id=event["id"],
            valid_time=event["valid_time"], limits=(sample["min"], sample["max"]),
            threshold=sample.get("threshold"),
        )
        if draft:
            alerts.append({"kind": "alert_raised", "id": draft.row["id"],
                           "site": event["site"], "device_id": event["device_id"],
                           "valid_time": event["valid_time"], "caused_by": draft.run_id,
                           "evidence": draft.evidence, "confidence": 1.0, "payload": draft.row})
    return alerts


class AlertService:
    def __init__(self, store):
        self.store = store

    def _action(self, conn, actor, action, target_id, at, payload):
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("operator name is required")
        action_id = f"action-{uuid4().hex}"
        self.store.mutate(
            "operator_actions", {"id": action_id, "actor": actor.strip(),
                                 "action": action, "target_id": target_id,
                                 "at": at, "payload": payload},
            event_kind="operator_action", caused_by=target_id,
            evidence={"actor": actor.strip()}, valid_time=at, conn=conn,
        )
        return action_id

    def _transition(self, alert_id, actor, state):
        with self.store.transaction() as conn:
            current = self.store.row("alerts", alert_id, conn=conn, for_update=True)
            if current is None:
                raise KeyError(alert_id)
            if current["state"] == state:
                return current
            if current["state"] == "dismissed":
                raise ValueError("a dismissed alert is closed")
            now = datetime.now(timezone.utc)
            event_kind = "alert_acked" if state == "acked" else "alert_dismissed"
            action_id = self._action(conn, actor, event_kind, alert_id, now,
                                     {"previous_state": current["state"]})
            patch = {"id": alert_id, "state": state}
            if state == "acked":
                patch.update(ack_by=actor.strip(), ack_at=now)
            self.store.mutate("alerts", patch, event_kind=event_kind, caused_by=action_id,
                              evidence={"previous_state": current["state"]},
                              valid_time=now, op_kind="update", conn=conn)
            return self.store.row("alerts", alert_id, conn=conn)

    def acknowledge(self, alert_id, actor):
        return self._transition(alert_id, actor, "acked")

    def dismiss(self, alert_id, actor):
        return self._transition(alert_id, actor, "dismissed")

    def configure(self, device_id, patch, actor):
        if not isinstance(patch, dict) or not patch:
            raise ValueError("device configuration requires a nonempty object")
        with self.store.transaction() as conn:
            device = self.store.row("devices", device_id, conn=conn, for_update=True)
            if device is None:
                raise KeyError(device_id)
            merged = {**device["config"], **patch}
            if "thresholds" in patch:
                thresholds = patch["thresholds"]
                if not isinstance(thresholds, dict) or any(
                    isinstance(v, bool) or not isinstance(v, (float, int)) or not isfinite(v)
                    for v in thresholds.values()
                ):
                    raise ValueError("thresholds must map metrics to finite numbers")
                if any(metric not in KINDS[device["kind"]] for metric in thresholds):
                    raise ValueError("threshold metric is not measured by this device")
                merged["thresholds"] = {**device["config"].get("thresholds", {}), **thresholds}
            if merged == device["config"]:
                return device
            now = datetime.now(timezone.utc)
            action_id = self._action(conn, actor, "config_change", device_id, now, {"patch": patch})
            self.store.mutate("devices", {"id": device_id, "config": merged},
                              event_kind="config_change", caused_by=action_id,
                              evidence={"patch": patch}, valid_time=now, op_kind="update", conn=conn)
            return self.store.row("devices", device_id, conn=conn)
