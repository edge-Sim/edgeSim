"""Measure live Compare and Rewind through Chromium on isolated, checkpointed stores."""
import argparse
from datetime import datetime
import json
from multiprocessing import get_context
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.request import Request, urlopen

from playwright.sync_api import sync_playwright

from demo.localdb import available_port, local_database
from demo.reset import reset_demo
from demo.store import Store


def seed(dsn, root, count):
    store = Store(dsn)
    store.init_schema()
    journal = reset_demo(store, root / "journal")
    seeded = journal.head
    with store.transaction() as conn:
        cutoff = conn.execute("SELECT clock_timestamp() AS t").fetchone()["t"]
        conn.execute("""
            WITH samples AS (
                INSERT INTO readings (id, device_id, metric, value, unit, valid_time)
                SELECT 'scale-' || n, 'R-5', 'pressure', 160 + mod(n, 17), 'kPa',
                       %s::timestamptz - n * interval '1 second'
                FROM generate_series(1, %s) n RETURNING *
            )
            INSERT INTO shadow_outbox
                (table_name, record_id, op_kind, event_kind, after_state, caused_by, evidence, confidence, valid_time)
            SELECT 'readings', id, 'insert', 'reading', to_jsonb(samples), 'R-5', '{}', 1, valid_time
            FROM samples
        """, (cutoff, count))
    while journal.drain(store, limit=512):
        pass
    if journal.head != seeded + count:
        raise RuntimeError("Unexpected number of sealed mutations")
    with store.connect() as conn:
        rewind = conn.execute("""
            SELECT record_id FROM shadow_outbox WHERE table_name = 'readings' AND shadowed_seq <= 1668
            ORDER BY valid_time DESC LIMIT 1
        """).fetchone()["record_id"]
    expected = {"cutoff": cutoff.isoformat(), "prefix": seeded, "head": journal.head, "rewind": rewind}
    (root / "expected.json").write_text(json.dumps(expected))
    journal.checkpoint_for_shutdown(print)
    journal.close()


def pressure(view):
    return next((metric for device in view["fleet"] if device["id"] == "R-5"
                 for metric in device["metrics"] if metric["metric"] == "pressure"), None)


def inspect(page, url, expected):
    page.goto(url)

    def compare(button):
        start = time.perf_counter()
        with page.expect_response(lambda r: r.url == url + "/api/temporal", timeout=120000) as response:
            button.click()
        if not response.value.ok:
            raise RuntimeError(f"Compare returned HTTP {response.value.status}: {response.value.text()}")
        result = response.value.json()
        page.locator(".iv-split .iv-projection").first.wait_for(timeout=120000)
        return result, round(time.perf_counter() - start, 3)

    first, first_seconds = compare(page.locator("#time-investigate"))
    button = page.get_by_role("button", name="Compare", exact=True)
    repeated, repeat_seconds = compare(button)
    if first != repeated:
        raise RuntimeError("Repeated comparison changed with the fleet paused")
    cutoff = datetime.fromisoformat(expected["cutoff"]).replace(tzinfo=None)
    page.locator(".iv-date").evaluate("(input, value) => { input.value = value; }",
                                      cutoff.isoformat(timespec="milliseconds"))
    result, cutoff_seconds = compare(button)
    columns = page.locator(".iv-split .iv-projection")
    columns.nth(0).get_by_text("No sample", exact=True).wait_for()
    columns.nth(1).get_by_text("161 kPa", exact=True).wait_for()
    actual = pressure(result["true"])
    if (result["head"] != expected["head"] or result["seq"] != expected["prefix"]
            or pressure(result["believed"]) is not None or actual is None
            or actual["id"] != "scale-1" or actual["value"] != 161):
        raise RuntimeError("Temporal result disagrees with the fixture at the controlled cutoff")

    page.locator(".dialog-close").click()
    page.locator("#time-history").click()
    start = time.perf_counter()
    with page.expect_response(lambda r: r.url == url + "/api/history"
                              and r.request.post_data_json["seq"] == 1668) as response:
        page.get_by_label("Exact journal sequence").fill("1668")
        page.get_by_role("button", name="View fleet at sequence").click()
    snapshot = response.value.json()
    page.get_by_role("heading", name="Fleet & incidents at #1668", exact=True).wait_for()
    rewind_seconds = round(time.perf_counter() - start, 3)
    if snapshot["seq"] != 1668 or pressure(snapshot)["id"] != expected["rewind"]:
        raise RuntimeError("Rewind disagrees with the PostgreSQL outbox at #1668")
    return {"sealed_head": result["head"], "cutoff": result["at"], "arrival_sequence": result["seq"],
            "known_pressure_kPa": None, "recovered_pressure_kPa": actual["value"],
            "rewind_record": expected["rewind"], "browser_seconds": {"first_compare": first_seconds,
            "repeat_compare": repeat_seconds, "controlled_cutoff": cutoff_seconds, "prepared_rewind": rewind_seconds}}


def run(count):
    with TemporaryDirectory() as name:
        root = Path(name)
        with local_database(root / "db", temporary_port=True) as dsn:
            writer = get_context("spawn").Process(target=seed, args=(dsn, root, count))
            writer.start()
            writer.join()
            if writer.exitcode != 0:
                raise RuntimeError("Scale fixture failed")
            port = available_port()
            url = f"http://127.0.0.1:{port}"
            with (root / "server.log").open("w+") as log:
                start = time.perf_counter()
                server = subprocess.Popen([sys.executable, "-m", "demo", "--port", str(port),
                                           "--journal", str(root / "journal"), "--tick", "300"],
                                          env={**os.environ, "DEMO_DATABASE_URL": dsn}, stdout=log, stderr=log)
                try:
                    while time.perf_counter() - start < 120 and server.poll() is None:
                        try:
                            with urlopen(url + "/api/startup", timeout=2) as response:
                                if json.load(response)["ready"]:
                                    break
                        except OSError:
                            pass
                        time.sleep(.05)
                    else:
                        raise RuntimeError("The console did not become ready")
                    ready_seconds = round(time.perf_counter() - start, 3)
                    with urlopen(Request(url + "/api/pause", data=b"{}", headers={"Content-Type": "application/json"}), timeout=10):
                        pass
                    with sync_playwright() as playwright:
                        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
                        page = browser.new_page(timezone_id="UTC")
                        report = inspect(page, url, json.loads((root / "expected.json").read_text()))
                        browser.close()
                    return {**report, "ready_seconds": ready_seconds}
                finally:
                    if server.poll() is None:
                        try:
                            with urlopen(Request(url + "/api/shutdown", data=b"{}", headers={"Content-Type": "application/json"}), timeout=8):
                                pass
                            server.wait(timeout=30)
                        finally:
                            if server.poll() is None:
                                server.kill()
                                server.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--readings", type=int, default=150000)
    args = parser.parse_args()
    if args.readings < 1668:
        parser.error("--readings must be at least 1668 for the rewind sample")
    print(json.dumps(run(args.readings), indent=2))
