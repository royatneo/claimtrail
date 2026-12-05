"""Fill the claim form in a real browser window. The user always presses Submit.

Runs as its own process (`claimtrail fill <id>`) so the web server stays responsive.
Uses a dedicated browser profile in ~/.claimtrail/browser: sign in to your work
account there once and it is remembered. Progress is written to
<data_dir>/jobs/<id>.json for the web UI.
"""
from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path

from . import agents
from .config import Config
from .ledger import Ledger

SCRAPE_JS = r"""
() => {
  const txt = el => (el ? el.innerText || el.textContent || '' : '').replace(/\s+/g, ' ').trim();
  let items = [...document.querySelectorAll('[data-automation-id="questionItem"]')];
  let flavour = 'msforms';
  if (!items.length) { items = [...document.querySelectorAll('[role="listitem"]')].filter(i => i.querySelector('[role="heading"]')); flavour = 'gforms'; }
  return items.map((q, i) => {
    q.setAttribute('data-ct-index', String(i));
    const title = txt(q.querySelector('[data-automation-id="questionTitle"], [role="heading"]')) || txt(q).slice(0, 120);
    let type = 'text', options = [];
    const radios = q.querySelectorAll('input[type="radio"], [role="radio"]');
    const checks = q.querySelectorAll('input[type="checkbox"], [role="checkbox"]');
    if (q.querySelector('input[type="file"], [data-automation-id="fileUpload"], button[aria-label*="pload" i]')) type = 'file';
    else if (radios.length) { type = 'choice'; options = [...radios].map(r => txt(r.closest('label, [data-automation-id="choiceItem"], [role="radio"]')) || r.value); }
    else if (checks.length) { type = 'multi'; options = [...checks].map(r => txt(r.closest('label, [data-automation-id="choiceItem"], [role="checkbox"]')) || r.value); }
    else if (q.querySelector('[role="combobox"], [aria-haspopup="listbox"], select')) type = 'dropdown';
    else if (q.querySelector('input[type="date"], input[aria-label*="date" i], input[placeholder*="date" i]')) type = 'date';
    else if (q.querySelector('textarea')) type = 'long_text';
    const required = !!q.querySelector('[aria-required="true"], [required]') || /\*\s*$/.test(title);
    const inp = q.querySelector('input:not([type="hidden"]):not([type="radio"]):not([type="checkbox"]), textarea');
    const hint = inp ? (inp.getAttribute('placeholder') || '') : '';
    return { index: i, title, type, options, required, hint, flavour };
  });
}
"""

CONFIRM_WORDS = ("response was submitted", "your response has been recorded", "thanks for", "thank you",
                 "submit another response", "your response was sent")


class Job:
    def __init__(self, cfg: Config, eid: str):
        self.path = cfg.data_dir / "jobs" / f"{eid}.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.state: dict = {"id": eid, "started": dt.datetime.now().isoformat(timespec="seconds")}

    def set(self, state: str, message: str, **extra) -> None:
        self.state.update(state=state, message=message, updated=dt.datetime.now().isoformat(timespec="seconds"), **extra)
        self.path.write_text(json.dumps(self.state, indent=2))


def read_job(cfg: Config, eid: str) -> dict | None:
    p = cfg.data_dir / "jobs" / f"{eid}.json"
    return json.loads(p.read_text()) if p.exists() else None


def _open_browser(pw, cfg: Config):
    cfg.browser_profile.mkdir(parents=True, exist_ok=True)
    try:
        return pw.chromium.launch_persistent_context(str(cfg.browser_profile), headless=False, channel="chrome",
                                                     viewport={"width": 1200, "height": 900})
    except Exception:
        return pw.chromium.launch_persistent_context(str(cfg.browser_profile), headless=False,
                                                     viewport={"width": 1200, "height": 900})


def _wait_for_questions(page, job: Job, timeout_s: int = 600) -> list[dict]:
    end = time.time() + timeout_s
    asked = False
    while time.time() < end:
        try:
            qs = page.evaluate(SCRAPE_JS)
        except Exception:
            qs = []
        if qs:
            return qs
        if not asked and ("login" in page.url or "signin" in page.url or "accounts.google" in page.url):
            job.set("sign_in", "Sign in to your work account in the browser window that opened. claimtrail waits.")
            asked = True
        time.sleep(2)
    raise TimeoutError("The form's questions never appeared.")


def _fill_one(page, q: dict, value: str, receipt: str | None) -> str:
    box = page.locator(f'[data-ct-index="{q["index"]}"]')
    t = q["type"]
    if t == "file":
        if not receipt:
            return "no receipt file to attach"
        inp = box.locator('input[type="file"]')
        if inp.count():
            inp.first.set_input_files(receipt)
            return "attached"
        return "attach the receipt by hand"
    if t in ("choice", "multi"):
        for v in [s.strip() for s in value.split(";")] if t == "multi" else [value]:
            box.get_by_text(v, exact=True).first.click()
        return "picked"
    if t == "dropdown":
        sel = box.locator("select")
        if sel.count():
            sel.first.select_option(label=value)
        else:
            box.locator('[role="combobox"], [aria-haspopup="listbox"]').first.click()
            page.get_by_role("option", name=value, exact=True).first.click()
        return "picked"
    field = box.locator('textarea, input:not([type="hidden"]):not([type="radio"]):not([type="checkbox"])').first
    field.fill(value)
    if t == "date":
        field.press("Escape")
    return "typed"


def _confirmed(page) -> bool:
    try:
        body = page.inner_text("body").lower()
    except Exception:
        return False
    return any(w in body for w in CONFIRM_WORDS) and not page.evaluate(SCRAPE_JS)


def fill(cfg: Config, eid: str, wait_minutes: int = 30) -> None:
    from playwright.sync_api import sync_playwright

    job = Job(cfg, eid)
    ledger = Ledger(cfg)
    entry = ledger.get(eid)
    if not cfg.form_url:
        job.set("error", "Set form_url in ~/.claimtrail/config.toml first.")
        return
    receipt = next((f for f in entry["files"] if "-receipt" in f), entry["files"][0] if entry["files"] else None)
    job.set("opening", "Opening the claim form.")
    with sync_playwright() as pw:
        ctx = _open_browser(pw, cfg)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(cfg.form_url, wait_until="domcontentloaded")
            questions = _wait_for_questions(page, job)
            job.set("mapping", f"Found {len(questions)} questions. Asking your agent how to fill them.", questions=questions)
            agent, plan = agents.map_form(cfg, questions, entry)
            by_index = {q["index"]: q for q in questions}
            results = []
            for a in plan.get("answers", []):
                q = by_index.get(a["index"])
                if not q:
                    continue
                try:
                    outcome = _fill_one(page, q, a["value"], receipt)
                except Exception as exc:  # keep going; the user reviews everything anyway
                    outcome = f"could not fill: {exc.__class__.__name__}"
                results.append({"question": q["title"], "value": a["value"], "outcome": outcome})
            job.set("review", "Filled. Check every answer in the browser window, fix anything, then press Submit yourself.",
                    agent=agent, results=results, missing=plan.get("missing", []))
            end = time.time() + wait_minutes * 60
            while time.time() < end:
                if page.is_closed():
                    job.set("cancelled", "The browser window was closed before submitting. Nothing was recorded.")
                    return
                if _confirmed(page):
                    shot = cfg.data_dir / "jobs" / f"{eid}-confirmation.png"
                    page.screenshot(path=str(shot), full_page=True)
                    amount = entry.get("amount_local")
                    ledger = Ledger(cfg)
                    ledger.mark_claimed(eid, amount=amount, currency=cfg.policy.local_currency if amount is not None else "USD",
                                        confirmation=str(shot))
                    shot.unlink(missing_ok=True)
                    job.set("claimed", "Submitted. Confirmation saved and the claim is marked as claimed.")
                    time.sleep(3)
                    return
                time.sleep(2)
            job.set("timeout", "No submission seen within the time limit. Nothing was recorded.")
        except Exception as exc:
            job.set("error", f"{exc.__class__.__name__}: {exc}")
        finally:
            try:
                ctx.close()
            except Exception:
                pass
