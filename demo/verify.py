"""Verify the NEDB chain and reconcile it with a consistent application snapshot."""
from hashlib import blake2b

import psycopg
from psycopg.rows import dict_row

from .fleet import KINDS, bounds
from .store import TABLES, canonical_json


def digest(value):
    return blake2b(canonical_json(value).encode("utf-8"), digest_size=32).digest()


def reconcile(snapshot, ops):
    latest = {table: {} for table in TABLES}
    for op in ops:
        latest[op["table_name"]][op["record_id"]] = op
    divergences = []
    for table, records in latest.items():
        for key in sorted(records.keys() | snapshot[table].keys()):
            op = records.get(key)
            actual = snapshot[table].get(key)
            expected = op["after_state"] if op and op["op_kind"] != "delete" else None
            fields = {}
            if actual is None and expected is None:
                continue
            if actual is None:
                kind = "unjournaled_deletion"
            elif expected is None:
                kind = "unjournaled_insert"
            elif digest(actual) == digest(expected):
                continue
            else:
                kind = "changed"
                fields = {k: {"postgres": actual.get(k), "journal": expected.get(k)}
                          for k in sorted(actual.keys() | expected.keys())
                          if k not in expected or k not in actual or digest(actual[k]) != digest(expected[k])}
            row = expected or actual
            context = {k:row[k] for k in ("device_id","metric","unit","kind","raised_at","ack_by","detail")
                       if k in row}
            if table == "readings" and expected:
                device = latest["devices"].get(row["device_id"])
                device_kind = device["after_state"].get("kind") if device else None
                if row["metric"] in KINDS.get(device_kind, ()):
                    _, low, high = bounds(device_kind, row["metric"])
                    context.update(range_min=low, range_max=high)
            divergences.append({"table": table, "record_id": key, "kind": kind,
                                "seq": op["seq"] if op else None, "fields": fields, "context":context,
                                "hash":op["hash"] if op else None})
    return divergences


def verify(store, journal):
    # The barrier also covers direct SQL writers that ignore the application's advisory lock.
    # Postgres keeps share locks until this short-lived inspection transaction completes.
    with store.transaction() as conn:
        conn.execute("LOCK TABLE devices, readings, alerts, operator_actions IN SHARE MODE")
        while journal.drain(store):
            pass
        head = journal.head
        if not journal.verify():
            return {"verdict":"chain_failed", "chain_ok":False, "head":head, "divergences":None}
        snapshot = store.snapshot(conn)
        ops = journal.ops(as_of=head)
    diffs = reconcile(snapshot, ops)
    return {"verdict":"mismatch" if diffs else "match", "chain_ok":True, "head":head,
            "divergences":diffs, "table_rows":{table:len(rows) for table,rows in snapshot.items()}}


# Fixed statements make each button repeatable without exposing an arbitrary SQL console.
_EDITS = {
    "reading": """UPDATE readings SET value=18 WHERE id=(
          SELECT id FROM readings WHERE device_id='F-3' AND metric='vibration' AND value=480
          ORDER BY valid_time DESC,id DESC LIMIT 1) RETURNING id""",
    "delete": """DELETE FROM alerts WHERE id=(
          SELECT id FROM alerts WHERE device_id='R-5' AND kind='threshold'
          ORDER BY raised_at DESC,id DESC LIMIT 1) RETURNING id""",
    "ack": """UPDATE alerts SET ack_at=raised_at - interval '60 seconds' WHERE id=(
          SELECT id FROM alerts WHERE device_id='F-3' AND kind='impossible_value'
          AND state='acked' AND ack_at >= raised_at
          ORDER BY raised_at DESC,id DESC LIMIT 1) RETURNING id""",
}


def tamper(store, kind):
    if kind != "all" and kind not in _EDITS:
        raise ValueError("choose reading, delete, ack, or all")
    edits = list(_EDITS) if kind == "all" else [kind]
    changed = {}
    # Intentionally independent of Store.mutate() and its transactional outbox.
    with psycopg.connect(store.dsn, row_factory=dict_row) as conn:
        for edit in edits:
            row = conn.execute(_EDITS[edit]).fetchone()
            if not row:
                raise ValueError(f"no eligible row for {edit}; run its incident and check its state")
            changed[edit] = row["id"]
    return {"changed": changed}
