"""Exercise both sides of the native flush boundary on actual stores."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4


@unittest.skipUnless(os.getenv("EDGESIM_TEST_DSN"), "Set EDGESIM_TEST_DSN for real-store crash recovery")
class JournalRestart(unittest.TestCase):
    def test_abrupt_writer_exit(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        from demo.journal import Journal
        from demo.store import Store

        child = """
import os, sys
from demo.journal import Journal
from demo.store import Store
s = Store(sys.argv[1])
j = Journal(sys.argv[2])
if sys.argv[3] == 'before-flush':
    append = j._append
    def halt(row):
        append(row)
        os._exit(77)
    j._append = halt
else:
    s.mark_shadowed_batch = lambda *args: os._exit(77)
j.drain(s)
"""
        admin_dsn = os.environ["EDGESIM_TEST_DSN"]
        for phase in ("before-flush", "after-flush"):
            name = "edgesim_test_" + uuid4().hex
            with self.subTest(phase=phase), TemporaryDirectory() as tmp, psycopg.connect(
                admin_dsn, autocommit=True
            ) as admin:
                admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
                try:
                    store = Store(make_conninfo(admin_dsn, dbname=name))
                    store.init_schema()
                    store.seed()
                    path = Path(tmp) / "journal"
                    # Start with both committed and pending rows.
                    first = Journal(path)
                    first.drain(store, limit=4)
                    first.close()
                    killed = subprocess.run([sys.executable, "-c", child, store.dsn, str(path), phase],
                                            env={**os.environ, "NEDB_FLUSH_MS": "off"}, check=False)
                    self.assertEqual(killed.returncode, 77)
                    self.assertEqual(store.backlog(), 20)
                    journal = Journal(path)
                    try:
                        while journal.drain(store):
                            pass
                        ops = journal.ops()
                        self.assertTrue(journal.verify())
                        self.assertEqual([op["seq"] for op in ops], list(range(1, 25)))
                        self.assertEqual(len({op["id"] for op in ops}), 24)
                        self.assertEqual(len(list((path / "objects").glob("*/*"))), 25)
                    finally:
                        journal.close()
                finally:
                    admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
