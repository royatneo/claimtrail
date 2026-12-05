"""Local web app. Binds to 127.0.0.1 only and refuses requests from other origins."""
from __future__ import annotations

import json
import subprocess
import sys
import traceback
import uuid
from email import policy as email_policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import agents, config, formfill
from .ledger import Ledger, LedgerError

ALLOWED_UPLOAD = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf"}
MAX_UPLOAD = 15 * 1024 * 1024


def _state(cfg: config.Config) -> dict:
    led = Ledger(cfg)
    st = led.status()
    return {
        "entries": led.entries_with_flags(),
        "credits": led.data["credits"],
        "status": {k: (len(v) if isinstance(v, list) else v) for k, v in st.items()},
        "setup": {
            "agents": agents.available(),
            "agent_setting": cfg.agent,
            "form_url_set": bool(cfg.form_url),
            "claimant_set": any(cfg.claimant.values()) if cfg.claimant else False,
            "config_path": str(config.CONFIG_PATH),
            "local_currency": cfg.policy.local_currency,
        },
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "claimtrail"

    def log_message(self, fmt, *args):  # quiet
        pass

    # helpers -------------------------------------------------------------
    def _origin_ok(self) -> bool:
        port = self.server.server_address[1]
        ok_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if self.headers.get("Host") not in ok_hosts:
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin.replace("http://", "") in ok_hosts

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json")

    def _body_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def _upload(self, cfg: config.Config) -> list[Path]:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_UPLOAD:
            raise LedgerError("File too large (15 MB max).")
        raw = self.rfile.read(n)
        msg = BytesParser(policy=email_policy.default).parsebytes(
            f"Content-Type: {self.headers.get('Content-Type')}\r\n\r\n".encode() + raw)
        inbox = cfg.data_dir / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        saved = []
        for part in msg.iter_parts():
            name = part.get_filename()
            if not name:
                continue
            ext = Path(name).suffix.lower()
            if ext not in ALLOWED_UPLOAD:
                raise LedgerError(f"Unsupported file type {ext}. Use PNG, JPG, WEBP or PDF.")
            dest = inbox / f"{uuid.uuid4().hex}{ext}"
            dest.write_bytes(part.get_payload(decode=True))
            saved.append(dest)
        if not saved:
            raise LedgerError("No file received.")
        return saved

    # routes --------------------------------------------------------------
    def do_GET(self):
        if not self._origin_ok():
            return self._send(403, b"forbidden", "text/plain")
        cfg = config.load()
        url = urlparse(self.path)
        try:
            if url.path == "/":
                html = resources.files("claimtrail").joinpath("static/index.html").read_bytes()
                return self._send(200, html, "text/html; charset=utf-8")
            if url.path == "/api/state":
                return self._json(_state(cfg))
            if url.path.startswith("/api/jobs/"):
                return self._json(formfill.read_job(cfg, url.path.rsplit("/", 1)[1]) or {})
            if url.path == "/file":
                p = Path(parse_qs(url.query).get("path", [""])[0]).resolve()
                roots = [cfg.media_dir.resolve(), (cfg.data_dir / "inbox").resolve()]
                if not any(p.is_relative_to(r) for r in roots) or not p.is_file():
                    return self._send(404, b"not found", "text/plain")
                ctype = {".pdf": "application/pdf", ".png": "image/png", ".webp": "image/webp",
                         ".gif": "image/gif"}.get(p.suffix.lower(), "image/jpeg")
                return self._send(200, p.read_bytes(), ctype)
            return self._send(404, b"not found", "text/plain")
        except Exception as exc:
            traceback.print_exc()
            return self._json({"error": str(exc)}, 500)

    def do_POST(self):
        if not self._origin_ok():
            return self._send(403, b"forbidden", "text/plain")
        cfg = config.load()
        path = urlparse(self.path).path
        try:
            if path == "/api/read-receipt":
                files = self._upload(cfg)
                agent, draft = agents.read_receipt(cfg, files)
                return self._json({"agent": agent, "draft": draft, "uploads": [str(f) for f in files]})
            if path == "/api/read-credit":
                files = self._upload(cfg)
                agent, draft = agents.read_credit(cfg, files)
                for f in files:
                    f.unlink(missing_ok=True)  # payslips are not kept
                return self._json({"agent": agent, "draft": draft})
            body = self._body_json()
            led = Ledger(cfg)
            if path == "/api/entries":
                uploads = [u for u in body.pop("uploads", []) if Path(u).resolve().is_relative_to((cfg.data_dir / "inbox").resolve())]
                e = led.add(files=uploads, **{k: body.get(k) or None for k in
                            ("vendor", "date", "tool", "amount_usd", "amount_local", "invoice", "approval_ref", "note")},
                            plan=body.get("plan") or "monthly", force=bool(body.get("force")))
                for u in uploads:
                    Path(u).unlink(missing_ok=True)
                return self._json(e | {"flags": led.flags(e)})
            parts = path.strip("/").split("/")
            if len(parts) == 4 and parts[:2] == ["api", "entries"]:
                eid, action = parts[2], parts[3]
                if action == "update":
                    return self._json(led.update(eid, **body))
                if action == "delete":
                    led.delete(eid)
                    return self._json({"ok": True})
                if action == "claimed":
                    return self._json(led.mark_claimed(eid, date=body.get("date"), amount=body.get("amount"),
                                                       currency=body.get("currency")))
                if action == "settle":
                    led.settle([eid], body.get("status", "paid"), body.get("ref"), body.get("amount_local"))
                    return self._json({"ok": True})
                if action == "fill":
                    led.get(eid)
                    subprocess.Popen([sys.executable, "-m", "claimtrail.cli", "fill", eid],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                    return self._json({"ok": True})
            if path == "/api/reconcile":
                return self._json(led.reconcile(date=body["date"], amount_local=float(body["amount_local"]),
                                                ref=body.get("ref") or "salary credit", apply=bool(body.get("apply"))))
            return self._send(404, b"not found", "text/plain")
        except (LedgerError, agents.AgentError, KeyError, ValueError, TypeError) as exc:
            return self._json({"error": str(exc)}, 400)
        except Exception as exc:
            traceback.print_exc()
            return self._json({"error": str(exc)}, 500)


def serve(port: int = 8787, open_browser: bool = True) -> None:
    config.ensure_config()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"claimtrail running at {url}  (Ctrl+C to stop)")
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
