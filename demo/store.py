"""PostgreSQL application writes and their provenance share one transaction."""
import json
import os
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from weakref import WeakSet

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


TABLES = ("devices", "readings", "alerts", "operator_actions")
# Acquired before allocating identity values. A sequence alone orders allocation,
# which need not be the order in which concurrent transactions commit.
WRITE_LOCK = 0x4E454442


def utc_now():
    return datetime.now(timezone.utc)


def canonical(value):
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError("timestamps require a timezone")
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    if isinstance(value, dict):
        return {key: canonical(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [canonical(item) for item in value]
    return value


def canonical_json(value):
    return json.dumps(canonical(value), ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)


def table_name(table):
    if table not in TABLES:
        raise ValueError(f"unknown business table: {table}")
    return sql.Identifier(table)


class Store:
    def __init__(self, dsn=None, stop=None):
        self.stop = stop
        self._active = WeakSet()
        self._active_lock = Lock()
        self.dsn = dsn or os.getenv("DEMO_DATABASE_URL") or os.getenv("DATABASE_URL") or "dbname=nedb_demo"

    def connect(self):
        # PostgreSQL recognizes GMT even when the named timezone files are absent.
        if self.stop is None:
            return psycopg.connect(self.dsn, row_factory=dict_row, options="-c timezone=GMT")
        if self.stop.is_set():
            raise InterruptedError("EdgeSim is stopping")
        conn = psycopg.connect(self.dsn, row_factory=dict_row, options="-c timezone=GMT", connect_timeout=5)
        with self._active_lock:
            if self.stop.is_set():
                conn.close()
                raise InterruptedError("EdgeSim is stopping")
            self._active.add(conn)
        return conn

    def cancel_waits(self):
        with self._active_lock:
            connections = list(self._active)
        for conn in connections:
            if not conn.closed:
                try:
                    conn.cancel_safe(timeout=2)
                except psycopg.Error:
                    pass

    def init_schema(self):
        with self.connect() as conn:
            conn.execute(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))

    @contextmanager
    def transaction(self, connection=None):
        with (self.connect() if connection is None else nullcontext(connection)) as conn:
            with conn.transaction():
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK,))
                yield conn

    def sealed_outbox_id(self):
        with self.connect() as conn:
            row = conn.execute("SELECT id FROM shadow_outbox WHERE shadowed_seq IS NOT NULL "
                               "ORDER BY id DESC LIMIT 1").fetchone()
            return row["id"] if row else 0

    def mutate(self, table, row, *, event_kind, caused_by, evidence=None, confidence=1.0,
               valid_time=None, op_kind="insert", conn=None):
        """Return the outbox ID. Pass a transaction() connection to commit multiple events together."""
        if conn is None:
            with self.transaction() as txn:
                return self.mutate(table, row, event_kind=event_kind, caused_by=caused_by,
                                   evidence=evidence, confidence=confidence, valid_time=valid_time,
                                   op_kind=op_kind, conn=txn)
        target = table_name(table)
        if not row.get("id") or not caused_by or not event_kind:
            raise ValueError("id, event_kind and caused_by are required")
        values = dict(row)
        for key in ("config", "payload"):
            if key in values:
                values[key] = Jsonb(canonical(values[key]))
        if op_kind == "insert":
            names = sql.SQL(", ").join(map(sql.Identifier, values))
            slots = sql.SQL(", ").join(sql.Placeholder() for _ in values)
            query = sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING *").format(target, names, slots)
            params = list(values.values())
        elif op_kind == "update":
            record_id = values.pop("id")
            if not values:
                raise ValueError("update requires a changed field")
            assignments = sql.SQL(", ").join(
                sql.SQL("{} = %s").format(sql.Identifier(key)) for key in values
            )
            query = sql.SQL("UPDATE {} SET {} WHERE id = %s RETURNING *").format(target, assignments)
            params = [*values.values(), record_id]
        elif op_kind == "delete":
            query = sql.SQL("DELETE FROM {} WHERE id = %s RETURNING *").format(target)
            params = [values["id"]]
        else:
            raise ValueError(f"unknown op_kind: {op_kind}")
        result = conn.execute(query, params).fetchone()
        if result is None:
            raise KeyError((table, row["id"]))
        after_state = canonical(result)
        if op_kind == "delete":
            after_state["tombstone"] = True
        entry = conn.execute(
            """INSERT INTO shadow_outbox
                (table_name, record_id, op_kind, event_kind, after_state, caused_by, evidence, confidence, valid_time)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (table, row["id"], op_kind, event_kind, Jsonb(after_state), caused_by,
             Jsonb(canonical({} if evidence is None else evidence)), confidence, valid_time or utc_now()),
        ).fetchone()
        return entry["id"]

    def seed(self):
        """Register missing fleet members atomically. F-3 and R-5 are incident fixtures."""
        with self.transaction() as conn:
            present = {r["id"] for r in conn.execute("SELECT id FROM devices")}
            from .fleet import device_rows

            for device in device_rows():
                if device["id"] in present:
                    continue
                row = {"last_seen": utc_now(), **device}
                self.mutate("devices", row, event_kind="device_registered", caused_by="fleet_seed", conn=conn)

    def row(self, table, record_id, *, conn=None, for_update=False):
        if conn is None:
            if for_update:
                raise ValueError("for_update needs an open transaction")
            with self.connect() as txn:
                return self.row(table, record_id, conn=txn)
        query = sql.SQL("SELECT * FROM {} WHERE id = %s").format(table_name(table))
        if for_update:
            query += sql.SQL(" FOR UPDATE")
        return canonical(conn.execute(query, (record_id,)).fetchone())

    def rows(self, table, conn=None):
        if conn is None:
            with self.connect() as txn:
                return self.rows(table, conn=txn)
        query = sql.SQL("SELECT * FROM {} ORDER BY id").format(table_name(table))
        return canonical(conn.execute(query).fetchall())

    def snapshot(self, conn=None):
        if conn is None:
            with self.connect() as txn:
                txn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                return self.snapshot(conn=txn)
        return {table: {row["id"]: row for row in self.rows(table, conn)} for table in TABLES}

    def reference_keys(self, record_ids, before):
        # Postgres locates candidate IDs; the sealed NEDB op supplies the hash.
        with self.connect() as conn:
            return conn.execute(
                """SELECT DISTINCT ON (record_id) record_id, id FROM shadow_outbox
                   WHERE record_id = ANY(%s) AND id < %s
                     AND (table_name <> 'devices' OR event_kind IN ('device_registered','config_change'))
                   ORDER BY record_id, id DESC""", (record_ids, before)
            ).fetchall()

    def replay_ids(self, after, through):
        with self.connect() as conn:
            return conn.execute("""
                SELECT shadowed_seq, id FROM shadow_outbox
                WHERE shadowed_seq > %s AND shadowed_seq <= %s ORDER BY shadowed_seq
            """, (after, through)).fetchall()

    def pending(self, limit=100):
        with self.connect() as conn:
            return canonical(conn.execute(
                "SELECT * FROM shadow_outbox WHERE shadowed_seq IS NULL ORDER BY id LIMIT %s", (limit,)
            ).fetchall())

    def mark_shadowed_batch(self, marks):
        ids, seqs = zip(*marks)
        with self.connect() as conn:
            updated = conn.execute(
                """UPDATE shadow_outbox AS o SET shadowed_seq = m.seq
                   FROM unnest(%s::bigint[], %s::bigint[]) AS m(id, seq)
                   WHERE o.id = m.id AND (o.shadowed_seq IS NULL OR o.shadowed_seq = m.seq)""",
                (list(ids), list(seqs)),
            ).rowcount
            if updated != len(marks):
                raise RuntimeError("Outbox batch missing a row or marked at a different sequence")

    def backlog(self):
        with self.connect() as conn:
            return conn.execute("SELECT count(*) AS n FROM shadow_outbox WHERE shadowed_seq IS NULL").fetchone()["n"]
