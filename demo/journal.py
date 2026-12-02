"""One outbox drainer and one embedded NEDB 30.10.90 writer."""
import json
from collections import deque
from datetime import datetime, timezone
from importlib.machinery import EXTENSION_SUFFIXES
from importlib.metadata import version
from pathlib import Path
from threading import RLock

from nedb import _native

from .journal_recovery import atomic_write, digest, index_path, recover
from .store import canonical, canonical_json, utc_now


def _utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("NEDB valid time requires an offset")
    return canonical(value.astimezone(timezone.utc))


def _operation(node):
    return {**node["entry"], "seq": node["_seq"], "hash": node["_hash"],
            "previous_hash": node["previous_hash"], "transaction_time": node["transaction_time"]}


class Journal:
    def __init__(self, path):
        if version("nedb-engine") != "30.10.90" or not any(
            str(getattr(_native, "__file__", "")).endswith(s) for s in EXTENSION_SUFFIXES
        ):
            raise RuntimeError("The demo requires the native nedb-engine 30.10.90 wheel")
        self.path = Path(path)
        self._writer = RLock()
        recover(self.path)
        self._core = _native.NedbCore.open(str(self.path))
        self._references = {}
        self._last_hash = None
        self._seq = 0
        self._tail_ids = deque(maxlen=100)
        for op in self.ops():
            self._remember(op)

    def _remember(self, op):
        self._seq = op["seq"]
        self._last_hash = op["hash"]
        self._tail_ids.append(op["id"])
        # Device IDs refer to registration/configuration; heartbeats never
        # replace that causal anchor. Specific readings and runs have unique IDs.
        if op["table_name"] != "devices" or op["event_kind"] in ("device_registered", "config_change"):
            self._references[op["record_id"]] = op["hash"]

    @property
    def head(self):
        return self._seq

    def _append(self, raw):
        entry = {k: v for k, v in raw.items() if k != "shadowed_seq"}
        key = str(entry["id"])
        # 30.10.90 accepts idem in the binding but ignores it on the Rust
        # put path. An immutable key and one exclusive writer enforce replay.
        previous = self._core.get("journal", key)
        if previous is not None:
            node = json.loads(previous)
            if node["entry"] != entry:
                raise RuntimeError(f"outbox {key} conflicts with its sealed NEDB entry")
            return node["_seq"]

        refs = [entry["caused_by"]]
        evidence = entry["evidence"]
        if entry["event_kind"] == "pipeline_run":
            refs.extend(evidence if isinstance(evidence, list) else evidence.get("input_ids", []))
        if isinstance(evidence, dict) and evidence.get("reading_id"):
            refs.append(evidence["reading_id"])
        # The raw application reference remains in entry.caused_by, including
        # external roots such as fleet_seed. Native TRACE takes object hashes.
        cause_hashes = list(dict.fromkeys(self._references[r] for r in refs
                                           if isinstance(r, str) and r in self._references))
        doc = {"entry": entry, "caused_by": cause_hashes, "previous_hash": self._last_hash,
               "valid_from": _utc(entry["valid_time"]), "transaction_time": canonical(utc_now())}
        node = json.loads(self._core.put("journal", key, canonical_json(doc), idem=key))
        op = _operation(node)
        self._remember(op)
        return op["seq"]

    def drain(self, store, limit=100):
        with self._writer:
            rows = store.pending(limit)
            if not rows:
                return 0
            # A kill inside native put can leave durable object bytes ahead of
            # the buffered ID pointers. Capture the last committed boundary.
            marker = self.path / ".edgesim-appending"
            if marker.exists():
                raise RuntimeError("Unfinished NEDB append. Reopen the journal for recovery.")
            manifest_path = self.path / "MANIFEST"
            manifest = json.loads(manifest_path.read_bytes()) if manifest_path.exists() else {}
            intent = {"next_seq": self._core.seq(), "head": self._core.head(),
                      "tip_hash": manifest.get("tip_hash", ""), "coll_tips": manifest.get("coll_tips", {}),
                      "last_hash": self._last_hash, "ids": [str(row["id"]) for row in rows]}
            atomic_write(marker, canonical_json(intent).encode())
            marks = [(r["id"], self._append(r)) for r in rows]
            self._core.flush()
            # The binding's flush() logs I/O errors rather than raising them.
            # Confirm disk metadata reached the sealed boundary before PG ack.
            saved = json.loads(manifest_path.read_bytes())
            if saved["seq"] != self._core.seq() or saved["head"] != self._core.head():
                raise RuntimeError("NEDB manifest failed to reach the shadow batch boundary")
            for outbox_id, _ in marks:
                key = str(outbox_id)
                expected = json.loads(self._core.get("journal", key))["_hash"]
                if index_path(self.path, "journal", key).read_text() != expected:
                    raise RuntimeError(f"NEDB failed to persist index for outbox {key}")
            marker.unlink()
            for outbox_id, seq in marks:
                store.mark_shadowed(outbox_id, seq)
            return len(marks)

    def ops(self, as_of=None, valid_at=None):
        query = "FROM journal"
        if as_of is not None:
            query += f" AS OF {max(0, int(as_of))}"
        if valid_at is not None:
            query += " VALID AS OF " + json.dumps(_utc(valid_at))
        rows = [_operation(json.loads(s)) for s in self._core.query(query)]
        return sorted(rows, key=lambda row: row["seq"])

    def trace(self, outbox_id, reverse=False):
        query = f'FROM journal WHERE _id = "{int(outbox_id)}" TRACE caused_by'
        if reverse:
            query += " REVERSE"
        return sorted((_operation(json.loads(s)) for s in self._core.query(query)),
                      key=lambda row: row["seq"])

    def verify(self):
        with self._writer:
            if not self._core.verify():
                return False
            # Native verify() checks every content address. Independently fold
            # the ordered addresses using this release's running-head formula.
            registry = self._core.get("_nedb.collections", "journal")
            if registry is None:
                return self._core.seq() == 0 and not self._core.head()
            initial = json.loads(registry)
            if initial["_seq"] != 0:
                return False
            head = digest(bytes(8) + initial["_hash"].encode())
            previous = None
            last_seq = 0
            for op in self.ops():
                if op["seq"] != last_seq + 1 or op["previous_hash"] != previous:
                    return False
                previous, last_seq = op["hash"], op["seq"]
                head = digest(head.encode() + last_seq.to_bytes(8, "little") + previous.encode())
            return (head == self._core.head() and previous == self._last_hash
                    and last_seq == self._core.seq() - 1)

    def tail(self, limit=30):
        limit = max(0, int(limit))
        if not limit:
            return []
        if limit > self._tail_ids.maxlen:
            return self.ops()[-limit:][::-1]
        # Resolve the selected IDs through the engine, including on warm boots
        # where 30.10.90's transient since() sequence index can be empty.
        keys = tuple(self._tail_ids)[-limit:][::-1]
        return [_operation(json.loads(self._core.get("journal", str(key)))) for key in keys]

    def close(self):
        with self._writer:
            if self._core is not None:
                self._core.flush()
                self._core = None
