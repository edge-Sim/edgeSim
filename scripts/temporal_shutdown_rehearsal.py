"""Exercise the stop controls during a cold replay of 40,000 real journaled readings."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

from demo.localdb import available_port, local_database
from demo.reset import reset_demo
from demo.store import Store
from scripts.terminal_rehearsal import terminal, wait_for


def populate(store, path):
    store.init_schema()
    journal = reset_demo(store, path)
    try:
        with store.transaction() as conn:
            conn.execute("""
                WITH samples AS (
                    INSERT INTO readings (id, device_id, metric, value, unit, valid_time)
                    SELECT 'bench-' || n, 'R-5', 'pressure', 160 + n % 17, 'kPa',
                           now() - n * interval '1 second'
                    FROM generate_series(1, 40000) n RETURNING *
                )
                INSERT INTO shadow_outbox (table_name, record_id, op_kind, event_kind,
                                           after_state, caused_by, evidence, confidence, valid_time)
                SELECT 'readings', id, 'insert', 'reading', to_jsonb(samples), 'R-5',
                       '{}', 1, valid_time FROM samples
            """)
        while journal.drain(store, limit=250):
            pass
        assert journal.head == 40024
    finally:
        journal.close()


def main():
    with TemporaryDirectory(prefix="edge-time-stop-") as tmp, local_database(Path(tmp)/"db", temporary_port=True) as dsn:
        path = Path(tmp)/"journal"
        populate(Store(dsn), path)
        env = {**os.environ, "DEMO_DATABASE_URL": dsn}
        for method in ("Ctrl+C", "HTTP stop followed by Ctrl+C"):
            port = available_port()
            url = f"http://127.0.0.1:{port}/api/"

            def api(route, body=None):
                request = Request(url + route, data=None if body is None else json.dumps(body).encode(),
                                  headers={"Content-Type":"application/json"})
                with urlopen(request, timeout=20) as response:
                    return json.load(response)

            def ready():
                try:
                    return api("startup")["ready"]
                except URLError:
                    return False

            command = [sys.executable, "-m", "demo", "--journal", str(path), "--port", str(port), "--tick", "60"]
            with terminal(command, env) as (press, exited), ThreadPoolExecutor(max_workers=1) as pool:
                wait_for(ready, 90, "warm startup")
                task = pool.submit(api, "temporal", {"at":datetime.now(timezone.utc).isoformat()})

                def reading():
                    info = api("temporal/progress")
                    return 0 < info["read"] < info["total"]

                wait_for(reading, 15, "in-flight cold replay")
                early = api("history", {"seq":12})
                assert early["seq"] == 12 and len(early["fleet"]) == 12
                started = time.monotonic()
                if method.startswith("HTTP"):
                    assert api("shutdown", {})["stopping"]
                press("\x03")
                wait_for(exited, 15, "clean process exit")
                try:
                    task.result(timeout=3)
                except OSError:
                    pass
                else:
                    raise AssertionError("Comparison completed before cancellation")
                print(f"PASS {method} during replay: exit in {time.monotonic()-started:.2f}s", flush=True)


if __name__ == "__main__":
    main()
