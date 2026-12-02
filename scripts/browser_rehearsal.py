"""Exercise all 18 presenter controls against an isolated live EdgeSim instance."""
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


def main():
    root = Path(__file__).resolve().parents[1]
    with TemporaryDirectory() as tmp:
        env = {**os.environ, "PYTHONPATH":os.pathsep.join((str(root), os.getenv("PYTHONPATH","")))}
        env.pop("DATABASE_URL", None)
        env.pop("DEMO_DATABASE_URL", None)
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
                    rehearse(page, url)
                    page.set_viewport_size({"width":1440,"height":960})
                    rehearse_review(page, url, Path(tmp))
                    last_cutoff = page.locator("#time-cutoff").text_content()
                    page.locator("#time-run").click()
                    page.wait_for_function("previous => document.querySelector('#time-cutoff').textContent !== previous && !document.querySelector('#time-run').disabled", arg=last_cutoff, timeout=120000)
                    page.get_by_text("Measured this session · A9", exact=True).wait_for(timeout=120000)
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
