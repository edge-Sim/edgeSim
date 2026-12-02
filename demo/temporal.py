"""Historical projections of sealed mutations from the embedded NEDB store."""
from datetime import datetime, timezone
import json
import time
from threading import Event, Lock

from .journal_recovery import digest


TABLES = ("devices", "readings", "alerts", "operator_actions")


def _instant(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("choose a timestamp with a time zone")
    return value.astimezone(timezone.utc)


def _state(ops):
    state = {table: {} for table in TABLES}
    for op in ops:
        rows = state[op["table_name"]]
        if op["op_kind"] == "delete":
            rows.pop(op["record_id"], None)
        else:
            rows[op["record_id"]] = op["after_state"]
    return state


def as_of(journal, seq):
    """Replay the native AS OF result up to and including seq."""
    if isinstance(seq, bool) or not isinstance(seq, int) or not 0 <= seq <= journal.head:
        raise ValueError("sequence is outside the committed journal")
    return _state(journal.ops(as_of=seq))


def trace(journal, record_id, table=None):
    """Walk both native edge directions from the selected record's first operation."""
    matches = [op for op in journal.ops() if op["record_id"] == record_id
               and (table is None or op["table_name"] == table)]
    if not matches:
        raise KeyError(record_id)
    if len({op["table_name"] for op in matches}) > 1:
        raise ValueError("record ID is ambiguous; select its table")
    origin = min(matches, key=lambda op: op["seq"])
    found = {origin["seq"]: origin}
    for reverse in (False, True):
        for op in journal.trace(origin["id"], reverse=reverse):
            found[op["seq"]] = op
    return [found[seq] for seq in sorted(found)]


def _site_state(state, site):
    devices = {key: row for key, row in state["devices"].items() if row["site"] == site}
    rows = {"devices": devices}
    for table in ("readings", "alerts"):
        rows[table] = {key: row for key, row in state[table].items() if row["device_id"] in devices}
    targets = {site, *devices, *rows["alerts"], *rows["readings"]}
    rows["operator_actions"] = {
        key: row for key, row in state["operator_actions"].items()
        if row["target_id"] in targets or row["actor"] in devices
    }
    return rows


def believed_vs_true(journal, at, site="Remote"):
    """Compare sealed knowledge at T with valid-time evidence available at today's head."""
    instant = _instant(at)
    stamp = instant.isoformat(timespec="microseconds").replace("+00:00", "Z")
    head = journal.head
    ops = journal.ops(as_of=head)
    seq = max((op["seq"] for op in ops if _instant(op["transaction_time"]) <= instant), default=0)
    believed = as_of(journal, seq)
    valid = journal.ops(as_of=head, valid_at=stamp)
    # A late observation can arrive after newer source observations. Compare
    # source time first; the last committed correction at a tied instant wins.
    valid.sort(key=lambda op: (_instant(op["valid_time"]), op["seq"]))
    return {"at": stamp, "seq": seq, "head": head,
            "believed": _site_state(believed, site), "true": _site_state(_state(valid), site)}


class LiveComparison:
    """Read one immutable native tip, retaining only fields used by temporal replay."""

    def __init__(self, journal, shutdown):
        self.journal = journal
        self.shutdown = shutdown
        self.closed = Event()
        self.lock = Lock()
        self.rows = []
        self.address = None
        self.progress = {"stage": "Ready", "read": 0, "total": 0}

    def check(self):
        if self.shutdown.is_set() or self.closed.is_set():
            raise InterruptedError("Timestamp comparison stopped")

    def close(self):
        self.closed.set()
        with self.lock:
            self.rows.clear()

    def rewind(self, seq):
        with self.lock:
            self.check()
            head, tip = self.journal.sealed_tip()
            if isinstance(seq, bool) or not isinstance(seq, int) or not 0 <= seq <= head:
                raise ValueError("Sequence is outside the sealed journal")
            if seq > len(self.rows):
                self._extend(head, tip)
            snapshot = {t:{} for t in TABLES}
            for i in range(seq):
                if i % 256 == 0:
                    self.check()
                _, _, table, key, value = self.rows[i]
                if value is None:
                    snapshot[table].pop(key, None)
                else:
                    snapshot[table][key] = value
            stamp = self.rows[seq-1][0].isoformat() if seq else None
            self.progress = {"stage":"Complete", "read":seq, "total":seq}
            return snapshot, stamp

    def compare(self, at):
        instant = _instant(at)
        with self.lock:
            self.check()
            head, tip = self.journal.sealed_tip()
            self._extend(head, tip)
            self.progress = {"stage":"Comparing arrival and source times", "read":head, "total":head}
            # Match AS OF semantics even if the host clock stepped backwards.
            seq = 0
            for i, row in enumerate(self.rows, 1):
                if i % 256 == 0:
                    self.check()
                if row[0] <= instant:
                    seq = i
            believed = {t:{} for t in TABLES}
            valid = {t:{} for t in TABLES}
            latest = {}
            for i, (_, source, table, key, value) in enumerate(self.rows, 1):
                if i % 256 == 0:
                    self.check()
                if i <= seq:
                    if value is None:
                        believed[table].pop(key, None)
                    else:
                        believed[table][key] = value
                identity = (table, key)
                if source <= instant and (identity not in latest or latest[identity] <= source):
                    latest[identity] = source
                    if value is None:
                        valid[table].pop(key, None)
                    else:
                        valid[table][key] = value
            self.check()
            self.progress = {"stage":"Complete", "read":head, "total":head}
            return {"head":head, "seq":seq, "at":instant.isoformat(timespec="microseconds").replace("+00:00","Z"),
                    "believed":_site_state(believed, "Remote"), "true":_site_state(valid, "Remote")}

    def _extend(self, head, tip):
        new = []
        address = tip
        started = time.monotonic()
        for seq in range(head, len(self.rows), -1):
            self.check()
            if not address or len(address) != 64 or any(c not in "0123456789abcdef" for c in address):
                raise RuntimeError("Invalid NEDB object address during timestamp comparison")
            if not new or len(new) % 64 == 0:
                rate = len(new) / max(.001, time.monotonic() - started)
                self.progress = {"stage":"Reading sealed NEDB operations", "read":len(self.rows)+len(new),
                                 "total":head, "ops_per_second":round(rate, 1)}
            data = (self.journal.path / "objects" / address[:2] / address[2:]).read_bytes()
            if digest(data) != address:
                raise RuntimeError(f"NEDB object failed content verification at #{seq}")
            node = json.loads(data)
            if node["seq"] != seq or node["coll"] != "journal":
                raise RuntimeError(f"Unexpected journal operation at #{seq}")
            doc = node["data"]
            e = doc["entry"]
            new.append((_instant(doc["transaction_time"]), _instant(doc["valid_from"]), e["table_name"],
                        e["record_id"], None if e["op_kind"] == "delete" else e["after_state"]))
            address = doc["previous_hash"]
        if address != self.address:
            raise RuntimeError("The published NEDB tip does not extend the cached history")
        self.rows.extend(reversed(new))
        self.address = tip
