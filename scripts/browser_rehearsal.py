"""Exercise all 18 presenter controls against an isolated live EdgeSim instance."""
import argparse
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.request import urlopen

from playwright.sync_api import sync_playwright


def rehearse(page, url):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(url)
    page.locator(".fv-device").first.wait_for()
    assert page.locator(".fv-device").count() == 24
    page.wait_for_function("""() => /in memory through #[1-9]/.test(
        document.querySelector('#time-cache').textContent)""")
    page.get_by_role("button", name="Reconstruct this moment").click()
    assert page.locator("#time-old").text_content() == "161.31"
    assert page.locator("#time-new").text_content() == "325"
    assert "1 R-5 alert" in page.locator("#time-valid").text_content()
    page.locator("#time-return").click()
    assert page.locator("#time-answer").is_hidden()
    steps = page.locator("#walkthrough button").first
    dialog = page.locator("#investigation")
    for number in range(1, 19):
        if number == 2:
            # A presenter may inspect F-3 or acknowledge in the feed instead of using the guide.
            page.get_by_role("button", name="Inspect F-3,", exact=False).click()
            device = page.locator(".fv-dialog")
            device.get_by_text("480", exact=False).first.wait_for(timeout=45000)
            device.get_by_role("button", name="Close", exact=True).click()
            page.locator("#incidents").get_by_role("button", name="Acknowledge", exact=True).first.click()
            page.get_by_text("Walkthrough · 3/18", exact=True).wait_for()
            page.locator("#incidents").get_by_role("button", name="Next: Partition Remote").click()
            assert steps.text_content() == "Partition Remote"
            page.reload()
            page.get_by_text("Walkthrough · 3/18", exact=True).wait_for()
            # Also recover the existing ack in an upgraded tab with no saved step.
            page.evaluate("sessionStorage.removeItem('edgesim.walkthrough')")
            page.reload()
            page.get_by_role("button", name="Continue from acknowledged F-3").click()
            page.get_by_text("Walkthrough · 3/18", exact=True).wait_for()
            continue
        steps.click(timeout=45000)
        if number in (6, 8, 18):
            dialog.locator(".iv-stats").wait_for()
            scores = dialog.locator(".iv-stat strong").all_text_contents()
            assert scores[:2] == ["Intact", str({6: 0, 8: 3, 18: 4}[number])], scores
            finding = "PostgreSQL matches the journal" if number == 6 else "PostgreSQL reconciliation failed"
            assert dialog.locator(".iv-verdict").text_content() == finding
            if number == 8:
                assert dialog.locator(".proof-reading strong").all_text_contents() == ["18", "480"]
                assert dialog.get_by_text("R-5 alert missing from PostgreSQL", exact=True).is_visible()
                assert "60 seconds before" in dialog.locator(".iv-explanation").first.inner_text()
                assert dialog.locator("#toast").is_visible()
        elif number == 9:
            dialog.get_by_label("Exact journal sequence").fill("12")
            dialog.get_by_role("button", name="View fleet at sequence").click()
            page.get_by_role("heading", name="Fleet & incidents at #12", exact=True).wait_for()
            page.locator("#live").click()
            continue
        elif number == 10:
            dialog.locator(".iv-chain").wait_for()
            assert dialog.locator(".iv-chain li").count() >= 6
        elif number == 11:
            columns = dialog.locator(".iv-projection")
            columns.first.wait_for()
            assert columns.nth(0).locator(".iv-alert").count() == 0
            assert "R-5" in columns.nth(1).locator(".iv-alert").first.inner_text(timeout=10000)
        else:
            continue
        page.locator(".dialog-close").click()
    page.get_by_text("Walkthrough complete", exact=True).wait_for()
    page.set_viewport_size({"width":390,"height":844})
    assert page.evaluate("document.documentElement.scrollWidth <= 390")
    page.get_by_role("button", name="Harness", exact=True).click()
    page.get_by_role("button", name="Reset demo…").click()
    page.get_by_role("button", name="Clear and reseed").click()
    page.get_by_text("Walkthrough · 1/18", exact=True).wait_for()
    assert not errors, errors


def live_reveal(page, url):
    page.get_by_role("button", name="Try the live reveal").click()
    story = page.locator("#incident-dialog")
    story.get_by_role("button", name="Capture a fault").click()
    story.get_by_role("heading", name="F-3 tripped the vibration limit.").wait_for(timeout=90000)
    assert story.locator(".proof-reading strong").inner_text() == "480"
    story.get_by_role("button", name="Change PostgreSQL to 18 mm/s").click()
    story.get_by_role("heading", name="The reading now looks normal.").wait_for()
    assert story.locator(".proof-reading strong").inner_text() == "18"
    edited = page.request.get(url + "/api/incident").json()
    assert edited["head_before"] == edited["head_after_edit"] and edited["backlog"] == 0
    story.get_by_role("button", name="Close live reveal").click()
    page.reload()
    page.get_by_role("button", name="Try the live reveal").click()
    story.get_by_role("button", name="Reveal the original").click()
    story.get_by_role("heading", name="The original reading was 480 mm/s.").wait_for()
    assert story.locator(".proof-reading strong").all_text_contents() == ["18", "480"]
    with page.expect_download() as download:
        story.get_by_role("button", name="Save case evidence").click()
    evidence = json.loads(download.value.path().read_bytes())
    finding = evidence["verification"]["divergences"][0]
    assert evidence["verification"]["verdict"] == "mismatch" and evidence["verification"]["chain_ok"]
    assert finding["record_id"] == edited["reading_id"] and finding["seq"] and len(finding["hash"]) == 64
    story.get_by_role("button", name="Close live reveal").click()


def rehearse_review(page, url, directory):
    page.get_by_role("button", name="Pause simulation", exact=True).click()
    page.get_by_role("button", name="Resume simulation", exact=True).wait_for()
    page.wait_for_function("document.querySelector('#backlog').textContent === '0'")
    def live_snapshot():
        state = page.request.get(url + "/api/state").json()
        return {key:state[key] for key in ("run_id", "head", "tail", "fleet", "alerts", "events", "backlog")}
    before = live_snapshot()
    live_reveal(page, url)
    assert before == live_snapshot(), "Live reveal changed the presenter stores"
    page.get_by_role("button", name="Evaluator review", exact=True).click()
    panel = page.locator("#review-dialog")
    panel.get_by_text("Bundled rehearsal", exact=True).wait_for()
    assert panel.get_by_role("group", name="Acceptance checks").get_by_role("button").count() == 12
    for number in range(1, 13):
        panel.locator(f"button[data-check=A{number}]").click()
        panel.locator("#rv-detail .rv-verdict").get_by_text("PASS", exact=True).wait_for()
    panel.get_by_role("button", name="Run 12 checks").click()
    panel.get_by_role("button", name="Cancel run").click()
    panel.get_by_text("Run cancelled.", exact=False).wait_for(timeout=60000)
    panel.get_by_role("button", name="Run 12 checks").click()
    panel.get_by_role("button", name="Cancel run").wait_for()
    run = page.request.get(url + "/api/review").json()["run_id"]
    # Retried requests and a second tab attach to the same executing run.
    assert page.request.post(url + "/api/review", data={}).json()["run_id"] == run
    page.reload()
    page.get_by_role("button", name="Inspect recovery", exact=False).click()
    panel.get_by_text("Measured in this session", exact=True).wait_for(timeout=180000)
    assert panel.locator("#rv-score").inner_text() == "12 / 12"
    assert panel.locator("#rv-detail .rv-sample").count() == 4
    panel.locator("#rv-history [data-stage='Link restored']").click()
    assert "22 / 68" in panel.locator("#rv-signals").inner_text()
    assert "46 awaiting seal" in panel.locator("#rv-signals").inner_text()
    panel.locator("#rv-history [data-stage='Fully sealed']").click()
    assert "68 / 68" in panel.locator("#rv-signals").inner_text()
    panel.locator("#rv-signals").get_by_role("button", name="R-5 during the outage", exact=False).click()
    assert "325 kPa" in panel.locator("#rv-detail").inner_text()
    for label, extension in (("Download JSON","json"), ("Export report","html")):
        with page.expect_download() as downloaded:
            panel.get_by_role("button", name=label).click()
        downloaded.value.save_as(directory / ("review." + extension))
    artifact = json.loads((directory / "review.json").read_text(encoding="utf-8"))
    status = page.request.get(url + "/api/review").json()
    assert status["report"] == artifact and status["run_id"] == run
    assert len(artifact["criteria"]) == 12 and all(c["verdict"] == "PASS" for c in artifact["criteria"].values())
    assert before == live_snapshot(), "Review changed the paused presenter stores"
    viewer = page.context.new_page()
    try:
        viewer.goto((directory / "review.html").as_uri())
        assert viewer.locator("section").count() == 12
        assert viewer.get_by_text("12 of 12 acceptance checks passed", exact=True).is_visible()
        assert viewer.locator("script, [src], link").count() == 0
    finally:
        viewer.close()
    page.set_viewport_size({"width":390,"height":844})
    assert panel.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    panel.get_by_role("button", name="Close evaluator review").click()


def rehearse_fresh_stores(page, url, directory):
    """Confirm physical replacement, the browser lifecycle, and data loss boundaries."""
    import psycopg

    data = directory / ".edgesim"
    endpoint = url + "/api/fresh-stores"

    def live():
        response = page.request.get(url + "/api/state")
        assert response.ok, response.text()
        return response.json()

    def connect():
        # Read the current values each time: replacement may rotate both the port and credentials.
        cluster = data / "postgres"
        port = (cluster / "postmaster.pid").read_text().splitlines()[3]
        return psycopg.connect(host="127.0.0.1", port=port, user="edgesim", dbname="edgesim",
                               password=(data / "postgres.password").read_text().strip(), autocommit=True)

    def cluster_id():
        with connect() as conn:
            return conn.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0]

    def until_status(done, timeout=90):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            response = page.request.get(endpoint)
            assert response.ok, response.text()
            status = response.json()
            if done(status):
                return status
            page.wait_for_timeout(100)
        raise AssertionError(f"Fresh-store progress timed out: {status}")

    page.goto(url)
    page.locator(".fv-device").first.wait_for(timeout=45000)
    page.wait_for_function("!document.getElementById('time-run').disabled")
    until_status(lambda s: s["available"] and s["state"] != "running")
    # Acquire a real, sealed source reading and hold the simulation still so that
    # a cancelled confirmation has an exact, reproducible head to compare.
    if not live()["running"]:
        page.get_by_role("button", name="Resume simulation", exact=True).click()
    page.wait_for_function("document.querySelectorAll('.fv-device').length === 24")
    with connect() as conn:
        until = time.monotonic() + 20
        while not conn.execute("SELECT EXISTS (SELECT 1 FROM readings)").fetchone()[0]:
            assert time.monotonic() < until, "Fleet produced no readings"
            page.wait_for_timeout(100)
    page.get_by_role("button", name="Pause simulation", exact=True).click()
    page.get_by_role("button", name="Resume simulation", exact=True).wait_for()
    assert page.request.post(url + "/api/verify", data={}).json()["chain_ok"]
    old = live()
    with connect() as conn:
        old_reading = conn.execute("SELECT id FROM readings ORDER BY received_time LIMIT 1").fetchone()[0]
    old_cluster = cluster_id()
    old_hash = old["tail"][0]["hash"]
    # Use EdgeSim's own directory marker as the identity witness. A retained hard
    # link prevents inode reuse when replacement deletes and recreates the file.
    marker = data / "journal" / ".edgesim-directory"
    witness = directory / "previous-journal-marker"
    os.link(marker, witness)
    assert os.path.samefile(marker, witness)

    page.locator("#time-run").click()
    page.locator("#fresh-confirm").wait_for()
    page.locator("#fresh-cancel").click()
    assert page.locator("#fresh-confirm").is_hidden()
    assert (live()["run_id"], live()["head"]) == (old["run_id"], old["head"])
    assert cluster_id() == old_cluster and os.path.samefile(marker, witness)
    denied = page.request.post(endpoint, data={"run_id": old["run_id"], "confirm": "KEEP"})
    assert not denied.ok and cluster_id() == old_cluster

    posts = []
    def observe(request):
        if request.url == endpoint and request.method == "POST":
            posts.append(request.post_data_json)
    page.on("request", observe)
    page.locator("#time-run").click()
    # Hold one real PostgreSQL backend during fast shutdown so the browser
    # has time to lose contact, reconnect, and observe the same ongoing run.
    import psutil
    with connect() as delayed:
        backend = psutil.Process(delayed.info.backend_pid)
        backend.suspend()
        try:
            with page.expect_response(lambda r: r.url == endpoint and r.request.method == "POST") as submitted:
                page.locator("#fresh-replace").evaluate("(button) => { button.click(); button.click(); }")
            assert submitted.value.ok, submitted.value.text()
            assert posts == [{"confirm": "REPLACE", "run_id": old["run_id"]}], posts
            duplicate = page.request.post(endpoint, data=posts[0])
            assert duplicate.ok or duplicate.status in (400, 409, 503), duplicate.text()
            page.locator("body.fresh-busy").wait_for(state="attached", timeout=10000)
            page.locator("#fresh-steps li").first.wait_for()
            page.locator("#fresh-steps").get_by_text("process still running", exact=False).wait_for()
            def disconnect(route):
                route.abort("connectionreset")
            page.route(endpoint, disconnect)
            try:
                page.get_by_text("Reconnecting to the EdgeSim launcher", exact=False).wait_for()
                assert page.locator("#time-run").is_disabled()
                assert "Stop the local PostgreSQL server" in page.locator("#fresh-error").inner_text()
            finally:
                page.unroute(endpoint, disconnect)
            page.wait_for_function("document.getElementById('fresh-error').hidden")
            assert page.request.get(endpoint).json()["state"] == "running"
        finally:
            if backend.is_running():
                backend.resume()
    page.reload()
    page.wait_for_function("['running','complete'].includes(document.querySelector('#fresh-panel')?.dataset.state)")
    status = until_status(lambda s: s["state"] in ("complete", "failed"))
    assert status["state"] == "complete", status
    assert len(status["steps"]) >= 3 and all(step["label"] and step["state"] == "complete"
                                              for step in status["steps"]), status
    page.wait_for_function("document.querySelector('#fresh-panel').dataset.state === 'complete'")
    assert page.locator("#fresh-steps li").count() == len(status["steps"])
    page.get_by_role("button", name="Pause simulation", exact=True).wait_for(timeout=30000)
    fresh = live()
    assert fresh["running"] and fresh["run_id"] != old["run_id"] and len(fresh["fleet"]) == 24
    assert not os.path.samefile(marker, witness), "Previous journal directory marker was retained"
    new_cluster = cluster_id()
    assert new_cluster != old_cluster, "PostgreSQL reused the previous PGDATA"
    with connect() as conn:
        assert not conn.execute("SELECT 1 FROM readings WHERE id=%s", (old_reading,)).fetchone()
        deadline = time.monotonic() + 20
        while True:
            sample = conn.execute("SELECT r.id, o.shadowed_seq FROM readings r JOIN shadow_outbox o "
                                  "ON o.record_id=r.id WHERE o.shadowed_seq IS NOT NULL LIMIT 1").fetchone()
            if sample:
                break
            assert time.monotonic() < deadline, "Replacement store never sealed a new fleet reading"
            page.wait_for_timeout(100)
    trace = page.request.post(url + "/api/trace", data={"table": "readings", "record_id": sample[0]})
    assert any(op["seq"] == sample[1] for op in trace.json()), trace.text()
    assert old_hash not in {op["hash"] for op in fresh["tail"]}
    missing = page.request.post(url + "/api/trace", data={"table": "readings", "record_id": old_reading})
    assert missing.status == 400 and old_reading in missing.json()["error"], missing.text()
    receipt = page.request.post(url + "/api/verify", data={}).json()
    assert receipt["chain_ok"] and receipt["divergences"] == [], receipt
    late_duplicate = page.request.post(endpoint, data=posts[0])
    assert not late_duplicate.ok or late_duplicate.json()["state"] == "complete", late_duplicate.text()
    assert live()["run_id"] == fresh["run_id"] and cluster_id() == new_cluster

    # Database creation is limited to the cluster inside this TemporaryDirectory.
    # The guard must preserve the extra database, the journal and the presenter run.
    with connect() as conn:
        conn.execute("CREATE DATABASE rehearsal_keep_me")
    try:
        guarded = page.request.post(endpoint, data={"confirm": "REPLACE", "run_id": fresh["run_id"]})
        if guarded.ok:
            denied = until_status(lambda s: s["state"] != "running")
            assert denied["state"] == "failed", denied
        assert cluster_id() == new_cluster and live()["run_id"] == fresh["run_id"]
        with connect() as conn:
            assert conn.execute("SELECT 1 FROM pg_database WHERE datname='rehearsal_keep_me'").fetchone()
            assert conn.execute("SELECT 1 FROM readings WHERE id=%s", (sample[0],)).fetchone()
    finally:
        with connect() as conn:
            conn.execute("DROP DATABASE rehearsal_keep_me")


@contextmanager
def prestarted_postgres(directory):
    """Start the demo cluster independently so the launcher takes its attach path."""
    from demo.localdb import available_port, local_database, pg_command

    data = directory / ".edgesim"
    cluster = data / "postgres"
    with local_database(data, temporary_port=True):
        pass
    options = f"-h 127.0.0.1 -p {available_port()}"
    if os.name != "nt":
        options += " -c unix_socket_directories="
    pg_command("pg_ctl", "-D", cluster, "-l", data / "postgres.log",
               "-w", "-o", options, "start", check=True)
    try:
        yield
    finally:
        if pg_command("pg_ctl", "-D", cluster, "status", capture_output=True).returncode == 0:
            pg_command("pg_ctl", "-D", cluster, "-m", "fast", "-w", "stop", check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fresh-stores-only", action="store_true", help="Run only the live store replacement rehearsal")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if not __package__:
        sys.path.insert(0, str(root))
    with TemporaryDirectory() as tmp, ExitStack() as resources:
        if args.fresh_stores_only:
            resources.enter_context(prestarted_postgres(Path(tmp)))
        env = {**os.environ, "PYTHONPATH":os.pathsep.join((str(root), os.getenv("PYTHONPATH","")))}
        env.pop("DATABASE_URL", None)
        env.pop("DEMO_DATABASE_URL", None)
        env.pop("EDGESIM_JOURNAL", None)
        env["EDGESIM_PG_PORT"] = "55434"
        with open(Path(tmp) / "server.log", "w+") as log:
            server = subprocess.Popen([sys.executable, "-m", "demo", "--tick", ".6", "--port", "8792"],
                                      cwd=tmp, env=env, stdout=log, stderr=log)
            url = "http://127.0.0.1:8792"
            try:
                for _ in range(100):
                    if server.poll() is not None:
                        log.seek(0)
                        raise RuntimeError(log.read())
                    try:
                        with urlopen(url, timeout=1):
                            break
                    except OSError:
                        time.sleep(.2)
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"),
                                                        args=["--no-sandbox"])
                    context = browser.new_context(viewport={"width":1440,"height":960}, reduced_motion="reduce")
                    page = context.new_page()
                    if args.fresh_stores_only:
                        rehearse_fresh_stores(page, url, Path(tmp))
                        browser.close()
                        print("PASS: prestarted PostgreSQL replaced, live samples sealed, duplicate clicks and foreign database guard verified")
                        return
                    rehearse(page, url)
                    page.set_viewport_size({"width":1440,"height":960})
                    rehearse_review(page, url, Path(tmp))
                    rehearse_fresh_stores(page, url, Path(tmp))
                    page.locator("#time-reconstruct").click()
                    assert page.locator("#time-new").text_content() == "325"
                    page.locator("#time-investigate").click()
                    page.locator("#investigation .iv-split").wait_for()
                    page.locator(".dialog-close").click()
                    page.locator("#time-history").click()
                    page.locator("#investigation .iv-slider").wait_for()
                    browser.close()
                print("PASS: live F-3 reveal, SQL mismatch verdicts, 18-step guide, isolated 12-check review, exports and mobile layout")
            finally:
                if server.poll() is None:
                    try:
                        subprocess.run([sys.executable, "-m", "demo.stop", "--port", "8792"],
                                       cwd=root, env=env, check=True, timeout=8)
                        server.wait(timeout=30)
                    finally:
                        if server.poll() is None:
                            server.kill()
                            server.wait(timeout=10)


if __name__ == "__main__":
    main()
