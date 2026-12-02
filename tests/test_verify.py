"""Real-store acceptance tests. EDGESIM_TEST_DSN must allow CREATE DATABASE."""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from demo.store import Store
from demo.verify import tamper, verify


@unittest.skipUnless(os.getenv("EDGESIM_TEST_DSN"), "set EDGESIM_TEST_DSN to a PostgreSQL test cluster")
class VerifyAcceptance(unittest.TestCase):
    def setUp(self):
        from demo.journal import Journal

        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        name = f"edgesim_test_{uuid4().hex}"
        admin = psycopg.connect(os.environ["EDGESIM_TEST_DSN"], autocommit=True)
        self.addCleanup(admin.close)
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        self.addCleanup(admin.execute, sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
        self.store = Store(make_conninfo(os.environ["EDGESIM_TEST_DSN"], dbname=name))
        self.store.init_schema()
        self.store.seed()
        self.journal = Journal(Path(self.temp.name) / "source")
        self.addCleanup(self.journal.close)
        now = datetime.now(timezone.utc)
        self.store.mutate("readings", dict(id="sample", device_id="F-3", metric="vibration",
                          value=480, unit="mm/s", valid_time=now),
                          event_kind="reading", caused_by="F-3")
        for ident, device, kind in [("factory", "F-3", "impossible_value"), ("remote", "R-5", "threshold")]:
            self.store.mutate("alerts", dict(id=ident, device_id=device, kind=kind, detail=kind, raised_at=now),
                              event_kind="alert_raised", caused_by=device)
        self.store.mutate("alerts", dict(id="factory", state="acked", ack_by="operator",
                          ack_at=now + timedelta(seconds=15)), op_kind="update",
                          event_kind="alert_acked", caused_by="operator")
        self.assertEqual(verify(self.store, self.journal)["divergences"], [])

    def _apply(self, kind):
        tamper(self.store, kind)
        result = verify(self.store, self.journal)
        self.assertTrue(result["chain_ok"])
        self.assertEqual(result["verdict"], "mismatch")
        self.assertTrue(all(d["seq"] is not None for d in result["divergences"]))
        return result["divergences"]

    def test_a2_reading(self):
        change, = self._apply("reading")
        self.assertEqual((change["record_id"], change["fields"]),
                         ("sample", {"value": {"postgres": 18, "journal": 480}}))

    def test_a3_deletion(self):
        change, = self._apply("delete")
        self.assertEqual((change["kind"], change["record_id"]), ("unjournaled_deletion", "remote"))

    def test_a4_backdate(self):
        change, = self._apply("ack")
        ack = change["fields"]["ack_at"]
        self.assertLess(ack["postgres"], self.store.row("alerts", "factory")["raised_at"])
        self.assertLess(ack["postgres"], ack["journal"])

    def test_a5_combined(self):
        changes = self._apply("all")
        self.assertEqual(sorted(c["record_id"] for c in changes), ["factory", "remote", "sample"])

    def test_a6_negative_and_legitimate_tombstone(self):
        self.store.mutate("alerts", {"id": "remote"}, op_kind="delete",
                          event_kind="test_delete", caused_by="test_actor")
        self.assertEqual(verify(self.store, self.journal)["divergences"], [])

    def test_a7_throwaway_payload_corruption(self):
        from demo.journal import Journal

        copied = Path(self.temp.name) / "damaged"
        confirmed = next(op for op in self.journal.ops() if op["record_id"] == "sample")
        copytree(self.journal.path, copied)
        shadow = Journal(copied)
        self.addCleanup(shadow.close)
        digest = confirmed["hash"]
        obj = copied / "objects" / digest[:2] / digest[2:]
        original = obj.read_bytes()
        mutated = original.replace(b"mm/s", b"cm/s", 1)
        self.assertNotEqual(mutated, original)
        obj.write_bytes(mutated)
        result = verify(self.store, shadow)
        self.assertEqual(result["verdict"], "chain_failed")
        self.assertIsNone(result["divergences"])
        self.assertFalse(shadow.verify())
        self.assertTrue(self.journal.verify())
