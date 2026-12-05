"""The claims ledger: one JSON file, written atomically, plus an optional Markdown view.

Statuses: logged -> claimed -> paid | short | rejected
"""
from __future__ import annotations

import calendar
import datetime as dt
import json
import shutil
from pathlib import Path

from .config import Config

PLAN_MONTHS = {"monthly": 1, "quarterly": 3, "annual": 12, "one-off": 1}
STATUSES = ("logged", "claimed", "paid", "short", "rejected")


class LedgerError(Exception):
    pass


def _d(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def _add_months(day: dt.date, n: int, to_day: int) -> dt.date:
    y, m = divmod(day.month - 1 + n, 12)
    y, m = day.year + y, m + 1
    return dt.date(y, m, min(to_day, calendar.monthrange(y, m)[1]))


class Ledger:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.pol = cfg.policy
        self.path = cfg.data_dir / "ledger.json"
        self.data = self._load()

    # storage -----------------------------------------------------------
    def _load(self) -> dict:
        if self.path.exists():
            return json.loads(self.path.read_text())
        return {"version": 1, "entries": [], "credits": []}

    def save(self) -> None:
        self.cfg.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n")
        tmp.replace(self.path)
        if self.cfg.markdown_view:
            (self.cfg.data_dir / "Ledger.md").write_text(self.markdown())

    def store_file(self, src: str | Path, month: str, name: str) -> str:
        src = Path(src).expanduser()
        if not src.is_file():
            raise LedgerError(f"file not found: {src}")
        dest_dir = self.cfg.media_dir / month
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"{name}{src.suffix.lower()}"
        shutil.copy2(src, dest)
        return str(dest)

    # policy ------------------------------------------------------------
    def claim_deadline(self, paid_on: dt.date) -> dt.date:
        if paid_on.day <= self.pol.claim_day:
            return paid_on.replace(day=min(self.pol.claim_day, calendar.monthrange(paid_on.year, paid_on.month)[1]))
        return _add_months(paid_on, 1, self.pol.claim_day)

    def expected_payout(self, claimed_on: dt.date) -> dt.date:
        return _add_months(claimed_on, 1, self.pol.pay_day)

    @staticmethod
    def monthly_usd(e: dict) -> float:
        return (e.get("amount_usd") or 0) / PLAN_MONTHS.get(e.get("plan") or "monthly", 1)

    def month_total(self, month: str) -> float:
        return sum(self.monthly_usd(e) for e in self.data["entries"]
                   if e["paid_on"][:7] == month and e["status"] != "rejected")

    def band(self, total: float) -> str:
        for limit, label in self.pol.bands:
            if total <= float(limit):
                return label
        return self.pol.bands[-1][1]

    def flags(self, e: dict, today: dt.date | None = None) -> list[str]:
        today = today or dt.date.today()
        out: list[str] = []
        if e["status"] in ("paid", "rejected"):
            return out
        if self.pol.approved_tools and (e.get("tool") or "").lower() not in self.pol.approved_tools and not e.get("approval_ref"):
            out.append("Tool is not on the approved list. Get approval first and record it as the approval reference.")
        total = self.month_total(e["paid_on"][:7])
        first_limit = float(self.pol.bands[0][0]) if self.pol.bands else 1e12
        if total > first_limit:
            out.append(f"Month total ${total:,.2f} needs {self.band(total)}.")
        if e["status"] == "logged" and today > _d(e["claim_by"]):
            out.append(f"Claim deadline {e['claim_by']} has passed.")
        if e["status"] == "claimed" and e.get("expected_by") and today > _d(e["expected_by"]):
            out.append(f"Payout was expected by {e['expected_by']} and has not been matched.")
        return out

    # entries -----------------------------------------------------------
    def get(self, eid: str) -> dict:
        for e in self.data["entries"]:
            if e["id"] == eid:
                return e
        raise LedgerError(f"no entry {eid}")

    def add(self, *, vendor: str, date: str, tool: str | None = None, amount_usd: float | None = None,
            amount_local: float | None = None, plan: str = "monthly", invoice: str | None = None,
            approval_ref: str | None = None, note: str | None = None, files: list | None = None,
            force: bool = False) -> dict:
        paid = _d(date)
        if plan not in PLAN_MONTHS:
            raise LedgerError(f"plan must be one of {', '.join(PLAN_MONTHS)}")
        for e in self.data["entries"]:
            same_invoice = invoice and e.get("invoice") == invoice
            same_charge = (e["vendor"].lower() == vendor.lower() and e["paid_on"] == date
                           and ((amount_usd is not None and e.get("amount_usd") == amount_usd)
                                or (amount_local is not None and e.get("amount_local") == amount_local)))
            if (same_invoice or same_charge) and not force:
                raise LedgerError(f"Looks like a duplicate of {e['id']} ({e['vendor']}, {e['paid_on']}).")
        n = sum(1 for e in self.data["entries"] if e["paid_on"] == date) + 1
        eid = f"R-{paid:%Y%m%d}-{n}"
        e = {
            "id": eid, "vendor": vendor, "tool": (tool or vendor).lower(), "plan": plan,
            "paid_on": date, "amount_usd": amount_usd, "amount_local": amount_local,
            "local_currency": self.pol.local_currency, "invoice": invoice,
            "approval_ref": approval_ref, "note": note, "status": "logged",
            "claim_by": self.claim_deadline(paid).isoformat(), "claimed_on": None,
            "expected_by": None, "claim_amount": None, "claim_currency": None,
            "paid_amount_local": None, "paid_ref": None, "files": [],
            "added": dt.date.today().isoformat(),
        }
        for i, f in enumerate(files or [], 1):
            e["files"].append(self.store_file(f, date[:7], f"{eid}-receipt{i}"))
        self.data["entries"].append(e)
        self.save()
        return e

    def update(self, eid: str, **fields) -> dict:
        e = self.get(eid)
        for k, v in fields.items():
            if v is None or k == "files":
                continue
            if k == "paid_on":
                e["claim_by"] = self.claim_deadline(_d(v)).isoformat()
            if k == "status" and v not in STATUSES:
                raise LedgerError(f"status must be one of {', '.join(STATUSES)}")
            e[k] = v
        for f in fields.get("files") or []:
            e["files"].append(self.store_file(f, e["paid_on"][:7], f"{eid}-file{len(e['files']) + 1}"))
        self.save()
        return e

    def delete(self, eid: str) -> None:
        e = self.get(eid)
        self.data["entries"].remove(e)
        self.save()

    def mark_claimed(self, eid: str, *, date: str | None = None, amount: float | None = None,
                     currency: str | None = None, confirmation: str | None = None) -> dict:
        e = self.get(eid)
        on = _d(date) if date else dt.date.today()
        e.update(status="claimed", claimed_on=on.isoformat(),
                 expected_by=self.expected_payout(on).isoformat(),
                 claim_amount=amount if amount is not None else e.get("amount_local"),
                 claim_currency=currency or self.pol.local_currency)
        if confirmation:
            e["files"].append(self.store_file(confirmation, e["paid_on"][:7], f"{eid}-confirmation"))
        self.save()
        return e

    def settle(self, ids: list[str], status: str, ref: str | None = None,
               amount_local: float | None = None, date: str | None = None) -> None:
        for eid in ids:
            e = self.get(eid)
            e.update(status=status, paid_ref=ref, paid_seen_on=date or dt.date.today().isoformat(),
                     paid_amount_local=amount_local if len(ids) == 1 else self._claim_local(e))
        self.save()

    # reconciliation ----------------------------------------------------
    def _claim_local(self, e: dict) -> float:
        if e.get("claim_currency") == self.pol.local_currency and e.get("claim_amount") is not None:
            return float(e["claim_amount"])
        return float(e.get("amount_local") or 0)

    def reconcile(self, *, date: str, amount_local: float, ref: str = "salary credit", apply: bool = False) -> dict:
        credit_day = _d(date)
        month_end = _add_months(credit_day, 0, 31)
        open_claims = [e for e in self.data["entries"] if e["status"] == "claimed"]
        due = [e for e in open_claims if _d(e["expected_by"]) <= month_end]
        later = [e for e in open_claims if e not in due]
        expected = round(sum(self._claim_local(e) for e in due), 2)
        diff = round(amount_local - expected, 2)
        if abs(diff) < 1:
            verdict = "match"
        elif diff < 0:
            verdict = "short"
        else:
            verdict = "over"
        result = {
            "date": date, "amount_local": amount_local, "ref": ref, "expected": expected,
            "difference": diff, "verdict": verdict,
            "due": [{"id": e["id"], "vendor": e["vendor"], "amount": self._claim_local(e),
                     "claimed_on": e["claimed_on"]} for e in due],
            "not_due_yet": [{"id": e["id"], "vendor": e["vendor"], "expected_by": e["expected_by"]} for e in later],
        }
        if apply:
            self.data["credits"].append({k: result[k] for k in ("date", "amount_local", "ref", "expected", "difference", "verdict")}
                                        | {"matched": [e["id"] for e in due]})
            if verdict == "match":
                for e in due:
                    e.update(status="paid", paid_amount_local=self._claim_local(e), paid_ref=ref, paid_seen_on=date)
            self.save()
        return result

    def status(self, today: dt.date | None = None) -> dict:
        today = today or dt.date.today()
        month = today.strftime("%Y-%m")
        es = self.data["entries"]
        return {
            "today": today.isoformat(),
            "month_total_usd": round(self.month_total(month), 2),
            "month_band": self.band(self.month_total(month)),
            "to_claim": [e for e in es if e["status"] == "logged"],
            "waiting": [e for e in es if e["status"] == "claimed"],
            "overdue": [e for e in es if e["status"] == "claimed" and e.get("expected_by") and today > _d(e["expected_by"])],
        }

    def entries_with_flags(self) -> list[dict]:
        return [e | {"flags": self.flags(e)} for e in sorted(self.data["entries"], key=lambda e: e["paid_on"], reverse=True)]

    # views ---------------------------------------------------------------
    def markdown(self) -> str:
        cur = self.pol.local_currency
        t = dt.date.today().isoformat()
        lines = ["---", "type: topic", f"updated: {t}", "title: Tool reimbursements", "tags: [money, reimbursements]", "---", "",
                 "# Tool reimbursements", "", "Written by claimtrail from `ledger.json`. Change it through the app.", "",
                 f"| ID | Status | Tool | Paid on | USD | {cur} charged | Claimed | Expected by | Paid {cur} |",
                 "|---|---|---|---|---|---|---|---|---|"]
        fmt = lambda v: f"{v:,.2f}" if isinstance(v, (int, float)) else ""
        for e in sorted(self.data["entries"], key=lambda e: e["paid_on"], reverse=True):
            lines.append(f"| {e['id']} | {e['status']} | {e['vendor']} | {e['paid_on']} | {fmt(e.get('amount_usd'))} | "
                         f"{fmt(e.get('amount_local'))} | {e.get('claimed_on') or ''} | {e.get('expected_by') or ''} | "
                         f"{fmt(e.get('paid_amount_local'))} |")
        months = sorted({e["paid_on"][:7] for e in self.data["entries"]}, reverse=True)
        if months:
            lines += ["", "## Monthly spend", "", "| Month | USD (monthly equivalent) | Approval |", "|---|---|---|"]
            lines += [f"| {m} | {self.month_total(m):,.2f} | {self.band(self.month_total(m))} |" for m in months]
        if self.data["credits"]:
            lines += ["", "## Salary credits checked", "", f"| Date | {cur} | Source | Claims | Verdict |", "|---|---|---|---|---|"]
            lines += [f"| {c['date']} | {c['amount_local']:,.2f} | {c['ref']} | {', '.join(c['matched'])} | {c['verdict']} |"
                      for c in self.data["credits"]]
        return "\n".join(lines) + "\n"
