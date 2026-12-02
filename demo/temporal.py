"""Historical projections of sealed mutations from the embedded NEDB store."""
from datetime import datetime, timezone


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
