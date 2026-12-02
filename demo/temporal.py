"""Historical projections of sealed mutations from the embedded NEDB store."""
from datetime import datetime, timezone
import time
from threading import Event, Lock, Thread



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

    def __init__(self, journal, shutdown, store=None):
        self.store = store
        self.journal = journal
        self.shutdown = shutdown
        self.closed = Event()
        self.lock = Lock()
        self.rows = []
        self.address = None
        self.preparer = None
        self.prepare_error = None
        self.progress = {"stage": "Ready", "read": 0, "total": 0}

    def check(self):
        if self.shutdown.is_set() or self.closed.is_set():
            raise InterruptedError("Timestamp comparison stopped")

    def prepare(self):
        """Keep the replay prefix current while the operator inspects the console."""
        with self.lock:
            self.check()
            if self.preparer is not None:
                return
            def load():
                while not self.closed.is_set() and not self.shutdown.is_set():
                    try:
                        self._extend(*self.journal.sealed_tip())
                    except InterruptedError:
                        return
                    except Exception as error:
                        self.prepare_error = str(error)
                        self.closed.wait(5)
                    else:
                        self.closed.wait(1)

            self.preparer = Thread(target=load, name="prepare-temporal-history", daemon=True)
            self.preparer.start()

    def close(self):
        self.closed.set()
        with self.lock:
            self.rows.clear()
        if self.preparer is not None:
            self.preparer.join()

    def rewind(self, seq):
        head, tip = self.journal.sealed_tip()
        if isinstance(seq, bool) or not isinstance(seq, int) or not 0 <= seq <= head:
            raise ValueError("Sequence is outside the sealed journal")
        self._extend(seq, tip if seq == head else None)
        with self.lock:
            self.check()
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
        head, tip = self.journal.sealed_tip()
        self._extend(head, tip)
        with self.lock:
            self.check()
            self.progress = {"stage":"Comparing arrival and source times", "read":head, "total":head}
            # Match AS OF semantics even if the host clock stepped backwards.
            seq = 0
            for i in range(1, head+1):
                row = self.rows[i-1]
                if i % 256 == 0:
                    self.check()
                if row[0] <= instant:
                    seq = i
            believed = {t:{} for t in TABLES}
            valid = {t:{} for t in TABLES}
            latest = {}
            for i in range(1, head+1):
                _, source, table, key, value = self.rows[i-1]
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

    def _extend(self, target, tip):
        started = time.monotonic()
        fetched = 0
        while True:
            with self.lock:
                self.check()
                after = len(self.rows)
                if after >= target:
                    if after == target and tip is not None and self.address != tip:
                        raise RuntimeError("Cached prefix does not match the published NEDB tip")
                    if after >= self.journal.head:
                        self.prepare_error = None
                    return
                end = min(after + 256, target)
                self.progress = {"stage":"Reading sealed NEDB operations", "read":after, "total":target,
                                 "ops_per_second":round(fetched / max(.001, time.monotonic()-started), 1)}
                rows = []
                previous = self.address
                for seq, node in enumerate(self.journal.replay_page(after, end, self.store), after+1):
                    if node["_coll"] != "journal" or node["_seq"] != seq or node["previous_hash"] != previous:
                        raise RuntimeError(f"NEDB replay chain mismatch at #{seq}")
                    e = node["entry"]
                    rows.append((_instant(node["transaction_time"]), _instant(node["valid_from"]),
                                 e["table_name"], e["record_id"],
                                 None if e["op_kind"] == "delete" else e["after_state"]))
                    previous = node["_hash"]
                if len(rows) != end-after or (end == target and tip is not None and previous != tip):
                    raise RuntimeError(f"Incomplete or inconsistent NEDB replay page at #{end}")
                self.rows.extend(rows)
                self.address = previous
                fetched += len(rows)
            # Let an earlier sequence use the completed prefix between pages.
            time.sleep(0)
