"""Exercise all 18 presenter controls against an isolated live EdgeSim instance."""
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
        elif number == 9:
            dialog.locator(".iv-split").wait_for()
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
                    page = browser.new_page(viewport={"width":1440,"height":960}, reduced_motion="reduce")
                    rehearse(page, url)
                    browser.close()
                print("PASS: 18 browser steps, 0/3/4 divergences, temporal split, mobile width and UI reset")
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
