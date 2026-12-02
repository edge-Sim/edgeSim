"""Recover an interrupted native write batch in the pinned loose-object format.

NEDB 30.10.90 persists the objects before its buffered ID pointers and
sequence manifest. Rebuild only those derived files from the unchanged,
content-addressed objects while holding the engine's normal directory lock.
"""
import hashlib
import json
import os
from pathlib import Path


def digest(data):
    return hashlib.blake2b(data).hexdigest()[:64]


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".edgesim-tmp")
    with temp.open("wb") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    temp.replace(path)


def index_path(root, coll, key):
    # The pinned engine shards its ID pointers by the low byte of FNV-1a.
    shard = 0xC5
    for byte in key.encode("ascii"):
        shard = ((shard ^ byte) * 0x93) & 0xFF
    return root / "indexes" / coll / "id" / f"{shard:02x}" / key


def recover(path, report=None, stop=None):
    marker = path / ".edgesim-appending"
    if not marker.exists():
        return
    with (path / "LOCK").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not marker.exists():
            return
        checkpoint = json.loads(marker.read_bytes())
        next_seq = checkpoint["next_seq"]
        head = checkpoint["head"]
        tips = checkpoint["coll_tips"]
        last_hash = checkpoint["last_hash"]
        tip = checkpoint["tip_hash"]
        pending = {}
        if report:
            report("Checking interrupted append against sealed objects")
        for count, leaf in enumerate((path / "objects").glob("*/*"), 1):
            if stop is not None and stop.is_set():
                raise InterruptedError("Stopped while checking the interrupted append")
            if report and count % 1000 == 0:
                report(f"Recovering interrupted append · {count:,} objects examined")
            address = leaf.parent.name + leaf.name
            if len(address) != 64 or not all(ch in "0123456789abcdef" for ch in address):
                continue
            raw = leaf.read_bytes()
            if digest(raw) != address:
                raise RuntimeError(f"interrupted journal has corrupt object {address}")
            node = json.loads(raw)
            seq = node["seq"]
            if seq >= next_seq:
                if seq in pending:
                    raise RuntimeError(f"multiple NEDB objects at sequence {seq}")
                pending[seq] = (address, node)
        for seq in sorted(pending):
            address, node = pending[seq]
            coll, key = node["coll"], node["id"]
            if seq != next_seq:
                raise RuntimeError(f"missing NEDB object at sequence {next_seq}")
            if seq == 0 and (coll, key) == ("_nedb.collections", "journal"):
                pass
            elif (coll == "journal" and key in checkpoint["ids"] and key.isdecimal()
                  and node["data"]["previous_hash"] == last_hash):
                last_hash = address
            else:
                raise RuntimeError(f"unexpected NEDB object in unfinished batch at sequence {seq}")
            atomic_write(index_path(path, coll, key), address.encode())
            for cause in node["caused_by"]:
                if len(cause) != 64 or not all(ch in "0123456789abcdef" for ch in cause):
                    raise RuntimeError("invalid causal hash")
                for a, kind, b in ((address, "caused_by", cause), (cause, "caused_by_rev", address)):
                    edge = path / "graph" / a / kind / b
                    edge.parent.mkdir(parents=True, exist_ok=True)
                    edge.touch(exist_ok=True)
            head = digest(head.encode() + seq.to_bytes(8, "little") + address.encode())
            tips[coll] = tip = address
            next_seq += 1
        manifest = {"head": head, "seq": next_seq, "tip_hash": tip, "coll_tips": tips}
        atomic_write(path / "MANIFEST", json.dumps(manifest).encode())
        marker.unlink()
