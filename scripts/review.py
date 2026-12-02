"""Run the real-store acceptance suite against a fresh, disposable local cluster."""
import os
from importlib.metadata import version
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory
import unittest

from demo.localdb import local_database
from demo.store import Store, canonical


def main():
    with TemporaryDirectory(prefix="edgesim-review-") as directory, local_database(directory) as dsn:
        with Store(dsn).connect() as conn:
            row = conn.execute("""SELECT current_setting('server_version') AS postgres,
                                         current_setting('TimeZone') AS zone,
                                         TIMESTAMPTZ '2026-12-02 15:00:00-05' AS sample""").fetchone()
        if canonical(row["sample"]) != "2026-12-02T20:00:00.000000Z":
            raise SystemExit("UTC timestamp round-trip failed")
        print(f"{platform.system()} {platform.machine()} | Python {platform.python_version()} | "
              f"Postgres {row['postgres']} | NEDB {version('nedb-engine')} | session zone {row['zone']}", flush=True)
        os.environ["EDGESIM_TEST_DSN"] = dsn
        suite = unittest.defaultTestLoader.discover(str(Path(__file__).resolve().parents[1] / "tests"))
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        if not result.testsRun or result.skipped or not result.wasSuccessful():
            sys.exit(1)


if __name__ == "__main__":
    main()
