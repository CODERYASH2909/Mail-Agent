"""Browser check of the real UI (Chromium via Playwright). Run with: python tests/e2e/ui_check.py
Requires `pip install playwright` and an installed Chromium. Not part of the default pytest run."""
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from itsdangerous import TimestampSigner
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
PORT = 8099
BASE = f"http://127.0.0.1:{PORT}"
SHOTS = Path(os.environ.get("SHOT_DIR", tempfile.gettempdir()))
PY = os.environ.get("SERVER_PYTHON", sys.executable)


def session_cookie(user_id: int) -> str:
    data = base64.b64encode(json.dumps({"user_id": user_id}).encode("utf-8"))
    return TimestampSigner("e2e-secret-key-0123456789").sign(data).decode("utf-8")


def wait_ready():
    for _ in range(60):
        try:
            urllib.request.urlopen(BASE + "/healthz", timeout=1)
            return
        except Exception:
            time.sleep(0.5)
    raise RuntimeError("server did not start")


def main() -> int:
    db = Path(tempfile.mkdtemp()) / "e2e.db"
    server = subprocess.Popen([PY, "-m", "tests.e2e.server", str(PORT), str(db)], cwd=ROOT,
                              env={**os.environ, "PYTHONPATH": str(ROOT)})
    problems: list[str] = []
    try:
        wait_ready()
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--no-sandbox"])
            ctx = browser.new_context(viewport={"width": 1100, "height": 900})
            page = ctx.new_page()
            page.on("console", lambda m: problems.append(f"console {m.type}: {m.text}") if m.type in ("error", "warning") else None)
            page.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))

            # 1. signed-out state
            page.goto(BASE + "/?error=Test%20error%20message")
            page.wait_for_selector("#login:not(.hidden)")
            assert page.locator("#app-layout").is_hidden(), "app layout must be hidden when signed out"
            assert "Test error message" in page.inner_text("#login-error")
            assert page.get_attribute("a.btn.primary", "href") == "/auth/login"
            page.screenshot(path=str(SHOTS / "ui_login.png"))
            problems[:] = [x for x in problems if "401" not in x]  # the 401 from /api/me is expected here

            # 2. signed in
            ctx.add_cookies([{"name": "mail-agent_session", "value": session_cookie(1), "url": BASE}])
            page.goto(BASE + "/")
            page.wait_for_selector("#tabs:not(.hidden)")
            assert page.inner_text("#who") == "me@example.com"

            # 3. preview run: live agent trace + sandboxed iframe
            page.click("[data-run=preview]")
            page.wait_for_selector("#run-status.succeeded", timeout=30000)
            trace = page.inner_text("#run-events")
            for step in ("collector:", "triage:", "analyst:", "summarizer:", "critic:", "deliver:"):
                assert step in trace, f"missing agent step {step}: {trace}"
            page.wait_for_selector("#preview-card:not(.hidden)")
            frame = page.frame_locator("#preview")
            frame.locator("text=Requires Your Attention").wait_for(timeout=10000)
            assert frame.locator("text=Waiting on Others").count() == 1
            page.screenshot(path=str(SHOTS / "ui_briefing.png"), full_page=True)

            # 4. real run
            page.click("[data-run=full]")
            expect(page.locator("#run-title")).to_contain_text("full", timeout=30000)
            expect(page.locator("#run-status")).to_have_text("succeeded", timeout=30000)
            assert "briefing e-mailed" in page.inner_text("#run-events")

            # 5. history
            page.click("[data-tab=history]")
            page.wait_for_selector("#runs-table tbody tr")
            assert page.locator("#runs-table tbody tr").count() == 2
            page.click("#runs-table tbody tr:first-child")
            page.wait_for_selector("#history-detail:not(.hidden)")
            assert page.locator("#hd-table tbody tr").count() == 4
            page.screenshot(path=str(SHOTS / "ui_history.png"), full_page=True)

            # 6. settings
            page.click("[data-tab=settings]")
            page.wait_for_selector("#settings-form select[name=provider] option", state="attached")
            assert page.input_value("#settings-form [name=provider]") == "claude"
            assert "A key is stored" in page.inner_text("#key-hint")
            page.fill("#settings-form [name=persona_name]", "Dawn")
            page.fill("#settings-form [name=priority_contacts]", "boss@corp.com\n@vip.org")
            page.click("#settings-form button[type=submit]")
            page.wait_for_selector("#toast:not(.hidden)")
            assert "Settings saved" in page.inner_text("#toast")
            page.reload()
            page.click("[data-tab=settings]")
            expect(page.locator("#settings-form [name=persona_name]")).to_have_value("Dawn")
            assert page.input_value("#settings-form [name=priority_contacts]") == "boss@corp.com\n@vip.org"
            page.screenshot(path=str(SHOTS / "ui_settings.png"), full_page=True)

            # 7. local model tab: training refuses with too little data and says why
            page.click("[data-tab=model]")
            page.wait_for_selector("#model-status div")
            assert "0 / 150" in page.inner_text("#model-status")
            page.click("#train-btn")
            page.wait_for_selector("#toast.error:not(.hidden)")
            assert "at least 150" in page.inner_text("#toast")
            page.screenshot(path=str(SHOTS / "ui_model.png"), full_page=True)

            # 8. dark mode + mobile width render without errors
            dark = browser.new_context(color_scheme="dark", viewport={"width": 390, "height": 800})
            dark.add_cookies([{"name": "mail-agent_session", "value": session_cookie(1), "url": BASE}])
            dpage = dark.new_page()
            dpage.on("console", lambda m: problems.append(f"console {m.type}: {m.text}") if m.type in ("error", "warning") else None)
            dpage.goto(BASE + "/")
            dpage.wait_for_selector("#tabs:not(.hidden)")
            dpage.screenshot(path=str(SHOTS / "ui_dark_mobile.png"))

            # 9. sign out
            page.click("[data-tab=account]")
            page.click("#logout-btn")
            page.wait_for_selector("#login:not(.hidden)")
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
    # Chrome logs every non-2xx fetch as a console error. These two are provoked on purpose by this script:
    # 401 = signed-out /api/me and post-logout reload, 422 = "train" with too little data.
    problems = [x for x in problems if not (x.startswith("console error: Failed to load resource")
                                            and ("401" in x or "422" in x))]
    if problems:
        print("BROWSER PROBLEMS:\n" + "\n".join(problems))
        return 1
    print("UI CHECK PASSED (no console errors, no CSP violations)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
