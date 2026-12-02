"""Execute the presenter controls three times on real, isolated stores.

EDGESIM_TEST_DSN must point to a PostgreSQL account with CREATEDB privileges.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from threading import Event
import unittest
from uuid import uuid4


@unittest.skipUnless(os.getenv("EDGESIM_TEST_DSN"), "Set EDGESIM_TEST_DSN to run real-store rehearsals")
class Rehearsal(unittest.TestCase):
    def test_three_runs(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        from demo.journal import Journal
        from demo.reset import reset_demo
        from demo.simulation import Simulation
        from demo.store import Store
        from demo.temporal import LiveComparison, as_of, believed_vs_true, trace
        from demo.verify import tamper, verify

        dbname = "edgesim_test_" + uuid4().hex
        dsn = os.environ["EDGESIM_TEST_DSN"]
        with psycopg.connect(dsn, autocommit=True) as admin, TemporaryDirectory() as tmp:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
            path = Path(tmp) / "journal"
            store = Store(make_conninfo(dsn, dbname=dbname))
            journal = None
            try:
                store.init_schema()
                for round_number in range(3):
                    with self.subTest(round=round_number + 1):
                        if journal is not None:
                            journal.close()
                        journal = reset_demo(store, path)
                        self.assertEqual(len(store.rows("devices")), 24)
                        self.assertEqual(len(journal.ops()), 24)
                        self.assertEqual(store.rows("readings"), [])
                        opening = store.snapshot()
                        opening_seq = journal.head
                        sim = Simulation(store, tick_seconds=0.05)
                        base = datetime.now(timezone.utc) - timedelta(seconds=15)

                        def at(index):
                            return base + timedelta(seconds=index)

                        sim.control("impossible", now=at(0))
                        sim.tick(at(1))
                        sim.tick(at(2))
                        a = next(a for a in store.rows("alerts") if a["device_id"] == "F-3")
                        reading = next(r for r in store.rows("readings") if r["value"] == 480)
                        sim.control("ack", alert_id=a["id"], now=at(3))
                        sim.control("kill", device_id="O-1", now=at(3))
                        sim.control("restore", device_id="O-1", now=at(3))
                        sim.control("partition", now=at(4))
                        sim.control("remote_threshold", now=at(5))
                        before = sim.network.stats()["Remote"]["delivered"]
                        sim.tick(at(6))
                        self.assertEqual(sim.network.stats()["Remote"]["delivered"], before)
                        self.assertFalse(any(a["device_id"] == "R-5" for a in store.rows("alerts")))
                        self.assertEqual({r["status"] for r in store.rows("devices") if r["site"] == "Remote"}, {"dark"})
                        self.assertEqual(verify(store, journal)["divergences"], [])
                        during = datetime.now(timezone.utc)
                        # Keep T strictly inside a native millisecond transaction-time interval.
                        time.sleep(0.005)
                        stop = Event()
                        reader = LiveComparison(journal, stop, store)
                        self.assertEqual(reader.rewind(12)[0], as_of(journal, 12))
                        self.assertEqual(len(reader.rows), 12)
                        self.assertEqual(reader.compare(during), believed_vs_true(journal, during))
                        sim.control("heal")
                        verified = verify(store, journal)
                        self.assertTrue(verified["chain_ok"])
                        self.assertEqual(verified["divergences"], [])
                        self.assertEqual(as_of(journal, opening_seq), opening)
                        self.assertEqual(as_of(journal, journal.head), store.snapshot())
                        history = journal.ops()
                        by_id = {op["id"] for op in history}
                        with store.connect() as conn:
                            outbox = conn.execute("SELECT id,shadowed_seq FROM shadow_outbox").fetchall()
                        self.assertEqual(by_id, {o["id"] for o in outbox})
                        self.assertEqual(len(history), len(by_id))
                        self.assertEqual({o["shadowed_seq"] for o in outbox}, {op["seq"] for op in history})

                        source_types = {"reading", "heartbeat", "pipeline_run", "alert_raised"}
                        remote_sealed = sum(op["event_kind"] in source_types and
                                            (op["after_state"].get("device_id") or
                                             op["after_state"].get("actor") or op["record_id"]).startswith("R-")
                                            for op in history)
                        counts = sim.network.stats()["Remote"]
                        self.assertEqual(counts["queued"], 0)
                        self.assertEqual(counts["generated"], remote_sealed)
                        views = believed_vs_true(journal, during)
                        self.assertEqual(reader.rewind(opening_seq)[0], opening)
                        self.assertEqual(reader.compare(during), views)
                        self.assertEqual(reader.compare(during), views)
                        self.assertEqual(reader.compare(at(-3600)), believed_vs_true(journal, at(-3600)))
                        stop.set()
                        with self.assertRaises(InterruptedError):
                            reader.compare(during)
                        reader.close()
                        self.assertEqual(views["believed"]["alerts"], {})
                        self.assertTrue(any(a["device_id"] == "R-5" for a in views["true"]["alerts"].values()))
                        chain = trace(journal, reading["id"])
                        self.assertEqual([op["seq"] for op in chain], sorted(op["seq"] for op in chain))
                        self.assertTrue({"device_registered", "reading", "pipeline_run", "alert_raised",
                                         "operator_action", "alert_acked"} <= {op["event_kind"] for op in chain})

                        journal.close()
                        journal = Journal(path)
                        self.assertEqual(verify(store, journal)["divergences"], [])
                        tamper(store, "all")
                        final = verify(store, journal)
                        self.assertTrue(final["chain_ok"])
                        self.assertEqual(Counter(d["kind"] for d in final["divergences"]),
                                         {"changed": 2, "unjournaled_deletion": 1})
                        field_changes = {field: values for d in final["divergences"]
                                         for field, values in d["fields"].items()}
                        self.assertEqual(field_changes["value"], {"postgres": 18, "journal": 480})
                        self.assertLess(field_changes["ack_at"]["postgres"], a["raised_at"])
            finally:
                if journal is not None:
                    journal.close()
                admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(dbname)))
