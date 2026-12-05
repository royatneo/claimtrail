"""claimtrail command line. `claimtrail serve` starts the app; the rest is for scripts and agents."""
from __future__ import annotations

import argparse
import json
import sys

from . import agents, config
from .ledger import PLAN_MONTHS, STATUSES, Ledger, LedgerError


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="claimtrail", description="Track tool reimbursement claims from receipt to payslip.")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="start the local web app")
    s.add_argument("--port", type=int, default=8787)
    s.add_argument("--no-open", action="store_true")

    sub.add_parser("init", help="create ~/.claimtrail/config.toml and print its path")
    sub.add_parser("doctor", help="check config and agent CLIs")

    s = sub.add_parser("read", help="read a receipt with your agent and print the fields (adds nothing)")
    s.add_argument("files", nargs="+")

    s = sub.add_parser("add", help="log a payment")
    s.add_argument("--vendor", required=True)
    s.add_argument("--date", required=True)
    s.add_argument("--tool")
    s.add_argument("--usd", type=float, dest="amount_usd")
    s.add_argument("--local", type=float, dest="amount_local", help="amount charged in your salary currency")
    s.add_argument("--plan", default="monthly", choices=PLAN_MONTHS)
    s.add_argument("--invoice")
    s.add_argument("--approval-ref")
    s.add_argument("--note")
    s.add_argument("--file", action="append", dest="files")
    s.add_argument("--force", action="store_true")

    s = sub.add_parser("update", help="change fields or attach files")
    s.add_argument("id")
    for k in ("vendor", "tool", "plan", "invoice", "approval_ref", "note", "paid_on", "status"):
        s.add_argument("--" + k.replace("_", "-"), dest=k)
    s.add_argument("--usd", type=float, dest="amount_usd")
    s.add_argument("--local", type=float, dest="amount_local")
    s.add_argument("--file", action="append", dest="files")

    s = sub.add_parser("fill", help="open the claim form, fill it, wait for you to press Submit")
    s.add_argument("id")
    s.add_argument("--wait-minutes", type=int, default=30)

    s = sub.add_parser("claimed", help="record a claim you submitted yourself")
    s.add_argument("id")
    s.add_argument("--date")
    s.add_argument("--amount", type=float)
    s.add_argument("--currency")
    s.add_argument("--confirmation")

    s = sub.add_parser("settle", help="mark entries paid, short or rejected by hand")
    s.add_argument("ids", nargs="+")
    s.add_argument("--status", default="paid", choices=STATUSES[2:])
    s.add_argument("--ref")
    s.add_argument("--local", type=float, dest="amount_local")

    s = sub.add_parser("reconcile", help="check a reimbursement credit against open claims")
    s.add_argument("--date", required=True)
    s.add_argument("--local", type=float, required=True, dest="amount_local")
    s.add_argument("--ref", default="salary credit")
    s.add_argument("--apply", action="store_true")

    s = sub.add_parser("list")
    s.add_argument("--status", choices=STATUSES)
    sub.add_parser("status")

    a = p.parse_args(argv)
    try:
        if a.cmd == "serve":
            from .server import serve
            return serve(a.port, not a.no_open)
        if a.cmd == "init":
            print(config.ensure_config())
            return
        cfg = config.load()
        if a.cmd == "doctor":
            av = agents.available()
            _print({"config": str(config.CONFIG_PATH), "agents_installed": av, "agent_setting": cfg.agent,
                    "form_url_set": bool(cfg.form_url), "claimant_fields_set": [k for k, v in cfg.claimant.items() if v],
                    "data_dir": str(cfg.data_dir), "media_dir": str(cfg.media_dir)})
            return
        if a.cmd == "read":
            agent, draft = agents.read_receipt(cfg, a.files)
            _print({"agent": agent, "draft": draft})
            return
        if a.cmd == "fill":
            from .formfill import fill
            return fill(cfg, a.id, a.wait_minutes)
        led = Ledger(cfg)
        if a.cmd == "add":
            e = led.add(vendor=a.vendor, date=a.date, tool=a.tool, amount_usd=a.amount_usd, amount_local=a.amount_local,
                        plan=a.plan, invoice=a.invoice, approval_ref=a.approval_ref, note=a.note, files=a.files, force=a.force)
            _print(e | {"flags": led.flags(e)})
        elif a.cmd == "update":
            fields = {k: v for k, v in vars(a).items() if k not in ("cmd", "id")}
            _print(led.update(a.id, **fields))
        elif a.cmd == "claimed":
            _print(led.mark_claimed(a.id, date=a.date, amount=a.amount, currency=a.currency, confirmation=a.confirmation))
        elif a.cmd == "settle":
            led.settle(a.ids, a.status, a.ref, a.amount_local)
            print(f"marked {', '.join(a.ids)} as {a.status}")
        elif a.cmd == "reconcile":
            _print(led.reconcile(date=a.date, amount_local=a.amount_local, ref=a.ref, apply=a.apply))
        elif a.cmd == "list":
            _print([e for e in led.entries_with_flags() if not a.status or e["status"] == a.status])
        elif a.cmd == "status":
            st = led.status()
            _print({k: ([f"{e['id']} {e['vendor']}" for e in v] if isinstance(v, list) else v) for k, v in st.items()})
    except (LedgerError, agents.AgentError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
